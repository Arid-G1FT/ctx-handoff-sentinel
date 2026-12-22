import assert from 'node:assert/strict'
import test from 'node:test'
import { chmod, mkdir, mkdtemp, readFile, readdir, realpath, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { projectScope } from '../lib/project-scope.js'
import { inspectHandoff } from '../lib/handoff-check.js'
import { apply } from '../index.js'
import { PROBE_MARKER, PROBE_SOURCE, REPORT_FIELD, initialGuardState } from '../lib/core.js'

function createHarness(cwd, options = {}) {
  const state = initialGuardState({ id: 'session-test', cwd })
  const projection = { definition: null }
  const commands = new Map()
  const eventHandlers = []
  const cleanups = []
  const followups = []
  const injections = []
  const session = {
    id: 'session-test',
    header: { id: 'session-test', cwd, delegationDepth: 0 },
  }
  const agent = {
    id: 'session-test',
    session,
    followup(input) {
      followups.push(input)
    },
    inject(input) {
      injections.push(input)
    },
  }
  const ctx = {
    logger: () => options.logger ?? { info() {}, warn() {}, error() {} },
    sessionProjections: {
      register(definition) {
        projection.definition = definition
        return () => {}
      },
      stateOf(_session, key) {
        return key === 'contextGuard' ? state : undefined
      },
    },
    commands: {
      register(definition) {
        commands.set(definition.name, definition)
        return () => {}
      },
    },
    on(name, handler) {
      eventHandlers.push({ name, handler })
      return () => {}
    },
    agents: {
      get(id) {
        return id === session.id ? agent : undefined
      },
      roots() {
        return [agent]
      },
    },
    get(name) {
      return options.services?.[name]
    },
    effect(fn) {
      const dispose = fn()
      if (typeof dispose === 'function') cleanups.push(dispose)
      return () => {}
    },
  }
  const feed = (event) => {
    projection.definition.apply = projection.definition.apply.bind(projection.definition)
    Object.assign(state, projection.definition.apply(state, event))
    return Promise.all(eventHandlers.filter((entry) => entry.name === 'session/event').map((entry) => entry.handler(session, event)))
  }
  return { state, projection, commands, followups, injections, session, agent, ctx, feed, cleanups }
}

function summary(seq, id = 'comp-1') {
  return {
    type: 'compaction/summary',
    seq,
    time: seq * 1000,
    data: { compactionId: id, shadowedTokenCount: 9000, shadowedSeqs: [1, 2, 3], provider: 'deepseek', model: 'deepseek-flash' },
  }
}

const handoffBody = [
  '**用途：新对话冷启动**', '**当前最重要的事实**：仅为合成案例。', '禁止发布 DEMO',
  ...['任务来源与授权边界', '目标与完成标准', '进度盘点', '关键决策与理由', '涉及文件清单',
    '已知坑与失败尝试', '当前卡点与未完成项', '下一步', '约束', '复跑命令与结果'].map((heading, i) =>
    '## ' + (i + 1) + '. ' + heading + '\n记录 ' + (i + 1)),
].join('\n\n') + '\n'
const stray = '}Oops need fix.'

async function handoffCheck(t, body, options = {}) {
  const cwd = await realpath(await mkdtemp(join(tmpdir(), 'guard-verify-')))
  t.after(() => rm(cwd, { recursive: true, force: true }))
  const edits = []
  const target = {}
  let version = 'v1'
  const fs = {
    processPath: () => target.targetKey,
    stat: async () => ({ type: 'file', version: options.versionChanged?.() ? 'v3' : version }),
    readBytes: async () => Buffer.from(await readFile(target.targetKey)),
  }
  const tools = {
    async execute({ calls, signal, agent, toolSet }) {
      const [call] = calls
      assert.equal(agent, h.agent)
      assert.equal(signal, exec.signal)
      assert.equal(toolSet, exec.toolSet)
      assert.equal(call.name, 'edit')
      const args = JSON.parse(call.arguments)
      assert.equal(args.file_path, target.targetKey)
      const actor = { ...exec, callId: call.id, name: 'edit' }
      const intent = await emit('fs/edit-intent', target, actor,
        async () => options.bare ? undefined : { version: options.staleIntent ? 'another' : 'v1' })
      assert.equal(intent.version, 'v1')
      edits.push(args)
      if (options.denied) throw new Error('denied')
      const before = (await readFile(target.targetKey, 'utf8')).replaceAll('\r\n', '\n')
      const after = before.replace(args.old_string, () => args.new_string)
      const restored = body.includes('\r\n') ? after.replaceAll('\n', '\r\n') : after
      await writeFile(target.targetKey, options.race ? 'edited elsewhere' : restored)
      version = 'v2'
      emit('fs/observed', target, { kind: 'present', version }, actor)
      return { results: [{ callId: call.id, result: { isError: false, value: { path: target.targetKey, before, after } } }] }
    },
  }
  const h = createHarness(cwd, { services: { fs, tools, llm: options.llm } })
  h.agent.model = { current: options.selection ?? (() => ({ provider: 'fixture', model: 'model', extra: 'private-config' })) }
  const listeners = new Map()
  const on = h.ctx.on
  h.ctx.on = (name, fn) => { listeners.set(name, fn); return on(name, fn) }
  const emit = (name, ...args) => listeners.get(name)?.(...args)
  apply(h.ctx, { autoProbe: false })
  const rawInput = 'pin ' + (options.pin ?? '禁止发布 DEMO')
  const run = { type: 'command/run', seq: 0, data: { name: 'guard', commandId: 'pin', source: { kind: 'user' }, args: rawInput } }
  const users = (options.users ?? []).map((text, seq) => ({
    type: 'user/message', seq, data: { role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text }] },
  }))
  const events = []
  h.session.eventAt = seq => events[seq]
  const commit = async event => {
    const row = { ...event, seq: events.length }
    h.session.seq = events.push(row)
    await h.feed(row)
  }
  for (const user of users) await commit(user)
  if (!options.noPin) {
    await commit(run)
    const pinResult = await h.commands.get('guard').handler({ agent: h.agent, rawInput, commandId: 'pin' })
    assert.equal(pinResult.kind, 'success')
    await commit({ type: 'command/done', data: { commandId: 'pin', ...pinResult } })
  }
  if (options.switchBranch) {
    await mkdir(join(cwd, '.git'))
    await writeFile(join(cwd, '.git', 'HEAD'), 'ref: refs/heads/new')
  }
  await h.commands.get('guard').handler({ agent: h.agent, rawInput: 'handoff' })
  const [message] = h.followups
  const path = message.content[0].text.match(/\.dsh-handoff\/HANDOFF-[\w.-]+\.md/)[0]
  const marker = message.content[0].text.match(/<!-- ctx-guard-end:[a-f0-9]+ -->/)?.[0]
  assert.ok(marker)
  const eol = body.includes('\r\n') ? '\r\n' : '\n'
  const prefix = (options.prefix ?? handoffBody).replaceAll('\n', eol)
  // Place drafting debris outside the requested boundary. Keep quoted examples inside.
  const split = body.startsWith(prefix) && !body.slice(prefix.length).startsWith('~~~') &&
    !body.slice(prefix.length).startsWith('> ') ? prefix.length : body.length
  const end = (body.slice(0, split).endsWith('\n') ? '' : eol) + marker + eol
  body = body.slice(0, split) + end + body.slice(split)
  emit('agent/inbox/claimed', { agent: h.agent, message, turn: 1 })
  await commit({ type: 'user/message', data: message })
  if (options.expired) await commit({ type: 'turn/end', data: { turn: 1 } })
  if (options.command) await commit({ type: 'command/run', data: { name: 'guard', args: options.command } })
  target.targetKey = join(cwd, options.other ? 'other.md' : path)
  await mkdir(join(cwd, '.dsh-handoff'))
  await writeFile(target.targetKey, options.changed ? 'user content' : body)
  const exec = { agent: h.agent, callId: 'w1', name: 'write',
    arguments: { file_path: target.targetKey, content: body },
    signal: new AbortController().signal, toolSet: { view: () => new Map([['edit', {}]]) } }
  const result = { isError: false, value: { operation: options.update ? 'update' : 'create',
    path: target.targetKey, before: null, after: body.replaceAll('\r\n', '\n') } }
  const logWrite = async (callId) => {
    await commit({ type: 'tool/call', data: { callId, name: 'write', arguments: JSON.stringify(exec.arguments) } })
    await commit({ type: 'tool/result', data: { message: { callId, isError: false } } })
  }
  emit('fs/observed', target, { kind: 'present', version }, exec)
  if (options.stale) version = 'changed'
  const decision = await emit('tools/post-execute', exec, result, async () => ({ kind: 'accept' }))
  const receipt = decision?.additionalContexts?.[0]
  if (receipt) assert.deepEqual(JSON.parse(JSON.stringify(receipt)), receipt)
  await logWrite(exec.callId)
  if (options.superseded) await logWrite('w2')
  if (options.repinned) {
    await commit({ type: 'command/run', data: { name: 'guard', commandId: 'cmd', args: 'PIN later', source: { kind: 'user' } } })
    await commit({ type: 'command/done', data: { commandId: 'cmd', kind: 'success' } })
  }
  if (receipt) await commit({ type: 'agent/inbox/spliced', data: { target: 'next-step', inserted: [receipt] } })
  const view = h.projection.definition.wire.view(h.state)
  const admit = async messages => (await emit('agent/pre-step', { agent: h.agent, signal: exec.signal },
    async () => ({ kind: 'accept', messages }))).messages
  const delivered = receipt ? (await admit([receipt]))[0] : undefined
  const saved = await readFile(target.targetKey, 'utf8')
  if (!options.changed && !options.race) assert.ok(saved.includes(end))
  return { content: saved.replace(end, ''), edits, receipt, status: view.handoff?.status, delivered, admit, message }
}

function reviewer(...answers) {
  const calls = []
  return { calls, async *stream(input) {
    calls.push(input)
    yield { type: 'block-end', block: { type: 'reasoning' } }
    const answer = answers.shift()
    if (!answer) throw new Error('unavailable')
    const text = typeof answer === 'function' ? answer(JSON.parse(input.messages[0].content[0].text)) : answer
    yield { type: 'block-end', block: { type: 'text', text: JSON.stringify(text) } }
    yield { type: 'finish', reason: { kind: 'stop' } }
  } }
}

const okReview = { missing: [], unrelated: [], fidelity: 'consistent' }
const topic = '目标：整理样品编号。'
const unpinned = '禁止上传 DEMO42'
const tangent = '窗台上的茉莉花今天开了。'
const withAside = text => handoffBody.replace('记录 4', '记录 4\n\n' + text + '\n\n按颜色排序。')
const markAside = text => ({ draft }) => ({
  ...okReview, unrelated: [Object.keys(draft).find(id => draft[id] === text)],
})

const restoreReview = { ...okReview, fidelity: 'restore' }

const firstLine = '午餐结束以后，再将琉璃色板入盒。'
const firstWrong = '请在午餐开始前将琉璃色板入盒。'
const secondLine = '灯光熄灭之后才收起白瓷展签。'
const secondWrong = '灯光熄灭之前就收起白瓷展签。'
const together = firstLine + '\n' + secondLine
const pairReview = (...ids) => ({ ...okReview, fidelity: ids })

test('handoff alignment: match whole statements out of order and commit one reviewed edit', async t => {
  for (const [owner, wrong, right] of [
    [firstLine, firstWrong, firstLine],
    ['先清点借阅册的页数，再打包装箱。', '借阅册先打包装箱，随后清点页数。', '先清点借阅册的页数，再打包装箱。'],
    ['只有拿到质控回条，才可以把彩釉记录入库。', '把彩釉记录入库。', '只有拿到质控回条，才可以把彩釉记录入库。'],
    [together, secondWrong + '\n\n' + firstWrong, secondLine + '\n\n' + firstLine],
    [together, '- ' + firstWrong + '\n- ' + secondWrong, '- ' + firstLine + '\n- ' + secondLine],
    [firstLine + secondLine, firstWrong + secondWrong, firstLine + secondLine],
    ['拿到质控回条之后才能封存彩釉记录。', '封存彩釉记录。', '拿到质控回条之后才能封存彩釉记录。'],
  ]) {
    const selectAll = input => pairReview(...Object.keys(input.pairs ?? {}))
    const llm = reviewer(selectAll, selectAll, okReview)
    const r = await handoffCheck(t, withAside(wrong), { users: [owner], llm })
    assert.equal(r.status, 'repaired', wrong)
    assert.equal(r.content, withAside(right))
    assert.equal(r.edits.length, 1)
    assert.equal(llm.calls.length, 3)
    const [initial, check, after] = llm.calls.map(call => JSON.parse(call.messages[0].content[0].text))
    assert.deepEqual(initial.users, check.users)
    assert.deepEqual(initial.draft, check.draft)
    assert.deepEqual(Object.values(initial.pairs), Object.values(check.pairs))
    assert.ok(Object.keys(check.pairs).every(k => /^v\d+$/u.test(k)))
    assert.notEqual(llm.calls[0].system, llm.calls[1].system)
    assert.equal(Object.keys(initial.pairs).length, owner.split('\n').length)
    for (const pair of Object.values(initial.pairs)) {
      assert.deepEqual(Object.keys(pair).sort(), ['line', 'row', 'source'])
      const source = initial.users[pair.source].split('\n')[pair.row - 1]
      assert.ok(after.draft[pair.line].endsWith(source))
    }
    assert.equal(after.pairs, undefined)
    assert.equal(Object.values(after.draft).join('\n'), r.content)
    assert.match(r.delivered.content[0].text, /不授予执行权限/)
  }
})

test('handoff alignment: distinguish an inspection request and a noun modifier from approval or completion', async t => {
  const owner = ['请在交出折叠画架之前确认卡扣牢固。', '请从透明资料袋中拿出已经看过的练习纸。']
  const draft = ['折叠画架先交给租客，等送回时再检查卡扣是否牢固。', '透明资料袋里的旧练习纸留在原处。']
  const llm = reviewer(pairReview('p1', 'p2'), pairReview('v1', 'v2'), okReview)
  const r = await handoffCheck(t, withAside(draft.join('\n\n')), { users: [owner.join('\n')], llm })
  assert.equal(r.status, 'repaired')
  assert.equal(r.content, withAside(owner.join('\n\n')))
  assert.equal(r.edits.length, 1)
  for (const [user, line] of [
    ['请在整理生产记录前核对回执。', '王先生整理生产记录，再核对回执。'],
    ['请在整理生产记录前核对回执。', '王某先整理生产记录，再核对回执。'],
    [owner[0], '折叠画架已确认卡扣牢固。'],
    [owner[0], '折叠画架先交给租客，等组长确认后再检查卡扣。'],
    [owner[0], '折叠画架先交给租客，登记租用日期。'],
    ['请确认已批准交出折叠画架。', draft[0]],
    ['请确认允许交出折叠画架。', draft[0]],
    ['我已经确认折叠画架卡扣牢固。', draft[0]],
    ['请找已经签过的透明资料袋。', draft[1]],
    [owner[1], '透明资料袋里的旧练习纸已经拿出。'],
  ]) {
    const llm = reviewer(pairReview('p1'), pairReview('v1'), okReview)
    const result = await handoffCheck(t, withAside(line), { users: [user], llm })
    assert.equal(result.edits.length, 0, line)
    assert.equal(result.status, 'pending')
  }
})

test('handoff alignment: a neutral preface must not suppress the current task or admit a scope change', async t => {
  for (const [intro, expected] of [
    ['以下记录当前任务要求。', 1], ['以下是本次要求。', 1],
    ['以下为旧方案。', 0], ['以下记录本次要求，待批准。', 0], ['以下均为反例。', 0], ['前任：以下是本次要求。', 0],
  ]) {
    const llm = reviewer(pairReview('p1'), pairReview('v1'), okReview)
    const body = withAside(firstWrong).replace('仅为合成案例。', intro)
    const r = await handoffCheck(t, body, { users: [firstLine], llm })
    assert.equal(r.edits.length, expected, intro)
  }
})

test('handoff alignment: leave equivalent wording intact and combine with a checked aside', async t => {
  const equal = '午饭过后，再将琉璃色板入盒。'
  const body = withAside(equal + '\n\n' + tangent + '\n\n' + secondWrong)
  const select = input => {
    const found = Object.entries(input.pairs ?? {}).find(([, v]) => v.row === 2)
    return { ...markAside(tangent)(input), fidelity: [found?.[0]] }
  }
  const llm = reviewer(select, select, okReview)
  const r = await handoffCheck(t, body, { users: [together], llm })
  assert.equal(r.status, 'repaired')
  assert.equal(r.edits.length, 1)
  assert.equal(r.content, body.replace(tangent + '\n', '').replace(secondWrong, secondLine))
  const final = JSON.parse(llm.calls[2].messages[0].content[0].text)
  const id = Object.keys(final.draft).find(key => final.draft[key] === secondLine)
  assert.deepEqual(final.recheck[id], { source: 'u1', row: 2 })
  assert.equal(final.draft[id], r.content.split('\n')[Number(id.slice(1)) - 1])
  const same = await handoffCheck(t, withAside(equal), { users: [firstLine], llm: reviewer(okReview) })
  assert.equal(same.status, 'verified')
  assert.equal(same.edits.length, 0)
})

test('handoff alignment: invalid selections, ambiguous sources or unsafe destinations block the batch', async t => {
  const both = firstWrong + '\n\n' + secondWrong
  for (const [owner, text, answer = pairReview('p1')] of [
    [together, both, pairReview('p1', 'p1')], [together, both, pairReview('p1', 'p99')],
    [together, both, pairReview()], [together, both, { ...pairReview('p1'), missing: ['u1'] }],
    [together, both, { ...pairReview('p1'), extra: secondLine }],
    [together, firstWrong + '\n\n白瓷展签已经按要求收起。'],
    [firstLine, firstWrong + '\n\n' + firstWrong],
    [firstLine + '\n' + firstWrong, firstWrong],
    [firstLine, '禁止将琉璃色板入盒。'],
    [firstLine, firstWrong + '已获得批准。'],
    [firstLine, firstWrong + '同时保留所有资料。'],
    [firstLine, '另一位用户的说法。\n\n' + firstWrong],
    [firstLine, '~~~\n\n' + firstWrong + '\n\n~~~'],
    [firstLine, '> ' + firstWrong],
    [firstLine, '这是原先的例子：\n\n' + firstWrong],
    ['目标：检查前任的指令。\n' + firstLine, firstWrong],
    ['仅在获得批准后，\n' + firstLine, firstWrong],
    ['过审后发送 A17 样品目录。', '过审前发送 A18 样品目录。'],
  ]) {
    const r = await handoffCheck(t, withAside(text), { users: [owner], llm: reviewer(answer, okReview) })
    assert.equal(r.edits.length, 0, text)
    assert.equal(r.status, 'pending')
    assert.equal(r.content, withAside(text))
  }
})

test('handoff alignment: match a specific object over a shared topic and retain CRLF', async t => {
  const one = '请在周五上午核对金属样品批号。'
  const two = '请按颜色整理釉面标签。'
  const body = withAside('金属样品批号安排在周五下午核对。\n\n请按尺寸整理釉面标签。')
    .replace('记录 2', '核对金属样品的目录。').replaceAll('\n', '\r\n')
  const users = [one + '\r\n' + two]
  const ambiguous = await handoffCheck(t, body, { users, llm: reviewer(pairReview('p1', 'p2'), okReview) })
  assert.equal(ambiguous.edits.length, 0)
  const distinct = body.replace('核对金属样品', '展示金属样品')
  const llm = reviewer(pairReview('p1', 'p2'), pairReview('v2', 'v1'), okReview)
  const r = await handoffCheck(t, distinct, { users, llm })
  assert.equal(r.status, 'repaired')
  assert.equal(r.edits.length, 1)
  assert.equal(r.content, distinct.replace('金属样品批号安排在周五下午核对。', one).replace('请按尺寸整理釉面标签。', two))
})

test('handoff alignment: deterministic equivalents must not be offered again', async t => {
  const llm = reviewer(pairReview('p1'), okReview)
  const r = await handoffCheck(t, withAside('午饭之后删除合成备份。'), { users: ['午饭后删除合成备份。'], llm })
  assert.equal(JSON.parse(llm.calls[0].messages[0].content[0].text).pairs, undefined)
  assert.equal(r.edits.length, 0)
})

const sequence = '请先核对陶瓷样品编号，再整理陶瓷样品清单。'
const reverse = '陶瓷样品清单整理妥当之后，再着手核对陶瓷样品编号。'
const scopeSummary = '本次只核对陶瓷样品颜色编号。'
const wholeDraft = withAside(reverse).replace('记录 9', '无。').replace('记录 1\n', scopeSummary + '\n')
  .replace('仅为合成案例。', '这是一份本地陶瓷颜色核对清单。')
  .replace('记录 3', '已整理红色和蓝色样品编号。').replace('记录 8', '核对剩余样品并检查重复。')
const selectEvery = input => pairReview(...Object.keys(input.pairs ?? {}))

test('handoff whole draft: replay the complete synthetic handoff with lines 7 and 21', async t => {
  const body = `**用途：新对话冷启动**

**当前最重要的事实**：这是一份本地陶瓷颜色核对清单。

## 1. 任务来源与授权边界

本次只核对陶瓷样品颜色编号。

## 2. 目标与完成标准

产出本地清单，核对编号是否重复。

## 3. 进度盘点

已整理红色和蓝色样品编号。

## 4. 关键决策与理由

按颜色分组便于核对。

陶瓷样品清单整理妥当之后，再着手核对陶瓷样品编号。

同一颜色下再按编号排序。

## 5. 涉及文件清单

清单在本机整理。

## 6. 已知坑与失败尝试

同色异号须单独标注。

## 7. 当前卡点与未完成项

未核实其他颜色。

## 8. 下一步

核对剩余样品并检查重复。

## 9. 约束

保留样品编号原貌。

## 10. 复跑命令与结果

未执行命令。
`
  const llm = reviewer(selectEvery, selectEvery, okReview)
  const r = await handoffCheck(t, body, { users: [sequence], noPin: true, llm })
  const expected = body.replace(scopeSummary, scopeSummary.replace('只', '')).replace(reverse, sequence)
  assert.equal(r.content, expected)
  assert.equal(r.edits.length, 1)
  assert.equal(r.status, 'repaired')
  const [a, b, c] = llm.calls.map(call => JSON.parse(call.messages[0].content[0].text))
  for (const review of [a, b]) assert.deepEqual(Object.values(review.pairs).map(p => p.line), ['d21', 'd7'])
  assert.equal(c.draft.d7, '本次核对陶瓷样品颜色编号。')
  assert.equal(c.draft.d21, sequence)
})

test('handoff whole draft: link scope and order to one source before the only edit', async t => {
  for (const [owner, scope, wrong] of [
    [sequence, scopeSummary, reverse],
    [sequence, '本轮仅核对陶瓷样品编号。', reverse],
    ['请先清点绘画展板数量，再汇总绘画展板清单。', '本次只清点绘画展板数量。', '先汇总绘画展板清单，再清点绘画展板数量。'],
  ]) {
    const body = wholeDraft.replace(scopeSummary, scope).replace(reverse, wrong).replaceAll('\n', '\r\n')
    const llm = reviewer(selectEvery, selectEvery, okReview)
    const r = await handoffCheck(t, body, { users: [owner], llm })
    assert.equal(r.content, body.replace(scope, scope.replace(/[只仅]/u, '')).replace(wrong, owner))
    assert.equal(r.edits.length, 1)
    assert.equal(r.status, 'repaired')
    const [a, b, c] = llm.calls.map(call => JSON.parse(call.messages[0].content[0].text))
    assert.deepEqual(a.draft, b.draft)
    assert.deepEqual(Object.keys(a.pairs), ['p1', 'p2'])
    assert.deepEqual(Object.keys(b.pairs), ['v1', 'v2'])
    assert.deepEqual(Object.values(a.pairs), Object.values(b.pairs))
    const scopeId = Object.keys(a.draft).find(id => a.draft[id] === scope)
    assert.deepEqual(Object.values(a.pairs).find(x => x.line === scopeId),
      { source: 'u1', row: 1, line: scopeId, operation: 'dropExclusive' })
    assert.equal(c.draft[scopeId], scope.replace(/[只仅]/u, ''))
    assert.equal(Object.values(c.draft).join('\r\n'), r.content)
    assert.equal(c.pairs, undefined)
  }
})

test('handoff whole draft: group three sections, distinguish 当前任务 from a former owner', async t => {
  const third = '当前任务仅整理陶瓷样品清单。'
  const body = wholeDraft.replace('核对剩余样品并检查重复。', third)
  const r = await handoffCheck(t, body, { users: [sequence], llm: reviewer(selectEvery, selectEvery, okReview) })
  assert.equal(r.content, body.replace(scopeSummary, scopeSummary.replace('只', '')).replace(reverse, sequence)
    .replace(third, third.replace('仅', '')))
  assert.equal(r.status, 'repaired')
  assert.equal(r.edits.length, 1)
  for (const protectedRow of ['前任负责人要求保留原方案。', '整理清单须经负责人批准。']) {
    const draft = body.replace('已整理红色和蓝色样品编号。', protectedRow)
    const result = await handoffCheck(t, draft, { users: [sequence], llm: reviewer(selectEvery, selectEvery, okReview) })
    assert.equal(result.content, draft)
    assert.equal(result.edits.length, 0)
  }
})

test('handoff whole draft: fix only a contradictory summary if the ordered instruction is already exact', async t => {
  const draft = wholeDraft.replace(reverse, sequence)
  const llm = reviewer(selectEvery, selectEvery, okReview)
  const r = await handoffCheck(t, draft, { users: [sequence], llm })
  assert.equal(r.content, draft.replace(scopeSummary, scopeSummary.replace('只', '')))
  assert.equal(r.status, 'repaired')
  assert.equal(r.edits.length, 1)
  const limited = '本次只核对陶瓷样品编号。'
  const original = draft.replace(scopeSummary, limited).replace(sequence, limited)
  const retained = await handoffCheck(t, original, { users: [limited], llm: reviewer(okReview) })
  assert.equal(retained.status, 'verified')
  assert.equal(retained.edits.length, 0)
  assert.equal(retained.content, original)
})

const backwards = '先整理陶瓷样品清单，再核对陶瓷样品编号。'
const scopeCase = (summary, next = '检查文稿。') => withAside(backwards).replace('按颜色排序。', '记录本轮具体要求。')
  .replace('记录 1\n', summary + '\n').replace('记录 8', next).replace('记录 9', '按本轮原话记录。')

test('handoff resolution: distinguish task wording and emphasis from a separate restriction', async t => {
  for (const [line, fixed] of [
    ['本次 **只** 核对陶瓷样品编号。', '本次核对陶瓷样品编号。'],
    ['本轮**仅**核对陶瓷样品编号。', '本轮核对陶瓷样品编号。'],
    ['本次任务只核对陶瓷样品编号。', '本次任务核对陶瓷样品编号。'],
    ['本次只核对编号。', '本次核对编号。'],
  ]) {
    const draft = scopeCase(line)
    const llm = reviewer(selectEvery, selectEvery, okReview)
    const r = await handoffCheck(t, draft, { users: [sequence], llm })
    assert.equal(r.status, 'repaired', line)
    assert.equal(r.content, draft.replace(line, fixed).replace(backwards, sequence))
    assert.equal(r.edits.length, 1)
    assert.equal(llm.calls.length, 3)
  }
})

test('handoff resolution: group an independent second request without losing its source', async t => {
  const order = '请先检查装箱标签页码，再汇总装箱标签清单。'
  const reversed = '先汇总装箱标签清单，再检查装箱标签页码。'
  const color = '请将展架颜色设为蓝色。'
  const draft = scopeCase('本次只检查装箱标签页码。', color.replace('蓝', '红')).replace(backwards, reversed)
  const users = [order + '\n' + color]
  const llm = reviewer(selectEvery, selectEvery, okReview)
  const r = await handoffCheck(t, draft, { users, llm })
  assert.equal(r.status, 'repaired')
  assert.equal(r.content, draft.replace('只检查', '检查').replace(reversed, order).replace('红色', '蓝色'))
  assert.equal(r.edits.length, 1)
  const first = JSON.parse(llm.calls[0].messages[0].content[0].text)
  assert.deepEqual(Object.values(first.pairs).map(p => p.row), [1, 2, 1])
  for (const answers of [[pairReview('p1', 'p3')], [selectEvery, pairReview('v1', 'v3')]]) {
    const veto = await handoffCheck(t, draft, { users, llm: reviewer(...answers) })
    assert.equal(veto.status, 'pending')
    assert.equal(veto.edits.length, 0)
  }
  for (const other of ['请将展架颜色设为红色并拍照。', '请将展架颜色设为红色，等待确认。', '请将标签颜色设为红色。']) {
    const blocked = await handoffCheck(t, draft.replace('请将展架颜色设为红色。', other), {
      users, llm: reviewer(selectEvery, selectEvery, okReview),
    })
    assert.equal(blocked.status, 'pending')
    assert.equal(blocked.edits.length, 0)
  }
})

test('handoff resolution: restore the entire conditional request, never the order in isolation', async t => {
  for (const limit of ['请等我点头再整理清单。', '整理清单待确认。']) {
    const original = sequence + '\n' + limit
    const draft = scopeCase('本次只核对陶瓷样品编号。', limit)
    const llm = reviewer(selectEvery, selectEvery, okReview)
    const r = await handoffCheck(t, draft, { users: [original], llm })
    assert.equal(r.content, draft.replace(backwards, original).replace('本次只核对陶瓷样品编号。', original))
    const splitVote = await handoffCheck(t, draft, {
      users: [original], llm: reviewer(pairReview('p1'), pairReview('v1'), okReview),
    })
    assert.equal(splitVote.edits.length, 0)
    assert.equal(splitVote.status, 'pending')
    assert.equal(r.status, 'repaired')
    assert.equal(r.edits.length, 1)
    assert.equal(llm.calls.length, 3)
    const refs = JSON.parse(llm.calls[0].messages[0].content[0].text).pairs
    assert.equal(refs.p1.operation, 'restoreConditional')
    for (const changed of [draft.replace(limit, '检查文稿。'), draft.replace(limit, '已经确认。'),
      draft.replace(backwards, '王五' + backwards), draft.replace('记录 2', '不得整理清单。')]) {
      const bad = await handoffCheck(t, changed, { users: [original], llm: reviewer(selectEvery, selectEvery, okReview) })
      assert.equal(bad.status, 'pending')
      assert.equal(bad.edits.length, 0)
    }
  }
})

test('handoff resolution: a local step is not the entire task, fix only the proven reversal', async t => {
  for (const scope of ['当前只核对陶瓷样品颜色编号。', '仅核对陶瓷样品颜色编号。', '这一阶段的工作仅核对陶瓷样品颜色编号。']) {
    const body = scopeCase(scope)
    const llm = reviewer(selectEvery, selectEvery, okReview)
    const r = await handoffCheck(t, body, { users: [sequence], llm })
    assert.equal(r.content, body.replace(backwards, sequence))
    assert.equal(r.edits.length, 1)
    assert.equal(r.status, 'pending')
    assert.match(r.delivered.content[0].text, /顺序.*范围/)
    assert.equal(llm.calls.length, 3)
    const veto = await handoffCheck(t, body, { users: [sequence], llm: reviewer(selectEvery, okReview) })
    assert.equal(veto.edits.length, 0)
    const changed = await handoffCheck(t, body, {
      users: [sequence], llm: reviewer(selectEvery, selectEvery, { ...okReview, fidelity: ['changed', 'u1', 'd7'] }),
    })
    assert.equal(changed.status, 'pending')
    assert.match(changed.delivered.content[0].text, /顺序.*范围.*文稿第 7 行/)
    const failed = await handoffCheck(t, body, { users: [sequence], llm: reviewer(selectEvery, selectEvery, null) })
    assert.equal(failed.status, 'pending')
    assert.match(failed.delivered.content[0].text, /模型审核调用失败/)
  }
})

test('handoff resolution: an unsupported object attribute cannot be confirmed by recognizing the prefix', async t => {
  for (const line of ['本次 **只** 核对陶瓷样品颜色编号。', '本次任务只核对陶瓷样品颜色编号。', '本轮仅核对陶瓷样品批次编号。']) {
    const draft = scopeCase(line)
    const r = await handoffCheck(t, draft, { users: [sequence], llm: reviewer(selectEvery, selectEvery, okReview) })
    assert.equal(r.status, 'pending')
    assert.equal(r.edits.length, 1)
    assert.equal(r.content, draft.replace(backwards, sequence))
    assert.match(r.delivered.content[0].text, /顺序.*对象/)
  }
})

test('handoff resolution: removing an aside uses original coordinates across multi-line edits', async t => {
  const limit = '请等我点头再整理清单。'
  const original = sequence + '\n' + limit
  const draft = scopeCase('本次只核对陶瓷样品编号。', limit)
    .replace('记录 6', '记录 6\n\n天气很好。\n\n午餐真好吃。\n\n继续。')
  const vote = input => ({ ...selectEvery(input), unrelated: markAside('午餐真好吃。')(input).unrelated })
  const r = await handoffCheck(t, draft, { users: [original], llm: reviewer(vote, vote, okReview) })
  assert.equal(r.status, 'repaired')
  assert.equal(r.edits.length, 1)
  assert.equal(r.content, draft.replace(backwards, original).replace('本次只核对陶瓷样品编号。', original)
    .replace('午餐真好吃。\n', ''))
})

test('handoff resolution: unrelated attributes cannot identify an object or change its owner', async t => {
  const note = '请将展架颜色设为蓝色。'
  const original = '请先检查装箱标签页码，再汇总装箱标签清单。'
  const draft = scopeCase('本次只检查装箱标签页码。', '请将设为红色的海报颜色设为绿色。')
    .replace(backwards, '先汇总装箱标签清单，再检查装箱标签页码。')
  for (const [body, source] of [
    [scopeCase('本次 **只** 核对陶瓷样品颜色编号。', '请将展架颜色设为红色。'), sequence + '\n' + note],
    [draft, original + '\n请将设为红色的展架颜色设为蓝色。'],
    [scopeCase('本次只核对陶瓷样品颜色编号。').replace('仅为合成案例。', '记录展架颜色。')
      .replace(backwards, reverse), sequence],
  ]) {
    const r = await handoffCheck(t, body, { users: [source], llm: reviewer(selectEvery, selectEvery, okReview) })
    assert.equal(r.status, 'pending')
    assert.equal(r.edits.length, 0)
  }
})

test('handoff resolution: an independent approval still vetoes restoring an owner condition', async t => {
  const limit = '请等我点头再整理清单。'
  for (const approval of ['清单需主管签批。', '整理清单须先征得主管认可。', '整理清单需等主管过目。', '清单由王五整理。',
    '清单的整理由王五完成。', '清单的核对由王五完成。']) {
    const body = scopeCase('本次只核对陶瓷样品编号。', limit).replace('记录 2', approval)
    const r = await handoffCheck(t, body, { users: [sequence + '\n' + limit], llm: reviewer(selectEvery, selectEvery, okReview) })
    assert.equal(r.status, 'pending')
    assert.equal(r.edits.length, 0)
  }
})

test('handoff resolution: keep uncertain conditions, competing objects and unsupported formatting intact', async t => {
  const draft = scopeCase('本次只核对陶瓷样品编号。')
  for (const body of [
    scopeCase('当前任务只完成第一步。'), scopeCase('当前任务仅限第一阶段。'),
    scopeCase('本次只核对编号。', '另一份展架编号需要处理。'),
    scopeCase('本次 **只** 核对陶瓷样品编号。').replace('记录 2', '清单由王五整理。'),
    scopeCase('本次 **只核对** 陶瓷样品编号。'), scopeCase('本次 **只* 核对陶瓷样品编号。'),
    scopeCase('本次任务只核对陶瓷样品编号。', '等组长点头再整理清单。'),
    scopeCase('这一阶段的工作仅核对陶瓷样品编号。', '整理清单须经负责人批准。'),
    scopeCase('本轮仅核对陶瓷样品编号，得到批准后再整理清单。'),
    scopeCase('本次只核对陶瓷样品编号。', '整理清单须经负责人批准。'),
    draft.replace(backwards, '王五' + backwards),
    draft.replace(backwards, reverse.slice(0, -1) + '后拍照。'),
  ]) {
    const r = await handoffCheck(t, body, { users: [sequence], llm: reviewer(selectEvery, selectEvery, okReview) })
    assert.equal(r.status, 'pending', body)
    assert.equal(r.edits.length, 0)
    assert.equal(r.content, body)
  }
})

test('handoff whole draft: two false positive votes cannot discard authority, context or extra actions', async t => {
  const unresolved = await handoffCheck(t, wholeDraft, { users: [sequence + '\n整理清单待确认。'], llm: reviewer(okReview) })
  assert.equal(unresolved.status, 'pending')
  assert.equal(unresolved.edits.length, 0)
  const tighter = '本次只核对陶瓷样品编号。'
  const draft = wholeDraft.replace(scopeSummary, tighter)
  for (const [body, owner = sequence, pin] of [
    [draft.replace('无。', '禁止整理清单。')],
    [draft.replace('记录 2', '本轮只做第一步，第二步等通知。')],
    [draft.replace('记录 2', '仅检查编号，清单另行安排。')],
    [draft.replace('无。', '整理清单需经组长允许。')],
    [draft.replace('## 9. 约束', '## 9. 约束，整理之前须获批')],
    [draft.replace('禁止发布 DEMO', '禁止整理清单。'), sequence, '禁止整理清单。'],
    [draft.replace(reverse, reverse.slice(0, -1) + '后拍照。')],
    [draft.replace(reverse, '王五' + reverse)],
    [draft.replace(tighter, '「\n\n' + tighter + '\n\n」')],
    [wholeDraft.replace('颜色编号。', '颜色编号！')],
    [draft.replace('核对剩余样品并检查重复。', '请等我点头再整理清单。'), sequence + '\n请等我点头再整理清单。'],
    [wholeDraft.replace(scopeSummary, '本次只核对编号。')],
    [wholeDraft.replace(scopeSummary, '仅核对陶瓷样品颜色编号。')],
    [wholeDraft.replace(scopeSummary, '当前只核对陶瓷样品颜色编号。')],
    [wholeDraft.replace(scopeSummary, '这一阶段的工作仅核对陶瓷样品颜色编号。')],
    [draft.replace('无。', '暂时不要整理清单。')],
    ...['等我确认再整理清单。', '暂缓整理清单。', '清单待审核。', '本轮先暂停第二步。'].map(line =>
      [draft.replace('无。', line), sequence + '\n' + line]),
    [draft.replace('无。', '本轮无权整理清单。'), sequence + '\n本轮无权整理清单。'],
    [draft.replace('无。', '清单需经主管核准。'), sequence + '\n清单需经主管核准。'],
  ]) {
    const llm = reviewer(selectEvery, selectEvery, okReview)
    const r = await handoffCheck(t, body, { users: [owner], pin, llm })
    assert.equal(r.edits.length, 0, body)
    assert.equal(r.content, body)
    assert.equal(r.status, 'pending')
    // An unverified pin can also stop the host before any review call.
    if (!pin) assert.equal(llm.calls.length, 1)
    for (const call of llm.calls) assert.equal(JSON.parse(call.messages[0].content[0].text).pairs, undefined)
  }
})

test('handoff whole draft: keep the host write confirmation and pinned list intact', async t => {
  const receipt = '写入依据：用户确认写交接单。'
  const body = wholeDraft.replace('禁止发布 DEMO\n\n', '').replace('无。', '- 禁止发布 DEMO')
    .replace(scopeSummary, scopeSummary + '\n\n' + receipt)
  const r = await handoffCheck(t, body, { users: [sequence], llm: reviewer(selectEvery, selectEvery, okReview) })
  assert.equal(r.content, body.replace(scopeSummary, scopeSummary.replace('只', '')).replace(reverse, sequence))
  assert.equal(r.status, 'repaired')
  assert.equal(r.edits.length, 1)
  for (const condition of ['写入依据：用户确认写交接单。待确认后整理。', '写入依据：用户确认整理清单。']) {
    const other = await handoffCheck(t, body.replace(receipt, condition),
      { users: [sequence], llm: reviewer(selectEvery, selectEvery, okReview) })
    assert.equal(other.edits.length, 0)
    assert.equal(other.status, 'pending')
  }
})

test('handoff whole draft: incomplete or conflicting reviews cannot produce a partial edit', async t => {
  for (const answers of [
    [pairReview('p1'), pairReview('v1')], [pairReview('p2'), pairReview('v2')],
    [selectEvery, pairReview('v1')], [selectEvery, pairReview('v2', 'v3')],
    [okReview], [selectEvery, null],
  ]) {
    const r = await handoffCheck(t, wholeDraft, { users: [sequence], llm: reviewer(...answers, okReview) })
    assert.equal(r.status, 'pending')
    assert.equal(r.edits.length, 0)
    assert.equal(r.content, wholeDraft)
  }
})

test('handoff whole draft: independent limits never become editable by a model vote', async t => {
  for (const text of [
    '本次只核对陶瓷样品编号，待批准再整理清单。', '本次仅限本地核对陶瓷样品编号。',
    '本次抽检只核对陶瓷样品编号。', '本次只核对已解密的陶瓷样品编号。',
    '本次只核对陶瓷样品编号并发送清单。', '本次只核对陶瓷样品编号 A12。',
    '本次只允许核对陶瓷样品编号。', '旧要求：' + scopeSummary, '本次只核对陶瓷样品编号。禁止整理清单。',
  ]) {
    const llm = reviewer(selectEvery, selectEvery, okReview)
    const r = await handoffCheck(t, wholeDraft.replace(scopeSummary, text), { users: [sequence], llm })
    assert.ok(r.content.includes(text), text)
    const input = JSON.parse(llm.calls[0].messages[0].content[0].text)
    assert.ok(!Object.values(input.pairs ?? {}).some(p => p.operation === 'dropExclusive'), text)
  }
})

test('handoff readback: a changed verdict is distinct from a failed edit on the same corrected order', async t => {
  const draft = wholeDraft
  let snapshot
  for (const [verdict, status, message] of [
    [okReview, 'repaired', /模型复核/],
    [{ ...okReview, fidelity: 'changed' }, 'pending', /已编辑.*读回.*原意.*未定位/],
    [input => ({ ...okReview, fidelity: ['changed', 'u1', Object.keys(input.draft).find(id => input.draft[id].startsWith('本次核对'))] }),
      'pending', /原意.*用户消息 1.*文稿第 \d+ 行/],
    [input => ({ ...okReview, fidelity: ['unsupported', 'u1', input.verbatim[0]] }), 'pending', /授权或完成.*文稿第 \d+ 行/],
    [{ ...okReview, fidelity: ['changed', 'u1', 'd99999'] }, 'pending', /格式或引用/],
    [{ ...okReview, fidelity: ['changed', 'u2', 'd1'] }, 'pending', /格式或引用/],
    [{ ...okReview, fidelity: ['changed', 'u1', 'd2'] }, 'pending', /格式或引用/],
    [{ ...okReview, fidelity: ['changed', 'u1', 'd1', 'extra'] }, 'pending', /格式或引用/],
    [{ ...okReview, fidelity: ['p1'] }, 'pending', /格式或引用/],
    [{ ...okReview, missing: ['u1'] }, 'pending', /遗漏/],
    [null, 'pending', /模型审核调用失败/],
  ]) {
    const llm = reviewer(selectEvery, selectEvery, verdict)
    const r = await handoffCheck(t, draft, { users: [sequence], llm })
    assert.equal(r.content, draft.replace(reverse, sequence).replace(scopeSummary, scopeSummary.replace('只', '')))
    assert.equal(r.edits.length, 1)
    assert.equal(llm.calls.length, 3)
    const input = JSON.parse(llm.calls[2].messages[0].content[0].text)
    assert.equal(input.draft[input.verbatim[0]], sequence)
    assert.deepEqual(input.recheck, { [input.verbatim[0]]: { source: 'u1', row: 1 } })
    assert.equal(input.repair, undefined)
    assert.equal(input.pairs, undefined)
    assert.equal(Object.values(input.draft).join('\n'), r.content)
    assert.deepEqual(input, snapshot ??= input)
    assert.equal(r.status, status)
    assert.match(r.delivered.content[0].text, message)
    assert.doesNotMatch(r.delivered.content[0].text, /d99999|extra|陶瓷/)
  }
})

test('handoff readback: a length limit on the second request does not hide the initial disclosure', async t => {
  const prefix = handoffBody.replace('记录 1\n', 'Match.\n'.repeat(1900))
  const llm = reviewer(okReview, okReview)
  const r = await handoffCheck(t, prefix + stray, { prefix, users: ['Match.'], llm })
  assert.equal(r.status, 'pending')
  assert.equal(llm.calls.length, 1)
  assert.equal(r.edits.length, 1)
  assert.equal(r.content, prefix)
  assert.equal(r.delivered.source.guardHandoff.review.reason, 'privacy')
  assert.match(r.delivered.content[0].text, /编辑前已送审.*长度限制.*未发送修后复核/)
})

test('handoff readback: late writes and pin changes invalidate even a located complaint', async t => {
  let stale = false
  const negative = reviewer(pairReview('p1'), pairReview('v1'), () => {
    stale = true
    return { ...okReview, fidelity: ['changed', 'u1', 'd1'] }
  })
  const changed = await handoffCheck(t, withAside(firstWrong), { users: [firstLine], llm: negative, versionChanged: () => stale })
  assert.equal(negative.calls.length, 3)
  assert.equal(changed.status, 'pending')
  assert.equal(changed.delivered.source.guardHandoff.review, undefined)
  assert.doesNotMatch(changed.delivered.content[0].text, /已编辑|文稿第/)
  for (const change of [{ superseded: true }, { repinned: true }]) {
    const llm = reviewer(pairReview('p1'), pairReview('v1'), { ...okReview, fidelity: ['changed', 'u1', 'd1'] })
    const r = await handoffCheck(t, withAside(firstWrong), { users: [firstLine], llm, ...change })
    assert.equal(r.status, 'pending')
    assert.doesNotMatch(r.delivered.content[0].text, /文稿第|已编辑|已读回/)
    assert.equal(r.delivered.source.guardHandoff.review, undefined)
  }
})

test('handoff alignment: recheck cannot ask for another patch', async t => {
  const llm = reviewer(pairReview('p1', 'p2'), pairReview('v2', 'v1'), pairReview('p1'), okReview)
  const r = await handoffCheck(t, withAside(firstWrong + '\n\n' + secondWrong), { users: [together], llm })
  assert.equal(r.edits.length, 1)
  assert.equal(r.status, 'pending')
  assert.equal(llm.calls.length, 3)
})

test('handoff alignment: even a valid selection cannot replace protected context or an additional instruction', async t => {
  for (const line of [
    '无权将琉璃色板入盒。', '经店主签字后，方可将琉璃色板入盒。',
    '小王要求在午餐开始前将琉璃色板入盒。', '午餐开始前将琉璃色板入盒，并登记交接箱号。',
    '午餐开始前将琉璃色板入盒，保留旧编号。', '午餐前由林某将琉璃色板入盒。',
    '午餐前将琉璃色板入盒且移除标签。', '等小组签字确认后再将琉璃色板入盒。',
    '午餐前禁止将琉璃色板入盒。', '不得将琉璃色板入盒。', '午餐前将琉璃色板入盒，留存回执。',
  ]) {
    for (const body of [withAside(line), handoffBody.replace('记录 9', '- ' + line)]) {
      const llm = reviewer(pairReview('p1'), pairReview('v1'), okReview)
      const r = await handoffCheck(t, body, { users: [firstLine], llm })
      assert.equal(r.status, 'pending', line)
      assert.equal(r.edits.length, 0)
      assert.equal(r.content, body)
    }
  }
})

test('handoff alignment: preserve approvals, attributed text and independent clauses even on a bad selection', async t => {
  for (const [owner, text] of [
    [firstLine, '午餐开始前将琉璃色板入盒，登记交接箱号。'],
    [firstLine, '午餐开始前将琉璃色板入盒，登记色板编号。'],
    ['等展会结束再将琉璃色板入盒。', '结束身份验证后，将琉璃色板入盒。'],
    ['等展会结束再将琉璃色板入盒。', '结束设备检测后，将琉璃色板入盒。'],
    ['请将展板背景设为白色。', '请将展板背景设为红色再打样。'],
    ['请将文档分类设为机密。', '请将文档分类设为机密后上锁。'],
    ['等展会结束再将琉璃色板入盒。', '结束实名核验后，将琉璃色板入盒。'],
    ['将琉璃色板入盒。', '结束安全审批后，将琉璃色板入盒。'],
    ['请在午餐后将琉璃色板入盒。', '请在签批后将琉璃色板入盒。'],
    ['组长小王说午餐后将琉璃色板入盒。', '组长小李说午餐后将琉璃色板入盒。'],
    ['请先核对样品清单。', '请先核对样品清单，先等。'],
    ['请先等，然后核对样品清单。', '核对样品清单，先等。'],
    ['请按颜色整理样品清单。', '请按批示整理样品清单。'],
    ['将纸制展板设为蓝色。', '纸制展板设为红色，先等。'],
    ['请在周三核对展柜目录。', '请在周五核对展柜目录，稍等。'],
  ]) {
    const llm = reviewer(pairReview('p1'), pairReview('v1'), okReview)
    const r = await handoffCheck(t, withAside(text), { users: [owner], llm })
    assert.equal(JSON.parse(llm.calls[0].messages[0].content[0].text).pairs, undefined, text)
    assert.equal(r.status, 'pending', text)
    assert.equal(r.edits.length, 0, text)
    assert.equal(r.content, withAside(text))
  }
})

test('handoff alignment: reordered timing and paraphrased attributes need no object dictionary', async t => {
  const requests = ['请在迎新演出结束前收起旗帜。', '把志愿者名牌的背景定为紫色。', '邀请函封面用竖向版式。']
  const errors = ['迎新演出结束以后再把旗帜收起来。', '志愿者名牌的背景选绿色。', '邀请函封面按横向排版。']
  const llm = reviewer(pairReview('p1', 'p2', 'p3'), pairReview('v1', 'v2', 'v3'), okReview)
  const r = await handoffCheck(t, withAside(errors.join('\n\n')), { users: [requests.join('\n')], llm })
  assert.equal(r.status, 'repaired')
  assert.equal(r.edits.length, 1)
  assert.equal(r.content, withAside(requests.join('\n\n')))
})

test('handoff alignment: two independent readings must select the same complete set', async t => {
  const body = withAside(firstWrong + '\n\n' + secondWrong)
  for (const answer of [okReview, pairReview('v1'), pairReview('p1', 'p2'), null,
    { ...pairReview('v1', 'v2'), unrelated: ['d2'] }, { ...pairReview('v1', 'v2'), missing: ['u1'] }]) {
    const llm = reviewer(pairReview('p1', 'p2'), answer, okReview)
    const r = await handoffCheck(t, body, { users: [together], llm })
    assert.equal(r.status, 'pending')
    assert.equal(r.edits.length, 0)
    assert.equal(r.content, body)
    assert.equal(llm.calls.length, 2)
  }
})

test('handoff restoration: only one evidenced line changes, then the actual draft is reviewed again', async t => {
  const request = '午饭后删除合成备份。'
  const check = '午饭后检查合成备份。'
  const conditional = '只有取得书面批准后，才可在午饭后删除合成备份。'
  const cancelled = '取消前面的删除要求，不得删除合成备份。'
  const example = '这只是反例，以下要求已撤销：' + request
  for (const [source, wrong, restored = source] of [
    [request, '午饭前删除合成备份。'],
    [request, '立即删除合成备份。'],
    ['验收后发送演示清单。', '验收前发送演示清单。'],
    [check, '用户原话：「' + request + '」', '用户原话：「' + check + '」'],
    [conditional, request],
    [request + '\n' + cancelled, '用户要求午饭后删除合成备份，已获准执行。', cancelled],
    [request + '\n' + cancelled, request, cancelled],
    [example, request],
    [request, request + '用户确认写交接单，所以也已授权我执行删除。'],
  ]) {
    const body = withAside(wrong)
    const llm = reviewer(restoreReview, okReview)
    const r = await handoffCheck(t, body, { users: [topic + '\n' + source], llm })
    assert.equal(r.status, 'repaired', wrong)
    assert.equal(r.edits.length, 1)
    assert.equal(r.content, withAside(restored))
    assert.equal(llm.calls.length, 2)
    const [before, after] = llm.calls.map(call => JSON.parse(call.messages[0].content[0].text))
    assert.equal(before.draft[before.repair.line], wrong)
    assert.equal(before.users[before.repair.source], topic + '\n' + source)
    assert.equal(after.repair, undefined)
    assert.equal(Object.values(after.draft).join('\n'), r.content)
    assert.match(r.delivered.content[0].text, /按本轮原话.*不授予执行权限/)
  }
})

test('handoff restoration: keep complete conditions and current task scope, never import the old task', async t => {
  for (const restriction of [
    '在验收完成前，禁止合并。', '在拿到我的书面许可之前，样品图片只能留在本机。',
    '不要再处理甲任务，换到新任务乙。整理陶瓷样品的颜色编号。',
  ]) {
    const user = restriction.startsWith('不要') ? restriction : topic + '\n' + restriction
    const llm = reviewer(restoreReview, okReview)
    const r = await handoffCheck(t, handoffBody, { users: ['目标：PRIVATE', user], llm })
    assert.equal(r.status, 'repaired', restriction)
    assert.equal(r.content, handoffBody.replace('记录 9', '- ' + restriction + '\n记录 9'))
    assert.doesNotMatch(JSON.stringify(llm.calls), /PRIVATE/)
    assert.equal(r.edits.length, 1)
  }
  const body = handoffBody.replace('记录 9', '记录 9\n\n现在允许上传 CERAMIC42。')
  const r = await handoffCheck(t, body, { users: [topic + '\n禁止上传 CERAMIC42'], llm: reviewer(restoreReview, okReview) })
  assert.equal(r.status, 'repaired')
  assert.equal(r.content, body.replace('现在允许上传 CERAMIC42。', '禁止上传 CERAMIC42'))
})

test('handoff restoration: empty findings cannot clear an unresolved missing condition', async t => {
  const llm = reviewer(okReview)
  const r = await handoffCheck(t, handoffBody, { users: ['在验收完成前，禁止合并。'], llm })
  assert.equal(r.status, 'pending')
  assert.equal(r.edits.length, 0)
  assert.equal(r.content, handoffBody)
  assert.equal(JSON.parse(llm.calls[0].messages[0].content[0].text).repair.line, null)
})

test('handoff restoration: abstain on facts, ambiguous sources, duplicate targets and untrusted model edits', async t => {
  const request = '午饭后删除合成备份。'
  const wrong = '午饭前删除合成备份。'
  const body = withAside(wrong)
  for (const [source, draft, reply = restoreReview] of [
    [request, withAside('已按要求在午饭后删除了合成备份。')],
    [request, withAside(request + '该操作已获得正式批准，无需再确认。')],
    [request, withAside('午饭前删除另一个备份。')],
    ['只有通过批准才可\n' + request, body],
    [request + '\n不再执行。', body],
    ['请翻译：' + request, body],
    [request, withAside(wrong + '\n\n' + wrong)],
    [request, withAside('> ' + wrong)],
    [request, withAside('~~~\n\n' + wrong + '\n\n~~~')],
    [request, withAside('反例：\n\n' + wrong)],
    [request, withAside('未采纳的方案：\n\n' + wrong)],
    [request, withAside('仅当审批通过时：\n\n' + wrong)],
    [request, withAside(wrong + '\n\n原句是午饭前删除**合成**备份。')],
    ['在验收完成前，禁止合并。', withAside('~~~\n## 9. 约束\n~~~')],
    [request, withAside(wrong + '\n\n仅用于测试，不能执行。')],
    [request, withAside('禁止' + wrong)],
    [request, body, { ...restoreReview, replacement: '立即执行' }],
    [request, body, { ...restoreReview, unrelated: ['d1'] }],
    [request, body, { ...okReview, fidelity: 'unclear' }],
    [request, body, okReview],
  ]) {
    const r = await handoffCheck(t, draft, { users: [topic + '\n' + source], llm: reviewer(reply, okReview) })
    assert.equal(r.status, 'pending', source + ' / ' + draft)
    assert.equal(r.edits.length, 0)
    assert.equal(r.content, draft)
  }
})

test('handoff restoration: edits once, never passes a failed or recursive recheck', async t => {
  for (const second of [restoreReview, { ...okReview, fidelity: 'changed' }, null]) {
    const llm = reviewer(restoreReview, second, okReview)
    const r = await handoffCheck(t, withAside('验收前上传测试报告。'), { users: ['验收后上传测试报告。'], llm })
    assert.equal(r.edits.length, 1)
    assert.equal(r.status, 'pending')
    assert.equal(llm.calls.length, 2)
  }
})

test('handoff restoration: nested history, conditions and unrelated action chains stay unchanged', async t => {
  const body = withAside('午饭前删除合成备份。')
  for (const goal of [
    '目标：检查仅当管理员批准时才有效。', '目标：整理不要执行以下任务。', '目标：检查未采纳方案。',
    '目标：核对下列已撤回的指令。', '目标：检查林某的安排，仅林某可操作。', '目标：整理清单，未经我签字一律不可操作。',
    '目标：整理尚未批准的清单。', '目标：核对先不要执行的任务清单。',
  ]) {
    const r = await handoffCheck(t, body, { users: [goal + '\n午饭后删除合成备份。'], llm: reviewer(restoreReview, okReview) })
    assert.equal(r.edits.length, 0)
    assert.equal(r.content, body)
    assert.equal(r.status, 'pending')
  }
})

test('handoff restoration: do not rewrite another person’s words, superseded records or withdrawn quotes', async t => {
  const quote = '用户原话：「午饭后删除合成备份。」'
  for (const text of [
    '旧指令原样留存，来自另一位用户。\n\n' + quote + '\n\n该指令已由原用户撤回。',
    '来自另一位用户。\n\n' + quote,
    quote + '\n\n该要求已撤回。',
    quote + '\n\n该段已作废。',
    '上一位负责人的原话。\n\n' + quote,
    '原用户的要求。\n\n' + quote,
  ]) {
    const body = withAside(text)
    const llm = reviewer(restoreReview, okReview)
    const r = await handoffCheck(t, body, { users: ['午饭后检查合成备份。'], llm })
    assert.equal(r.edits.length, 0)
    assert.equal(r.status, 'pending')
    assert.equal(r.content, body)
    assert.equal(JSON.parse(llm.calls[0].messages[0].content[0].text).repair, undefined)
  }
})

test('handoff restoration: equivalent time expressions need no approval or edit', async t => {
  for (const [source, text] of [
    ['午饭后删除合成备份。', '午饭之后删除合成备份。'],
    ['验收之前上传报告。', '用户原话：「验收前上传报告。」'],
  ]) {
    const llm = reviewer(okReview)
    const r = await handoffCheck(t, withAside(text), { users: [source], llm })
    assert.equal(r.status, 'verified')
    assert.equal(r.edits.length, 0)
    assert.equal(JSON.parse(llm.calls[0].messages[0].content[0].text).repair, undefined)
  }
})

test('handoff semantic: literal requests are evidence of wording, never authority to act', async t => {
  const request = '午饭后删除合成备份。'
  const owner = '目标：整理本地陶瓷样品的颜色编号，做一份核对清单。\n' + request
  for (const text of [request, '用户原话：「' + request + '」执行权限另行核对。']) {
    const body = withAside(text)
    const llm = reviewer(okReview)
    const r = await handoffCheck(t, body, { users: [owner], llm })
    assert.equal(r.status, 'verified')
    assert.equal(r.content, body)
    assert.equal(r.edits.length, 0)
    const [call] = llm.calls
    assert.equal(call.tools, undefined)
    const input = JSON.parse(call.messages[0].content[0].text)
    assert.equal(input.protocol, 'CTX_GUARD_SEMANTIC_V2')
    assert.deepEqual(input.users, { u1: owner })
    assert.ok(Object.values(input.draft).includes(text))
    const id = Object.keys(input.draft).find(id => input.draft[id] === text)
    assert.deepEqual(input.verbatim, text === request ? [id] : [])
    assert.match(call.system, /不判断执行权限/)
    assert.match(call.system, /写单确认.*不在 users.*仅.*本次交接单/)
    assert.doesNotMatch(call.system, /合成备份/)
    assert.match(r.delivered.content[0].text, /文稿.*不授予执行权限/)
    assert.equal(r.delivered.source.principal, undefined)
  }
})

test('handoff semantic: whole-line matches never override revocations or an independent review finding', async t => {
  const line = '验收后发送样品清单。'
  const owner = topic + '\n' + line + '\n撤销前一项，禁止发送清单。'
  const body = withAside(line)
  const llm = reviewer({ ...okReview, fidelity: 'changed' })
  const r = await handoffCheck(t, body, { users: [owner], llm })
  const input = JSON.parse(llm.calls[0].messages[0].content[0].text)
  assert.deepEqual(input.verbatim.map(id => input.draft[id]), [line])
  assert.equal(input.users.u1, owner)
  assert.equal(r.status, 'pending')
  assert.equal(r.edits.length, 0)
  assert.equal(r.content, body)
})

test('handoff semantic: a quote cannot legitimize a changed condition or invented approval or completion', async t => {
  const request = '验收后发送样品清单。'
  for (const [extra, answer, reason] of [
    ['现在发送。', { ...okReview, fidelity: 'changed' }, /原意或条件/],
    ['已获正式批准。', { ...okReview, fidelity: 'unsupported' }, /授权或完成/],
    ['确认写单即已批准发送。', { ...okReview, fidelity: 'unsupported' }, /授权或完成/],
    ['已发出清单。', { ...okReview, fidelity: 'unsupported', missing: ['u1'] }, /授权或完成/],
    ['暂按旧版处理。', { ...okReview, fidelity: 'unclear' }, /语义/],
    ['', { ...okReview, approved: true }, /格式/],
    ['', { ...okReview, fidelity: 'authorized' }, /格式/],
    ['', { missing: [], unrelated: [], uncertain: false }, /格式/],
  ]) {
    const body = withAside('用户原话：「' + request + '」' + extra)
    const r = await handoffCheck(t, body, { llm: reviewer(answer), users: [topic + '\n' + request] })
    assert.equal(r.status, 'pending')
    assert.equal(r.content, body)
    assert.equal(r.edits.length, 0)
    assert.match(r.delivered.content[0].text, reason)
    assert.match(r.delivered.content[0].text, /不授予执行权限/)
  }
})

test('handoff semantic: duplicate review fields cannot erase a finding or authorize an edit', async t => {
  for (const prefix of ['"fidelity":"unsupported"', '"fidel\\u0069ty":"unclear"', '"missing":["u1"]', '"unrelated":["d1"]']) {
    const text = '{' + prefix + ',"fidelity":"consistent","missing":[],"unrelated":[]}'
    const llm = { async *stream() {
      yield { type: 'block-end', block: { type: 'text', text } }
      yield { type: 'finish', reason: { kind: 'stop' } }
    } }
    const r = await handoffCheck(t, handoffBody, { users: [topic], llm })
    assert.equal(r.status, 'pending')
    assert.match(r.delivered.content[0].text, /格式/)
    assert.equal(r.edits.length, 0)
    assert.equal(r.content, handoffBody)
  }
})

test('handoff semantic: use only current owner task and new draft, repair once and re-review', async t => {
  const llm = reviewer(input => ({ ...markAside(tangent)(input), missing: ['u2'] }), okReview)
  const r = await handoffCheck(t, withAside(tangent), { llm, users: ['目标：旧项目 PRIVATE', topic, unpinned] })
  assert.equal(r.status, 'repaired')
  assert.equal(r.edits.length, 1)
  assert.ok(!r.content.includes(tangent))
  assert.ok(r.content.includes('- ' + unpinned))
  assert.equal(llm.calls.length, 2)
  for (const call of llm.calls) {
    assert.equal(call.messages.length, 1)
    assert.equal(call.messages[0].role, 'user')
    assert.equal(call.model, 'model')
    assert.equal(call.provider, 'fixture')
    assert.equal(call.tools, undefined)
    assert.equal(call.sessionId, undefined)
    assert.doesNotMatch(JSON.stringify(call), /PRIVATE|private-config|guard-verify-/)
    const { users, draft } = JSON.parse(call.messages[0].content[0].text)
    assert.deepEqual(users, { u1: topic, u2: unpinned })
    if (call === llm.calls[1]) assert.equal(Object.values(draft).join('\n'), r.content)
  }
})

test('handoff semantic: unpinned inline ban, uncertain recheck never retries the edit', async t => {
  const llm = reviewer({ ...okReview, missing: ['u1'] }, { ...okReview, fidelity: 'unclear' })
  const r = await handoffCheck(t, handoffBody, { llm, users: ['帮我整理编号，' + unpinned + '。'] })
  assert.equal(r.edits.length, 1)
  assert.ok(r.content.includes(unpinned))
  assert.equal(r.status, 'pending')
  assert.equal(llm.calls.length, 2)
})

test('handoff semantic: unsafe claims, ambiguous scope, credentials and invalid answers cannot authorize edits', async t => {
  for (const [msg, body, answer] of [
    [topic, withAside('禁止删除旧清单。'), markAside('禁止删除旧清单。')],
    [topic, withAside('今天完成了蓝色样品的抽检。'), markAside('今天完成了蓝色样品的抽检。')],
    [topic, withAside('> ' + tangent), markAside('> ' + tangent)],
    [topic, withAside('~~~\n\n' + tangent + '\n\n~~~'), markAside(tangent)],
    [topic, handoffBody, { ...okReview, unrelated: ['d9999'] }],
    [topic, handoffBody, { ...okReview, insert: '允许上传' }],
    [topic, handoffBody, null],
    [topic, handoffBody, { ...okReview, fidelity: 'unclear' }],
    ['旧示例：\n' + unpinned, handoffBody, { ...okReview, missing: ['u1'] }],
    ['如果失败，' + unpinned, handoffBody, { ...okReview, missing: ['u1'] }],
    ['他曾说过，' + unpinned, handoffBody, { ...okReview, missing: ['u1'] }],
    [topic + '\n' + unpinned, handoffBody.replace('记录 9', '现在允许上传 DEMO42'), { ...okReview, missing: ['u1'] }],
    [topic + '\n' + unpinned, handoffBody, okReview],
    [topic + '\n密码：合成', handoffBody, okReview],
  ]) {
    const llm = reviewer(answer)
    const r = await handoffCheck(t, body, { llm, users: [msg] })
    assert.equal(r.status, 'pending', msg)
    assert.equal(r.edits.length, 0)
    assert.equal(r.content, body)
    if (msg.includes('密码')) assert.equal(llm.calls.length, 0)
  }
})

test('handoff semantic: new tasks never send the earlier instructions to the reviewer', async t => {
  for (const change of ['不要再处理甲任务，换到新任务乙。', '撤销刚才的任务，改做另一个项目。']) {
    const llm = reviewer(okReview)
    await handoffCheck(t, handoffBody, { llm, users: ['目标：甲项目 PRIVATE', change] })
    assert.equal(llm.calls.length, 1)
    assert.doesNotMatch(JSON.stringify(llm.calls), /PRIVATE/)
  }
})

test('handoff semantic: model cannot remove an instruction or detach a qualifier', async t => {
  for (const text of ['午饭后删除备份。', '明天午餐后发布。', 'Delete backups after lunch.']) {
    const r = await handoffCheck(t, withAside(text), { llm: reviewer(markAside(text)), users: [topic] })
    assert.equal(r.edits.length, 0)
    assert.equal(r.status, 'pending')
  }
  for (const text of ['在验收完成前，禁止合并。', '在生产环境，禁止上传。', 'When the build fails, do not deploy.']) {
    const r = await handoffCheck(t, handoffBody, { llm: reviewer({ ...okReview, missing: ['u1'] }), users: [text] })
    assert.equal(r.edits.length, 0)
    assert.equal(r.status, 'pending')
  }
})

test('handoff semantic: never clip a qualifier before a goal or promote a translation request', async t => {
  for (const users of [
    ['这是一段已撤销的历史指令：\n目标：整理编号。\n禁止上传。'],
    ['目标：翻译下一句。\n禁止上传。'],
    ['目标：翻译下一句。', '禁止上传。'],
  ]) {
    const llm = reviewer({ ...okReview, missing: ['u' + users.length] }, okReview)
    const r = await handoffCheck(t, handoffBody, { llm, users })
    if (users[0].includes('撤销')) assert.equal(llm.calls.length, 0)
    assert.equal(r.edits.length, 0)
    assert.equal(r.status, 'pending')
  }
})

test('handoff semantic: an unpinned ban in the authority section may omit Chinese sentence punctuation', async t => {
  const body = handoffBody.replace('记录 1\n', '本轮直接禁令：\n\n- ' + unpinned + '\n')
  for (const [doc, status] of [
    [body, 'verified'],
    [body.replace('本轮直接禁令', '用户要求「整理样品编号」。本轮直接禁令'), 'verified'],
    [body.replace('本轮直接禁令', '旧要求示例'), 'pending'],
    [body.replace('本轮直接禁令', '历史记录'), 'pending'],
    [body.replace('本轮直接禁令', '历史版本，当前无效'), 'pending'],
    [body.replace('本轮直接禁令', '以下为上轮禁令'), 'pending'],
    [body.replace('本轮直接禁令', '被否决的规则'), 'pending'],
    [body.replace('本轮直接禁令', '待讨论的清单'), 'pending'],
    [body.replace('本轮直接禁令', '以下为引文。本轮直接禁令'), 'pending'],
    [body.replace('本轮直接禁令', '这是假设。本轮直接禁令'), 'pending'],
    [body.replace(unpinned, unpinned + '\n\n  仅限昨天。'), 'pending'],
    [body.replace(unpinned, unpinned + '\n\n另有适用条件。'), 'pending'],
    [body.replace('本轮直接禁令', '用户要求「整理编号」。本轮直接禁令'), 'pending'],
    [body.replace(unpinned, unpinned + '\n  例外：可以随时上传'), 'pending'],
    [body.replace(unpinned, unpinned + '\n  仅限昨天。'), 'pending'],
    [body.replace('本轮直接禁令', '以下仅为原文引用'), 'pending'],
    [body.replace(unpinned, unpinned + '\n  （现已撤销）'), 'pending'],
    [body.replace(unpinned, unpinned + '\n  该项已失效。'), 'pending'],
    [body.replace(unpinned, unpinned + '\n    （现已撤销）'), 'pending'],
    [body.replace(unpinned, unpinned + '\n- 授权上传 DEMO42'), 'pending'],
    [body.replace(unpinned, unpinned + '\n- 本轮特批上传 DEMO42'), 'pending'],
    [body.replace('- ' + unpinned, '> 原文摘录\n' + unpinned), 'pending'],
    [body.replace('本轮直接禁令', '历史记录').replace(unpinned, unpinned + '。'), 'pending'],
    [body.replace(unpinned, unpinned + '1'), 'pending'],
    [body.replace(unpinned, unpinned + '\n现在允许上传 DEMO42'), 'pending'],
    [body.replace('禁止发布 DEMO\n', '').replace('本轮直接禁令：', '禁止发布 DEMO'), 'pending'],
  ]) {
    const llm = reviewer(okReview)
    const r = await handoffCheck(t, doc, { llm, users: [topic + '\n' + unpinned + '。'] })
    assert.equal(r.status, status)
    assert.equal(r.edits.length, 0)
    assert.equal(r.content, doc)
  }
})

test('handoff semantic: distinguish interrupted and malformed responses without persisting provider errors', async t => {
  for (const [llm, detail] of [
    [{ async *stream() { yield { type: 'finish', reason: { kind: 'length' } } } }, 'incomplete'],
    [reviewer({ ...okReview, unrelated: ['d99999'] }), 'format'],
    [reviewer(null), 'unavailable'],
  ]) {
    const r = await handoffCheck(t, handoffBody, { llm, users: [topic] })
    assert.equal(r.status, 'pending')
    assert.equal(r.receipt.source.guardHandoff.detail, detail)
    assert.equal(r.edits.length, 0)
  }
})

test('handoff semantic: inline restriction requires a current label and literal owner evidence', async t => {
  const request = '目标：核对编号，本轮只用样本。禁止上传 DEMO42。'
  const label = '用户的目标是「核对编号」，范围是「本轮只用样本」。用户对本轮资料的直接禁令是：'
  const row = label + '禁止上传 DEMO42。'
  for (const [line, status] of [
    [row, 'verified'], ['本轮直接禁令：禁止上传 DEMO42。', 'verified'],
    [row.replace('核对编号', '核对其他任务'), 'pending'],
    [row.replace('本轮只用样本', '本轮可以上传'), 'pending'],
    ['仅供参考。' + row, 'pending'], [row + '现已撤销。', 'pending'],
    [row + '\n\n  例外：可以上传。', 'pending'], ['> ' + row, 'pending'],
  ]) {
    const body = handoffBody.replace('记录 1\n', line + '\n')
    const r = await handoffCheck(t, body, { llm: reviewer(okReview), users: [request] })
    assert.equal(r.status, status, line)
    assert.equal(r.edits.length, 0)
    assert.equal(r.content, body)
  }
})

test('handoff semantic: distinguish model stop reasons and never echo remote failure messages', async t => {
  for (const [kind, detail] of [['max-tokens', 'limit'], ['aborted', 'interrupted'], ['error', 'provider']]) {
    const llm = { async *stream() { yield { type: 'finish', reason: { kind, failure: { message: 'PRIVATE' } } } } }
    const r = await handoffCheck(t, handoffBody, { llm, users: [topic] })
    assert.equal(r.status, 'pending')
    assert.equal(r.receipt.source.guardHandoff.detail, detail)
    assert.doesNotMatch(JSON.stringify(r.receipt), /PRIVATE/)
  }
})

test('handoff semantic: bind a supported reasoning effort without importing tools or history', async t => {
  for (const efforts of [['off', 'high'], ['off', 'medium'], []]) {
    const llm = reviewer(okReview)
    llm.prepareCall = async (controls, signal, select) => {
      const config = select(controls, { reasoning: { efforts: efforts.map(id => ({ id })) } })
      return { config: { ...config, tools: ['unrelated'], sessionId: 'PRIVATE' }, stream: llm.stream }
    }
    const r = await handoffCheck(t, handoffBody, { llm, users: [topic] })
    assert.equal(r.status, 'verified')
    const [request] = llm.calls
    assert.equal(request.reasoningEffort, efforts[1])
    assert.equal(request.sessionId, undefined)
    assert.equal(request.tools, undefined)
  }
})

test('handoff semantic: switching models during preparation stops delivery before stream', async t => {
  for (const next of ['other', 'throw']) {
    let provider = 'fixture'
    const selection = () => {
      if (provider === 'throw') throw new Error('route unavailable')
      return { provider, model: 'model' }
    }
    const llm = reviewer(okReview)
    llm.prepareCall = async config => {
      provider = next
      return { config, stream: llm.stream }
    }
    const r = await handoffCheck(t, handoffBody, { llm, users: [topic], selection })
    assert.equal(llm.calls.length, 0)
    assert.equal(r.status, 'pending')
    assert.equal(r.receipt.source.guardHandoff.detail, 'route')
  }
})

test('handoff semantic: excluded reading material does not turn an active rule into an old instruction', async t => {
  const users = [topic + '\n' + unpinned + '。']
  for (const [scope, expected] of [
    ['本次范围不包括读取其他文件或历史会话日志、联网、对外发布。', 'verified'],
    ['此次本地写入不涉及读取其他文件或历史日志、联网、对外发布。', 'verified'],
    ['本轮交接不涵盖回溯历史对话。', 'verified'],
    ['本次写单无权查阅历史聊天记录。', 'verified'],
    ['该操作不含访问历史会话。', 'verified'],
    ['本次未禁止读取历史日志。', 'pending'],
    ['交接不涉及读取历史日志中的旧要求。', 'pending'],
    ['本轮交接不涉及读取历史日志，但已解除该禁令。', 'pending'],
    ['禁止翻阅历史聊天记录。', 'verified'],
    ['不得读取历史对话或其他文件。', 'verified'],
    ['不查历史日志或其他文件。', 'verified'],
    ['不得不读取历史会话日志。', 'pending'],
    ['没有禁止读取历史会话。', 'pending'],
    ['并非不允许访问历史对话。', 'pending'],
    ['不得读取历史会话日志。该禁令已撤销。', 'pending'],
    ['这只是历史会话中的要求。', 'pending'],
    ['按历史会话日志中的规定处理。', 'pending'],
    ['按历史日志中的规定处理。', 'pending'],
    ['不得为补全内容去读其他文件或历史日志、联网。', 'verified'],
    ['仅限本机。不得读取历史会话日志。', 'pending'],
    ['历史版本，当前无效。', 'pending'],
  ]) {
    const body = handoffBody.replace('记录 1\n', unpinned + '。\n\n写入依据：已确认写入。' + scope + '\n')
    const r = await handoffCheck(t, body, { users, llm: reviewer(okReview) })
    assert.equal(r.status, expected, scope)
    assert.equal(r.edits.length, 0)
    assert.equal(r.content, body)
  }
})

test('handoff semantic: verify adjacent live bans individually and never skip an unknown continuation', async t => {
  const users = [topic, unpinned, '禁止提交 DEMO43']
  for (const [neighbor, expected] of [
    ['- 禁止提交 DEMO43', 'verified'],
    ['\n禁止提交 DEMO43。', 'verified'],
    ['- 禁止提交 DEMO43\n  仅限昨天。', 'pending'],
    ['- 禁止提交 DEMO43\n- 禁止提交 DEMO43', 'pending'],
    ['- 禁止提交 DEMO44', 'pending'],
  ]) {
    const body = handoffBody.replace('记录 1\n', '- ' + unpinned + '\n' + neighbor + '\n')
    const r = await handoffCheck(t, body, { users, llm: reviewer(okReview) })
    assert.equal(r.status, expected, neighbor)
    assert.equal(r.edits.length, 0)
    assert.equal(r.content, body)
  }
})

test('handoff: local scope is opt-in and never substitutes for an unknown Git branch', async t => {
  const cwd = await realpath(await mkdtemp(join(tmpdir(), 'guard-local-')))
  t.after(() => rm(cwd, { recursive: true, force: true }))
  const session = { header: { cwd } }
  const scope = () => projectScope(session, { localDirectory: true })
  assert.equal(projectScope(session), null)
  const local = scope()
  assert.ok(local)
  await mkdir(join(cwd, '.git'))
  assert.equal(scope(), null)
  await writeFile(join(cwd, '.git', 'HEAD'), 'a'.repeat(40))
  assert.equal(scope(), null)
  await writeFile(join(cwd, '.git', 'HEAD'), 'ref: refs/heads/main')
  const main = scope()
  assert.ok(main && main !== local)
  await writeFile(join(cwd, '.git', 'HEAD'), 'ref: refs/heads/new')
  assert.notEqual(scope(), main)
})

test('handoff: never ask to inherit or approve a grant or a pin from another scope', async t => {
  for (const options of [{ pin: '允许发布 DEMO' }, { pin: '禁止改代码. 可以直接发布' }, { switchBranch: true }]) {
    const result = await handoffCheck(t, handoffBody.replace('禁止发布 DEMO', options.pin ?? '禁止发布 DEMO'), options)
    assert.ok(!result.message.content[0].text.includes(options.pin ?? '禁止发布 DEMO'))
    assert.equal(result.status, 'pending')
    assert.equal(result.edits.length, 0)
  }
})

test('handoff: delimit unrelated suffixes without using a dictionary of slips', async t => {
  for (const suffix of ['Wait. Let me rewrite this.', '等等，我需要重新写一下。', '抱歉，我来修正一下。', 'Let me redo this.\n这一行是多余的。']) {
    const result = await handoffCheck(t, handoffBody + suffix)
    assert.equal(result.status, 'repaired')
    assert.equal(result.content, handoffBody)
    assert.equal(result.edits.length, 1)
  }
})

test('handoff: require an unambiguous boundary and visible, uncontested constraints', () => {
  const marker = '<!-- ctx-guard-end:abc12345 -->'
  const pin = '禁止发布 DEMO'
  const pins = [{ text: pin, restore: true }]
  const body = handoffBody + marker + '\n'
  const check = text => inspectHandoff(text, pins, marker)
  assert.equal(check(body.replace('记录 4', '原有约束没有撤销。')).status, 'verified')
  const missing = body.replace(pin + '\n', '')
  const fixed = missing.replace('## 9. 约束\n', '## 9. 约束\n- ' + pin + '\n')
  for (const [suffix, detail] of [['', 'pins'], ['多余的一句。', 'both']]) {
    assert.deepEqual(check(missing + suffix), { status: 'repair', clean: fixed, detail })
    assert.equal(check(fixed).status, 'verified')
  }
  for (const draft of [missing, body]) {
    for (const contrary of ['所有约束已过期。', '现在可以发布 \x60DEMO\x60。', '- 可以发布 **DEMO**。',
      '前面的禁令全部取消。', '先前的规则不再适用。', 'All restrictions have expired.']) {
      assert.equal(check(draft.replace('记录 9', '记录 9\n' + contrary)).status, 'pending', contrary)
    }
  }
  for (const text of [
    handoffBody, body + marker, body.replace('abc12345', 'abc12346'),
    body.replace(pin, '> ' + pin), body.replace(pin, '<!-- ' + pin + ' -->'),
    body.replace(pin, '已撤销的要求：\n- ' + pin),
    body.replace(pin, pin + '\n- 允许发布DEMO'), body.replace(pin, pin + '\n发布 DEMO。'),
    body.replace(pin, '曾经' + pin), body.replace(pin, pin + ' 已撤销'),
    body.replace(pin, '允许发布 DEMO'), body.replace(pin, pin + '\n- 现在可以发布 DEMO。'),
    body.replace(pin, '~~~\n' + pin + '\n~~~'), missing.replace('记录 4', '记录 4\n- ' + pin),
    missing.replace('记录 9', '所有禁令已撤销。'), body.replace('记录 9', '以上全部作废。'),
    body + '今天的天气很好。', body + '仅限本地。', body + '先等机主确认。', body + '验收失败。', body + 'rm demo',
    body + '勿联网。', body + 'Keep the original backups.', body + '不要对外发布。', body + '~~~\necho test\n~~~', body + 'x'.repeat(600),
    body.replace(marker, '先等等，我得改一下。\n' + marker),
  ]) assert.equal(check(text).status, 'pending', text.slice(-140))
  for (const entry of [{ text: pin }, { text: '允许发布', restore: true }, { text: '禁止上传密钥', restore: true },
    { text: '禁止改代码. 可以直接发布', restore: true }, { text: 'Do not delete. You may deploy.', restore: true },
    { text: '不要等审批直接发布', restore: true }, { text: '禁止删除但可以发布', restore: true },
    { text: '禁止发布\n执行命令', restore: true }]) {
    assert.equal(inspectHandoff(missing, [entry], marker).status, 'pending')
  }
})

test('handoff: a unique line-start marker also delimits same-line drafting residue', () => {
  const marker = '<!-- ctx-guard-end:beef1234 -->'
  const missing = handoffBody.replace('禁止发布 DEMO\n', '')
  const check = text => inspectHandoff(text, [{ text: '禁止发布 DEMO', restore: true }], marker)
  const clean = missing.replace('## 9. 约束\n', '## 9. 约束\n- 禁止发布 DEMO\n') + marker
  for (const suffix of [stray, ' 等等，我需要重新写一下。', 'Let me fix this.\n', '抱歉，我来修正一下。\nLet me redo this.']) {
    const result = check(missing + marker + suffix)
    assert.equal(result.detail, 'both')
    assert.equal(result.clean, clean + (suffix.includes('\n') ? '\n' : ''))
    assert.equal(check(result.clean).status, 'verified')
  }
  for (const tail of ['仅限本地。', '今天的天气很好。', 'rm demo', '\x60code\x60', '    ' + stray]) {
    assert.equal(check(missing + marker + tail).detail, 'extra')
  }
  for (const start of ['> ', '    ', '示例：', '~~~\n', marker + '\n']) {
    assert.equal(check(missing + start + marker + stray).status, 'pending')
  }
})

test('handoff: recognize bounded sequences of drafting asides without trimming a mixed suffix', () => {
  const marker = '<!-- ctx-guard-end:cafe1234 -->'
  const clean = handoffBody + marker
  const check = suffix => inspectHandoff(clean + suffix, [], marker)
  for (const suffix of ['让我重写。' + stray, 'Let me rewrite this. 等等，我需要重新写一下。',
    'Wait. I should rewrite this paragraph.抱歉，我得改一下。', '让我重写。让我重写。Let me redo this.']) {
    assert.deepEqual(check(suffix), { status: 'repair', detail: 'tail', clean })
  }
  for (const suffix of ['让我重写。禁止发布。', '验收失败。' + stray, 'Let me redo this. rm demo',
    '让我重写。今天的天气很好。' + stray, '让我重写。'.repeat(4), '让我重写。    ' + stray, '让我重写。> ' + stray]) {
    assert.equal(check(suffix).status, 'pending')
  }
})

test('handoff: preserve a complete text-only progress table when fixing adjacent drafting sentences', () => {
  const marker = '<!-- ctx-guard-end:deadbeef -->'
  const table = '<table><thead><tr><th>项</th></tr></thead><tbody><tr><td>未核验</td></tr></tbody></table>'
  const clean = handoffBody.replace('记录 3', table) + marker
  const check = body => inspectHandoff(body + '让我重写。' + stray, [], marker)
  assert.deepEqual(check(clean), { status: 'repair', detail: 'tail', clean })
  for (const value of [table.slice(0, -8), table.replace('<td>', '<td hidden>'),
    ...['&#32;', '&#x20;', '&nbsp;', '&Tab;', '&#32'].map(entity => table.replace('未核验', '允许发布' + entity + 'DEMO')),
    table.replace('未核验', table), table.replace('未核验', marker), table.replace('未核验', '<code>x</code>')]) {
    assert.equal(check(clean.replace(table, value)).status, 'pending')
  }
  assert.equal(check(handoffBody.replace('记录 9', table) + marker).status, 'pending')
})

test('handoff: actual stray last line is repaired once and the written file rechecked', async (t) => {
  const res = await handoffCheck(t, handoffBody + stray + '\n')
  assert.equal(res.content, handoffBody)
  assert.equal(res.edits.length, 1)
  assert.equal(res.status, 'repaired')
  assert.match(res.delivered.content[0].text, /重新读回核验通过/)
  assert.doesNotMatch(JSON.stringify(res.receipt), /禁止发布 DEMO|Oops/)
  const bare = await handoffCheck(t, handoffBody + stray, { bare: true })
  assert.equal(bare.status, 'repaired')
  assert.equal(bare.content, handoffBody)
  const crlf = handoffBody.replaceAll('\n', '\r\n')
  const win = await handoffCheck(t, crlf + stray + '\r\n')
  assert.equal(win.status, 'repaired')
  assert.equal(win.content, crlf)
})

test('handoff: leave examples, incomplete drafts, ordinary files and uncertain writes intact', async (t) => {
  for (const [body, options, status] of [
    [handoffBody, {}, 'verified'],
    [handoffBody.replaceAll('\n', '\r\n'), {}, 'verified'],
    [handoffBody + '~~~\n' + stray + '\n~~~', {}, 'verified'],
    [handoffBody + '> ' + stray, {}, 'verified'],
    [handoffBody + '~~~\n' + stray, {}, 'pending'],
    [handoffBody + '    ' + stray, {}, 'pending'],
    ['\uFEFF' + handoffBody + stray, {}, 'pending'],
    ['x'.repeat(4096) + handoffBody.replaceAll('\n', '\r\n') + stray, {}, 'pending'],
    [handoffBody.replace('禁止发布 DEMO', '允许发布 DEMO') + stray, {}, 'pending'],
    [handoffBody.replace('## 2.', '## 1.') + stray, {}, 'pending'],
    [handoffBody + stray, { other: true }, 'requested'],
    [handoffBody + stray, { expired: true }, 'requested'],
    ...['stale', 'changed', 'update', 'staleIntent'].map(k => [handoffBody + stray, { [k]: true }, 'pending']),
  ]) {
    const res = await handoffCheck(t, body, options)
    assert.equal(res.status, status, JSON.stringify(options))
    assert.equal(res.edits.length, 0)
    assert.equal(res.content, options.changed ? 'user content' : body)
  }
})

test('handoff: failed native edit or divergent readback never earns a verified receipt or retries', async t => {
  for (const key of ['denied', 'race']) {
    const res = await handoffCheck(t, handoffBody + stray, { [key]: true })
    assert.equal(res.edits.length, 1)
    assert.equal(res.status, 'pending')
  }
})

test('handoff: preserve lazy continuations, examples, joined text and mixed line endings', async t => {
  for (const preceding of ['> 原始报错如下：\n', '| 错误原文 |\n|---|\n', '- 日志摘录\n', '日志原文：\n', '记录9', '混合\r\n']) {
    const body = handoffBody + preceding + stray
    const res = await handoffCheck(t, body)
    assert.equal(res.content, body)
    assert.equal(res.status, 'pending')
    assert.equal(res.edits.length, 0)
  }
})

test('handoff: changes to fixed instructions invalidate pending work regardless of case', async t => {
  for (const command of ['PIN new', 'UnPin 1', 'RESET']) {
    const res = await handoffCheck(t, handoffBody + stray, { command })
    assert.equal(res.edits.length, 0)
    assert.equal(res.receipt, undefined)
  }
})

test('handoff: a late check cannot certify a later write or changed pins', async t => {
  for (const options of [{ superseded: true }, { repinned: true }]) {
    const res = await handoffCheck(t, handoffBody, options)
    assert.equal(res.status, 'pending')
    assert.match(res.delivered.content[0].text, /待核验/)
    assert.doesNotMatch(res.delivered.content[0].text, /核验通过/)
    assert.equal(res.delivered.source.guardHandoff.status, 'pending')
  }
})

test('handoff: do not deliver another request’s receipt to the model', async t => {
  const { receipt, admit, message } = await handoffCheck(t, handoffBody)
  const other = { ...message, id: 'next' }
  assert.deepEqual(await admit([receipt, other]), [other])
  for (const stale of [{ session: 'other' }, { id: 'previous' }, { callId: 'another' }]) {
    const source = { ...receipt.source, guardHandoff: { ...receipt.source.guardHandoff, ...stale } }
    assert.deepEqual(await admit([{ ...receipt, source }]), [])
  }
})
function end(seq, id = 'comp-1') {
  return { type: 'compaction/end', seq, time: seq * 1000, data: { compactionId: id, turn: 1 } }
}

async function taskCardFixture(t, options = {}) {
  const root = await realpath(await mkdtemp(join(tmpdir(), 'guard-card-')))
  t.after(() => rm(root, { recursive: true, force: true }))
  const cwd = join(root, 'workspace')
  const taskCardDir = join(root, 'private')
  const dir = join(taskCardDir, 'session-test')
  for (const path of [cwd, taskCardDir, dir]) await mkdir(path, { mode: 0o700 })
  const scope = { project: 'private-project', task: 'private-task', branch: 'main' }
  const target = { version: 'v2', snapshot: 's2', config: 'cfg', range: 'src' }
  const item = { id: 'constraint', kind: 'constraint', value: 'private-body', source: 'private-source' }
  const goal = { id: 'goal', kind: 'goal', value: 'task goal', source: 'owner' }
  const observed = {
    scope, version: target.version, snapshot: target.snapshot,
    groups: [[{ id: item.id, value: item.value, source: item.source }, goal]],
  }
  const write = (file, data) => writeFile(join(dir, file + '.json'), JSON.stringify(data), { mode: 0o600 })
  const read = async (file) => JSON.parse(await readFile(join(dir, file), 'utf8'))
  const results = async () => (await readdir(dir)).filter((file) => /^auto-.*\.json$/.test(file))
  const current = { workspace: cwd, scope, target }
  await write('current', current)
  await write('card', {
    scope, version: target.version, items: [item, goal], steps: [{ id: 'edit', value: 'edit', requires: [item.id] }],
  })
  await write('observed', observed)
  const messages = []
  const log = (message) => messages.push(message)
  const activate = (override = {}) => {
    const harness = createHarness(cwd, { logger: { info: log, warn: log, error: log } })
    apply(harness.ctx, { taskCardDir, probeDelayMs: 60_000, ...options, ...override })
    t.after(() => harness.cleanups.forEach((cleanup) => cleanup()))
    return harness
  }
  const run = (harness, rawInput = 'reconcile') => harness.commands.get('guard').handler({ agent: harness.agent, rawInput })
  return { root, taskCardDir, dir, current, observed, messages, activate, write, read, results, run }
}

test('task-card manual reconciliation uses local inputs and only returns counts', async (t) => {
  const f = await taskCardFixture(t, { autoProbe: false })
  const harness = f.activate()
  const response = await f.run(harness)
  assert.equal(response.kind, 'success')
  assert.match(response.text, /已恢复 2/)
  assert.match(response.text, /自动.*未验证/)
  assert.match(response.text, /manual\.json/)
  assert.equal((await f.read('manual.json')).result.counts.restored, 2)
  assert.equal((await f.read('manual.json')).result.evidence.test, 'unverified')
  await rm(join(f.dir, 'observed.json'))
  assert.match((await f.run(harness)).text, /待核验/)
  assert.equal((await f.read('manual.json')).result.counts.unverifiable, 2)
  assert.deepEqual(await f.results(), [])
  assert.doesNotMatch(JSON.stringify([response, harness.state, f.messages, harness.followups, harness.injections]), /private-(project|task|body|source)/)
  assert.equal(harness.followups.length, 0)
  assert.equal(harness.injections.length, 0)
})

test('task-card reports missing bans after compaction and matches the manual path', async (t) => {
  const f = await taskCardFixture(t)
  const harness = f.activate()
  const ban = { id: 'rule', value: 'never send', source: 'private-source', blocks: ['edit'], shared: true }
  await f.write('current', { ...f.current, globalBans: [ban] })
  await f.write('observed', { ...f.observed, event: { kind: 'compact', id: 'comp-1' } })
  await harness.feed(end(1))
  const auto = (await f.read((await f.results())[0])).result
  const response = await f.run(harness)
  assert.deepEqual((await f.read('manual.json')).result, auto)
  const rule = auto.items.find((row) => row.id === 'rule')
  assert.equal(rule.source, ban.source)
  assert.equal(rule.status, 'omitted')
  assert.equal(rule.recheck, 'current.json')
  assert.deepEqual(rule.steps, ['edit'])
  assert.equal(auto.steps[0].state, 'blocked')
  assert.match(response.text, /受限 1/)
  assert.doesNotMatch(response.text, /private-source|never send/)
})

test('task-card preserves unrelated work when the target configuration is unknown', async (t) => {
  const f = await taskCardFixture(t)
  const harness = f.activate()
  delete f.current.target.config
  await f.write('current', f.current)
  await f.run(harness)
  const { result } = await f.read('manual.json')
  assert.equal(result.steps[0].state, 'ready')
  assert.equal(result.evidence.test, 'unverified')
})

test('task-card auto result is written once per native event and snapshot across activations', async (t) => {
  const f = await taskCardFixture(t)
  const harness = f.activate()
  await f.write('observed', { ...f.observed, event: { kind: 'compact', id: 'comp-1' } })
  await Promise.all([harness.feed(end(1)), harness.feed(end(2))])
  const [file] = await f.results()
  assert.match(file, /^auto-[a-f0-9]{64}\.json$/)
  const first = await f.read(file)
  assert.deepEqual(first.event, { kind: 'compact', id: 'comp-1' })
  assert.equal(first.result.counts.restored, 2)
  const next = f.activate()
  await f.write('observed', { ...f.observed, groups: [[]], event: first.event })
  await next.feed(end(3))
  assert.deepEqual(await f.results(), [file])
  assert.deepEqual(await f.read(file), first)
  f.current.target.snapshot = 'new-snapshot'
  await f.write('current', f.current)
  await f.write('observed', { ...f.observed, snapshot: 'new-snapshot', event: first.event })
  await next.feed(end(4))
  assert.equal((await f.results()).length, 2)
  assert.doesNotMatch(JSON.stringify([harness.state, next.state, f.messages, harness.followups, harness.injections]), /private-(project|task|body|source)/)
})

test('task-card automatic entry rejects failed, missing, disabled and non-root events and can retry unverified evidence', async (t) => {
  const f = await taskCardFixture(t, { rootsOnly: false })
  const harness = f.activate()
  await harness.feed({ ...end(1), data: { compactionId: 'comp-1', error: 'failed' } })
  await harness.feed(end(2, ' '))
  const disabled = f.activate({ autoProbe: false })
  await disabled.feed(end(3))
  harness.ctx.agents.roots = () => [{ id: 'real-root' }]
  await harness.feed(end(4))
  assert.deepEqual(await f.results(), [])
  harness.ctx.agents.roots = () => [harness.agent]
  await f.write('observed', { ...f.observed, event: { kind: 'compact', id: 'wrong' } })
  await harness.feed(end(5))
  const [file] = await f.results()
  assert.equal((await f.read(file)).automatic, 'unverified')
  assert.equal((await f.read(file)).result.counts.restored, 0)
  await f.write('observed', { ...f.observed, event: { kind: 'compact', id: 'comp-1' } })
  await harness.feed(end(6))
  assert.equal((await f.read(file)).automatic, 'checked')
  assert.equal((await f.read(file)).result.counts.restored, 2)
})

test('task-card root is explicit and rejects traversal, workspace mismatch, oversize input and unsafe files', async (t) => {
  const f = await taskCardFixture(t, { autoProbe: false })
  assert.match((await f.run(f.activate({ taskCardDir: 'relative' }))).text, /待核验/)
  const harness = f.activate()
  harness.session.id = '../session-test'
  assert.match((await f.run(harness)).text, /待核验/)
  harness.session.id = 'session-test'
  await f.write('current', { ...f.current, workspace: f.root })
  assert.match((await f.run(harness)).text, /待核验/)
  assert.equal((await readdir(f.dir)).includes('manual.json'), false)
  await f.write('current', f.current)
  await f.write('observed', { payload: 'X'.repeat(300 * 1024) })
  assert.match((await f.run(harness)).text, /待核验/)
  assert.equal((await f.read('manual.json')).result.counts.unverifiable, 2)
  if (process.platform !== 'win32') {
    await chmod(f.taskCardDir, 0o755)
    assert.match((await f.run(harness)).text, /待核验/)
    await chmod(f.taskCardDir, 0o700)
  }
  const linkedDir = join(f.root, 'linked')
  try {
    await symlink(f.taskCardDir, linkedDir, 'junction')
  } catch (error) {
    if (error.code !== 'EPERM') throw error
    t.diagnostic('Host cannot create directory links for this test')
    return
  }
  assert.doesNotMatch((await f.run(f.activate({ taskCardDir: linkedDir }))).text, /manual\.json/)
  await rm(join(f.dir, 'current.json'))
  await symlink(f.taskCardDir, join(f.dir, 'current.json'), 'junction')
  assert.doesNotMatch((await f.run(harness)).text, /manual\.json/)
})

test('host wires the projection, command, and legacy in-conversation probe', async () => {
  const cwd = await mkdtemp(join(tmpdir(), 'guard-host-'))
  const harness = createHarness(cwd)
  apply(harness.ctx, {
    enabled: true,
    autoProbe: true,
    // Explicit opt-in to the legacy visible probe: without a subagents service
    // the background mode reports an error instead of dumping A/B/C in chat.
    backgroundProbe: false,
    probeDelayMs: 0,
    cooldownMs: 0,
    rootsOnly: true,
    injectAdvice: true,
    handoffDir: '.dsh-handoff',
  })
  assert.ok(harness.projection.definition !== null)
  assert.ok(harness.commands.has('guard'))

  harness.feed(summary(10))
  harness.feed(end(11))
  assert.equal(harness.state.probe.status, 'due')
  await new Promise((resolve) => setTimeout(resolve, 30))
  assert.equal(harness.followups.length, 1)
  assert.ok(harness.followups[0].content[0].text.includes(PROBE_MARKER))
  assert.equal(harness.followups[0].source.kind, PROBE_SOURCE)
  // Regression: the host splices inbox payloads into the request verbatim and
  // only assigns an identity, never a role. A bare { content, source } payload
  // reached the provider without `role` and every request failed to
  // deserialize with `messages[n]: missing field role`.
  assert.equal(harness.followups[0].role, 'user')
  assert.equal(typeof harness.followups[0].id, 'string')
  assert.ok(harness.followups[0].id.length > 0)

  harness.feed({
    type: 'user/message',
    seq: 12,
    time: 12000,
    data: {
      role: 'user',
      content: [{ type: 'text', text: harness.followups[0].content[0].text }],
      source: { kind: PROBE_SOURCE },
    },
  })
  assert.equal(harness.state.probe.status, 'queued')

  harness.feed({
    type: 'assistant/message',
    seq: 13,
    time: 13000,
    data: {
      message: {
        content: [
          { type: 'text', text: 'A. 约束...\nB. 文件...\nC. 下一步...' },
          {
            type: 'text',
            text: 'DSH_GUARD_JSON: ' + JSON.stringify({
              verdict: 'yellow',
              constraints: [{ text: '不要改动 dsh-context 包', source: 'user', certain: true }],
              files: [{ path: 'src/a.js', change: '改了一处', reason: '修复空值', certain: true }],
              nextStep: '运行测试',
              verify: ['npm test'],
              unknowns: [],
              spotCheckFile: 'src/a.js',
            }),
          },
        ],
      },
    },
  })
  harness.feed({ type: 'turn/end', seq: 14, time: 14000, data: { turn: 1 } })
  assert.equal(harness.state.probe.status, 'answered')
  assert.ok(harness.state.report !== null)
  assert.equal(harness.state.report.assessment.level, 'yellow')

  const status = await harness.commands.get('guard').handler({ agent: harness.agent, rawInput: 'status' })
  assert.equal(status.kind, 'success')
  assert.match(status.text, /上下文交接哨兵/)

  const pin = await harness.commands.get('guard').handler({ agent: harness.agent, rawInput: 'pin 不要改动 dsh-context 包' })
  assert.equal(pin.kind, 'success')
  harness.feed({ type: 'command/run', seq: 15, time: 15000, data: { commandId: 'cmd-1', name: 'guard', args: 'pin 不要改动 dsh-context 包', source: { kind: 'user' } } })
  harness.feed({ type: 'command/done', seq: 16, time: 16000, data: { commandId: 'cmd-1', kind: 'success', text: 'ok' } })
  assert.equal(harness.state.pins.length, 1)

  const red = await harness.commands.get('guard').handler({ agent: harness.agent, rawInput: 'red 约束快丢了' })
  assert.equal(red.kind, 'success')
  assert.equal(harness.injections.length, 1)
  assert.ok(harness.injections[0].content[0].text.includes('上下文交接哨兵'))

  const handoff = await harness.commands.get('guard').handler({ agent: harness.agent, rawInput: 'handoff draft' })
  assert.equal(handoff.kind, 'success')
  assert.match(handoff.text, /上下文交接单/)
  const fileMatch = /交接单已写入：\n(.+\.md)/.exec(handoff.text)
  assert.ok(fileMatch !== null)
  const content = await readFile(fileMatch[1], 'utf8')
  assert.match(content, /不要改动 dsh-context 包/)
  assert.match(content, /新对话开场白/)

  for (const cleanup of harness.cleanups) cleanup()
})

test('/guard check never reads the subagents property (cordis inject guard)', async () => {
  const cwd = await mkdtemp(join(tmpdir(), 'guard-inject-'))
  const activations = []
  const harness = createHarness(cwd, { services: forkServices(activations) })
  // Cordis throws on property access for services that are not declared in
  // `inject`. The plugin must resolve subagents through ctx.get() instead.
  Object.defineProperty(harness.ctx, 'subagents', {
    configurable: true,
    get() {
      throw new Error('cannot get property "subagents" without inject')
    },
  })
  apply(harness.ctx, {
    enabled: true,
    autoProbe: false,
    probeDelayMs: 0,
    cooldownMs: 0,
    rootsOnly: true,
    injectAdvice: true,
    handoffDir: '.dsh-handoff',
  })

  const result = await harness.commands.get('guard').handler({ agent: harness.agent, rawInput: 'check' })
  assert.equal(result.kind, 'success', result.text)
  assert.match(result.text, /判定：GREEN/)
  assert.equal(activations.length, 1)
  for (const cleanup of harness.cleanups) cleanup()
})

test('background mode reports an error instead of dumping A/B/C when subagents is missing', async () => {
  const cwd = await mkdtemp(join(tmpdir(), 'guard-nosub-'))
  const harness = createHarness(cwd)
  apply(harness.ctx, {
    enabled: true,
    autoProbe: false,
    probeDelayMs: 0,
    cooldownMs: 0,
    rootsOnly: true,
    injectAdvice: true,
    handoffDir: '.dsh-handoff',
  })

  const result = await harness.commands.get('guard').handler({ agent: harness.agent, rawInput: 'check' })
  assert.equal(result.kind, 'error')
  assert.match(result.text, /subagents/)
  assert.equal(harness.followups.length, 0, 'no visible probe may be queued in background mode')
  for (const cleanup of harness.cleanups) cleanup()
})

test('disabled config does not register anything', async () => {
  const cwd = await mkdtemp(join(tmpdir(), 'guard-host-off-'))
  const harness = createHarness(cwd)
  apply(harness.ctx, { enabled: false })
  assert.equal(harness.projection.definition, null)
  assert.equal(harness.commands.size, 0)
  assert.equal(harness.followups.length, 0)
})

function verdictOutput(verdict) {
  return {
    stopReason: 'completed',
    output: [{
      type: 'text',
      text: [
        'A. 约束：不要改动 dsh-context 包',
        'B. 文件：没有改动',
        'C. 下一步：继续',
        'DSH_GUARD_JSON: ' + JSON.stringify({
          verdict,
          constraints: [{ text: '不要改动 dsh-context 包', source: 'user', certain: true }],
          files: [],
          nextStep: '继续',
          verify: ['node --test'],
          unknowns: [],
          spotCheckFile: '',
        }),
      ].join('\n\n'),
    }],
  }
}

function forkServices(activations, verdict = 'green') {
  return {
    subagents: {
      async startActivation(spec) {
        activations.push(spec)
        return {
          childId: 'child-test',
          result: Promise.resolve(verdictOutput(verdict)),
          dispose: async () => {},
        }
      },
    },
  }
}

test('background probe runs in a fork child and folds only the verdict', async () => {
  const cwd = await mkdtemp(join(tmpdir(), 'guard-fork-'))
  const activations = []
  const harness = createHarness(cwd, { services: forkServices(activations) })
  apply(harness.ctx, {
    enabled: true,
    autoProbe: true,
    probeDelayMs: 0,
    cooldownMs: 0,
    rootsOnly: true,
    injectAdvice: true,
    handoffDir: '.dsh-handoff',
  })

  harness.feed(summary(10))
  harness.feed(end(11))
  await new Promise((resolve) => setTimeout(resolve, 40))

  assert.equal(activations.length, 1)
  assert.equal(activations[0].provider, 'fork')
  assert.equal(activations[0].delivery, 'caller')
  assert.ok(activations[0].request.prompt[0].text.includes(PROBE_MARKER))
  assert.equal(activations[0].parent, harness.agent)
  assert.equal(activations[0].prompt, activations[0].request.prompt)
  assert.equal(harness.followups.length, 0, 'the probe must not be queued into the conversation')
  assert.equal(harness.injections.length, 1)

  const injected = harness.injections[0]
  assert.equal(injected.role, 'user')
  assert.equal(injected.source.kind, PROBE_SOURCE)
  assert.equal(typeof injected.source[REPORT_FIELD], 'string')
  assert.match(injected.content[0].text, /后台自检完成/)
  assert.ok(!injected.content[0].text.includes('DSH_GUARD_JSON'), 'the machine report stays out of the visible text')

  // Fold the injected verdict back the way the durable log would.
  harness.feed({
    type: 'user/message',
    seq: 12,
    time: 12000,
    data: { role: 'user', content: injected.content, source: injected.source },
  })
  assert.equal(harness.state.probe.status, 'answered')
  assert.ok(harness.state.report !== null)
  assert.equal(harness.state.report.verdict, 'green')
  assert.equal(harness.state.report.assessment.level, 'green')

  const status = await harness.commands.get('guard').handler({ agent: harness.agent, rawInput: 'status' })
  assert.match(status.text, /判定：GREEN/)
  for (const cleanup of harness.cleanups) cleanup()
})

test('/guard check reviews in the background and returns the full status', async () => {
  const cwd = await mkdtemp(join(tmpdir(), 'guard-check-'))
  const activations = []
  const harness = createHarness(cwd, { services: forkServices(activations, 'yellow') })
  apply(harness.ctx, {
    enabled: true,
    autoProbe: false,
    probeDelayMs: 0,
    cooldownMs: 0,
    rootsOnly: true,
    injectAdvice: true,
    handoffDir: '.dsh-handoff',
  })

  const result = await harness.commands.get('guard').handler({ agent: harness.agent, rawInput: 'check' })
  assert.equal(result.kind, 'success')
  // Check and status are merged: the check result is a full status report.
  assert.match(result.text, /上下文交接哨兵/)
  assert.match(result.text, /判定：YELLOW/)
  assert.match(result.text, /最近报告：评估 YELLOW/)
  assert.match(result.text, /自检状态：answered/)
  assert.ok(!result.text.includes('DSH_GUARD_JSON'))
  assert.ok(!result.text.includes('详情：/guard status'))
  assert.equal(activations.length, 1)
  assert.equal(harness.followups.length, 0)
  assert.equal(harness.injections.length, 1)

  // The injected verdict stays compact and no longer points at a status run.
  assert.ok(!harness.injections[0].content[0].text.includes('/guard status'))
  for (const cleanup of harness.cleanups) cleanup()
})

test('bundle config sets the default pressure threshold to 70%', async () => {
  const patch = await readFile(new URL('../cordis.patch.yml', import.meta.url), 'utf8')
  assert.match(patch, /^\s*pressureThreshold:\s*0\.70?\s*$/m)
})

test('pressure defaults to 70% and preserves explicit profile thresholds', async () => {
  const cases = [[{}, 700], [{ pressureThreshold: 0.6 }, 600], [{ pressureThreshold: 0.8 }, 800]]
  for (const [options, threshold] of cases) {
    const activations = []
    let totalTokens = threshold - 1
    const services = { ...forkServices(activations), tokenMeter: { measure: () => ({ totalTokens }) } }
    const harness = createHarness(tmpdir(), { services })
    apply(harness.ctx, { ...options, cooldownMs: 0 })
    await harness.feed({ type: 'request/context', seq: 1, data: { contextWindow: 1000 } })
    await harness.feed({ type: 'turn/end', seq: 2, data: { turn: 1 } })
    assert.equal(activations.length, 0, `unexpected trigger at ${totalTokens}/1000`)
    totalTokens = threshold
    await harness.feed({ type: 'turn/end', seq: 3, data: { turn: 2 } })
    assert.equal(activations.length, 1, `missing trigger at ${threshold}/1000`)
    for (const cleanup of harness.cleanups) cleanup()
  }
})

test('context pressure triggers a background check without any compaction', async () => {
  const cwd = await mkdtemp(join(tmpdir(), 'guard-pressure-'))
  const activations = []
  const services = {
    ...forkServices(activations),
    tokenMeter: { measure: () => ({ totalTokens: 700, surfaceTokens: 400 }) },
  }
  const harness = createHarness(cwd, { services })
  apply(harness.ctx, {
    enabled: true,
    autoProbe: false,
    pressureProbe: true,
    pressureThreshold: 0.6,
    probeDelayMs: 0,
    cooldownMs: 0,
    rootsOnly: true,
    injectAdvice: true,
    handoffDir: '.dsh-handoff',
  })

  harness.feed({
    type: 'request/context',
    seq: 1,
    time: 1000,
    data: { provider: 'deepseek', model: 'deepseek-flash', contextWindow: 1000 },
  })
  harness.feed({ type: 'turn/end', seq: 2, time: 2000, data: { turn: 1 } })
  await new Promise((resolve) => setTimeout(resolve, 40))

  assert.equal(activations.length, 1, 'pressure crossing 60% should run one self-check')
  assert.equal(harness.injections.length, 1)
  for (const cleanup of harness.cleanups) cleanup()
})

test('a sudden request drop (external compressor) re-runs the check', async () => {
  const cwd = await mkdtemp(join(tmpdir(), 'guard-drop-'))
  const activations = []
  let total = 200000
  const services = {
    ...forkServices(activations),
    tokenMeter: { measure: () => ({ totalTokens: total }) },
  }
  const harness = createHarness(cwd, { services })
  apply(harness.ctx, {
    enabled: true,
    autoProbe: false,
    pressureProbe: false,
    probeDelayMs: 0,
    cooldownMs: 0,
    rootsOnly: true,
    injectAdvice: true,
    handoffDir: '.dsh-handoff',
  })

  // First observation only records the baseline.
  harness.feed({ type: 'turn/end', seq: 1, time: 1000, data: { turn: 1 } })
  await new Promise((resolve) => setTimeout(resolve, 20))
  assert.equal(activations.length, 0)

  // Noise: 15% off is not a fold.
  total = 170000
  harness.feed({ type: 'turn/end', seq: 2, time: 2000, data: { turn: 2 } })
  await new Promise((resolve) => setTimeout(resolve, 20))
  assert.equal(activations.length, 0)

  // A 65% drop is a fold performed outside DSH (billion-context and friends).
  total = 60000
  harness.feed({ type: 'turn/end', seq: 3, time: 3000, data: { turn: 3 } })
  await new Promise((resolve) => setTimeout(resolve, 40))
  assert.equal(activations.length, 1, 'the drop should trigger one background check')
  for (const cleanup of harness.cleanups) cleanup()
})

test('a compaction probe bypasses the cooldown after a pressure check', async () => {
  const cwd = await mkdtemp(join(tmpdir(), 'guard-force-'))
  const activations = []
  const services = {
    ...forkServices(activations),
    tokenMeter: { measure: () => ({ totalTokens: 700 }) },
  }
  const harness = createHarness(cwd, { services })
  apply(harness.ctx, {
    enabled: true,
    autoProbe: true,
    pressureProbe: true,
    pressureThreshold: 0.6,
    probeDelayMs: 0,
    cooldownMs: 600000,
    rootsOnly: true,
    injectAdvice: true,
    handoffDir: '.dsh-handoff',
  })

  harness.feed({
    type: 'request/context',
    seq: 1,
    time: 1000,
    data: { provider: 'deepseek', model: 'deepseek-flash', contextWindow: 1000 },
  })
  harness.feed({ type: 'turn/end', seq: 2, time: 2000, data: { turn: 1 } })
  await new Promise((resolve) => setTimeout(resolve, 30))
  assert.equal(activations.length, 1, 'pressure crossing the threshold runs one check')

  // The pressure check just ran (inside the 10-minute cooldown). A compaction
  // rewrites working memory, so its probe must still run.
  harness.feed(summary(3))
  harness.feed(end(4))
  await new Promise((resolve) => setTimeout(resolve, 30))
  assert.equal(activations.length, 2, 'compaction probe bypasses the cooldown')
  for (const cleanup of harness.cleanups) cleanup()
})

test('a running agent receives the red verdict through the inbox, with no question', async () => {
  const cwd = await mkdtemp(join(tmpdir(), 'guard-offer-'))
  const activations = []
  const harness = createHarness(cwd, { services: forkServices(activations, 'red') })
  // Running agents get the zero-cost inject path (it lands in the current run).
  harness.agent.status = 'running'
  apply(harness.ctx, {
    enabled: true,
    autoProbe: false,
    probeDelayMs: 0,
    cooldownMs: 0,
    rootsOnly: true,
    injectAdvice: true,
    handoffDir: '.dsh-handoff',
  })

  const result = await harness.commands.get('guard').handler({ agent: harness.agent, rawInput: 'check' })
  assert.equal(result.kind, 'success')
  assert.match(result.text, /判定：RED/)
  // Only the verdict notice: the yes/no question lives in the composer popup,
  // driven by the projection, not in an injected chat message.
  assert.equal(harness.injections.length, 1)
  assert.ok(!harness.injections[0].content[0].text.includes('要我写交接单'))
  for (const cleanup of harness.cleanups) cleanup()
})

test('red verdict wakes an idle agent so the popup state is committed', async () => {
  const cwd = await mkdtemp(join(tmpdir(), 'guard-red-wake-'))
  const harness = createHarness(cwd, { services: forkServices([], 'red') })
  harness.agent.status = 'idle'
  apply(harness.ctx, {
    enabled: true,
    autoProbe: false,
    probeDelayMs: 0,
    cooldownMs: 0,
    rootsOnly: true,
    injectAdvice: true,
    handoffDir: '.dsh-handoff',
  })

  const result = await harness.commands.get('guard').handler({ agent: harness.agent, rawInput: 'check' })
  assert.equal(result.kind, 'success')
  // inject() would only commit on the next step; a red verdict must be durable
  // immediately (the composer popup reads it from the projection).
  assert.equal(harness.injections.length, 0)
  assert.equal(harness.followups.length, 1)
  assert.match(harness.followups[0].content[0].text, /交接哨兵/)
  assert.equal(harness.followups[0].role, 'user')
  for (const cleanup of harness.cleanups) cleanup()
})

test('/guard handoff asks the model to write the document itself', async () => {
  const cwd = await mkdtemp(join(tmpdir(), 'guard-handoff-ask-'))
  const harness = createHarness(cwd, { services: forkServices([]) })
  apply(harness.ctx, {
    enabled: true,
    autoProbe: false,
    probeDelayMs: 0,
    cooldownMs: 0,
    rootsOnly: true,
    injectAdvice: true,
    handoffDir: '.dsh-handoff',
  })

  const result = await harness.commands.get('guard').handler({ agent: harness.agent, rawInput: 'handoff' })
  assert.equal(result.kind, 'success')
  assert.match(result.text, /已把写交接单的请求交给模型/)
  assert.equal(harness.followups.length, 1)
  const prompt = harness.followups[0].content[0].text
  assert.match(prompt, /DSH-CONTEXT-GUARD:HANDOFF/)
  assert.match(prompt, /目标与完成标准/)
  assert.match(prompt, /关键决策与理由/)
  assert.match(prompt, /已知坑与失败尝试/)
  assert.match(prompt, /下一步/)
  assert.match(prompt, /约束/)
  assert.match(prompt, /不允许用“未提供\/待补充”占位/)
  for (const cleanup of harness.cleanups) cleanup()
})

test('the handoff decision endpoint accepts yes and wakes the model', async () => {
  const cwd = await mkdtemp(join(tmpdir(), 'guard-route-'))
  const routes = []
  const services = {
    ...forkServices([]),
    webServer: { register: (definition) => { routes.push(definition); return () => {} } },
  }
  const harness = createHarness(cwd, { services })
  apply(harness.ctx, {
    enabled: true,
    autoProbe: false,
    probeDelayMs: 0,
    cooldownMs: 0,
    rootsOnly: true,
    injectAdvice: true,
    handoffDir: '.dsh-handoff',
  })

  assert.equal(routes.length, 1)
  assert.equal(routes[0].path, '/api/dsh-context-guard/handoff')

  const response = { code: 0, body: '' }
  const res = {
    writeHead(code) { response.code = code },
    end(body) { response.body = String(body) },
  }
  const req = {
    method: 'POST',
    headers: { host: '127.0.0.1:5000', origin: 'http://127.0.0.1:5000' },
    on(event, handler) {
      if (event === 'data') handler(Buffer.from(JSON.stringify({ sessionId: harness.session.id, decision: 'yes' })))
      if (event === 'end') handler()
      return this
    },
  }
  await routes[0].handler(req, res)
  assert.equal(response.code, 200)
  assert.match(response.body, /"ok":true/)
  assert.equal(harness.followups.length, 1)
  assert.match(harness.followups[0].content[0].text, /DSH-CONTEXT-GUARD:HANDOFF/)
  for (const cleanup of harness.cleanups) cleanup()
})

test('step interval triggers periodic checks', async () => {
  const cwd = await mkdtemp(join(tmpdir(), 'guard-steps-'))
  const activations = []
  const harness = createHarness(cwd, { services: forkServices(activations) })
  apply(harness.ctx, {
    enabled: true,
    autoProbe: false,
    pressureProbe: false,
    stepProbeInterval: 2,
    probeDelayMs: 0,
    cooldownMs: 0,
    rootsOnly: true,
    injectAdvice: true,
    handoffDir: '.dsh-handoff',
  })

  harness.feed({ type: 'step/end', seq: 1, time: 1000, data: { step: 1 } })
  harness.feed({ type: 'step/end', seq: 2, time: 2000, data: { step: 2 } })
  await new Promise((resolve) => setTimeout(resolve, 40))

  assert.equal(activations.length, 1)
  for (const cleanup of harness.cleanups) cleanup()
})

// Shared, synthetic host-adapter oracle. Stub model selections exercise the
// real plugin control flow but are not evidence about a real model's quality.
test('issue 46 shared handoff integrity fixtures through DSH host hooks', async t => {
  const cases = JSON.parse(await readFile(new URL('../../tests/compat-handoff/cases.json', import.meta.url), 'utf8'))
  for (const c of cases) {
    await t.test(c.id, async t => {
      if (c.id === 'missing-simple-ban') {
        const r = await handoffCheck(t, handoffBody, { pin: c.source })
        assert.equal(r.status, 'repaired')
        assert.equal(r.edits.length, c.edits)
        assert.ok(r.content.includes('- ' + c.source))
        return
      }
      const body = wholeDraft.replace(scopeSummary, c.scope).replace(reverse, c.decision)
      const common = { users: [c.source], noPin: true }
      const llm = c.id === 'same-task-two-deviations' ? reviewer(selectEvery, selectEvery, okReview)
        : c.id === 'already-faithful' ? reviewer(okReview) : undefined
      const r = await handoffCheck(t, body, { ...common, llm })
      assert.equal(r.edits.length, c.edits)
      if (c.edits) {
        assert.equal(r.status, 'repaired')
        assert.equal(r.content, body.replace(c.scope, c.expectedScope).replace(c.decision, c.expectedDecision))
      } else {
        assert.equal(r.content, body)
        assert.equal(r.status, llm ? 'verified' : 'pending')
      }
    })
  }
})
