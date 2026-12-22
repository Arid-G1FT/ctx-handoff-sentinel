import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createReadLedger } from '../../dsh-plugin/lib/read-evidence.js'
import { initialGuardState, applyGuardEvent } from '../../dsh-plugin/lib/core.js'
import { firstReportAndRecovery } from '../../dsh-plugin/lib/session-recovery.js'

const cases=JSON.parse(readFileSync(new URL('./read-evidence.json',import.meta.url)))
const cwd=process.cwd(), path=resolve(cwd,'sample.txt')
function simulate(l,scope,st,id,backend) {
  const [letter,first,last,kind]=st
  const file_path='sample.txt', args={file_path,offset:first,limit:last-first+1}
  l.event(scope,cwd,{type:'tool/call',data:{name:letter==='list'?'bash':letter==='write'?'write':'read',callId:id,arguments:JSON.stringify(letter==='list'?{command:'git ls-files'}:args)}})
  if(letter==='list') l.event(scope,cwd,{type:'tool/result',data:{message:{role:'tool',toolCallId:id,content:[{type:'text',text:'sample.txt'}]}}})
  if(['list','write'].includes(letter)) return
  const fs=backend??{processPath:()=>path,stat:async ()=>({type:'file',version:kind==='no-version'?'other':letter})}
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
 const log=[{seq:0,type:'unused'}, {seq:1,type:'compaction/end',data:{compactionId:'k'}}, {seq:2,type:'user/message',data:{source:src(0,'old')}},
   {seq:3,type:'user/message',data:{source:{kind:'dsh-context-guard-recovery',compactionId:'k'}}},
   {seq:4,type:'user/message',data:{source:src(1,'k')}}]
 const s={seq:log.length,eventAt:i=>log[i]}, c={seq:1,id:'k',summary:null}
 assert.deepEqual(firstReportAndRecovery(s,c,{items:[]},0,log.reduce(applyGuardEvent,initialGuardState({id:'s',cwd})).firstAudit),{retained:null,delivered:true,firstFiles:1})
})
test('first foreground and durable inbox receipts are not replaced by later notices',()=>{
 const raw=n=>JSON.stringify({verdict:'green',files:Array.from({length:n},(_,i)=>({path:'m'+i})),nextStep:'check',verify:['npm test'],unknowns:[]})
 const at=(type,data)=>({type,data})
 const c={seq:1,id:'k',summary:null}
 const src={kind:'dsh-context-guard',form:'notice',guardCompactionSeq:1,guardCompactionId:'k'}
 const legacy=n=>at('user/message',{role:'user',source:{...src,guardReport:raw(n)}})
 const start=at('compaction/end',{compactionId:'k'})
 const make=a=>{const log=a.map((x,seq)=>({...x,seq,time:seq}));return {id:'own',header:{id:'own',cwd},seq:log.length,eventAt:i=>log[i]}}
 const fg=[at('user/message',{role:'user',source:{kind:src.kind,guardCompactionId:'k',guardCompactionSeq:1},content:[{type:'text',text:'[[DSH-CONTEXT-GUARD:PROBE:auto]]'}]}),
   at('assistant/message',{message:{content:[{type:'text',text:'DSH_GUARD_JSON: '+raw(2)}]}}),at('turn/end',{})]
 const reset=[at('command/run',{name:'guard',args:'reset',commandId:'reset',source:{kind:'user'}}),at('command/done',{commandId:'reset',kind:'success',text:'reset'})]
 const inbox=(n,sid,seq)=>at('agent/inbox/spliced',{target:'next-step',inserted:[{role:'user',id:'msg',source:{...src,guardReport:raw(n),guardInbox:{id:'msg',seq,session:sid,project:'project'}}}]})
 for(const [events,expected] of [[fg,2],[[...fg,legacy(3)],2],[[inbox(1,'own',2)],1],[[inbox(1,'own',2),legacy(2)],1],[[inbox(1,'foreign',2),legacy(3)],3],
    [[inbox(1,'own',99),legacy(3)],3],[[legacy(2)],2],[[fg[1],fg[2]],null],[[legacy(0),legacy(3)],0],[[fg[0],...reset,fg[1],fg[2]],null],[[fg[0],at('compaction/end',{compactionId:'new-failed',error:{message:'failed'}}),fg[1],fg[2]],null]]) {
   const s=make([at('unused',{}),start,...events])
   assert.deepEqual(firstReportAndRecovery(s,c,{items:[]},0,Array.from({length:s.seq},(_,i)=>s.eventAt(i)).reduce(applyGuardEvent,initialGuardState(s.header)).firstAudit,'project'),{retained:null,delivered:false,firstFiles:expected})
 }
})

test('attested unchanged listing preserves history, not an opaque mutation; incoming revision changes fail closed',async()=>{
 let version='A'
 const l=createReadLedger(), scope={}, fs={processPath:()=>path,stat:async()=>({type:'file',version})}
 simulate(l,scope,['A',1,4],'r',fs)
 assert.equal((await l.snapshot(scope)).counts.full,1)
 version='B'
 simulate(l,scope,['list'],'paths')
 assert.equal((await l.snapshot(scope)).counts.unknown,1)
 simulate(l,scope,['B',1,4],'again',fs)
 assert.equal((await l.snapshot(scope)).counts.full,1)
 l.event(scope,cwd,{type:'tool/call',data:{name:'bash',callId:'compound',arguments:JSON.stringify({command:'git ls-files && run-other-command'})}})
 assert.equal((await l.snapshot(scope)).counts.unknown,1)
})
