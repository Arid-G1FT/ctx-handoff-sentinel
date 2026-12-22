import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createReadLedger } from '../../dsh-plugin/lib/read-evidence.js'
import { firstReportAndRecovery } from '../../dsh-plugin/lib/session-recovery.js'

const cases=JSON.parse(readFileSync(new URL('./read-evidence.json',import.meta.url)))
const cwd=process.cwd(), path=resolve(cwd,'sample.txt')
function simulate(l,scope,st,id) {
  const [letter,first,last,kind]=st
  const file_path='sample.txt', args={file_path,offset:first,limit:last-first+1}
  l.event(scope,cwd,{type:'tool/call',data:{name:letter==='list'?'bash':letter==='write'?'write':'read',callId:id,arguments:JSON.stringify(args)}})
  if(['list','write'].includes(letter)) return
  const fs={processPath:()=>path,stat:async ()=>({type:'file',version:kind==='no-version'?'other':letter})}
  l.observed(scope,fs,{targetKey:path},{kind:'present',version:letter},{name:'read',callId:id,rootCallId:id})
  const lines=Array.from({length:last-first+1},(_,i)=>({number:first+i,text:letter+(first+i)}))
  const footer=last===4?'(End of file - total 4 lines)':`(Showing lines ${first}-${last} of 4. Use offset=${last+1} to continue.)`
  const body=lines.map(i=>`${i.number}: ${i.text}`).join('\n')
  const text=`<path>${path}</path>\n<type>file</type>\n<content>\n${body}\n\n${footer}\n</content>`
  l.event(scope,cwd,{type:'tool/result',data:{meta:{path,offset:first,lines,totalLines:4},
    message:{role:'tool',toolCallId:id,content:[{type:'text',text:kind==='different'?'different body':text}]}}})
}
for(const [name,steps,expected,cross] of cases) test(name,async()=>{
  const l=createReadLedger(), scope={}
  steps.forEach((st,i)=>simulate(l,scope,st,String(i)))
  const c=(await l.snapshot(scope)).counts
  assert.equal(c.crossVersion,cross?1:0)
  assert.equal(c.full+c.partial+c.unknown+c.cumulative,expected==='none'?0:1)
  if(expected!=='none')assert.equal(c[expected],1)
})
test('scope change cannot inherit another task; replay without native signals is unknown',async()=>{
  const l=createReadLedger(),scope={},other={}
  simulate(l,scope,['A',1,4],'live')
  assert.equal(await l.snapshot(other),null)
  assert.equal((await l.snapshot(scope)).counts.full,1)
})
test('retention, delivery, and first report are separate; no compaction signal means unknown',()=>{
 const session={seq:0,eventAt:()=>undefined,inheritedEventCount:0}, card={items:[{seq:1,text:'keep'}]}
 assert.deepEqual(firstReportAndRecovery(session,{seq:5,id:'K',summary:null},card,0),{retained:null,delivered:false,firstFiles:null})
 assert.deepEqual(firstReportAndRecovery(session,{seq:5,id:'K',summary:{data:{shadowedSeqs:[1],summary:[{type:'text',text:'keep'}]}}},card,0),{retained:1,delivered:false,firstFiles:null})
})

test('file-list coverage is not a count of lost bodies or a red verdict',async()=>{
  const f=JSON.parse(readFileSync(new URL('./report-coverage.json',import.meta.url)))
  const {initialGuardState,assessReport}=await import('../../dsh-plugin/lib/core.js')
  const st=initialGuardState({cwd})
  st.files=Array.from({length:f.written},(_,i)=>({abs:resolve(cwd,'m'+i+'.txt')}))
  const r={verdict:'green',files:st.files.slice(0,f.reported).map(x=>({path:x.abs,reason:'synthetic write'})),constraints:[],nextStep:'check',verify:['npm test'],unknowns:[]}
  const outcome=assessReport(st,r)
  assert.notEqual(outcome.level,'red')
  assert.equal(outcome.counts.missing,f.written-f.reported)
  assert.equal(await createReadLedger().snapshot({}),null)
})
test('the first bound report remains separate from next-step injection; stale reports do not count',()=>{
 const src=(n,id)=>({kind:'dsh-context-guard',form:'notice',guardCompactionSeq:n,guardCompactionId:id,
   guardReport:JSON.stringify({verdict:'green',files:[{path:'a.txt'}],constraints:[],nextStep:'check',verify:['npm test'],unknowns:[]})})
 const log=[{seq:0,type:'unused'}, {seq:1,type:'unused'}, {seq:2,type:'user/message',data:{source:src(0,'old')}},
   {seq:3,type:'user/message',data:{source:{kind:'dsh-context-guard-recovery',compactionId:'k'}}},
   {seq:4,type:'user/message',data:{source:src(1,'k')}}]
 const s={seq:log.length,eventAt:i=>log[i]}, c={seq:1,id:'k',summary:null}
 assert.deepEqual(firstReportAndRecovery(s,c,{items:[]},0),{retained:null,delivered:true,firstFiles:1})
})
