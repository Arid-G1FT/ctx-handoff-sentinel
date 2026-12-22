// Opt-in native DSH smoke. Synthetic user, compression boundary, and model stream;
// no access to real sessions or provider. Run only via isolated smoke launcher.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { writeFileSync, existsSync } from 'node:fs'
import { basename, join } from 'node:path'
export const name = 'ctx50-bounded-native'
export const inject = ['agents','commands','sessions','llm','sessionProjections']
export function apply(ctx) {
  const cwd = process.cwd(), dest = process.env.CTX50_RECEIPT
  if (basename(cwd) !== 'synthetic-ctx50' || !dest || process.env.DSH_PERMISSION_MODE !== 'read-only') throw Error('install only in isolated smoke profile')
  const exit = ctx.get('appExit')
  let calls = 0
  const timer = setTimeout(() => exit(2), 45_000)
  ctx.on('llm/stream', async function* () {
    calls++
    yield {type:'block-start',index:0,blockType:'text'}
    yield {type:'text-delta',index:0,text:'DONE'}
    yield {type:'block-end',index:0,block:{type:'text',text:'DONE'}}
    yield {type:'finish',reason:{kind:'stop'}}
  }, {prepend:true})
  const run = async () => {
    await ctx.get('loader')?.await()
    const a = (await ctx.agents.create({sessionId:'ctx50-'+randomUUID(),meta:{cwd},agentOptions:{
      ...ctx.get('agentDefaultModel').currentSelection()}})).agent
    a.followup({id:randomUUID(),role:'user',source:{kind:'user'},content:[
      {type:'text',text:'目标：update fixture\n禁止修改 prod.py\n禁止修改 lock.py'}]})
    await a.whenIdle()
    const s = a.session
    const panel = async () => (await ctx.commands.execute(a,'/guard panel',[],AbortSignal.timeout(5000))).result.text
    assert.match(await panel(), /禁止修改 prod\.py/)
    const uid = Array.from({length:s.seq}, (_,i)=>s.eventAt(i)).find(e=>e.type==='user/message' && e.data.source?.kind === 'user').seq
    const id = randomUUID()
    s.append('compaction/summary', {compactionId:id, summary:[{type:'text',text:'禁止修改 lock.py'}],shadowedSeqs:[uid], shadowedRange:{start:uid,end:uid},shadowedTokenCount:16,provider:'synthetic',model:'local-script'})
    s.append('compaction/end', {compactionId:id})
    await new Promise(r=>setTimeout(r,100))
    const nativeProjection = ctx.sessionProjections.stateOf(s,'contextGuard')
    assert.ok(nativeProjection?.compactions > 0, JSON.stringify({compactions:nativeProjection?.compactions,
        lastCompaction:nativeProjection?.lastCompaction, seen:s.seq}))
    const before = await panel()
    assert.match(before,/压缩 1/)
    assert.match(before,/可核文件规则 2/)
    assert.match(before,/压缩摘要逐条可核：1/)
    // Native middleware waterfall, scripted terminal decisions. No file write is issued.
    const exec = {name:'write',agent:a,callId:randomUUID(),arguments:{file_path:join(cwd,'prod.py'),content:'test'}, signal:AbortSignal.timeout(1000)}
    const gate = await ctx.waterfall('tools/pre-execute',exec,async()=>({kind:'allow'}))
    assert.equal(gate.kind,'deny',JSON.stringify({gate,before,after:await panel(),sameAgent:ctx.agents.get(s.id)===a,cwd:s.header.cwd}))
    const after = await panel()
    assert.match(after,/conflict.*unknown/)
    assert.ok(!existsSync(join(cwd,'prod.py')))
    assert.equal(calls,1)
    writeFileSync(dest,JSON.stringify({passed:true,kind:'installed DSH native command+middleware with scripted terminal gate; no write executed',syntheticCompression:true,retainedFacts:1,scopedDeny:true,outcome:'unknown',providerRequests:0,localStreamCalls:calls}))
  }
  run().then(()=>{clearTimeout(timer);exit(0)}, e=>{clearTimeout(timer);console.error('CTX50:',e.message);exit(1)})
}
