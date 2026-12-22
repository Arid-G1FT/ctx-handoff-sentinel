// Installed DSH command service; no model turns are requested.
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync } from 'node:fs'
import { basename } from 'node:path'
export const name = 'ctx52-final-native'
export const inject = ['agents','commands','sessions','llm','sessionProjections']
export function apply(ctx) {
  const exit = ctx.get('appExit')
  if (basename(process.cwd()) !== 'synthetic-ctx52' || !process.env.CTX52_RESULT ||
      process.env.DSH_PERMISSION_MODE !== 'read-only') throw Error('isolated smoke profile required')
  const timer=setTimeout(()=>exit(2),60000)
  let calls=0
  ctx.on('llm/stream',async function* () { calls++; throw Error('Unexpected model request') },{prepend:true})
  const run = async () => {
    await ctx.get('loader')?.await()
    const cases=JSON.parse(readFileSync(process.env.CTX52_CASES,'utf8'))
    const rows=[]
    for (const c of cases) {
      const a=(await ctx.agents.create({sessionId:c.id,meta:{cwd:c.root},
        agentOptions:{...ctx.get('agentDefaultModel').currentSelection()}})).agent
      const response=(await ctx.commands.execute(a,'/guard reconcile final',[],AbortSignal.timeout(8000))).result
      assert.equal(response.kind,c.kind,c.id+': '+response.text)
      assert.equal(response.text,c.text,c.id)
      rows.push(c.id)
    }
    assert.equal(calls,0)
    writeFileSync(process.env.CTX52_RESULT,JSON.stringify({passed:true,installedDSHCommands:rows,modelRequests:calls}))
  }
  run().then(()=>{clearTimeout(timer);exit(0)},e=>{clearTimeout(timer);console.error('CTX52:',e.message);exit(1)})
}
