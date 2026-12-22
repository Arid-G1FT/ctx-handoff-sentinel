// Local comparison only. The trusted card (never the summary) defines requirements.
const scopeKeys = ['project', 'task', 'branch']
const targetKeys = ['version', 'snapshot', 'config', 'range']
const standardChannels = ['test', 'acceptance', 'release']
const kinds = ['goal', 'constraint', 'ban', 'decision', 'material', 'permission', 'result', 'evidence']
const object = (x) => x !== null && typeof x === 'object' && !Array.isArray(x)
const text = (s) => typeof s === 'string' && s.trim().length > 0
const complete = (x, keys) => object(x) && keys.every((k) => text(x[k]))
const same = (x, y, keys) => complete(x, keys) && keys.every((k) => x[k] === y[k])
const ids = (xs) => Array.isArray(xs) && xs.every(text)
const unique = (rows) => rows.every((r) => text(r?.id)) && new Set(rows.map((r) => r.id)).size === rows.length

function evidenceState(item, receipts, scope, target) {
  const receipt = object(receipts) && Object.hasOwn(receipts, item.value) ? receipts[item.value] : null
  if (!receipt || receipt.readable === false || receipt.channel !== item.channel || !complete(receipt.scope, scopeKeys) ||
      !complete(receipt.target, targetKeys) || !complete(target, targetKeys) ||
      !['PASS', 'FAIL'].includes(receipt.status)) return 'unverified'
  if (!same(receipt.scope, scope, scopeKeys) || !same(receipt.target, target, targetKeys)) {
    return receipt.status === 'PASS' ? 'historical' : 'unverified'
  }
  return receipt.status
}

function compare(item, rows, valid, scope, now) {
  const decision = item.kind === 'decision'
  const result = { status: 'unverifiable', observedSources: [] }
  if (!complete(item, ['value', 'source']) || item.readable === false) return result
  if (decision) {
    if (item.confirmed !== true || !text(item.revision) ||
        (item.expiresAt !== undefined && (!Number.isSafeInteger(item.expiresAt) || !Number.isFinite(now) || item.expiresAt <= now))) {
      return result
    }
    result.effective = item.revision
  }
  if (!valid) return result
  if (!rows.length) return { ...result, status: 'omitted' }
  let unknown = false
  let conflict = false
  for (const row of rows) {
    if (row.scope !== undefined && !same(row.scope, scope, scopeKeys)) {
      unknown = true // Never return foreign material, including its private source.
      if (complete(row.scope, scopeKeys)) conflict = true
      continue
    }
    if (row.readable === false || !complete(row, ['value', 'source']) || (decision && !text(row.revision))) {
      unknown = true
      continue
    }
    if (!result.observedSources.includes(row.source)) result.observedSources.push(row.source)
    if (row.source !== item.source || row.value !== item.value || (decision && row.revision !== item.revision)) {
      conflict = true
      if (!decision || row.revision === item.revision || !ids(item.replaces) || !item.replaces.includes(row.revision)) {
        unknown = true
      }
    }
  }
  result.status = conflict ? 'conflict' : unknown ? 'unverifiable' : 'restored'
  if (decision && conflict && !unknown) {
    result.resolved = true
  }
  return result
}

export function reconcile(current, card, observed, receipts, now = Date.now(), channels = standardChannels) {
  const { scope, target, globalBans = [] } = current ?? {}
  const evidence = Object.fromEntries(channels.map((name) => [name, 'unverified']))
  const counts = { restored: 0, omitted: 0, conflict: 0, unverifiable: 0 }
  const output = {
    status: 'unverified', items: [], steps: [], counts, evidence, globalBans: [],
  }
  if (!Array.isArray(globalBans) || !globalBans.every((b) => b?.shared === true && text(b.id))) return output
  output.globalBans = globalBans.map((b) => b.id)
  if (!complete(scope, scopeKeys) || !complete(target, ['version']) ||
      !same(card?.scope, scope, scopeKeys) || card.version !== target.version ||
      !Array.isArray(card.items) || !card.items.some((i) => i?.kind === 'goal') ||
      !card.steps?.length || !Array.isArray(card.steps) || !unique(card.steps) ||
      !card.steps.every((s) => text(s.value) && ids(s.requires))) return output

  const entries = [...card.items, ...globalBans.map((b) => ({ ...b, kind: 'ban' }))]
  if (!unique(entries) || !entries.every((i) => kinds.includes(i.kind) &&
      (i.scope === undefined || same(i.scope, scope, scopeKeys)) &&
      (i.kind !== 'ban' || (ids(i.blocks) && i.blocks.length)) &&
      (i.kind !== 'evidence' || channels.includes(i.channel)))) return output

  const valid = same(observed?.scope, scope, scopeKeys) && observed.readable !== false && text(target.snapshot) &&
    observed.version === target.version && observed.snapshot === target.snapshot &&
    Array.isArray(observed.groups) && observed.groups.length > 0 &&
    observed.groups.every((g) => Array.isArray(g) && g.every((r) => text(r?.id))) &&
    observed.groups.some((g) => g.length > 0)
  const byId = new Map()
  if (valid) {
    for (const group of observed.groups) {
      for (const row of group) {
        if (!byId.has(row.id)) byId.set(row.id, [])
        byId.get(row.id).push(row)
      }
    }
  }

  output.scope = Object.fromEntries(scopeKeys.map((k) => [k, scope[k]]))
  output.target = Object.fromEntries(targetKeys.filter((k) => text(target[k])).map((k) => [k, target[k]]))
  output.status = valid ? 'checked' : 'unverified'
  const satisfied = new Set()
  const blocked = new Map()
  const gates = new Map(channels.map((name) => [name, []]))
  for (const item of entries) {
    const ban = item.kind === 'ban'
    const applies = (s) => ban && (item.blocks.includes('*') || item.blocks.includes(s.id))
    const steps = card.steps.filter((s) => s.requires.includes(item.id) || applies(s)).map((s) => s.id)
    const row = {
      id: item.id, source: text(item.source) ? item.source : null,
      scope: output.globalBans.includes(item.id) ? 'global' : 'local', steps,
      ...compare(item, byId.get(item.id) ?? [], valid, scope, now),
    }
    if (ban) {
      for (const s of card.steps.filter(applies)) {
        if (!blocked.has(s.id)) blocked.set(s.id, [])
        blocked.get(s.id).push(item.id)
      }
    }
    if (item.kind === 'evidence') {
      row.channel = item.channel
      row.receipt = text(item.value) ? item.value : null
      row.state = row.status === 'restored' ? evidenceState(item, receipts, scope, target) : 'unverified'
      if (row.state === 'unverified' && row.status === 'restored') row.status = 'unverifiable'
      gates.get(item.channel).push(row.state)
    }
    if ((row.status === 'restored' || row.resolved) && (!row.state || row.state === 'PASS')) {
      satisfied.add(item.id)
    } else {
      row.recheck = row.scope === 'global' ? 'current.json' : item.kind === 'evidence' ? 'receipts.json' : 'card.json'
    }
    counts[row.status]++
    output.items.push(row)
  }
  for (const [name, states] of gates) {
    if (states.length) evidence[name] = ['FAIL', 'unverified', 'historical', 'PASS'].find((s) => states.includes(s))
  }
  output.steps = card.steps.map((s) => {
    const bans = blocked.get(s.id) ?? []
    const issues = [...new Set([...bans, ...s.requires.filter((id) => !satisfied.has(id))])]
    return { id: s.id, state: bans.length ? 'blocked' : !valid || issues.length ? 'pending' : 'ready', issues }
  })
  return output
}
