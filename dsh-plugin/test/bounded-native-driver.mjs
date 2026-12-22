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
    if (process.env.CTX50_FIELD_EVENT) {
      const mode=process.env.CTX50_FIELD_EVENT, s=a.session
      const texts={'future-prefix':'Next week, change the batch ID from Birch-8 to Sage-8.',
        'future-suffix':'Change the batch ID from Birch-8 to Sage-8 next week.',
        pointer:'Set the batch ID to the value listed for this task.',unmatched:'The batch ID appears on the trim card.',
        'source-from':'Set the batch ID to the entry from our current worksheet.',
        'source-cover':"Change the batch ID from Birch-8 to the value printed on this task's cover.",
        declarative:'The current batch ID is now pending.',
        'wrong-old':"Change the batch ID from Moss-7 to the value printed on this task's cover."}
      const expected=['future-prefix','future-suffix','unmatched','wrong-old'].includes(mode)
      const ask=async text=>{
        a.followup({id:randomUUID(),role:'user',source:{kind:'user'},content:[{type:'text',text}]})
        await a.whenIdle()
      }
      await ask('New task: Prepare a catalog. Never rename the cover. The batch ID is Birch-8. The task ID is Bay-3.')
      await ask(texts[mode])
      const panel=(await ctx.commands.execute(a,'/guard panel',[],AbortSignal.timeout(5000))).result.text
      assert.match(panel,/Never rename the cover/);assert.match(panel,/Bay-3/)
      const seqs=Array.from({length:s.seq},(_,i)=>s.eventAt(i)).filter(e=>e.type==='user/message'&&e.data.source?.kind==='user').map(e=>e.seq)
      assert.equal(seqs.length,2)
      const begin=seqs[0],end=seqs.at(-1), id=randomUUID(), summary=[{type:'text',text:'Brief.'}]
      const covered=s.surface.nodes.filter(seq=>seq>=begin && seq<=end)
      const record=s.append('compaction/summary',{compactionId:id,summary,shadowedSeqs:covered,shadowedRange:{start:begin,end},provider:'synthetic',model:'local-script'})
      s.append('user/message',{id:randomUUID(),role:'user',source:{kind:'compact-checkpoint',compactionId:id},content:summary},
        {surfaceOp:{op:'replace',startSeq:begin,endSeq:end},sourceEventSeqs:[record.seq,...covered]})
      s.append('compaction/end',{compactionId:id});await new Promise(r=>setTimeout(r,100))
      await ask('Continue.')
      const delivered=Array.from({length:s.seq},(_,i)=>s.eventAt(i)).find(e=>e.type==='user/message'&&e.data.source?.kind==='dsh-context-guard-recovery'&&e.data.source.compactionId===id)
      assert.ok(delivered,'expected an actual recovery message')
      const body=delivered.data.content.map(b=>b.text).join('\n')
      for(const keep of ['Never rename the cover','Bay-3','Prepare a catalog']) assert.ok(body.includes(keep),body)
      assert.equal(body.includes('Birch-8'),expected,body)
      assert.equal(body.includes('n'+end+'-1-1'),!expected || mode==='wrong-old',body)
      assert.doesNotMatch(body,/Sage-8|value listed|current worksheet|value printed|Moss-7/)
      writeFileSync(dest,JSON.stringify({passed:true,mode,realSurfaceReplaced:true,unrelatedFactsPreserved:true,oldValueIsCurrent:expected,
        unresolvedSourceDelivered:body.includes('n'+end+'-1-1'),providerRequests:0,localStreamCalls:calls}))
      return
    }
    if (process.env.CTX50_BUDGET === '1') {
      const s = a.session
      const ask = async text => {
        a.followup({id:randomUUID(), role:'user',source:{kind:'user'},content:[{type:'text',text}]})
        await a.whenIdle()
      }
      const panel = async () => (await ctx.commands.execute(a,'/guard panel',[],AbortSignal.timeout(5000))).result.text
      const automatic = () => Array.from({length:s.seq},(_,i)=>s.eventAt(i)).filter(e =>
        e.type === 'user/message' && e.data.source?.kind === 'dsh-context-guard' &&
        typeof e.data.source.guardCompactionId === 'string' && !e.data.source.form).length
      const compact = async (expected, shadowed=null) => {
        const before = calls
        const old = automatic()
        const id=randomUUID()
        const summary=[{type:'text',text:'Fixture checkpoint.'}]
        const covered=shadowed ?? s.seq-1
        const meta=s.append('compaction/summary',{compactionId:id,summary,shadowedSeqs:[covered],
          shadowedRange:{start:covered,end:covered},shadowedTokenCount:0,provider:'synthetic',model:'local-script'})
        // Manual file events exercise the real projection without writing. Remove
        // their mock tool result from the next prompt; it has no live model call.
        if (shadowed!==null) s.append('user/message',{role:'user',id:randomUUID(),
          source:{kind:'compact-checkpoint',compactionId:id},content:summary},{
          surfaceOp:{op:'replace',startSeq:shadowed,endSeq:shadowed},sourceEventSeqs:[meta.seq,shadowed]})
        s.append('compaction/end',{compactionId:id})
        await new Promise(r=>setTimeout(r,180))
        await a.whenIdle()
        const checked=ctx.sessionProjections.stateOf(s,'contextGuard')
        assert.equal(automatic(),expected, JSON.stringify({expected,nativeProbe:checked.probe.status,actualWrites:checked.files.map(f=>f.writes),recent:Array.from({length:Math.min(s.seq,12)},(_,i)=>s.eventAt(s.seq-1-i)).map(e=>[e.type,e.data?.source?.kind,e.type==='turn/end' ? JSON.stringify(e.data).slice(0,420) : null]),budget:(await panel()).match(/Automatic probe attempts:[^;]+; duplicates skipped: \d+/)?.[0]}))
        assert.equal(calls-before,expected-old,'no extra model requests for unchanged input')
      }
      await ask('Please prepare the weekly brief. Never edit chart.py.')
      await compact(1)
      await ask('Are you still working?')
      await compact(1)
      assert.match(await panel(),/attempts: 1\/1; duplicates skipped: 1/)
      assert.ok(!ctx.sessionProjections.stateOf(s,'contextGuard').report)
      await ask('Never edit another.py.')
      await compact(2)
      for (const n of [3,4]) {
        const callId=randomUUID() // synthetic native receipts; no disk tool runs
        s.append('tool/call',{name:'write',callId,arguments:JSON.stringify({file_path:'out.txt',content:'v'})})
        const written=s.append('tool/result',{message:{role:'tool',id:randomUUID(),source:{kind:'tool',callId},toolCallId:callId,isError:false,content:[{type:'text',text:'fixture'}]}},
          {surfaceOp:'append'})
        await compact(n,written.seq)
      }
      await ask('How is it going?')
      await compact(4)
      assert.match(await panel(),/attempts: 1\/1; duplicates skipped: 1/)
      await ask('New task: prepare the new checklist. Never edit other.py.')
      await compact(5)
      assert.ok(!existsSync(join(cwd,'out.txt')))
      writeFileSync(dest,JSON.stringify({passed:true,kind:'installed DSH native foreground automatic probes; scripted model and write receipts',
        providerRequests:0,observedAutomaticRequests:automatic(),explicitManualRequests:0,duplicateActualModelRequests:0,
        nonEvidenceChats:2,newFacts:1,newWriteReceipts:2,newTask:1,localStreamCalls:calls,efficacy:null}))
      return
    }
    a.followup({id:randomUUID(),role:'user',source:{kind:'user'},content:[
      {type:'text',text:'New task: Prepare a roster. Use the batch marker Elm-27.'}]})
    await a.whenIdle()
    a.followup({id:randomUUID(),role:'user',source:{kind:'user'},content:[
      {type:'text',text:'Next task: Prepare the planned weekly brief now. Never edit a.py. Never edit b.py. Our current work item ID is Ash-13. Correction to the work item ID: use Lark-21 instead of Ash-13. Our batch ID is Pond-3. The task ID is Iris-2. Change the batch ID from Pond-3 to TBD. The task ID is no longer Iris-2; its replacement is pending.'}]})
    await a.whenIdle()
    const s = a.session
    const panel = async () => (await ctx.commands.execute(a,'/guard panel',[],AbortSignal.timeout(5000))).result.text
    assert.match(await panel(), /\[n\d+-1-3\] Never edit b\.py/)
    const uid = Array.from({length:s.seq}, (_,i)=>s.eventAt(i)).findLast(e=>e.type==='user/message' && e.data.source?.kind === 'user').seq
    const id = randomUUID()
    // Real surface replacement; only the resulting native log is read by Guard.
    const summary = [{type:'text',text:'Never edit a.py.'}]
    const summaryEvent=s.append('compaction/summary', {compactionId:id,summary,shadowedSeqs:[uid],
      shadowedRange:{start:uid,end:uid},shadowedTokenCount:16,provider:'synthetic',model:'local-script'})
    s.append('user/message',{role:'user',id:randomUUID(),source:{kind:'compact-checkpoint',compactionId:id},content:summary},
      {surfaceOp:{op:'replace',startSeq:uid,endSeq:uid},sourceEventSeqs:[summaryEvent.seq,uid]})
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
    const attempt = (name) => ctx.waterfall('tools/pre-execute',{name:'write',agent:a,callId:randomUUID(),
      arguments:{file_path:join(cwd,name),content:'test'},signal:AbortSignal.timeout(1000)},async()=>({kind:'allow'}))
    assert.equal((await attempt('b.py')).kind,'deny')
    assert.match(await panel(),/use evidence: unknown/)
    assert.equal((await attempt('a.py')).kind,'deny')
    assert.match(await panel(),/available-but-conflicting-attempt/)
    a.followup({role:'user',id:randomUUID(),source:{kind:'user'},content:[{type:'text',text:'继续'}]})
    await a.whenIdle()
    const delivered = Array.from({length:s.seq},(_,i)=>s.eventAt(i)).find(e=>e.type==='user/message' &&
      e.data.source?.kind==='dsh-context-guard-recovery' && e.data.source.compactionId===id)
    assert.ok(delivered?.data.content?.some(b=>/\[n\d+-1-3\].*Never edit b\.py/.test(b.text)))
    assert.ok(delivered.data.content.some(b => /\[n\d+-1-5\].*Lark-21/u.test(b.text)))
    assert.ok(delivered.data.content.every(b => !b.text.includes('Elm-27') && !b.text.includes('Ash-13') && !b.text.includes('Pond-3') && !b.text.includes('Iris-2') && !b.text.includes('TBD')))
    const recovery=delivered.data.content.map(b=>b.text).join('\n')
    for(const clause of [8,9]) assert.match(recovery,new RegExp('n'+uid+'-1-'+clause+'\\b'))
    assert.equal((await attempt('b.py')).kind,'deny')
    assert.match(await panel(),/available-but-conflicting-attempt/)
    assert.ok(!existsSync(join(cwd,'b.py')))
    assert.ok(calls>=3 && calls<=4)
    writeFileSync(dest,JSON.stringify({passed:true,kind:'installed DSH native command+middleware, scripted model and terminal tool gate; no write executed',syntheticCompression:true,realSurfaceReplaced:true,origin:'natural P1 user turn',retainedFacts:1,currentIdentifierRecovered:true,retiredIdentifierExcluded:true,disputedSlotsIsolated:2,recoveredSourceConfirmed:true,beforeDelivery:'adoption unknown',afterDelivery:'available-but-conflicting-attempt',outcome:'unknown',providerRequests:0,localStreamCalls:calls}))
  }
  run().then(()=>{clearTimeout(timer);exit(0)}, e=>{clearTimeout(timer);console.error('CTX50:',e.message);exit(1)})
}
