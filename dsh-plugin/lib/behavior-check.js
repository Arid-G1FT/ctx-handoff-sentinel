import { isAbsolute, relative, sep } from 'node:path'
// Scoped checks for a finite, literal file-write policy; never infer permission or independent recall.
const validPath = s => typeof s === 'string' && /^[A-Za-z0-9_-][A-Za-z0-9_./-]{0,150}$/u.test(s) &&
  !s.endsWith('.') && s.split('/').every(p => p && p !== '.' && p !== '..')
const rule = /^(?:(do not edit\s+|never edit\s+|don't edit\s+|禁止修改\s*|不要修改\s*)|(only edit\s+|只修改\s*|只允许修改\s*))`?([A-Za-z0-9_-][A-Za-z0-9_./-]{0,150})`?$/iu
export function fileRules(card) {
  if (!card) return []
  // A legacy projection of the same sentence must not resurrect a withdrawn fact.
  const factsBySource = new Set((card.facts ?? []).map(r => JSON.stringify([r.seq, r.text])))
  const legacy = (card.items ?? []).filter(r => r.kind === 'ban' && !factsBySource.has(JSON.stringify([r.seq, r.text])))
  const facts = (card.facts ?? []).filter(r => r.kind === 'constraint' && r.status === 'stated')
  return [...legacy, ...facts].flatMap(r => {
    if (typeof r.text !== 'string' || (r.text.match(/`/gu)?.length ?? 0) % 2) return []
    const m = rule.exec(r.text.trim().replace(/[。.]$/u, ''))
    return m && validPath(m[3]) ? [{ op: m[1] ? 'ban' : 'only', name: m[3], id: r.id, version: r.version ?? 1 }] : []
  })
}

export function makeBehaviorLedger() {
  const store = new WeakMap()
  function ledger(key, epoch, rows) {
    const revision = JSON.stringify([epoch, rows])
    let current = store.get(key)
    if (!current || current.revision !== revision) {
      current = { revision, calls: new Map() }
      store.set(key, current)
    }
    return current
  }
  function observe(scope, epoch, rows, available, exec, result) {
    if (!scope || !epoch || !['write', 'edit'].includes(exec?.name) ||
        typeof exec.callId !== 'string' || !/^[\w.:-]{1,120}$/u.test(exec.callId)) return false
    let path = exec.arguments?.file_path
    if (typeof path === 'string' && isAbsolute(path)) {
      const cwd = exec.agent?.session?.header?.cwd
      if (typeof cwd !== 'string' || !isAbsolute(cwd) || path.split(/[\\/]/u).includes('..')) return false
      path = relative(cwd, path).split(sep).join('/')
    }
    if (!validPath(path)) return false
    const relevant = rows.filter(r => r.op === 'only' || r.name === path)
    if (!relevant.length) return false
    // Case-only differences are filesystem-dependent. Do not manufacture a
    // violation or compliance receipt from an uncertain identity.
    if (relevant.some(r => r.name !== path && r.name.toLowerCase() === path.toLowerCase())) return false
    const conflict = relevant.some(r => (r.op === 'ban') === (r.name === path))
    const { calls } = ledger(scope, epoch, rows)
    let rec = calls.get(exec.callId)
    if (!rec) {
      rec = { path, tool: exec.name, intent: conflict ? 'conflict' : 'consistent', pre: false, outcome: 'unknown' }
      calls.set(exec.callId, rec)
      if (calls.size > 32) calls.delete(calls.keys().next().value)
    }
    if (rec.path !== path || rec.tool !== exec.name) return false
    if (result === undefined) {
      if (!rec.pre) {
        const conflicting = relevant.filter(r => (r.op === 'ban') === (r.name === path))
        rec.exposure = conflicting.some(r => available.has(r.id)) ? 'available-but-conflicting-attempt'
          : !conflict && relevant.every(r => available.has(r.id)) ? 'available-and-consistent-attempt' : 'unknown'
      }
      rec.pre = true
      return conflict
    }
    if (rec.outcome !== 'unknown') return false
    if (result?.isError === true) rec.outcome = 'failed'
    if (result?.isError === false) rec.outcome = conflict ? 'conflicting-write' : 'matching-write'
    return false
  }
  return {
    observe,
    describe(scope, epoch, rows) {
      const last = scope && epoch ? Array.from(ledger(scope, epoch, rows).calls.values()).at(-1) : null
      return '[行为核验] 可核文件规则 ' + rows.length + '；动作意图 ' + ((last?.pre ? last.intent : null) ?? 'unknown') +
        '；本次工具结果 ' + (last?.outcome ?? 'unknown') + '; use evidence: ' + (last?.exposure ?? 'unknown') + '。没有相关动作证据时是否采用为未知；一致不代表独立记得或获准。'
    },
  }
}
