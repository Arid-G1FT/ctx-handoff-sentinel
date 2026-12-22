// Optional smoke fixture for an *isolated* installed headless DSH. All model
// responses are supplied in-process; no account or provider is needed.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { writeFileSync } from 'node:fs'
import { basename } from 'node:path'

export const name = 'ctx49-natural-card-smoke'
export const inject = ['agents','commands','sessions','llm']
export function apply(ctx) {
  if (basename(process.cwd()) !== 'synthetic-ctx49' || !process.env.CTX49_RECEIPT) throw Error('isolated fixture directory required')
  const exit = ctx.get('appExit')
  let calls = 0
  const timer = setTimeout(() => exit(2), 60_000)
  ctx.on('llm/stream', async function* () {
    calls++
    yield { type:'block-start', index:0, blockType:'text' }
    yield { type:'text-delta', index:0, text:'DONE' }
    yield { type:'block-end', index:0, block:{type:'text',text:'DONE'} }
    yield { type:'finish', reason:{kind:'stop'} }
  }, { prepend:true })
  async function run() {
    await ctx.get('loader')?.await()
    const a = (await ctx.agents.create({sessionId:'ctx49-'+randomUUID(),meta:{cwd:process.cwd()},
      agentOptions:{...ctx.get('agentDefaultModel').currentSelection()}})).agent
    const user = async text => {
      a.followup({role:'user',id:randomUUID(),source:{kind:'user'},content:[{type:'text',text}]})
      await a.whenIdle()
    }
    const command = async raw => {
      const {result} = await ctx.commands.execute(a,raw,[],AbortSignal.timeout(5000))
      assert.equal(result.kind,'success')
      return result.text
    }
    await user('Please prepare a timetable. Until Jules confirms, do not send it. Use CSV as the output format.')
    const first = await command('/guard panel')
    const id = first.match(/\[(n\d+-\d+-\d+)\] Until Jules confirms, do not send it/u)?.[1]
    assert.ok(id)
    assert.ok((await command('/guard read '+id)).includes('Until Jules confirms, do not send it'))
    await user('Change the output format from CSV to HTML.')
    const second = await command('/guard panel')
    assert.match(second,/Change the output format from CSV to HTML.*v2/u)
    assert.doesNotMatch(second,/Use CSV as the output format/u)
    await user('新任务：整理练习周报。只有八段录像都能打开才算完成。还缺教练的回执。')
    const third = await command('/guard panel')
    assert.match(third,/只有八段录像都能打开才算完成/u)
    assert.match(third,/还缺教练的回执/u)
    assert.doesNotMatch(third,/Jules|timetable|HTML/u)
    assert.equal(calls,3,'only the three scripted user turns, no extra Guard model calls')
    writeFileSync(process.env.CTX49_RECEIPT, JSON.stringify({passed:true,kind:'installed DSH, local model stream',turns:3,streamCalls:calls,panels:3,reads:1}))
  }
  run().then(()=>{ clearTimeout(timer); exit(0) },err=>{ clearTimeout(timer); console.error('CTX49 smoke:',err.message); exit(1) })
}
