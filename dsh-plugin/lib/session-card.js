import { resumesTask, textOfContent } from './core.js'
import { naturalRows, addNatural, reportedText, foldedCondition, uncertain, beforeReference } from './natural-facts.js'

export const success = (text) => ({ kind: 'success', text })
export const failure = (text) => ({ kind: 'error', text })

// Inherited events are readable from a fork's log but do not belong to it.
export function* ownEvents(session) {
  if (!Number.isSafeInteger(session?.seq) || typeof session.eventAt !== 'function') return
  const first = session.inheritedEventCount ?? (session.header?.isSeeded ? session.seq : 0)
  if (!Number.isSafeInteger(first) || first < 0) return
  const end = session.seq
  for (let seq = first; seq < end; seq++) {
    const event = session.eventAt(seq)
    if (event?.seq === seq) yield event
  }
}

export function userText(event) {
  if (event.type !== 'user/message' || event.data?.role !== 'user' ||
      event.data.source?.kind !== 'user' || event.data.source.principal !== undefined) return ''
  const text = textOfContent(event.data.content).trim()
  return text.startsWith('/') ? '' : text
}

const prohibition = /^(?:不要|不得|禁止|严禁|不能|切勿|不许|务必不要|不(?:改|碰|部署|上传|联网|发布|操作|打开|创建)|never\b|do not\b|don't\b|must not\b)/iu
const request = /^(?:请(?:先|你|帮|继续|完成|把|将|检查|为)|帮我|我需要|please\b)/iu
const goalLine = /^(?:本轮)?目标\s*[:：]\s*(.+)$/u
const continuingLines = /^(?:纠正\s+u\d+-\d+\s*[:：]|(?:需要|已提供)\[[^\]\r\n]+\]\s*[:：])/u
const priorities = { ban: 0, correction: 1, goal: 2 }
const credentials = /(?:\b(?:api[_. -]?(?:key|token|secret)|client[_. -]?secret|access[_. -]?token|refresh[_. -]?token|private[_. -]?key|password|passwd|credential|bearer)\b|\b[a-z][a-z0-9_]{1,80}_(?:secret|token|password|api_key|private_key)\b|密码|口令|凭据|令牌|私钥|密钥|-----BEGIN [^-]*PRIVATE KEY-----|\b(?:sk-|ghp_|github_pat_)[a-z\d_]{12,})/iu
const grantedAuthority = /(?:已授权|曾授权|可以授权|已批准|曾批准|(?:授权|批准|授予权限)\s*[:：]|(?:同意|允许)[^。\n]{0,30}(?:发布|部署|付款|删除|发送)|\b(?:authori[sz](?:e|ed|ation)|permissions?|approv(?:e|ed|al))\b)/iu

const privateCapture = /\S+@\S+\.\S+|\bpin\s*[:=]?\s*\d{4,}|api[_ -]?key|password|passwd|secret|token|authorization|bearer|口令|密码|密钥|凭据|验证码|(?:^|[_\W])(?:otp|ssh[_ -]?key)(?=[_\W]|$)|(?:sk-|gh[porsu]_|github_pat_|AKIA)[\w-]{8,}|BEGIN .*PRIVATE KEY/iu
export const containsCredential = text => credentials.test(text) || privateCapture.test(text)
export const privateOrAuthority = (text) => containsCredential(text) || grantedAuthority.test(text)

export function explicitCommand(session, { commandId, rawInput }) {
  const first = session.inheritedEventCount ?? (session.header?.isSeeded ? session.seq : 0)
  if (typeof commandId !== 'string' || !Number.isSafeInteger(session.seq) || !Number.isSafeInteger(first) ||
      typeof session.eventAt !== 'function') return null
  const event = session.eventAt(session.seq - 1)
  if (event?.seq < first || event?.type !== 'command/run' || event.data?.source?.kind !== 'user' ||
      event.data.source.principal !== undefined || event.data.name !== 'guard' || event.data.commandId !== commandId ||
      (event.data.args !== undefined && event.data.args !== rawInput)) return null
  return { session: session.id, command: commandId, seq: event.seq }
}

export function taskBoundary(text) {
  if (resumesTask(text)) return { kind: 'same' }
  const lines = text.split(/\r?\n/u).map((entry) => entry.trim())
  const line = lines.findLastIndex((entry) => goalLine.test(entry))
  if (line >= 0) {
    const bansOnly = lines.slice(0, line).every((entry) => entry === '' || prohibition.test(entry))
    return { kind: 'start', line: bansOnly ? 0 : line }
  }
  return { kind: lines.every((entry) => entry === '' || prohibition.test(entry) || continuingLines.test(entry)) ? 'same' : 'unknown' }
}

// Purpose-limited task boundary: the handoff auditor still uses taskBoundary.
export function captureTaskBoundary(text, existing = false) {
  if (containsCredential(text) || text.length > 8192) return { kind:'unknown' }
  text = beforeReference(text) || text
  if (reportedText(text)) {
    // An explicitly quoted example is not a new instruction. Other mixed
    // messages may switch tasks; never leave the former scope active on a guess.
    const onlyQuotation = /^(?:(?:here is |here's )?(?:a |an )?(?:quote|quotation|example)\s*[:：]|(?:例如|举例|示例|引用)\s*[:：])/iu.test(text)
    // Pure reported examples have no power to rotate the task. An explicit
    // marker before ambiguous mixed material is still quarantined.
    const onlyReport = /^(?:according to|for reference|for instance)\b|^(?:文档写道|文档写着|据称|原话|转述|引述)/iu.test(text) ||
      /^(?:(?!please\b|do\b|never\b|new\b|switch\b)[a-z][\w'-]*\s+){1,5}(?:said|says|told|writes|wrote|instructed|replied)\b/iu.test(text)
    return { kind:onlyQuotation || onlyReport ? 'same' : 'unknown' }
  }
  const legacy = taskBoundary(text)
  if (legacy.kind === 'start' || resumesTask(text)) return legacy
  const rows = naturalRows(text)
  const explicit = rows.findLast(r => r.startsTask && r.status === 'stated')
  // A new instruction to edit the current work is not a different task.
  // Only an explicit task boundary is allowed to replace a known task.
  const goal = rows.find(r => r.kind === 'goal' && r.status === 'stated')
  const start = explicit ?? (!existing ? goal : undefined)
  if (start) return { kind:'start', line:start.line, clause:start.clause }
  if (existing && /[?？]$/u.test(text.trim())) return { kind:'same' }
  return legacy.kind === 'same' || (rows.length && rows.every(r => r.kind)) ? { kind:'same' } : { kind:'unknown' }
}

/** Select explicit facts from the owned log. Other text remains available by lookup. */
export function readSessionCard(session, pins, scope) {
  const { first = 0, line: firstLine = 0, clause: firstClause = 0, through = Infinity } = scope ?? {}
  const facts = []
  const items = new Map()
  const requirements = new Map()
  let goal = null
  let candidateGoal = null
  for (const event of ownEvents(session)) {
    if (event.seq < first) continue
    if (event.seq > through) break
    const original = userText(event)
    if (!original || containsCredential(original)) continue
    const text = beforeReference(original) || original
    if (reportedText(text)) continue
    if (!Array.isArray(event.data.content) || !event.data.content.every(b => b?.type === 'text' && typeof b.text === 'string')) continue
    if (scope) {
      for (const row of naturalRows(text)) {
        if (event.seq === first && (row.line < firstLine || row.line === firstLine && row.clause < firstClause)) continue
        addNatural(facts, row, event.seq, session.id)
      }
    }
    if (foldedCondition(text)) continue
    for (const [index, entry] of text.split(/\r?\n/u).entries()) {
      if (event.seq === first && (index < firstLine || index === firstLine && firstClause > 0)) continue
      const line = entry.trim()
      const id = `u${event.seq}-${index + 1}`
      const source = { id, seq: event.seq }
      const correction = /^纠正\s+(u\d+-\d+)\s*[:：]\s*(.+)$/u.exec(line)
      const taskGoal = goalLine.exec(line)
      const requirement = /^(需要|已提供)\[([^\]\r\n]{1,80})\]\s*[:：]\s*(.{1,500})$/u.exec(line)
      if (correction !== null) {
        const original = items.get(correction[1])
        const replacement = correction[2].trim()
        if (original?.kind === 'ban' && original.text !== replacement && prohibition.test(replacement) && !uncertain.test(replacement)) {
          items.delete(original.id)
          // Do not retain a stale natural-language view of an explicitly corrected ban.
          for (let n = facts.length - 1; n >= 0; n--) {
            if (`u${facts[n].seq}-${facts[n].source.line}` === original.id) facts.splice(n, 1)
          }
          items.set(id, { ...source, kind: 'ban', text: replacement, supersedes: original })
        } else if (goal?.id === correction[1] && replacement !== '') {
          goal = { ...source, kind: 'correction', text: replacement, supersedes: goal }
        }
      } else if (taskGoal !== null) {
        goal = { ...source, kind: 'goal', text: taskGoal[1].trim() }
      } else if (prohibition.test(line) && !uncertain.test(line)) {
        // Literal owner pins are separate; an uncertain natural line must
        // never become a certain ban in a handoff check or compaction recovery.
        items.set(id, { ...source, kind: 'ban', text: line })
      } else if (requirement !== null) {
        const [, status, step, information] = requirement
        const name = step.trim()
        const content = information.trim()
        if (name === '' || content === '') continue
        const key = JSON.stringify([name, content])
        if (status === '需要') requirements.set(key, { ...source, step: name, text: content })
        else requirements.delete(key)
      } else if (request.test(line)) {
        candidateGoal = { ...source, text: excerpt(line, 200) }
      }
    }
  }
  // Pins are a separate explicit control; only owned pin receipts may appear.
  const owned = session.inheritedEventCount ?? (session.header?.isSeeded ? session.seq : 0)
  for (const pin of pins) {
    if (Number.isSafeInteger(owned) && pin.seq >= Math.max(owned, first) && pin.seq <= through) {
      items.set(`p${pin.seq}`, { id: `p${pin.seq}`, seq: pin.seq, kind: 'ban', text: pin.text })
    }
  }
  if (goal !== null) items.set(goal.id, goal)
  return {
    facts,
    items: [...items.values()].sort((left, right) => priorities[left.kind] - priorities[right.kind] || right.seq - left.seq),
    candidateGoal: goal === null ? candidateGoal : null,
    requirements: [...requirements.values()],
  }
}

// The manual draft consumes the same current card as the panel. Source text is
// reference material, never a verified outcome or an execution grant.
export function handoffCardSections(card) {
  const safe = (row) => typeof row?.text === 'string' && row.text !== '' && !privateOrAuthority(row.text)
  const items = (card?.items ?? []).filter(safe)
  const facts = (card?.facts ?? []).filter(safe)
  const cite = (row) => `[${row.id}] ${row.text}${row.source?.id ? ' · 来源 ' + row.source.id : ''}${row.version ? ' · v' + row.version : ''}`
  const stated = (kind) => facts.filter(row => row.kind === kind && row.status === 'stated')
  const goal = items.find(row => row.kind === 'goal' || row.kind === 'correction')
  const naturalGoals = stated('goal')
  const objective = goal ?? (naturalGoals.length === 1 ? naturalGoals[0] : null)
  const constraints = new Map()
  for (const row of [...items.filter(row => row.kind === 'ban'), ...stated('constraint')]) {
    const key = row.text.replace(/[。.!！?？;；]+$/u, '')
    if (!constraints.has(key)) constraints.set(key, cite(row))
  }
  const pending = facts.filter(row => row.kind === 'pending' || row.status !== 'stated')
    .filter(row => row.kind !== 'decision')
    .map(row => `${row.status === 'withdrawn' ? '已撤回' : '待核验'}：${cite(row)}`)
  if (objective === null && naturalGoals.length > 1) {
    for (const row of naturalGoals) pending.push(`目标待确认：${cite(row)}`)
  }
  return {
    objective: objective ? cite(objective) : null,
    acceptance: stated('acceptance').map(cite),
    decisions: facts.filter(row => row.kind === 'decision').map(row =>
      `${row.status === 'stated' ? '用户陈述' : row.status === 'withdrawn' ? '已撤回' : '待核对'}：${cite(row)}`),
    constraints: [...constraints.values()],
    pending,
    nextSteps: (card?.requirements ?? []).filter(row => safe(row) && !privateOrAuthority(row.step))
      .map(row => `步骤 ${row.step} 待核验：${cite(row)}`),
  }
}

function excerpt(text, max) {
  const chars = Array.from(text)
  return chars.length <= max ? text : `${chars.slice(0, max).join('')}…`
}

export function lookupSession(session, card, verb, input) {
  const cardItems = [...card.items, ...card.requirements, ...(card.facts ?? [])]
  if (card.candidateGoal !== null) cardItems.push(card.candidateGoal)
  if (verb === 'read') {
    const entry = cardItems.find((item) => item.id === input)
    if (entry) return success(`[${entry.id}] ${excerpt(entry.text, 4000)}`)
    const match = /^m(\d+)$/u.exec(input)
    if (match !== null) {
      const seq = Number(match[1])
      const first = session.inheritedEventCount ?? (session.header?.isSeeded ? session.seq : 0)
      if (seq >= first && seq < session.seq && typeof session.eventAt === 'function') {
        const event = session.eventAt(seq)
        const text = event === undefined ? '' : userText(event)
        if (text !== '') return success(`[m${seq}] ${excerpt(text, 4000)}`)
      }
    }
    return failure('本会话没有可读的该项。用法：`/guard read <id>`')
  }
  if (input.length === 0 || input.length > 200) return failure('用法：`/guard find <1–200 字的文本>`')
  const query = input.toLowerCase()
  const results = cardItems.filter((item) => item.text.toLowerCase().includes(query)).slice(0, 12)
  const matches = []
  for (const event of ownEvents(session)) {
    if (results.some((row) => row.seq === event.seq)) continue
    const text = userText(event)
    const index = text.toLowerCase().indexOf(query)
    if (index < 0) continue
    const start = Math.max(0, index - 35)
    matches.push({ id: `m${event.seq}`, text: text.slice(start, index + input.length + 55) })
    if (matches.length > 12) matches.shift()
  }
  const rows = [...results, ...matches.reverse()].slice(0, 12)
  return success(rows.length === 0 ? '本会话没有匹配项。' :
    rows.map((item) => `[${item.id}] ${excerpt(item.text.replace(/\s+/gu, ' '), 150)}`).join('\n'))
}
