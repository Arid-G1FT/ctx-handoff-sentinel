// Installed DSH commands and packaged Codex hook, both in one temporary project. Zero remote model calls.
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { writeFileSync } from 'node:fs'
import { basename } from 'node:path'
import { randomUUID } from 'node:crypto'
export const name='ctx51-transfer-native'
export const inject=['agents','commands','sessions','llm']
export function apply(ctx){
  if(basename(process.cwd())!=='synthetic-ctx51'||!process.env.CTX51_RECEIPT||!process.env.CTX51_CODEX_HOOK)throw Error('synthetic profile required')
  let calls=0,turn=0
  const exit=ctx.get('appExit'),timer=setTimeout(()=>exit(2),65000)
  ctx.on('llm/stream',async function*(){
    calls++;yield {type:'block-start',index:0,blockType:'text'};yield {type:'text-delta',index:0,text:'OK'}
    yield {type:'block-end',index:0,block:{type:'text',text:'OK'}};yield {type:'finish',reason:{kind:'stop'}}
  },{prepend:true})
  async function run(){
    await ctx.get('loader')?.await()
    for(const direction of ['codex-to-dsh','dsh-to-codex']){
      const session='ctx51-'+randomUUID()
      const a=(await ctx.agents.create({sessionId:session,meta:{cwd:process.cwd()},agentOptions:{...ctx.get('agentDefaultModel').currentSelection()}})).agent
      const codex=event=>{const r=spawnSync(process.env.CTX51_PYTHON,['-B',process.env.CTX51_CODEX_HOOK],{
        input:JSON.stringify({cwd:process.cwd(),session_id:session+'-c',...event}),encoding:'utf8'});assert.equal(r.status,0,r.stderr);return JSON.parse(r.stdout)}
      codex({hook_event_name:'SessionStart',source:'startup'})
      const cText=prompt=>codex({hook_event_name:'UserPromptSubmit',prompt,turn_id:'u'+(++turn)})
      const dText=async text=>{a.followup({role:'user',id:randomUUID(),source:{kind:'user'},content:[{type:'text',text}]});await a.whenIdle()}
      const cCmd=s=>{const r=cText('guard transfer '+s),msg=r.systemMessage??r.hookSpecificOutput?.additionalContext
        return JSON.parse(msg.slice(msg.indexOf('{')))}
      const dCmd=async s=>{const {result}=await ctx.commands.execute(a,'/guard transfer '+s,[],AbortSignal.timeout(5000))
        return JSON.parse(result.text)}
      const [src,dst,say]=direction==='codex-to-dsh'?[cCmd,dCmd,cText]:[dCmd,cCmd,dText]
      await cText('Please prepare a timetable.');await dText('Please prepare a timetable.');await say('未经我批准，不得发布')
      const address=await dst('here'),pick=(await src('list')).items.find(x=>x.kind==='constraint')
      assert.ok(pick);assert.equal(pick.text,'未经我批准，不得发布');const off=await src('offer '+address.target+' '+pick.key);assert.equal(off.status,'offered',JSON.stringify(off))
      assert.equal((await dst('read')).status,'blocked')
      const prev=await dst('preview');assert.equal(prev.status,'preview-only')
      assert.equal((await dst('accept '+prev.receipt)).status,'accepted-reference')
      const read=await dst('read');assert.equal(read.rows.length,1);assert.equal(read.rows[0].text,pick.text)
      assert.equal(read.authority,'none');assert.equal(read.hostState,'unknown')
      assert.equal((await src('revoke '+address.target)).status,'revoked');assert.equal((await dst('read')).status,'blocked')
    }
    assert.equal(calls,3,'only the three synthetic DSH user turns')
    writeFileSync(process.env.CTX51_RECEIPT,JSON.stringify({passed:true,directions:2,selectedPerDirection:1,readback:2,unacceptedRejected:2,revokedRejected:2,syntheticDshUserTurns:3,realProvider:'NOT_RUN',desktopUi:'NOT_RUN'}))
  }
  run().then(()=>{clearTimeout(timer);exit(0)},e=>{clearTimeout(timer);console.error('CTX51:',e.message);exit(1)})
}
