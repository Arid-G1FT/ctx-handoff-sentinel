// Installed DSH command service. Only the native source capture uses a local scripted stream.
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync } from 'node:fs'
import { basename, join } from 'node:path'
import { createHash, randomUUID } from 'node:crypto'
export const name = 'ctx52-final-native'
export const inject = ['agents','commands','sessions','llm','sessionProjections']
export function apply(ctx) {
  const exit = ctx.get('appExit')
  if (basename(process.cwd()) !== 'synthetic-ctx52' || !process.env.CTX52_RESULT ||
      process.env.DSH_PERMISSION_MODE !== 'read-only') throw Error('isolated smoke profile required')
  const timer=setTimeout(()=>exit(2),60000)
  let calls=0
  ctx.on('llm/stream',async function* () {
    calls++
    yield {type:'block-start',index:0,blockType:'text'}
    yield {type:'text-delta',index:0,text:'DONE'}
    yield {type:'block-end',index:0,block:{type:'text',text:'DONE'}}
    yield {type:'finish',reason:{kind:'stop'}}
  },{prepend:true})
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
      if (c.sourceFixture) {
        assert.equal(c.id,'ctx52-native-source')
        const cmd=async raw=>(await ctx.commands.execute(a,raw,[],AbortSignal.timeout(5000))).result.text
        a.followup({role:'user',id:randomUUID(),source:{kind:'user'},content:[{type:'text',
          text:'Please prepare the weekly brief. Never edit chart.py.'}]})
        await a.whenIdle()
        const panel=await cmd('/guard panel')
        const dir=c.sourceFixture
        const read=n=>JSON.parse(readFileSync(join(dir,n+'.json'),'utf8'))
        const write=(n,row)=>writeFileSync(join(dir,n+'.json'),JSON.stringify(row))
        const card=read('card'),obs=read('observed')
        const basis=card.items.filter(i=>i.kind==='goal'||i.kind==='constraint')
        assert.equal(basis.length,2)
        for (const item of basis) {
          const line=panel.split('\n').find(s=>s.includes(item.value) && /\[n\d+-\d+-\d+\]/.test(s))
          assert.ok(line,'native source missing for '+JSON.stringify({kind:item.kind,value:item.value,panel}))
          const id=line.match(/\[(n\d+-\d+-\d+)\]/)[1]
          const from=await cmd('/guard read '+id)
          assert.ok(from.includes(item.value),'native source not readable')
          item.source='dsh:'+id
          obs.groups[0].find(x=>x.id===item.id).source=item.source
        }
        // Isolated test collector translates checked source references; the plugin never creates approval.
        write('card',card); write('observed',obs)
        const stale=await cmd('/guard reconcile final')
        assert.match(stale,/测试 historical/u)
        assert.match(stale,/独立验收 unverified/u)
        // A fresh synthetic test receipt is written ONLY after an actual byte assertion, not a model statement.
        assert.equal(readFileSync(join(c.root,'demo.txt'),'utf8'),'example')
        const rec=read('proof-test')
        rec.basis=basis
        write('proof-test',rec)
        card.items.find(r=>r.channel==='test').proof.sha256=createHash('sha256')
          .update(readFileSync(join(dir,'proof-test.json'))).digest('hex')
        write('card',card)
        const fresh=await cmd('/guard reconcile final')
        assert.match(fresh,/测试 PASS/u); assert.match(fresh,/独立验收 unverified/u); assert.match(fresh,/部署 unverified/u)
      }
      rows.push(c.id)
    }
    assert.equal(calls,1)
    writeFileSync(process.env.CTX52_RESULT,JSON.stringify({hostCommandsMatched:true,installedDSHCommands:rows,providerRequests:0,localScriptedTurns:calls,hostSources:"Codex Hook and DSH owner card; fresh mechanical test only"}))
  }
  run().then(()=>{clearTimeout(timer);exit(0)},e=>{clearTimeout(timer);console.error('CTX52:',e.message);exit(1)})
}
