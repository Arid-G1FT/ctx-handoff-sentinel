// Installed DSH commands and packaged Codex hook, both in one temporary project. Zero remote model calls.
import assert from 'node:assert/strict'
import {hook as callHook,withoutNode} from './transfer-child.mjs'
import {renameSync} from 'node:fs'
import { writeFileSync } from 'node:fs'
import { basename } from 'node:path'
import { randomUUID } from 'node:crypto'
export const name='ctx51-transfer-native'
export const inject=['agents','commands','sessions','llm']
export function apply(ctx){
  if(basename(process.cwd())!=='synthetic-ctx51'||!process.env.CTX51_RECEIPT||!process.env.CTX51_CODEX_HOOK)throw Error('synthetic profile required')
  let calls=0,turn=0
  const exit=ctx.get('appExit'),timer=setTimeout(()=>exit(2),115000)
  ctx.on('llm/stream',async function*(){
    calls++;yield {type:'block-start',index:0,blockType:'text'};yield {type:'text-delta',index:0,text:'OK'}
    yield {type:'block-end',index:0,block:{type:'text',text:'OK'}};yield {type:'finish',reason:{kind:'stop'}}
  },{prepend:true})
  async function run(){
    await ctx.get('loader')?.await()
    let offlineRecipient
    for(const direction of ['codex-to-dsh','dsh-to-codex']){
      const session='ctx51-'+randomUUID()
      const a=(await ctx.agents.create({sessionId:session,meta:{cwd:process.cwd()},agentOptions:{...ctx.get('agentDefaultModel').currentSelection()}})).agent
      let nodeAvailable=true
      const codex=event=>callHook(process.env.CTX51_PYTHON,process.env.CTX51_CODEX_HOOK,
        {cwd:process.cwd(),session_id:session+'-c',...event},nodeAvailable?process.env:withoutNode(process.env))
      await codex({hook_event_name:'SessionStart',source:'startup'})
      const cText=prompt=>codex({hook_event_name:'UserPromptSubmit',prompt,turn_id:'u'+(++turn)})
      const dText=async text=>{a.followup({role:'user',id:randomUUID(),source:{kind:'user'},content:[{type:'text',text}]});await a.whenIdle()}
      const cCmd=async s=>{const r=await cText('guard transfer '+s),msg=r.systemMessage??r.hookSpecificOutput?.additionalContext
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
      await say('Use CSV as the output format.')
      const select=async value=>{const row=(await src('list')).items.find(x=>x.kind==='decision'&&x.text.includes(value))
        assert.ok(row);const o=await src('offer '+address.target+' '+row.key);assert.equal(o.status,'offered');return o.receipt}
      const csv=await select('CSV');await dst('preview');await dst('accept '+csv)
      assert.match((await dst('read')).rows[0].text,/CSV/)
      const exchange=process.env.CTX_GUARD_TRANSFER_DIR, moved=exchange+'-offline'
      renameSync(exchange,moved);assert.equal((await dst('read')).status,'blocked')
      renameSync(moved,exchange);assert.equal((await dst('read')).status,'accepted-reference')
      if(direction==='codex-to-dsh')nodeAvailable=false;else renameSync(exchange,moved)
      try{await say('Change the output format from CSV to HTML.')}
      finally{if(direction==='codex-to-dsh')nodeAvailable=true;else renameSync(moved,exchange)}
      assert.equal((await dst('read')).status,'blocked');assert.equal((await dst('accept '+csv)).status,'blocked')
      const html=await select('HTML');assert.notEqual(html,csv)
      assert.equal((await dst('accept '+html)).status,'blocked')
      const fresh=await dst('preview');assert.match(fresh.rows[0].text,/HTML/);assert.equal((await dst('accept '+html)).status,'accepted-reference')
      if(direction==='codex-to-dsh')nodeAvailable=false;else renameSync(exchange,moved)
      try{assert.equal((await src('revoke '+address.target)).status,'revoked-at-source')}
      finally{if(direction==='codex-to-dsh')nodeAvailable=true;else renameSync(moved,exchange)}
      assert.equal((await dst('read')).status,'blocked')
      if(direction==='dsh-to-codex'){
        const final=await select('HTML');await dst('preview');assert.equal((await dst('accept '+final)).status,'accepted-reference')
        offlineRecipient=session+'-c'
      }
    }
    assert.equal(calls,5,'only the five synthetic DSH user turns')
    writeFileSync(process.env.CTX51_RECEIPT,JSON.stringify({passed:true,offlineRecipient,directions:2,selectedPerDirection:1,readback:2,unacceptedRejected:2,revokedRejected:2,oldAcceptanceAfterSourceChangeRejected:2,successfulFreshAcceptance:2,syntheticDshUserTurns:5,realProvider:'NOT_RUN',desktopUi:'NOT_RUN'}))
  }
  run().then(()=>{clearTimeout(timer);exit(0)},e=>{clearTimeout(timer);console.error('CTX51:',e.message);exit(1)})
}
