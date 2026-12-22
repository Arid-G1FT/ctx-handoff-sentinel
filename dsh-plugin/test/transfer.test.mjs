import {hook as callHook,withoutNode} from './transfer-child.mjs'
import test from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync, spawnSync } from 'node:child_process'
import { chmod, mkdir, mkdtemp, readFile, realpath, rename, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { apply } from '../index.js'
import { initialGuardState } from '../lib/core.js'
import { runTransfer } from '../lib/transfer.js'
const root=resolve(dirname(fileURLToPath(import.meta.url)),'../..')
const objective='Please prepare a timetable.'
const restriction='未经我批准，不得发布'
async function fixture(t){
  const tmp=await realpath(await mkdtemp(join(tmpdir(),'ctx51-')))
  const repo=join(tmp,'repo'), dir=join(tmp,'private-exchange')
  await mkdir(repo);execFileSync('git',['init','-q','-b','main',repo])
  const vars={CTX_GUARD_TRANSFER_DIR:dir,CTX_GUARD_SOURCE_DIR:join(tmp,'witness'),CTX_GUARD_STATE_DIR:join(tmp,'codex-state')}
  const old=Object.fromEntries(Object.keys(vars).map(k=>[k,process.env[k]]));Object.assign(process.env,vars)
  const cleanup=[]
  t.after(async()=>{for(const cb of cleanup)cb?.(); for(const [k,v] of Object.entries(old)){if(v===undefined)delete process.env[k];else process.env[k]=v}
    await rm(tmp,{recursive:true,force:true})})
  const python=execFileSync(process.env.PYTHON??'python',['-c','import sys;print(sys.executable)'],{encoding:'utf8'}).trim()

  const run=(args,env,input)=>{const result=spawnSync(process.env.PYTHON??'python',args,{encoding:'utf8',env:{...process.env,...env},input:JSON.stringify(input),cwd:repo});assert.equal(result.status,0,result.stderr);return result.stdout}
  const market=join(tmp,'market')
  run(['-B',join(root,'scripts/build_codex_plugin.py'),'--output',market],{},'')
  const hook=join(market,'ctx-guard/skill/scripts/codex_hook.py')
  function codex(id='codex-root'){
    let turn=0
    let noNode=false
    const event=(eventName,extra={})=>callHook(python,hook,{session_id:id,cwd:repo,hook_event_name:eventName,...extra},
      {...(noNode?withoutNode(process.env):process.env),CTX_GUARD_TASK_CARD_DIR:join(tmp,'cards')})
    const start=event('SessionStart',{source:'startup'})
    const text=async(prompt,extra={})=>{await start;return event('UserPromptSubmit',{prompt,turn_id:'turn'+(++turn),...extra})}
    const command=async(c,extra)=>{const out=await text('guard transfer '+c,extra);const msg=out.systemMessage??out.hookSpecificOutput?.additionalContext??''
      return msg?JSON.parse(msg.slice(msg.indexOf('{'))):null}
    return {text,command,nodeAvailable(v){noNode=!v}}
  }
  function dsh(id='dsh-root'){
    const events=[],handlers=[],registered=new Map(),session={id,header:{id,cwd:repo,delegationDepth:0},seq:0,eventAt:i=>events[i]}
    const agent={id,session},state=initialGuardState(session.header)
    let projection
    const ctx={commands:{register:d=>registered.set(d.name,d)},agents:{get:key=>key===id?agent:null,roots:()=>[agent]},
      logger:()=>({info(){},warn(){},error(){}}),on:(k,fn)=>handlers.push([k,fn]),effect:f=>{cleanup.push(f())},get:()=>undefined,
      sessionProjections:{register:p=>{projection=p},stateOf:()=>state}}
    apply(ctx,{autoProbe:false,taskCardDir:join(tmp,'cards')})
    const feed=async(type,data)=>{const seq=session.seq;const row={type,data,seq,time:seq+1};events.push(row);session.seq++
      Object.assign(state,projection.apply(state,row));for(const [k,fn] of handlers)if(k==='session/event')await fn(session,row)}
    const text=(s,source={kind:'user'})=>feed('user/message',{role:'user',source,content:[{type:'text',text:s}]})
    const command=async(c,source={kind:'user'})=>{
      const rawInput='transfer '+c,commandId='c'+session.seq
      await feed('command/run',{name:'guard',commandId,args:rawInput,source})
      const reply=await registered.get('guard').handler({agent,rawInput,commandId,signal:AbortSignal.timeout(5000)})
      try{return JSON.parse(reply.text)}catch{return {status:'blocked',reason:reply.text}}
    }
    const pre=async(line)=>{
      let decision={kind:'accept',messages:[{role:'user',source:{kind:'user'},content:[{type:'text',text:line}]}]}
      for(const [k,fn] of handlers)if(k==='agent/pre-step'){const old=decision;decision=await fn({agent,signal:AbortSignal.timeout(5000)},async()=>old)}
      return decision.messages.filter(m=>m.source.kind==='ctx-guard-transfer-reference')
    }
    return {text,command,pre}
  }
  return {tmp,dir,repo,codex,dsh}
}
for(const direction of ['codex-to-dsh','dsh-to-codex'])test(direction+' through packaged Codex hook and DSH owner command',async t=>{
  const f=await fixture(t), [src,dst]=direction==='codex-to-dsh'?[f.codex(),f.dsh()]:[f.dsh(),f.codex()]
  await src.text(objective);await src.text(restriction);await src.text('Still missing the timetable receipt.')
  await dst.text(objective)
  const {target}=await dst.command('here');assert.match(target,/^[a-f0-9]{24}$/)
  const items=(await src.command('list')).items
  const keep=items.find(r=>r.kind==='constraint');assert.ok(keep);assert.equal(keep.text,restriction)
  const send='offer '+target+' '+keep.key
  const offer=await src.command(send);assert.equal(offer.status,'offered',JSON.stringify({offer,source:items.filter(x=>x.kind==='goal'),target:(await dst.command('list')).items}))
  assert.equal((await src.command(send)).receipt,offer.receipt,'retry is idempotent')
  assert.equal((await dst.command('read')).status,'blocked')
  assert.equal((await dst.command('accept '+offer.receipt)).status,'blocked','no implicit preview')
  const prev=await dst.command('preview');assert.equal(prev.status,'preview-only',JSON.stringify(prev))
  assert.equal(prev.rows.length,1);assert.equal(prev.rows[0].text,keep.text);assert.equal(prev.authority,'none')
  assert.equal((await dst.command('accept '+'0'.repeat(24))).status,'blocked')
  const accepted=await dst.command('accept '+prev.receipt);assert.equal(accepted.status,'accepted-reference')
  assert.deepEqual((await dst.command('read')).rows,prev.rows);assert.equal(accepted.hostState,'unknown')
  if(dst.pre){
    assert.equal((await dst.pre('Continue.')).length,1)
    await dst.command('accept '+prev.receipt)
    assert.equal((await dst.pre('Continue.')).length,0,'idempotent retry must not enqueue a duplicate')
  }
  const disk=await readFile(join(f.dir,target+'.json'),'utf8')
  assert.ok(!disk.includes('Still missing')&&!disk.includes(f.repo))
  assert.equal((await src.command('revoke '+target)).status,'revoked');assert.equal((await dst.command('read')).status,'blocked')
})
test('fail closed: revised decisions, unregistered source, target session/task/branch, old schema and missing source', async t=>{
  const f=await fixture(t);const c=f.codex(),d=f.dsh(),other=f.codex('other'),wrong=f.codex('wrong')
  await c.text(objective);await c.text('Use CSV as the output format.');await d.text(objective)
  await other.text('Please prepare a balance sheet.');await wrong.text(objective)
  const target=(await d.command('here')).target
  const selected=(await c.command('list')).items.find(r=>r.kind==='decision')
  assert.equal((await other.command('offer '+target+' '+(await other.command('list')).items[0].key)).status,'blocked')
  assert.equal(await c.command('offer '+target+' '+selected.key,{agent_id:'child'}),null)
  assert.equal((await d.command('here',{kind:'plugin'})).status,'blocked')
  const offer=await c.command('offer '+target+' '+selected.key)
  assert.equal((await wrong.command('revoke '+target)).status,'blocked')
  await d.command('preview');await d.command('accept '+offer.receipt)
  await d.text('Use CSV as the output format.');await d.text('Change the output format from CSV to HTML.')
  assert.equal((await d.command('read')).reason,'local-decision-or-constraint-conflict')
  assert.equal((await d.pre('Continue.')).length,0)
  await c.text('Change the output format from CSV to JSON.')
  assert.equal((await d.command('preview')).reason,'source-changed-revoke-or-reoffer')
  execFileSync('git',['symbolic-ref','HEAD','refs/heads/other'],{cwd:f.repo})
  assert.equal((await d.command('read')).status,'blocked')
  execFileSync('git',['symbolic-ref','HEAD','refs/heads/main'],{cwd:f.repo})
  const p=join(f.dir,target+'.json');const old=JSON.parse(await readFile(p));old.schema=99;await writeFile(p,JSON.stringify(old))
  assert.equal((await c.command('revoke '+target)).status,'revoked-at-source')
  const ctx={host:'codex',session:'fixture',cwd:f.repo,rows:[{kind:'goal',source:'user',status:'stated',ref:null,version:1,text:objective}]}
  assert.equal((await runTransfer(ctx,'here')).status,'blocked')
})
test('selection excludes private, tentative and grants; no implicit ordinary authority or unsafe directories',async t=>{
  const f=await fixture(t);const d=f.dsh();await d.text(objective)
  await d.text('We decided to include the confidential scorecard.')
  await d.text('We decided to share the private listing.')
  await d.text('Perhaps use CSV as the output format?')
  const r=await d.command('list')
  assert.ok(!JSON.stringify(r).match(/scorecard|private listing|CSV/))
  const ctx={host:'codex',session:'fixture',cwd:f.repo,rows:[{kind:'goal',source:'user',status:'stated',ref:'u1#1',version:1,text:objective}]}
  const screening = await runTransfer({...ctx, rows:[...ctx.rows,
    ...['未经我批准，不得发布','Until I approve, do not publish','I approve deployment','Read /mnt/internal/chart'].map((text,i)=>({
      kind:'constraint',source:'user',status:'stated',ref:'u2#'+(i+1),version:1,text
    }))]},'list')
  assert.equal(screening.items.length,3)
  assert.ok(screening.items.some(r=>r.text==='未经我批准，不得发布'))
  assert.ok(screening.items.some(r=>r.text==='Until I approve, do not publish'))
  process.env.CTX_GUARD_TRANSFER_DIR=join(f.repo,'exchange');assert.equal((await runTransfer(ctx,'here')).status,'blocked')
  if(process.platform!=='win32'){
    const dir=join(f.tmp,'not-private');await mkdir(dir);await chmod(dir,0o755)
    process.env.CTX_GUARD_TRANSFER_DIR=dir;assert.equal((await runTransfer(ctx,'here')).status,'blocked')
  }
})

test('selected receipt pointers require existing independent matching proof, never export result or path', async t=>{
  const f=await fixture(t),c=f.codex(),d=f.dsh()
  await c.text(objective);await d.text(objective)
  const cardDir=join(f.tmp,'cards'),dir=join(cardDir,'codex-root')
  await mkdir(cardDir,{mode:0o700});await mkdir(dir,{mode:0o700})
  const scope={project:'exercise',task:'schedule',branch:'main'},target={version:'v2',snapshot:'tree-two',config:'local',range:'text'}
  const evidence={id:'build',kind:'evidence',source:'ci#8',value:'run8',channel:'test',shared:true}
  const card={scope,version:'v2',items:[{kind:'goal',value:objective.slice(0,-1),source:'u1'},evidence]}
  const put=(name,value)=>writeFile(join(dir,name+'.json'),JSON.stringify(value),{mode:0o600})
  await put('current',{workspace:f.repo,scope,target});await put('card',card)
  assert.ok(!(await c.command('list')).items.some(x=>x.kind==='evidence'))
  const rec={scope,target,channel:'test',status:'PASS'}
  await put('receipts',{run8:{...rec,target:{...target,config:'old'}}})
  assert.ok(!(await c.command('list')).items.some(x=>x.kind==='evidence'))
  await put('receipts',{run8:rec});evidence.shared=false;await put('card',card)
  assert.ok(!(await c.command('list')).items.some(x=>x.kind==='evidence'))
  evidence.shared=true;await put('card',card)
  const item=(await c.command('list')).items.find(x=>x.kind==='evidence');assert.ok(item)
  const a=await d.command('here')
  assert.equal((await c.command('offer '+a.target+' '+item.key)).status,'offered')
  const preview=await d.command('preview')
  assert.equal(preview.rows[0].text,'run8');assert.equal(preview.rows[0].verification,'must-recheck-original-receipt')
  assert.ok(!JSON.stringify(preview).includes('PASS'))
  // Even a configured directory carrying matching files is not a private source if it becomes a checkout.
  execFileSync('git',['init','-q','-b','main',cardDir])
  assert.ok(!(await c.command('list')).items.some(x=>x.kind==='evidence'))
})
test('changing a source fact requires a new preview/accept for both native hosts',async t=>{
  const f=await fixture(t)
  for(const [a,b] of [[f.codex('sender-a'),f.dsh('receiver-a')],[f.dsh('sender-b'),f.codex('receiver-b')]]){
    await a.text(objective);await a.text('Use CSV as the output format.');await b.text(objective)
    const addr=(await b.command('here')).target
    const send=async()=>{const r=(await a.command('list')).items.find(x=>x.kind==='decision');assert.ok(r);return a.command('offer '+addr+' '+r.key)}
    const first=await send();assert.equal(first.status,'offered')
    await b.command('preview');await b.command('accept '+first.receipt)
    await a.text('Change the output format from CSV to HTML.')
    assert.equal((await b.command('read')).reason,'source-changed-revoke-or-reoffer')
    const second=await send();assert.equal(second.status,'offered')
    assert.notEqual(first.receipt,second.receipt)
    const preview=await b.command('preview');assert.match(preview.rows[0].text,/HTML/)
    assert.equal((await b.command('accept '+first.receipt)).status,'blocked')
    assert.equal((await b.command('accept '+second.receipt)).rows[0].version,2)
  }
})

test('both source authorities survive the original offline-invalidation cases, old receipt never revives',async t=>{
  const f=await fixture(t)
  for(const dir of ['codex-to-dsh','dsh-to-codex']){
    const c=f.codex('c-'+dir),d=f.dsh('d-'+dir),[a,b]=dir==='codex-to-dsh'?[c,d]:[d,c]
    await a.text(objective);await b.text(objective);await a.text('Use CSV as the output format.')
    const target=(await b.command('here')).target
    const select=async value=>{const found=(await a.command('list')).items.find(r=>r.kind==='decision' && r.text.includes(value));assert.ok(found,value)
      return a.command('offer '+target+' '+found.key)}
    const csv=await select('CSV')
    assert.equal((await b.command('preview')).receipt,csv.receipt);await b.command('accept '+csv.receipt)
    assert.match((await b.command('read')).rows[0].text,/CSV/)
    if(dir==='codex-to-dsh'){
      const location=process.env.CTX_GUARD_STATE_DIR
      await rename(location,location+'-offline')
      try{const result=await b.command('read');assert.equal(result.status,'blocked');assert.equal(result.hostState,'unknown')}
      finally{await rename(location+'-offline',location)}
      assert.equal((await b.command('read')).status,'accepted-reference')
    }
    const moved=f.dir+'-offline'
    await rename(f.dir,moved);assert.equal((await b.command('read')).status,'blocked')
    await rename(moved,f.dir);assert.equal((await b.command('read')).status,'accepted-reference','verified unchanged source')
    if(dir==='codex-to-dsh') a.nodeAvailable(false); else await rename(f.dir,moved)
    try{await a.text('Change the output format from CSV to HTML.')}
    finally{if(dir==='codex-to-dsh') a.nodeAvailable(true);else await rename(moved,f.dir)}
    assert.equal((await b.command('read')).status,'blocked')
    assert.equal((await b.command('accept '+csv.receipt)).status,'blocked')
    const html=await select('HTML');assert.notEqual(html.receipt,csv.receipt)
    assert.equal((await b.command('accept '+html.receipt)).status,'blocked')
    const preview=await b.command('preview');assert.match(preview.rows[0].text,/HTML/);await b.command('accept '+html.receipt)
    if(dir==='codex-to-dsh') a.nodeAvailable(false); else await rename(f.dir,moved)
    try{assert.equal((await a.command('revoke '+target)).status,'revoked-at-source')}
    finally{if(dir==='codex-to-dsh') a.nodeAvailable(true);else await rename(moved,f.dir)}
    assert.equal((await b.command('read')).status,'blocked')
  }
})
