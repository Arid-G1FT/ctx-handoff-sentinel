import { randomUUID } from 'node:crypto'
import { basename, join } from 'node:path'
import { writeFileSync } from 'node:fs'
// This test driver supplies the model stream locally. The installed DSH agent,
// filesystem tool, session ledger, scope checks and owner command are real.
export const name='ctx46-native-smoke'
export const inject=['agents','commands','sessions','llm','sessionProjections','subagents']
export function apply(ctx) {
  const exit=ctx.get('appExit'), rows=[], cwd=process.cwd()
  if(basename(cwd)!=='synthetic-ctx46' || !process.env.CTX46_RECEIPT) throw Error('isolated test directory required')
  let request=0
  const timer=setTimeout(()=>exit(2),60000)
  ctx.on('llm/stream',async function* (){
    const n=request++
    if(n<2){
      const b={type:'tool-call',id:randomUUID(),name:'read',arguments:JSON.stringify({file_path:join(cwd,'sample.txt'),offset:n*2+1,limit:2})}
      yield {type:'block-start',index:0,blockType:b.type}
      yield {type:'tool-call-delta',index:0,id:b.id,name:b.name,argumentsDelta:b.arguments}
      yield {type:'block-end',index:0,block:b}; yield {type:'finish',reason:{kind:'tool-calls'}}
    } else {
      yield {type:'block-start',index:0,blockType:'text'}
      yield {type:'text-delta',index:0,text:'DONE'}
      yield {type:'block-end',index:0,block:{type:'text',text:'DONE'}}
      yield {type:'finish',reason:{kind:'stop'}}
    }
  },{prepend:true})
  const run=async()=>{
    await ctx.get('loader')?.await()
    const a=(await ctx.agents.create({sessionId:'ctx46-'+randomUUID(),meta:{cwd},agentOptions:{...ctx.get('agentDefaultModel').currentSelection()}})).agent
    ctx.on('session/event',(s,e)=>{
      if(s===a.session && ['tool/call','tool/result'].includes(e.type))rows.push({seq:e.seq,type:e.type,id:e.data.callId??e.data.message?.toolCallId,
        error:e.data.message?.isError??false,lines:e.data.meta?.lines?.map(x=>x.number)??[]})
    })
    a.followup({role:'user',id:randomUUID(),source:{kind:'user'},content:[{type:'text',text:'目标：核对合成样本的四行，不修改文件。'}]})
    await a.whenIdle()
    const p=(await ctx.commands.execute(a,'/guard panel',[],AbortSignal.timeout(5000)))?.result
    const passed=p?.kind==='success' && /同版分段读全 1/u.test(p.text) && rows.filter(r=>r.type==='tool/result'&&!r.error).length===2
    const receipt={kind:'installed-dsh/synthetic-model-stream',requests:request,passed,rows,panel:p?.text}
    writeFileSync(process.env.CTX46_RECEIPT,JSON.stringify(receipt,null,2))
    if(!passed)throw Error('native panel did not verify cumulative read')
  }
  run().then(()=>{clearTimeout(timer);exit(0)},err=>{clearTimeout(timer);console.error('CTX46 smoke',err.message);exit(1)})
}
