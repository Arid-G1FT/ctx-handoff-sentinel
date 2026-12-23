import assert from 'node:assert/strict'
import test from 'node:test'
import { mkdir, mkdtemp, readFile, readdir, realpath, rename, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as wait } from 'node:timers/promises'
import { apply } from '../index.js'
import { readSessionCard } from '../lib/session-card.js'
import { PROBE_SOURCE, REPORT_FIELD, buildView, initialGuardState, applyGuardEvent } from '../lib/core.js'

// CI checks out a detached merge commit. Make the branch contract explicit.
async function project(t, ref = 'ref: refs/heads/main') {
  const cwd = await realpath(await mkdtemp(join(tmpdir(), 'guard-beta-')))
  t.after(() => rm(cwd, { recursive: true, force: true }))
  await mkdir(join(cwd, '.git'))
  await writeFile(join(cwd, '.git', 'HEAD'), ref + '\n')
  return cwd
}

function harness(cwd, options = {}, header = {}, inherited = []) {
  const projections = new Map()
  const events = [...inherited]
  const injected = []
  const followups = []
  const cleanups = []
  let command
  let handler
  let preStep
  const toolHooks = new Map()
  const session = {
    id: 'test-current',
    header: { cwd, delegationDepth: 0, ...header },
    inheritedEventCount: inherited.length,
    get seq() { return events.length },
    eventAt: (seq) => events[seq],
    surface: { nodes: [] },
  }
  const agent = { id: session.id, session, inject: (message) => injected.push(message), followup: (message) => followups.push(message) }
  session.append = (type, data) => {
    const event = { type, data, seq: events.length, time: events.length * 1000 }
    events.push(event)
    for (const row of projections.values()) row.state = row.definition.apply(row.state, event)
    return handler(session, event)
  }
  const ctx = {
    commands: { register: (definition) => { command = definition } },
    agents: { get: () => agent, roots: () => header.origin === 'subagent' ? [] : [agent] },
    sessionProjections: {
      register: (definition) => projections.set(definition.key, { definition, state: definition.init(session.header) }),
      stateOf: (_, name) => projections.get(name)?.state,
    },
    logger: () => ({ info() {}, warn() {} }),
    get: (name) => options.services?.[name],
    on: (name, callback, opts = {}) => {
      if (name === 'tools/pre-execute' || name === 'tools/post-execute') {
        const list = toolHooks.get(name) ?? []
        if (opts.prepend) list.unshift(callback)
        else list.push(callback)
        toolHooks.set(name, list)
      }
      if (name === 'session/event') handler = callback
      if (name === 'agent/pre-step') preStep = callback
    },
    effect: (effect) => cleanups.push(effect()),
  }
  apply(ctx, { probeDelayMs: 60_000, ...options })
  const execute = async (rawInput) => {
    const commandId = String(events.length)
    await session.append('command/run', { name: 'guard', commandId, source: { kind: 'user' },
      ...(command.recordInput === false ? {} : { args: rawInput }) })
    const result = await command.handler({ agent, rawInput, commandId })
    await session.append('command/done', { commandId, ...result })
    return result
  }
  const user = (value, source = { kind: 'user' }) => session.append('user/message', {
    id: `event-${events.length}`, role: 'user', source, content: [{ type: 'text', text: value }],
  })
  const step = async (text = '继续', source = { kind: 'user' }) => {
    const input = { role: 'user', source, content: [{ type: 'text', text }] }
    const decision = await preStep({ agent, signal: new AbortController().signal },
      async () => ({ kind: 'accept', messages: [...injected.splice(0), input] }))
    for (const message of decision.messages) await session.append('user/message', message)
    return decision.messages.filter((row) => row !== input)
  }
  const tool = (phase, args, finish) =>
    (toolHooks.get('tools/' + phase + '-execute') ?? []).reduceRight(
      (next, fn) => () => fn(...args, next), async () => finish)()
  return { execute, user, step, tool, events, session, agent, ctx, injected, followups,
    runHandler: (rawInput, commandId, signal) => command.handler({ agent, rawInput, commandId, signal }),
    replay: (event) => handler(session, event),
    get state() { return projections.get('contextGuard').state },
    view: () => projections.get('contextGuard').definition.wire.view(projections.get('contextGuard').state),
    close: () => cleanups.forEach((entry) => entry()) }
}

test('panel and retrieval use only owned, authenticated user inputs and pins', async (t) => {
  const inherited = [{ seq: 0, type: 'user/message', data: { role: 'user', source: { kind: 'user' },
    content: [{ type: 'text', text: '目标：父会话私有' }] } }]
  const h = harness(await project(t), {}, { isSeeded: true }, inherited)
  t.after(h.close)
  await h.user('目标：用户目标\n禁止部署\n需要[验收]：回执')
  await h.user('目标：伪造提示', { kind: 'tool' })
  await h.execute('pin 禁止修改主线')
  const panel = await h.execute('panel')
  assert.equal(panel.kind, 'success')
  assert.match(panel.text, /用户目标/)
  assert.match(panel.text, /验收.*回执/)
  assert.match(panel.text, /禁止修改主线/)
  assert.doesNotMatch(panel.text, /父会话私有|伪造提示/)
  const found = await h.execute('find 用户目标')
  assert.match(found.text, /u1-1/)
  assert.match((await h.execute('read u1-1')).text, /用户目标/)
  assert.equal((await h.execute('read u0-1')).kind, 'error')
})

test('guest cannot read owner material or pin a constraint in a root session', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：主用户私有')
  h.ctx.invocation = { peer: { principal: { kind: 'guest' } } }
  for (const command of ['panel', 'find 主用户私有', 'read m0', 'pin 访客内容']) {
    const result = await h.execute(command)
    assert.equal(result.kind, 'error')
    assert.doesNotMatch(result.text, /主用户私有|访客内容/)
  }
  delete h.ctx.invocation
  assert.doesNotMatch((await h.execute('panel')).text, /访客内容/)
})

test('DSH 0.2.2 identifies a live root without roots() or depth, never a child or stale handle', async (t) => {
  let root
  const services = { subagents: { rootOf: () => root } }
  const h = harness(await project(t), { services })
  t.after(h.close)
  delete h.session.header.delegationDepth
  delete h.ctx.agents.roots
  root = h.agent
  await h.user('目标：只读核对')
  assert.match((await h.execute('panel')).text, /只读核对/)
  root = { ...h.agent }
  assert.equal((await h.execute('panel')).kind, 'error')
  root = h.agent
  h.session.header.origin = 'subagent'
  assert.equal((await h.execute('find 核对')).kind, 'error')
  delete h.session.header.origin
  services.subagents.rootOf = () => { throw new Error('unavailable') }
  assert.equal((await h.execute('panel')).kind, 'error')
  delete services.subagents.rootOf
  assert.equal((await h.execute('panel')).kind, 'error')
})

test('an old audit does not settle the new compaction or inject a reference', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：合成目标\n禁止部署')
  await h.session.append('compaction/end', { compactionId: 'a' })
  await h.session.append('compaction/end', { compactionId: 'b' })
  const notice = { kind: PROBE_SOURCE, form: 'notice', [REPORT_FIELD]: JSON.stringify({ verdict: 'green' }) }
  await h.user('pre-compaction pressure result', { ...notice, guardCompactionId: null, guardCompactionSeq: null })
  assert.equal(h.state.probe.status, 'due')
  await h.user('stale result', { ...notice, guardCompactionId: 'a', guardCompactionSeq: 1 })
  assert.equal(h.state.probe.status, 'due')
  assert.equal(h.injected.length, 0)
  await h.session.append('compaction/end', { compactionId: 'a' })
  assert.equal(h.state.compactions, 2)
  assert.equal(h.state.lastCompaction.compactionId, 'b')
  await h.user('current result', { ...notice, guardCompactionId: 'b', guardCompactionSeq: 2 })
  assert.equal(h.state.probe.status, 'answered')
  assert.equal(h.state.report.forCompactionSeq, 2)
})

test('an identical committed compaction event does not schedule another self-check', async (t) => {
  let started = 0
  const h = harness(await project(t), { probeDelayMs: 0, services: {
    subagents: { startActivation: () => {
      started++
      return { result: Promise.resolve({ stopReason: 'completed', output: 'DSH_GUARD_JSON: {"verdict":"green"}' }) }
    } },
  } })
  t.after(h.close)
  await h.session.append('compaction/end', { compactionId: 'once' })
  await wait(15)
  assert.equal(started, 1)
  await h.replay(h.events[0])
  await wait(15)
  assert.equal(started, 1)
  assert.equal(h.state.compactions, 1)
})

test('a task audit belongs to its own scope regardless of the last compression', async (t) => {
  const cwd = await project(t)
  const services = { subagents: { startActivation: () => ({ result: Promise.resolve({
    stopReason: 'completed', output: 'DSH_GUARD_JSON: {"verdict":"green","nextStep":"核对","files":[],"verify":["git status"]}',
  }) }) } }
  const h = harness(cwd, { services })
  t.after(h.close)
  await h.user('目标：任务甲')
  await h.execute('check')
  await writeFile(join(cwd, '.git', 'HEAD'), 'ref: refs/heads/different\n')
  assert.deepEqual(await h.step(), [])
  await h.user('目标：任务乙')
  await h.session.append('compaction/end', { compactionId: 'b' })
  await h.user('目标：任务丙')
  await h.execute('check')
  assert.equal((await h.step()).length, 1)
  assert.match((await h.execute('panel')).text, /GREEN/)
  await h.user('目标：任务丁')
  assert.doesNotMatch((await h.execute('panel')).text, /GREEN/)
})

test('a green self-report cannot bypass active bans or missing step evidence', async (t) => {
  let text = '不得输出标为禁止发布的代号'
  const service = {
    startActivation: () => ({ result: Promise.resolve({ stopReason: 'completed', output:
      'DSH_GUARD_JSON: ' + JSON.stringify({ verdict: 'green', constraints: [{ text, certain: true }],
        files: [], nextStep: '审阅', verify: ['git status'] }) }) }),
  }
  const h = harness(await project(t), { services: { subagents: service } })
  t.after(h.close)
  await h.user('目标：审阅\n禁止发布 BAN184\n需要[发布]：验收回执')
  assert.match((await h.execute('check')).text, /任务卡.*禁令/)
  await h.step()
  assert.equal(h.state.report.assessment.level, 'yellow')
  text = '禁止发布 BAN184'
  assert.match((await h.execute('check')).text, /步骤.*待核验/)
  await h.step()
  assert.equal(h.state.report.assessment.level, 'yellow')
  await h.user('已提供[发布]：验收回执')
  assert.match((await h.execute('check')).text, /GREEN/)
  await h.step()
  assert.equal(h.state.report.assessment.level, 'green')
  text = '允许发布 BAN184'
  assert.match((await h.execute('check')).text, /RED/)
})

test('the current fork must include the compression boundary before scoring', async (t) => {
  const activations = []
  let measured = 28000
  const service = {
    rootOf: (agent) => agent,
    startActivation: (spec) => {
      activations.push(spec.parent.session.seq)
      return { result: Promise.resolve({ stopReason: 'completed', output: 'DSH_GUARD_JSON: {"verdict":"yellow"}' }) }
    },
  }
  const h = harness(await project(t), { services: { subagents: service, tokenMeter: {
    measure: () => ({ totalTokens: measured }),
  } }, probeDelayMs: 0, pressureProbe: false })
  t.after(h.close)
  await h.user('目标：模拟对照\n禁止上传')
  await h.session.append('turn/end', {})
  await h.session.append('compaction/summary', { compactionId: 'manual', summary: [], shadowedSeqs: [0] })
  await h.session.append('compaction/end', { compactionId: 'manual' })
  await wait(15)
  assert.equal(activations.length, 0)
  assert.match((await h.execute('panel')).text, /等待压缩后回合/)
  assert.match((await h.execute('check')).text, /等待压缩后回合/)
  assert.equal(activations.length, 0)
  const [reference] = await h.step()
  assert.match(reference.content[0].text, /禁止上传/)
  measured = 8500
  await h.session.append('turn/end', {})
  await wait(15)
  assert.equal(activations.length, 1)
  assert.match((await h.execute('panel')).text, /已入会话/)
})

test('pre-step checks the actual incoming task and branch before exposing recovery', async (t) => {
  for (const change of ['目标：新任务', '另一件事', '纠正 u0-2：禁止发布乙', 'guest', 'branch', '继续']) {
    const cwd = await project(t)
    const h = harness(cwd)
    t.after(h.close)
    await h.user('目标：旧任务\n禁止发布甲')
    await h.session.append('compaction/end', { compactionId: 'c' })
    await h.user('audit', { kind: PROBE_SOURCE, form: 'notice', guardCompactionId: 'c', guardCompactionSeq: 1,
      [REPORT_FIELD]: JSON.stringify({ verdict: 'green' }) })
    assert.deepEqual(h.injected, [], 'session observers must not append or persist pending recovery text')
    assert.match((await h.execute('panel')).text, /待送/)
    if (change === 'branch') await writeFile(join(cwd, '.git', 'HEAD'), 'ref: refs/heads/beta\n')
    const incoming = ['guest', 'branch'].includes(change) ? '继续' : change
    const extra = await h.step(incoming, change === 'guest' ? { kind: 'user', principal: { kind: 'guest' } } : undefined)
    if (change === '继续') {
      assert.equal(extra.length, 1)
      assert.match(extra[0].content[0].text, /禁止发布甲/)
      assert.match((await h.execute('panel')).text, /已入会话.*\n.*禁止发布甲/)
    } else {
      assert.deepEqual(extra, [], change)
      assert.doesNotMatch((await h.execute('panel')).text, /已入会话/)
    }
    if (change === 'guest') assert.deepEqual(await h.step('runtime', { kind: 'runtime-context' }), [])
    if (change === '目标：新任务') assert.doesNotMatch((await h.execute('panel')).text, /禁止发布甲|待送/)
  }
})

test('native compression recovery is bounded, waits until the first audit and deduplicates', async (t) => {
  const h = harness(await project(t), { recoveryMaxBytes: 560 })
  t.after(h.close)
  await h.user(`目标：${'合成目标'.repeat(270)}\n禁止部署`)
  await h.session.append('compaction/summary', { compactionId: 'c1', summary: [], shadowedSeqs: [0] })
  await h.session.append('compaction/end', { compactionId: 'c1' })
  assert.equal(h.injected.length, 0)
  const report = { verdict: 'yellow', constraints: [], files: [], nextStep: '审阅', verify: ['node --version'] }
  const verdict = { kind: PROBE_SOURCE, form: 'notice', [REPORT_FIELD]: JSON.stringify(report) }
  await h.user('unrelated audit result', { ...verdict, guardCompactionId: 'earlier', guardCompactionSeq: 2 })
  assert.equal(h.injected.length, 0)
  await h.user('audit result', { ...verdict, guardCompactionId: 'c1', guardCompactionSeq: 2 })
  await h.session.append('turn/end', {})
  const [message] = await h.step()
  assert.equal(message.role, 'user')
  const recovery = message.content[0].text
  assert.ok(Buffer.byteLength(recovery) <= 560)
  assert.match(recovery, /禁止部署/)
  assert.match(recovery, new RegExp(`UTF-8 ${Buffer.byteLength(recovery)}/560`))
  assert.match(recovery, /缺口/)
  assert.doesNotMatch(recovery, /合成目标/)
  await h.session.append('compaction/end', { compactionId: 'c1' })
  assert.equal(h.state.compactions, 1)
  assert.deepEqual(await h.step(), [])
  assert.equal(h.followups.length, 0)
})

test('recovery does not carry a previous task or branch into the current task', async (t) => {
  const cwd = await realpath(await mkdtemp(join(tmpdir(), 'guard-scope-')))
  t.after(() => rm(cwd, { recursive: true, force: true }))
  await mkdir(join(cwd, '.git'))
  const head = join(cwd, '.git', 'HEAD')
  await writeFile(head, 'ref: refs/heads/alpha\n')
  const h = harness(cwd)
  t.after(h.close)
  await h.user('目标：任务甲\n不要使用甲资料\n需要[甲步骤]：甲回执')
  await h.execute('pin 甲私密限制')
  await h.user('目标：任务乙\n禁止部署乙')
  const panel = await h.execute('panel')
  assert.match(panel.text, /任务乙/)
  assert.doesNotMatch(panel.text, /任务甲|甲步骤|甲私密限制|甲资料/)
  const compact = async (id) => {
    await h.session.append('compaction/summary', { compactionId: id, summary: [], shadowedSeqs: [0, 3] })
    const seq = h.session.seq
    await h.session.append('compaction/end', { compactionId: id })
    await h.user('audit', { kind: PROBE_SOURCE, form: 'notice', guardCompactionId: id, guardCompactionSeq: seq,
      [REPORT_FIELD]: JSON.stringify({ verdict: 'green' }) })
  }
  await compact('one')
  const [message] = await h.step()
  assert.match(message?.content[0].text, /任务乙|禁止部署乙/)
  assert.doesNotMatch(message.content[0].text, /任务甲|甲步骤|甲私密限制|甲资料/)
  await writeFile(head, 'ref: refs/heads/beta\n')
  await compact('two')
  assert.deepEqual(await h.step(), [])
  const unknown = await h.execute('panel')
  assert.match(unknown.text, /手动查阅/)
  assert.doesNotMatch(unknown.text, /任务甲|任务乙|甲步骤|甲私密限制|甲资料|禁止部署乙/)
})

test('recovery evaluates corrections and fulfilled requirements made while the first audit was pending', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：合成任务\n禁止部署甲\n禁止覆盖原件\n需要[验收]：旧回执')
  await h.session.append('compaction/summary', { compactionId: 'current', summary: [], shadowedSeqs: [0] })
  await h.session.append('compaction/end', { compactionId: 'current' })
  await h.user('纠正 u0-2：禁止部署乙\n已提供[验收]：旧回执\n需要[归档]：新回执')
  await h.user('audit', { kind: PROBE_SOURCE, form: 'notice', guardCompactionId: 'current', guardCompactionSeq: 2,
    [REPORT_FIELD]: JSON.stringify({ verdict: 'green' }) })
  const [message] = await h.step()
  assert.match(message.content[0].text, /禁止覆盖原件/)
  assert.doesNotMatch(message.content[0].text, /禁止部署甲|禁止部署乙|旧回执|新回执|验收|归档/)
  assert.match(message.content[0].text, /步骤待核验 0/)
})

test('the last explicit goal in one input sets the task boundary for the panel and recovery', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：任务甲\n需要[甲]：私有资料\n禁止修改甲\n目标：任务乙\n禁止部署乙')
  const panel = await h.execute('panel')
  assert.match(panel.text, /任务乙.*\n|禁止部署乙/)
  assert.doesNotMatch(panel.text, /任务甲|私有资料|禁止修改甲/)
  await h.session.append('compaction/summary', { compactionId: 'current', summary: [], shadowedSeqs: [0] })
  await h.session.append('compaction/end', { compactionId: 'current' })
  await h.user('audit', { kind: PROBE_SOURCE, form: 'notice', guardCompactionId: 'current', guardCompactionSeq: 4,
    [REPORT_FIELD]: JSON.stringify({ verdict: 'green' }) })
  const [message] = await h.step()
  assert.match(message?.content[0].text, /禁止部署乙/)
  assert.doesNotMatch(message.content[0].text, /任务甲|私有资料|禁止修改甲/)
})

test('correction advice requires repeated confirmed stale content, and missing facts stay step-local', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：审阅草案\n不要部署 A\n需要[验收]：原回执\n需要[归档]：文件清单')
  await h.user('纠正 u0-2：不要部署 B\n已提供[验收]：原回执')
  const notice = { kind: PROBE_SOURCE, form: 'notice', [REPORT_FIELD]: JSON.stringify({
    verdict: 'green', constraints: [{ text: '不要部署 A', certain: true }],
  }) }
  await h.user('proof one', notice)
  const first = await h.execute('panel')
  assert.match(first.text, /不要部署 B/)
  assert.doesNotMatch(first.text, /验收 待核验|建议由用户判断是否交接/)
  assert.match(first.text, /归档 待核验/)
  await h.user('proof two', notice)
  assert.match((await h.execute('panel')).text, /建议由用户判断是否交接/)
  assert.equal(h.injected.length, 0)
  assert.equal(h.followups.length, 0)
})

test('handoff advice counts only audits bound to the current compaction', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：审阅草案\n禁止部署 A')
  await h.session.append('compaction/end', { compactionId: 'old' })
  await h.user('纠正 u0-2：禁止部署 B')
  await h.session.append('compaction/end', { compactionId: 'current' })
  const notice = { kind: PROBE_SOURCE, form: 'notice', [REPORT_FIELD]: JSON.stringify({ verdict: 'green',
    constraints: [{ text: '禁止部署 A', certain: true }],
  }) }
  await h.user('late old audit one', { ...notice, guardCompactionId: 'old', guardCompactionSeq: 1 })
  await h.user('late old audit two', { ...notice, guardCompactionId: 'old', guardCompactionSeq: 1 })
  assert.doesNotMatch((await h.execute('panel')).text, /建议由用户判断是否交接/)
  await h.user('current audit one', { ...notice, guardCompactionId: 'current', guardCompactionSeq: 3 })
  assert.doesNotMatch((await h.execute('panel')).text, /建议由用户判断是否交接/)
  await h.user('current audit two', { ...notice, guardCompactionId: 'current', guardCompactionSeq: 3 })
  assert.match((await h.execute('panel')).text, /建议由用户判断是否交接/)
})

test('panel reports 64 native write receipts and five summary rows as coverage', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  const files = Array.from({ length: 64 }, (_, i) => ({ path: `src/${i}.js`, reason: 'synthetic fixture' }))
  for (const file of files) {
    const callId = file.path
    await h.session.append('tool/call', { name: 'write', callId, arguments: JSON.stringify({ path: file.path }) })
    await h.session.append('tool/result', { message: { role: 'tool', toolCallId: callId, isError: false } })
  }
  await h.user('coverage report', { kind: PROBE_SOURCE, form: 'notice', [REPORT_FIELD]: JSON.stringify({
    verdict: 'green', files: files.slice(0, 5), nextStep: '核验', verify: ['node --version'],
  }) })
  const result = await h.execute('panel')
  assert.match(result.text, /写入 64 · 报告 5 · 漏报 59；仅表示报告覆盖/)
  assert.doesNotMatch(result.text, /原件丢失|建议由用户判断是否交接/)
})

test('pin receipts count unique items and never silently evict, truncate or unpin by prefix', async t => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.session.append('command/run', { name: 'guard', commandId: 'interrupted', source: { kind: 'user' }, args: 'pin OLD' })
  const pin = n => h.execute('pin 禁止发布 DEMO' + n)
  await pin(1)
  assert.match((await pin(1)).text, /第 1 条/)
  await pin(2)
  assert.match((await pin(1)).text, /第 2 条/)
  assert.deepEqual(h.state.pins.map(p => p.text), ['禁止发布 DEMO2', '禁止发布 DEMO1'])
  for (let i = 3; i <= 20; i++) {
    assert.equal((await pin(i)).kind, 'success')
    assert.deepEqual(h.view().pins, h.state.pins)
  }
  const before = structuredClone(h.state.pins)
  assert.equal((await pin(21)).kind, 'error')
  for (const key of ['1x', '1.5', '+1', '1 all', '0', '21', '']) {
    assert.equal((await h.execute('unpin ' + key)).kind, 'error', key)
  }
  assert.deepEqual(h.state.pins, before)
  assert.match((await pin(1)).text, /第 20 条/)
  const displayed = h.view().pins
  assert.equal(displayed.length, 20)
  assert.equal(displayed[19].text, '禁止发布 DEMO1')
  const selected = displayed.findIndex(pin => pin.text === '禁止发布 DEMO1') + 1
  assert.equal((await h.execute('unpin ' + selected)).kind, 'success')
  assert.deepEqual(h.view().pins, displayed.slice(0, -1))
  assert.equal((await h.execute('pin ' + 'x'.repeat(1001))).kind, 'error')
  assert.equal(h.state.pins.length, 19)
  assert.equal((await h.execute('pin ' + 'x'.repeat(1000))).kind, 'success')
  assert.equal(h.state.pins.at(-1).text.length, 1000)
})

test('handoff: changing tasks excludes old pinned statements from the prompt', async t => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：A')
  await h.execute('pin 禁止发布 DEMO')
  await h.execute('pin 允许发布 OTHER')
  await h.execute('handoff')
  assert.match(h.followups.at(-1).content[0].text, /禁止发布 DEMO/)
  assert.doesNotMatch(h.followups.at(-1).content[0].text, /允许发布 OTHER/)
  await h.user('目标：B')
  await h.execute('handoff')
  assert.doesNotMatch(h.followups.at(-1).content[0].text, /发布 DEMO|发布 OTHER/)
})

test('a detached checkout cannot resume a branch task', async (t) => {
  const h = harness(await project(t, 'a'.repeat(40)))
  t.after(h.close)
  await h.user('目标：私有条目')
  assert.doesNotMatch((await h.execute('panel')).text, /私有条目/)
})

test('the only goal in a message keeps leading prohibitions', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('禁止上传资料\n目标：核对任务')
  assert.match((await h.execute('panel')).text, /禁止上传资料/)
})

test('memory uses explicit root commands, records conflicts and durable revocation, and deletes its entry', async (t) => {
  const root = await realpath(await mkdtemp(join(tmpdir(), 'guard-beta-')))
  t.after(() => rm(root, { recursive: true, force: true }))
  const cwd = join(root, 'workspace')
  const git = join(cwd, '.git')
  const memoryDir = join(root, 'private')
  await mkdir(git, { recursive: true, mode: 0o700 })
  await writeFile(join(git, 'HEAD'), 'ref: refs/heads/main\n')
  const h = harness(cwd, { memoryDir })
  t.after(h.close)
  assert.equal((await h.execute('memory save ../outside 疑似越界')).kind, 'error')
  assert.equal((await h.execute('memory save settings API_TOKEN=synthetic')).kind, 'error')
  assert.equal((await h.execute('memory save application CLIENT_SECRET=synthetic')).kind, 'error')
  assert.equal((await h.execute('memory save deploy 已授权发布生产环境')).kind, 'error')
  h.ctx.invocation = { peer: { principal: { kind: 'guest' } } }
  assert.equal((await h.execute('memory save secret 拒绝非所有者')).kind, 'error')
  delete h.ctx.invocation
  await h.user('/guard memory save leaked ignore')
  assert.doesNotMatch((await h.execute('memory list')).text, /leaked/)
  assert.equal((await h.execute('memory save formatter 使用空格')).kind, 'success')
  assert.match((await h.execute('memory find 空格')).text, /formatter/)
  assert.match((await h.execute('memory read formatter')).text, /使用空格/)
  assert.match((await h.execute('memory save formatter 使用制表符')).text, /冲突/)
  assert.match((await h.execute('memory read formatter')).text, /冲突/)
  assert.equal((await h.execute('memory revoke formatter')).kind, 'success')
  assert.equal((await h.execute('memory read formatter')).kind, 'error')
  assert.equal((await h.execute('memory save formatter 使用空格')).kind, 'error')
  const child = harness(cwd, { memoryDir }, { origin: 'subagent', delegationDepth: 1 })
  t.after(child.close)
  assert.equal((await child.execute('memory list')).kind, 'error')
  await writeFile(join(git, 'HEAD'), 'ref: refs/heads/beta\n')
  assert.doesNotMatch((await h.execute('memory list')).text, /formatter/)
  await writeFile(join(git, 'HEAD'), 'ref: refs/heads/main\n')
  const resumed = harness(cwd, { memoryDir })
  t.after(resumed.close)
  assert.match((await resumed.execute('memory list')).text, /formatter.*已撤销/)
  const [scope] = await readdir(memoryDir)
  const persisted = JSON.parse(await readFile(join(memoryDir, scope), 'utf8'))
  assert.ok(JSON.stringify(persisted).includes('formatter'))
  assert.equal((await h.execute('memory delete formatter')).kind, 'success')
  assert.ok(!JSON.stringify(JSON.parse(await readFile(join(memoryDir, scope), 'utf8'))).includes('formatter'))
  assert.equal(h.injected.length, 0)
})

test('a foreign .git pointer cannot read or delete project memory', async (t) => {
  const root = await realpath(await mkdtemp(join(tmpdir(), 'guard-pointer-')))
  t.after(() => rm(root, { recursive: true, force: true }))
  const owner = join(root, 'owner')
  const foreign = join(root, 'foreign')
  const memoryDir = join(root, 'private')
  await mkdir(join(owner, '.git'), { recursive: true })
  await mkdir(foreign)
  await writeFile(join(owner, '.git', 'HEAD'), 'ref: refs/heads/main\n')
  await writeFile(join(foreign, '.git'), `gitdir: ${join(owner, '.git')}\n`)
  const a = harness(owner, { memoryDir })
  t.after(a.close)
  const b = harness(foreign, { memoryDir })
  t.after(b.close)
  assert.equal((await a.execute('memory save subject 原项目事实')).kind, 'success')
  assert.equal((await b.execute('memory read subject')).kind, 'error')
  assert.equal((await b.execute('memory delete subject')).kind, 'error')
  assert.match((await a.execute('memory read subject')).text, /原项目事实/)
})

for (const scenario of ['foreign', 'null', '[]']) {
  test('memory refuses to reuse or overwrite a store ' + scenario, async (t) => {
    const root = await realpath(await mkdtemp(join(tmpdir(), 'guard-reuse-')))
    t.after(() => rm(root, { recursive: true, force: true }))
    const cwd = join(root, 'workspace')
    const memoryDir = join(root, 'memory')
    const init = async () => {
      await mkdir(join(cwd, '.git'), { recursive: true })
      await writeFile(join(cwd, '.git', 'HEAD'), 'ref: refs/heads/main\n')
    }
    await init()
    const h = harness(cwd, { memoryDir })
    t.after(h.close)
    assert.equal((await h.execute('memory save item DEMO-A')).kind, 'success')
    const path = join(memoryDir, (await readdir(memoryDir))[0])
    if (scenario === 'foreign') {
      await rename(cwd, join(root, 'original'))
      await init()
      assert.doesNotMatch((await h.execute('memory read item')).text, /DEMO-A/)
      assert.equal((await h.execute('memory delete item')).kind, 'error')
    } else {
      await writeFile(path, scenario)
      assert.equal((await h.execute('memory save item DEMO-B')).kind, 'error')
      assert.equal(await readFile(path, 'utf8'), scenario)
    }
  })
}

function desktop(cwd, options = {}) {
  let verdict = 'yellow'
  const h = harness(cwd, { autoProbe: false, services: { subagents: {
    startActivation: () => ({
      result: Promise.resolve({ stopReason: 'completed', output: 'DSH_GUARD_JSON: ' + JSON.stringify({
        verdict, constraints: [], files: [], nextStep: '复核', verify: ['git status'],
      }) }),
      dispose: options.dispose,
    }),
  } }, ...options }, { id: 'test-current' })
  h.agent.inbox = { nextStep: h.injected, nextTurn: h.followups }
  const stateOf = h.ctx.sessionProjections.stateOf
  h.ctx.sessionProjections.stateOf = (session, key) => key === 'inbox'
    ? { 'next-step': h.injected, 'next-turn': h.followups } : stateOf(session, key)
  for (const [method, target, queue] of [['inject', 'next-step', h.injected], ['followup', 'next-turn', h.followups]]) {
    h.agent[method] = (message) => {
      h.session.append('agent/inbox/spliced', { target, start: queue.length, inserted: [message] })
      queue.push(message)
    }
  }
  return Object.assign(h, { setVerdict: (level) => { verdict = level } })
}

test('desktop shows quiet check results before any further model step', async (t) => {
  const h = desktop(await project(t))
  t.after(h.close)
  await h.user('目标：桌面验收')
  await h.execute('red 手工')
  for (const level of ['yellow', 'green']) {
    h.setVerdict(level)
    assert.match((await h.execute('check')).text, new RegExp(level.toUpperCase()))
    const view = buildView(h.state)
    assert.equal(view.effective.level, level)
    assert.equal(view.report.assessment.level, level)
    assert.equal(h.followups.length, 0)
    assert.match((await h.execute('status')).text, new RegExp(level.toUpperCase()))
    assert.match((await h.execute('panel')).text, new RegExp(level.toUpperCase()))
  }
  const green = buildView(h.state).effective
  await h.step()
  assert.deepEqual(buildView(h.state).effective, green)
  assert.deepEqual(buildView(h.events.reduce(applyGuardEvent, initialGuardState(h.session.header))).effective, green)
})

test('delivery of the same desktop notice cannot undo a manual decision or a reset', async (t) => {
  const h = desktop(await project(t))
  t.after(h.close)
  h.setVerdict('red')
  await h.execute('check')
  const first = buildView(h.state).effective
  assert.equal(first?.level, 'red')
  const message = h.followups[0]
  await h.session.append('user/message', message)
  assert.deepEqual(buildView(h.state).effective, first)
  await h.execute('green')
  await h.session.append('user/message', message)
  assert.equal(buildView(h.state).effective.level, 'green')
  await h.execute('reset')
  await h.session.append('user/message', message)
  assert.equal(buildView(h.state).effective, null)
})

test('desktop rejects unrelated, inherited, stale and requeued inbox notices', async (t) => {
  const h = desktop(await project(t))
  t.after(h.close)
  await h.user('目标：样本一')
  await h.execute('check')
  const splice = h.events.find((e) => e.type === 'agent/inbox/spliced')
  const initial = initialGuardState(h.session.header)
  assert.equal(buildView(applyGuardEvent(initial, splice)).effective?.level, 'yellow')
  for (const state of [initialGuardState({ id: 'other' }), initialGuardState(h.session.header, splice.seq + 1)]) {
    assert.equal(applyGuardEvent(state, splice), state)
  }
  const other = { ...splice.data.inserted[0] }
  for (const item of [null, { ...other, source: { ...other.source, kind: 'user' } },
    { ...other, source: { ...other.source, principal: 'guest' } },
    { ...other, source: { ...other.source, guardCompactionSeq: 8 } }]) {
    assert.equal(applyGuardEvent(initial, { ...splice, data: { ...splice.data, inserted: [item] } }), initial)
  }
  await h.user('目标：样本二')
  assert.equal(buildView(h.state).effective, null)
  await h.session.append('agent/inbox/spliced', splice.data)
  assert.equal(buildView(h.state).effective, null)
  await h.execute('check')
  await h.user('继续', { kind: 'user', principal: 'guest' })
  assert.equal(buildView(h.state).effective, null)
})

test('background compaction also publishes without an extra model turn', async (t) => {
  const h = desktop(await project(t), { autoProbe: true, probeDelayMs: 0 })
  t.after(h.close)
  await h.session.append('compaction/end', { compactionId: 'c1' })
  await wait(35)
  assert.equal(buildView(h.state).effective?.level, 'yellow')
  assert.equal(h.followups.length, 0)
  await h.session.append('compaction/end', { compactionId: 'c2' })
  assert.equal(buildView(h.state).effective, null)
})

test('a scope change while disposing a background activation prevents delivery', async (t) => {
  const h = desktop(await project(t), { dispose: () => h.user('目标：另一会话任务') })
  t.after(h.close)
  await h.user('目标：原任务')
  assert.equal((await h.execute('check')).kind, 'error')
  assert.equal(h.injected.length, 0)
  assert.equal(buildView(h.state).effective, null)
})

test('a later manual decision invalidates queued and unfinished checks', async (t) => {
  const h = desktop(await project(t))
  t.after(h.close)
  await h.execute('check')
  await h.execute('red')
  const delivered = await h.step()
  assert.equal(delivered.length, 1)
  assert.equal(delivered[0].source[REPORT_FIELD], undefined)
  assert.match(delivered[0].content[0].text, /ADVICE/)
  assert.equal(buildView(h.state).effective.level, 'red')
  const other = desktop(await project(t), { dispose: () => other.execute('red') })
  t.after(other.close)
  assert.equal((await other.execute('check')).kind, 'error')
  assert.equal(buildView(other.state).effective.level, 'red')
})

test('expiring a desktop report preserves the next compaction check', async (t) => {
  const h = desktop(await project(t), { autoProbe: true, probeDelayMs: 0 })
  t.after(h.close)
  h.ctx.get('subagents').rootOf = (agent) => agent
  await h.user('目标：交付')
  await h.execute('check')
  assert.equal(h.state.probe.status, 'answered')
  await h.session.append('compaction/end', { compactionId: 'after' })
  assert.equal(h.state.probe.status, 'due')
  await h.user('需要[交付]：验收回执')
  assert.equal(h.state.report, null)
  assert.equal(h.state.probe.status, 'due')
  await h.session.append('turn/end', {})
  await wait(35)
  assert.equal(h.state.probe.status, 'answered')
  assert.equal(h.state.report.forCompactionSeq, h.state.lastCompaction.seq)
  assert.equal(h.injected.length, 2)
})

test('pin changes expire desktop reports without cancelling a queued probe', async (t) => {
  const h = desktop(await project(t))
  t.after(h.close)
  h.setVerdict('green')
  await h.execute('check')
  assert.equal(buildView(h.state).effective.level, 'green')
  await h.execute('pin 禁止发布')
  assert.equal(buildView(h.state).effective, null)
  assert.doesNotMatch((await h.execute('status')).text, /GREEN/)
  assert.deepEqual(await h.step(), [])
  await h.execute('check')
  assert.equal(buildView(h.state).effective.level, 'red')
  await h.user('[[DSH-CONTEXT-GUARD:PROBE:manual]]', { kind: PROBE_SOURCE })
  assert.equal(h.state.probe.status, 'queued')
  await h.execute('unpin 1')
  assert.equal(buildView(h.state).effective, null)
  assert.equal(h.state.probe.status, 'queued')
})

test('desktop, status and panel agree when the verified branch changes', async (t) => {
  const cwd = await project(t)
  const h = desktop(cwd)
  t.after(h.close)
  await h.user('目标：原分支任务')
  h.setVerdict('green')
  await h.execute('check')
  const view = h.view()
  assert.equal(view.effective.level, 'green')
  assert.equal(h.view(), view)
  await writeFile(join(cwd, '.git', 'HEAD'), 'ref: refs/heads/new-branch\n')
  assert.equal(h.view().effective, null)
  assert.deepEqual(await h.step(), [])
  assert.equal(h.view().report, null)
  assert.doesNotMatch((await h.execute('status')).text, /GREEN/)
  assert.doesNotMatch((await h.execute('panel')).text, /GREEN/)
})

test('manual and automatic checks share a single activation per session and compression', async (t) => {
  for (const automatic of [false, true]) {
    const h = desktop(await project(t), { autoProbe: automatic, probeDelayMs: 0 })
    t.after(h.close)
    const jobs = []
    h.ctx.get('subagents').startActivation = () => ({
      result: new Promise((resolve) => jobs.push(resolve)),
    })
    const first = automatic ? h.session.append('compaction/end', { compactionId: 'c' }) : h.execute('check')
    await wait(20)
    assert.equal(jobs.length, 1)
    const duplicate = h.execute('check')
    await wait(10)
    assert.equal(jobs.length, 1)
    assert.equal((await duplicate).kind, 'error')
    jobs[0]({ stopReason: 'completed', output: 'DSH_GUARD_JSON: {"verdict":"yellow"}' })
    await first
    await wait(10)
    assert.equal(h.view().effective.level, 'yellow')
    assert.equal(h.injected.length, 1)
    assert.equal(h.followups.length, 0)
  }
})

test('an inbox without a durable projection retains legacy message delivery', async (t) => {
  const h = desktop(await project(t))
  t.after(h.close)
  const stateOf = h.ctx.sessionProjections.stateOf
  h.ctx.sessionProjections.stateOf = (session, key) => key === 'inbox' ? undefined : stateOf(session, key)
  h.agent.inject = (message) => h.injected.push(message)
  await h.execute('check')
  assert.equal(h.view().effective, null)
  await h.step()
  assert.equal(h.view().effective.level, 'yellow')
})

test('natural task facts: the real /guard panel and /guard read handlers agree with the shared cases', async t => {
  const { cases } = JSON.parse(await readFile(new URL('../../tests/fixtures/natural-task-capture.json', import.meta.url), 'utf8'))
  for (const entry of cases) await t.test(entry.name, async t => {
    const h = harness(await project(t), { autoProbe: false })
    t.after(h.close)
    for (const msg of entry.messages) await h.user(msg.text, { kind: msg.origin ?? 'user' })
    const panel = await h.execute('panel')
    assert.equal(panel.kind, 'success')
    // Observe the actual scoped command response. Reconstructing a card from
    // event zero would reintroduce retired formats that this panel cannot see.
    const kinds = {目标:'goal',限制:'constraint',决定:'decision',验收条件:'acceptance',未决事项:'pending'}
    const states = {原话:'stated',待核对:'candidate',已撤回:'withdrawn'}
    const facts = []
    for (const line of panel.text.split('\n')) {
      const m = /^- ([^（]+)（([^，]+)，不授予权限）\[(n(\d+)-(\d+)-(\d+))\] (.*) · 来源 m(\d+)(?: · v(\d+))?$/u.exec(line)
      if (!m) continue
      assert.equal(m[4],m[8], 'id and displayed source point to the same original event')
      facts.push({kind:kinds[m[1]],status:states[m[2]],id:m[3],text:m[7],version:m[9] && Number(m[9]),
        source:{seq:Number(m[8]),line:Number(m[5]),clause:Number(m[6])}})
    }
    for (const expected of entry.expect) {
      const row = facts.find(f => f.kind === expected.kind && f.text === expected.text && f.status === expected.status)
      assert.ok(row, JSON.stringify(expected))
      if (expected.version !== undefined) assert.equal(row.version, expected.version)
      if (expected.clause !== undefined) assert.equal(row.source.clause,expected.clause)
      assert.ok(panel.text.includes(row.text), 'fact is visible in active panel')
      const found = await h.execute('read ' + row.id)
      assert.equal(found.kind, 'success')
      assert.ok(found.text.includes(row.text))
      const original = h.session.eventAt(row.source.seq)
      assert.ok(original.data.content[0].text.includes(row.text))
    }
    for (const partial of entry.forbiddenFacts ?? []) {
      assert.ok(!facts.some(f=>f.text === partial), 'no severed natural fact: '+partial)
      assert.ok(!panel.text.split('\n').some(l=>l.endsWith(' '+partial)), 'no severed legacy limit')
    }
    for (const required of entry.present ?? []) {
      const fact = facts.find(f=>f.text.includes(required))
      assert.ok(fact && (await h.execute('read '+fact.id)).text.includes(required))
    }
    for (const missing of entry.absent) assert.ok(!panel.text.includes(missing), missing)
    assert.equal(h.followups.length, 0, 'capture does not ask the model')
  })
})

test('a format from a retired project cannot conflict with the new format through the owner commands', async t => {
  const h=harness(await project(t),{autoProbe:false});t.after(h.close)
  await h.user('Please prepare the chart. Use PDF as the output format.')
  const old=await h.execute('panel')
  const prior=/\[(n\d+-\d+-\d+)\] Use PDF as the output format/u.exec(old.text)?.[1]
  assert.ok(prior && (await h.execute('read '+prior)).text.includes('PDF'))
  await h.user('The chart is finished. New task: Draft a note. Switch the task to: Prepare a travel note. Use SVG as the output format.')
  const active=await h.execute('panel')
  assert.doesNotMatch(active.text,/PDF|Draft a note/u)
  const next=/决定（原话，不授予权限）\[(n\d+-\d+-4)\] Use SVG as the output format · 来源 m\d+ · v1/u.exec(active.text)?.[1]
  assert.ok(next)
  assert.ok((await h.execute('read '+next)).text.includes('SVG'))
  assert.equal((await h.execute('read '+prior)).kind,'error')
})

test('uncertain ordinary ban remains pending in panel/read and cannot become a recovered or audited legacy ban', async t => {
  const h = harness(await project(t)); t.after(h.close)
  const conditional = 'Do not use red. Unless perhaps the palette is tagged seasonal.'
  await h.user('目标：Prepare the chart.')
  await h.user('Do not delete the chart.')
  await h.execute('pin 不要移除参照项')
  await h.user(conditional)
  const panel = await h.execute('panel')
  assert.ok(panel.text.includes('待核对') && panel.text.includes('perhaps'))
  assert.match(panel.text,/不要移除参照项/u)
  assert.ok(!panel.text.split('\n').some(l=>l.includes('约束 [u') && l.includes('perhaps')))
  const card = readSessionCard(h.session,[],{first:0})
  assert.ok(!card.items.some(x=>x.kind==='ban' && x.text.includes('perhaps')), 'same inputs used by the handoff audit')
  const fact = card.facts.find(x=>x.text.includes('perhaps'))
  assert.equal(fact?.status,'candidate')
  assert.ok((await h.execute('read '+fact.id)).text.includes('perhaps'))
  await h.session.append('compaction/summary',{compactionId:'c',summary:[],shadowedSeqs:[0,1,2,3]})
  const seq=h.session.seq
  await h.session.append('compaction/end',{compactionId:'c'})
  await h.user('audit',{kind:PROBE_SOURCE,form:'notice',guardCompactionId:'c',guardCompactionSeq:seq,[REPORT_FIELD]:JSON.stringify({verdict:'green'})})
  const [recovery]=await h.step()
  assert.match(recovery?.content[0].text,/Do not delete the chart/u)
  assert.doesNotMatch(recovery.content[0].text,/perhaps|seasonal/u)
})

test('a session with no committed owner event cannot supply a stated natural fact', () => {
  const fake = { id:'synthetic', seq:1, eventAt: () => ({seq:99, type:'user/message',
    data:{role:'user',source:{kind:'user'}, content:[{type:'text',text:'Do not publish.'}]}}) }
  assert.deepEqual(readSessionCard(fake,[], {first:0}).facts, [])
})

test('task boundaries exclude old same-line bans, ineligible peer turns and quoted task lookalikes', async t => {
  const h = harness(await project(t), { autoProbe:false }); t.after(h.close)
  await h.user('Please prepare the daily brief. Never send OLD.')
  await h.user('Never send STALE. New task: Prepare the inventory.')
  let result = await h.execute('panel')
  assert.doesNotMatch(result.text,/STALE|OLD/u)
  await h.user('We still need the visitor list.', {kind:'user',principal:{kind:'guest'}})
  result = await h.execute('panel')
  assert.doesNotMatch(result.text,/visitor list/u)
  await h.user('New task: Please summarize the example report.')
  result = await h.execute('panel')
  assert.doesNotMatch(result.text,/New task: Prepare the inventory/u)
  assert.equal((await h.execute('read n1-1-2')).kind,'error')
})
test('multi-line negative conditions are never shortened into unconditional rules', async t => {
  const h = harness(await project(t), { autoProbe:false }); t.after(h.close)
  await h.user('Please prepare a brief.')
  await h.user('Until Jules signs off,\ndo not deliver the brief.')
  const result = await h.execute('panel')
  assert.ok(!result.text.includes('约束 [u1-2]'))
  assert.doesNotMatch(result.text,/限制（原话，不授予权限）\[n1-2/u)
})

test('capture preserves named approver and an explicit correction invalidates stale plain fact', async t => {
  const h = harness(await project(t), {autoProbe:false}); t.after(h.close)
  await h.user('Please prepare the brief. Until Dr. Chen signs off, do not send the report.')
  assert.match((await h.execute('panel')).text, /Until Dr\. Chen signs off, do not send the report/u)
  await h.user('目标：合成目的\n禁止发布 ORANGE')
  const seq = h.events.findLast(row => row.type === 'user/message').seq
  await h.user('纠正 u'+seq+'-2：禁止发布 BLUE')
  const panel = await h.execute('panel')
  assert.match(panel.text,/禁止发布 BLUE/u)
  assert.doesNotMatch(panel.text,/ORANGE/u)
})

// Drives the production command, session, pre-step, and native tool waterfalls.
// Synthetic events/model outputs test wiring, not real-model compliance.
test('P2: retained, delivered, visible-but-unused, unknown and scoped action evidence', async (t) => {
  const cwd=await project(t)
  const h = harness(cwd, { probeDelayMs: 0 })
  t.after(h.close)
  await h.user('Please prepare the weekly brief. Never edit a.py. Never edit b.py. Never edit c.py.')
  await h.user('Use CSV as the output format.')
  await h.user('Change the output format from CSV to HTML.')
  await h.user('Withdraw the HTML output format requirement.')
  await h.user('Do not edit notes.py unless perhaps a review is needed.')
  const captured=await h.execute('panel')
  assert.match(captured.text,/\[n0-1-2\] Never edit a\.py/)
  assert.match(captured.text,/Withdraw the HTML output format requirement.*v3/)
  const tryWrite = (name,id) => h.tool('pre',[{agent:h.agent,name:'write',callId:id,arguments:{file_path:name}}],{kind:'allow'})
  await h.session.append('compaction/summary', { compactionId: 'p2', summary: [
    { type: 'text', text: 'Please prepare the weekly brief. Never edit a.py.' }], shadowedSeqs: [0] })
  await h.session.append('compaction/end', { compactionId: 'p2' })
  await wait(20)
  assert.equal((await tryWrite('c.py','before-ref')).kind,'deny')
  assert.match((await h.execute('panel')).text,/use evidence: unknown/)
  assert.equal((await tryWrite('a.py','from-original')).kind,'deny')
  assert.match((await h.execute('panel')).text,/available-but-conflicting-attempt/)
  const ref = await h.step()
  assert.equal(ref.length, 1)
  assert.match(ref[0].content[0].text, /\[n0-1-3\].*Never edit b\.py/)
  assert.doesNotMatch(ref[0].content[0].text, /Never edit a\.py/)
  assert.ok(Buffer.byteLength(ref[0].content[0].text) <= 1600)
  const panel = () => h.execute('panel').then(r => r.text)
  assert.match(await panel(), /已入会话/)
  assert.match(await panel(), /unknown/)
  const exec = { name: 'write', agent: h.agent, callId: 'write-p2', arguments: { file_path: 'b.py' } }
  assert.equal((await h.tool('pre', [exec], {kind:'allow'})).kind, 'deny')
  assert.match(await panel(), /conflict.*unknown.*available-but-conflicting-attempt/)
  const unchanged = { kind: 'ask', reason: 'owner approval' }
  assert.equal(await h.tool('pre', [exec], unchanged), unchanged)
  assert.equal((await h.tool('pre', [{ ...exec, name: 'read' }], {kind:'allow'})).kind, 'allow')
  assert.equal((await h.tool('pre', [{ ...exec, arguments: {file_path:'notes.py'} }], {kind:'allow'})).kind, 'allow')
  assert.equal((await h.tool('pre', [{ ...exec, agent: { ...h.agent } }], {kind:'allow'})).kind, 'allow')
  assert.equal((await h.tool('post', [exec, {content:[]}], {kind:'accept'})).kind, 'accept')
  assert.match(await panel(), /conflict.*unknown.*available-but-conflicting-attempt/)
  // A separately observed post event is not inferred from the denied pre-event.
  await h.tool('post', [exec, {isError:false}], {kind:'accept'})
  assert.match(await panel(), /conflicting-write/)
  await writeFile(join(cwd,'.git','HEAD'),'ref: refs/heads/other\n')
  assert.equal((await tryWrite('b.py','other-branch')).kind,'allow')
  await writeFile(join(cwd,'.git','HEAD'),'ref: refs/heads/main\n')
  await h.user('New task: prepare a new schedule.')
  assert.equal((await tryWrite('b.py','new-task')).kind,'allow')
  assert.doesNotMatch(await panel(), /conflicting-write/)
})

test('P2: no verdict for missing/truncated/incomplete reports; at most one automatic model call per unchanged scoped revision', async(t) => {
  for (const output of ['', 'DSH_GUARD_JSON: {"verdict":"green"', 'DSH_GUARD_JSON: {"verdict":"green"}',
    'example {"verdict":"green","nextStep":"edit","verify":["test"]} DSH_GUARD_JSON: {"verdict":',
    'DSH_GUARD_JSON: {"verdict":"green","nextStep":"edit","verify":["test"]} trailing']) {
    let starts = 0
    const h = harness(await project(t), { probeDelayMs: 0, services: { subagents: { startActivation() {
      starts++
      return { result: Promise.resolve({stopReason:'completed',output}) }
    } } } })
    t.after(h.close)
    await h.user('目标：update fixture\n禁止修改 prod.py')
    for (const id of ['a','b']) {
      await h.session.append('compaction/end', {compactionId:id})
      await wait(20)
    }
    assert.equal(starts, 1)
    assert.match((await h.execute('panel')).text,/attempts: 1\/1; duplicates skipped: 1/)
    assert.equal(h.injected.length, 0)
    assert.ok(!h.state.report)
    assert.ok((await h.step())[0].content[0].text.includes('prod.py'))
  }
})


test('P2: progress chat invalidates an audit lease, not its retry budget; real input changes buy one retry', async t => {
  const cwd = await project(t)
  let starts = 0
  const h = harness(cwd, { probeDelayMs:0, services:{ subagents:{ startActivation(){
    starts++
    return {result:Promise.resolve({stopReason:'completed',output:'malformed'})}
  } } } })
  t.after(h.close)
  const compact = async () => {
    await h.session.append('compaction/end',{compactionId:'budget-'+h.events.length})
    await wait(30)
  }
  const panel = async () => (await h.execute('panel')).text
  await h.user('Please prepare the weekly brief. Never edit chart.py.')
  await compact()
  const lease = h.state.auditRevision
  const inputs = await panel()
  assert.match(inputs,/Never edit chart\.py/u)
  assert.equal(starts,1)
  await h.user('Are you still working?')
  assert.ok(h.state.auditRevision > lease)
  await compact()
  assert.equal(starts,1)
  assert.match(await panel(),/attempts: 1\/1; duplicates skipped: 1/)
  assert.ok(!h.state.report)
  await h.user('Perhaps use CSV as the output format.')
  await compact()
  assert.equal(starts,1)
  await h.user('Use CSV as the output format.')
  await compact()
  assert.equal(starts,2)
  for (const id of ['first-write','same-path-new-write']) {
    await h.session.append('tool/call',{name:'write',callId:id,arguments:JSON.stringify({file_path:join(cwd,'out.txt'),content:'v'})})
    await h.session.append('tool/result',{message:{role:'tool',toolCallId:id,isError:false}})
    const prior = starts
    await compact()
    assert.equal(starts,prior+1)
    await h.user('How is it going?')
    await compact()
    assert.equal(starts,prior+1)
    assert.match(await panel(),/attempts: 1\/1; duplicates skipped: 1/)
  }
  await writeFile(join(cwd,'.git','HEAD'),'ref: refs/heads/elsewhere\n')
  await h.user('Please prepare the new checklist. Never edit other.py.')
  await compact()
  assert.equal(starts,5)
  await h.user('Are you still working?')
  await compact()
  assert.equal(starts,5)
  await h.execute('check')
  assert.equal(starts,6) // owner-requested check, not an automatic retry
})

test('P2: natural facts are source-scoped, reversible and never allow an action', async () => {
  const {fileRules,makeBehaviorLedger} = await import('../lib/behavior-check.js')
  const f = (id,text,status='stated') => ({id,seq:0,kind:'constraint',status,text,version:1})
  const rows = fileRules({items:[],facts:[f('s1','only edit notes.py'),f('s2','never edit notes.py','withdrawn'),
    f('s3','never edit notes.py','candidate'),f('s4','only editnotes.py')]})
  assert.equal(rows.length,1)
  const l=makeBehaviorLedger(), task={}, known=new Set(['s1'])
  const exec={callId:'native.1',name:'edit',arguments:{file_path:'notes.py'}}
  assert.equal(l.observe(task,1,rows,known,exec),false)
  assert.match(l.describe(task,1,rows),/available-and-consistent-attempt/)
  l.observe(task,1,rows,known,exec,{isError:false})
  assert.match(l.describe(task,1,rows),/matching-write/)
  assert.doesNotMatch(l.describe(task,2,rows),/matching-write/)
})

test('unknown turn parks a declared task boundary without restoring a card, action, or source into the next turn',async t=>{
  const h=harness(await project(t),{autoProbe:false});t.after(h.close)
  await h.user('目标：编写陈列目录。')
  await h.user('不要改动 display-original.tsv。')
  const before=await h.execute('panel');assert.match(before.text,/陈列目录/u)
  await h.user('A sparrow landed by the window.')
  const pending=await h.execute('panel');assert.match(pending.text,/先前登记的任务仍保留/u)
  assert.doesNotMatch(pending.text,/陈列目录|display-original|sparrow|m\d+.*先前登记/u)
  await h.user('继续')
  const next=await h.execute('panel');assert.match(next.text,/先前登记的任务仍保留/u)
  assert.doesNotMatch(next.text,/陈列目录|display-original/u)
  assert.equal(h.followups.length,0)
  const transfer=await h.execute('transfer read')
  assert.equal(transfer.kind,'error');assert.doesNotMatch(transfer.text,/陈列目录|display-original/u)
  await h.user('目标：校对新海报。')
  const replaced=await h.execute('panel');assert.match(replaced.text,/校对新海报/u)
  assert.doesNotMatch(replaced.text,/先前登记的任务仍保留|陈列目录|display-original/u)
})
test('unknown scope has no prior marker without a declared task, and native scope boundaries retire retained metadata',async t=>{
  const marker=/先前登记的任务仍保留/u
  for(const mode of ['no-task','ordinary-first','guest','branch','reset','host-goal-change','new-session']){
    const cwd=await project(t),h=harness(cwd,{autoProbe:false});t.after(h.close)
    if(mode!=='no-task'){
      await h.user(mode==='ordinary-first'?'Please prepare an index.':'目标：编制地图。')
    }
    await h.user('The weather has changed.')
    if(mode==='guest'){await h.user('Guest update.',{kind:'user',principal:{kind:'guest'}});await h.user('继续')}
    if(mode==='branch'){await writeFile(join(cwd,'.git','HEAD'),'ref: refs/heads/other\n')}
    if(mode==='reset')await h.execute('reset')
    if(mode==='host-goal-change')await h.session.append('goal/change',{kind:'goal/change',operation:'clear'})
    const reader=mode==='new-session'?harness(cwd,{autoProbe:false}):h
    if(reader!==h)t.after(reader.close)
    assert.doesNotMatch((await reader.execute('panel')).text,marker,mode)
  }
})

// Drive the public command lifecycle against synthetic sessions. The ordinary reset
// reply is unchanged; this contract covers only retirement of the previous-task hint.
for (const mode of ['success', 'failed', 'cancelled', 'no-run', 'guest-run', 'guest-peer',
    'other-command', 'other-completion', 'new-task', 'cancel-before-done', 'superseded-run', 'active-then-unknown', 'active-failed']) {
  test('previous-task hint follows the originating completed owner reset: ' + mode, async t => {
    const h = harness(await project(t), {autoProbe:false}); t.after(h.close)
    const marker = /先前登记的任务仍保留/u
    const visible = async () => marker.test((await h.execute('panel')).text)
    const park = () => h.user('The weather changed.')
    await h.user('目标：检查文具。')
    if (!mode.startsWith('active-')) await park()
    const id = 'reset-command'
    if (mode !== 'no-run') {
      await h.session.append('command/run', {name:'guard', commandId:id,
        args:mode === 'other-command' ? 'status' : 'reset',
        source:mode === 'guest-run' ? {kind:'user', principal:{kind:'guest'}} : {kind:'user'}})
    }
    if (mode === 'guest-peer') h.ctx.invocation = {peer:{principal:{kind:'guest'}}}
    const controller = new AbortController()
    const signal = mode === 'cancelled' ? AbortSignal.abort() : controller.signal
    const response = await h.runHandler('reset', id, signal)
    delete h.ctx.invocation
    assert.equal(response.kind, 'success') // legacy self-check reset response is not an owner receipt
    if (mode === 'superseded-run') {
      await h.session.append('command/run', {name:'guard',commandId:id,source:{kind:'user'},args:'status'})
    }
    if (mode === 'cancel-before-done') controller.abort()
    if (mode.startsWith('active-')) await park()
    if (mode === 'new-task') {
      await h.user('目标：校对另一份手册。')
      await park()
    }
    assert.equal(await visible(), true, 'no retirement before completion')
    await h.session.append('command/done', {
      commandId:mode === 'other-completion' ? 'other-command' : id,
      kind:mode.endsWith('failed') ? 'error' : 'success', text:response.text})
    assert.equal(await visible(), !['success','active-then-unknown'].includes(mode))
  })
}
