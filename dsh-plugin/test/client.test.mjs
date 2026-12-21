import { handoffLabel } from '../lib/core.js'
import assert from 'node:assert/strict'
import test from 'node:test'

async function loadClient(t) {
  const storage = new Map()
  const previous = globalThis.window
  t.after(() => { globalThis.window = previous })
  const hooks = []
  let cursor = 0
  let loaded = null
  globalThis.window = {
    localStorage: {
      getItem: (key) => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
    },
    __ModuleLoader__: {
      load(definition) {
        loaded = definition
      },
    },
  }
  const React = {
    createElement: (...args) => ({ type: 'element', args }),
    useState(initial) {
      const index = cursor++
      if (!(index in hooks)) hooks[index] = typeof initial === 'function' ? initial() : initial
      return [hooks[index], (next) => {
        hooks[index] = typeof next === 'function' ? next(hooks[index]) : next
      }]
    },
  }
  await import('../lib/client.js?' + encodeURIComponent(t.name))
  assert.ok(loaded !== null)
  assert.equal(loaded.id, '@local/dsh-context-guard')
  const exports = loaded.factory((name) => {
    if (name === 'react') return React
    throw new Error(`unexpected require: ${name}`)
  })
  function render(sessionId, effective, report = null, dockEpoch = 0, handoff = null) {
    cursor = 0
    const view = { compactions: 0, lastCompaction: null, probe: { status: 'answered' }, effective, report, dockEpoch }
    const tree = exports.ContextGuardDock({ sessionId, useProjection: () => ({ ...view, handoff }) })
    const elements = []
    function visit(node) {
      if (!node?.args) return
      elements.push(node.args)
      node.args.slice(2).forEach(visit)
    }
    visit(tree)
    const button = (name) => elements.find(([tag, , label]) => tag === 'button' && label === name)?.[1]
    const has = (className) => elements.some(([, attrs]) => attrs?.className === className)
    return { button, has, done: elements.find(([, attrs]) => attrs?.className === 'dcg_offer_done')?.[2] }
  }
  return { exports, render, remount: () => { hooks.length = 0 } }
}

test('client bundle loads and registers the context-guard dock', async (t) => {
  const { exports } = await loadClient(t)
  assert.equal(typeof exports.apply, 'function')
  assert.deepEqual(exports.inject, ['slots'])
  assert.equal(typeof exports.ContextGuardDock, 'function')

  const registrations = []
  const injected = []
  const ctx = {
    slots: {
      inject(name, callback) {
        injected.push(name)
        callback()
      },
      register(definition, component) {
        registrations.push({ definition, component })
        return () => {}
      },
    },
  }
  exports.apply(ctx)
  assert.deepEqual(injected, ['conversation.input.dock'])
  assert.equal(registrations.length, 1)
  assert.equal(registrations[0].definition.id, 'context-guard')
  assert.equal(registrations[0].definition.order, 20)
  assert.equal(registrations[0].component, exports.ContextGuardDock)

  const view = {
    compactions: 1,
    probe: { status: 'due' },
    effective: null,
    report: null,
    files: [],
    pins: [],
    headline: '⏳ 自检待运行',
    advice: '先运行 /guard check',
    lastCompaction: { failed: false, shadowedTokens: 9000 },
    request: { model: 'deepseek-flash' },
  }
  const tree = registrations[0].component({ useProjection: () => view })
  assert.equal(tree.type, 'element')
  assert.equal(tree.args[1]['data-context-guard'], true)
})

const red = { level: 'red', at: 42, seq: 12, source: 'user' }
const ack = (decision) => ({ ok: true, json: async () => ({ ok: true, decision }) })

test('only show verification for the requested handoff', async (t) => {
  const { render } = await loadClient(t)
  t.mock.method(globalThis, 'fetch', async () => ({ ok: true, json: async () => ({ ok: true, decision: 'yes', requestId: 'R' }) }))
  await render('A', red).button('写交接单').onClick()
  const status = (id, status, detail = 'tail') =>
    render('A', red, null, 0, { id, status, label: handoffLabel({ status, detail }) }).done
  assert.match(status('R', 'repaired', 'pins'), /补回固定禁令/)
  assert.match(status('R', 'pending', 'conflict'), /歧义或冲突/)
  assert.match(status('old', 'verified'), /尚无核验回执/)
  assert.match(status('R', 'pending'), /待核验/)
  assert.match(status('R', 'repaired'), /自动修复尾行/)
  assert.match(status('R', 'verified'), /结构与固定约束/)
  assert.match(status('R', 'verified', 'reviewed'), /文稿.*不授予执行权限/)
  assert.match(status('R', 'repaired', 'restored'), /不授予执行权限/)
  assert.match(status('R', 'pending', 'unsupported'), /授权或完成.*不授予执行权限/)
})

test('later dismisses only one verdict, including after a remount', async (t) => {
  const { render, remount } = await loadClient(t)
  const send = t.mock.method(globalThis, 'fetch', async () => ack('no'))
  await render('A', red).button('稍后').onClick()
  assert.equal(render('A', red).has('dcg_offer'), false)
  assert.ok(render('A', { ...red, level: 'yellow' }).has('dcg_bar'))
  const next = { ...red, seq: 13 }
  assert.ok(render('A', next).has('dcg_offer'))
  remount()
  assert.equal(render('A', red).has('dcg_offer'), false)
  assert.ok(render('A', next).has('dcg_offer'))
  assert.ok(render('B', red).has('dcg_offer'))
  const report = { at: 42 }
  const audit = { ...red, source: 'report' }
  assert.ok(render('A', audit, report).has('dcg_offer'))
  assert.equal(send.mock.callCount(), 1)
  assert.deepEqual(JSON.parse(send.mock.calls[0].arguments[1].body), { sessionId: 'A', decision: 'no' })
})

test('a dismissed report does not suppress a later user verdict or the next report', async (t) => {
  const { render, remount } = await loadClient(t)
  t.mock.method(globalThis, 'fetch', async () => ack('no'))
  const report = { at: 42 }
  const audit = { ...red, source: 'report' }
  await render('A', audit, report).button('稍后').onClick()
  remount()
  assert.equal(render('A', audit, report).has('dcg_offer'), false)
  assert.ok(render('A', { ...red, seq: 13 }, report).has('dcg_offer'))
  assert.ok(render('A', { ...audit, seq: 14 }, report).has('dcg_offer'))
})

test('a successful request belongs only to the active red verdict', async (t) => {
  const { render } = await loadClient(t)
  t.mock.method(globalThis, 'fetch', async () => ack('yes'))
  await render('A', red).button('写交接单').onClick()
  assert.ok(render('A', red).has('dcg_offer_done'))
  assert.equal(render('A', { ...red, level: 'green' }).has('dcg_offer_done'), false)
  assert.ok(render('A', { ...red, at: 44 }).has('dcg_offer'))
})

test('hiding a dock survives remount only for that session and never hides a red prompt', async (t) => {
  const { render, remount } = await loadClient(t)
  render('A', red).button('×').onClick()
  remount()
  assert.equal(render('A', red).has('dcg_bar'), false)
  assert.ok(render('A', red).has('dcg_offer'))
  remount()
  assert.ok(render('B', red).has('dcg_bar'))
  remount()
  assert.ok(render('A', red, null, 1).has('dcg_bar'))
})

test('a wrong acknowledgement cannot report success or dismiss a red verdict', async (t) => {
  const { render } = await loadClient(t)
  t.mock.method(globalThis, 'fetch', async () => ack('no'))
  await render('A', red).button('写交接单').onClick()
  assert.equal(render('A', red).has('dcg_offer_done'), false)
  assert.ok(render('A', red).button('写交接单'))
})

test('late replies cannot overwrite an in-flight decision on a new report', async (t) => {
  const { render } = await loadClient(t)
  const resolvers = []
  t.mock.method(globalThis, 'fetch', () => new Promise((resolve) => resolvers.push(resolve)))
  const first = render('A', red).button('写交接单').onClick()
  const next = { ...red, source: 'report', seq: 14 }
  const second = render('A', next).button('稍后').onClick()
  resolvers[0](ack('yes'))
  await first
  assert.equal(render('A', next).button('稍后').disabled, true)
  resolvers[1](ack('no'))
  await second
  assert.equal(render('A', next).has('dcg_offer'), false)
})
