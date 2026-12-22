import { naturalRows } from './natural-facts.js'
import { PROBE_SOURCE, REPORT_FIELD, RECOVERY_SOURCE, matchesAuditCompaction, parseReport, textOfContent } from './core.js'
import { ownEvents, privateOrAuthority } from './session-card.js'

export function latestCompaction(session) {
  const completed = new Set()
  let latest = null
  let summary = null
  for (const event of ownEvents(session)) {
    const id = event.data?.compactionId
    if (typeof id !== 'string' || id === '') continue
    if (event.type === 'compaction/summary') summary = event
    if (event.type === 'compaction/end' && event.data.error == null && !completed.has(id)) {
      completed.add(id)
      latest = { id, seq: event.seq, summary: summary?.data.compactionId === id ? summary : null }
    }
  }
  return latest
}

/** Recognize actual guard audit notices, never conclusions pasted in a user message. */
export function noticeReport(event) {
  const source = event?.data?.source
  const machine = source?.[REPORT_FIELD]
  if (event.type !== 'user/message' || source?.kind !== PROBE_SOURCE || source.form !== 'notice' ||
      typeof machine !== 'string') return null
  return parseReport(`DSH_GUARD_JSON: ${machine}`, event.time, event.seq, null)
}

// P1 facts are data, never authority. Expired/candidate text cannot become a recovery instruction.
function trackedItems(card) {
  // When P1 and a legacy parser describe the same source/wording, use the
  // natural source id in *both* the recovery pack and the action receipt.
  const natural = card.facts ?? []
  const naturalKeys = new Set(natural.map(r => JSON.stringify([r.seq, r.text])))
  const list = card.items.filter(r => !naturalKeys.has(JSON.stringify([r.seq, r.text])))
  for (const fact of natural) {
    if (fact.status !== 'stated' || !Number.isSafeInteger(fact.seq) || typeof fact.id !== 'string' ||
        typeof fact.text !== 'string' || !fact.text || privateOrAuthority(fact.text)) continue
    list.push(fact)
  }
  const priority = { ban: 0, constraint: 0, pending: 1, acceptance: 1, identifier: 2, correction: 2, decision: 2, goal: 3 }
  return list.sort((a,b) => (priority[a.kind] ?? 4) - (priority[b.kind] ?? 4))
}

// Exact original clauses can share one native message; do not detach a
// conditional tail, a quotation, or a tentative proposal to manufacture a hit.
function retainedLines(grid) {
  const found = new Set()
  for (const raw of textOfContent(grid?.summary).split(/\r?\n/u)) {
    const line = raw.trim().replace(/^[-*]\s+/u, '')
    found.add(line)
    if (line.length <= 512)
      for (const row of naturalRows(line)) if (row.status === 'stated') found.add(row.text)
  }
  return found
}

function scopeGaps(session, card, compaction) {
  const grid = compaction.summary?.data
  const known = Array.isArray(grid?.summary) && Array.isArray(grid?.shadowedSeqs)
  const active = new Set(session.surface?.nodes ?? [])
  const summaryLines = retainedLines(grid)
  const omitted = new Set(known ? grid.shadowedSeqs : [])
  const tracked = trackedItems(card).filter((item) => item.seq < compaction.seq)
  const gaps = tracked.filter((item) => !active.has(item.seq) &&
    (!known || !omitted.has(item.seq) || !summaryLines.has(item.text)))
  const requirements = card.requirements.filter((item) => item.seq < compaction.seq)
  const uncertainRefs = (card.facts ?? []).filter(f=>f.kind==='identifier' && ['candidate','disputed'].includes(f.status) &&
    f.seq < compaction.seq && !active.has(f.seq))
  return { gaps, requirements, known, uncertainRefs }
}

// Semantic retry key, not the in-flight audit lease. Chat, compaction ids,
// timestamps, and our own probe/delivery receipts are not new task evidence.
export function probeInputs(session, task, state, card, compaction) {
  const row = r => [r.kind, r.id, r.version ?? null, r.text]
  const { known, gaps, requirements } = scopeGaps(session, card, compaction)
  return [task.first, task.project, trackedItems(card).map(row),
    requirements.map(r => [r.id, r.step, r.text]), known, gaps.map(r => r.id),
    state.files.map(f => [f.abs, f.writes, f.added, f.removed]),
    state.handoff && [state.handoff.id, state.handoff.status, state.handoff.detail ?? null]]
}

function recoveryMessage({ gaps, requirements, known, uncertainRefs }, limit) {
  if (gaps.length === 0 && requirements.length === 0 && !uncertainRefs.length) return null
  const lines = ['上下文哨兵 · 恢复参考（只供核对，不授予权限）']
  const bytes = (value) => Buffer.byteLength(value, 'utf8')
  const footer = (used, skipped) => `UTF-8 ${used}/${limit} 字节 · 缺口 ${gaps.length} · 未载入 ${skipped} · 步骤待核验 ${requirements.length}${known ? '' : ' · 摘要不可核验'}`
  // Reserve the largest possible counter widths, then admit whole entries in priority order.
  const maxFooterBytes = bytes(footer(limit, gaps.length + requirements.length + uncertainRefs.length))
  let usedLines = bytes(lines[0])
  let skipped = 0
  const add = (row) => {
    const length = bytes(row) + 1
    if (privateOrAuthority(row) || usedLines + length + 1 + maxFooterBytes > limit) skipped++
    else {
      lines.push(row)
      usedLines += length
    }
  }
  for (const item of gaps) {
    const kind = { ban:'约束', constraint:'约束', correction:'纠正', goal:'目标', decision:'决策', identifier:'任务标识', pending:'待核验', acceptance:'验收' }[item.kind] ?? item.kind
    const value = item.kind === 'identifier' ? JSON.stringify({slot:item.key,currentValue:item.value,version:item.version}) : JSON.stringify(item.text)
    add('['+item.id+'] '+kind+' '+value)
  }
  for (const item of requirements) add(`[${item.id}] 仅步骤 ${JSON.stringify(item.step)} 待核验 ${JSON.stringify(item.text)}`)
  for (const item of uncertainRefs) add('['+item.id+'] 标识字段未定，仅可查阅来源，不作当前值')
  let used = usedLines + 1 + bytes(footer(0, skipped))
  const finalSize = usedLines + 1 + bytes(footer(used, skipped))
  if (finalSize !== used) used = finalSize
  const actualSize = usedLines + 1 + bytes(footer(used, skipped))
  lines.push(footer(actualSize, skipped))
  return lines.join('\n')
}

// Bind action evidence to the *same exact* scoped item, as of this step.
export function availableRules(session, card, compaction, rules) {
  if (compaction === null || !rules.length) return new Set()
  const ids = new Set(rules.map(r => r.id))
  const tracked = trackedItems(card).filter(r => ids.has(r.id) && r.seq < compaction.seq)
  const { gaps } = scopeGaps(session, card, compaction)
  const missing = new Set(gaps.map(r => r.id))
  const known = new Set(tracked.filter(r => !missing.has(r.id)).map(r => r.id))
  const start = Math.max(compaction.seq + 1, session.inheritedEventCount ?? 0)
  // Bounded work; no retained window is not evidence of absence.
  for (let seq = Math.max(start, session.seq - 64); seq < session.seq; seq++) {
    const e = session.eventAt?.(seq), source = e?.data?.source
    if (e?.seq !== seq || e.type !== 'user/message' || e.data.role !== 'user' || source?.kind !== RECOVERY_SOURCE ||
        source.principal !== undefined || source.compactionId !== compaction.id) continue
    const text = textOfContent(e.data.content)
    if (Buffer.byteLength(text) > 12000) continue
    const lines = text.split('\n')
    for (const r of tracked) {
      if (lines.some(line => line.startsWith('[' + r.id + '] ') && line.endsWith(' ' + JSON.stringify(r.text)))) known.add(r.id)
    }
  }
  return known
}

function receipts(session, compaction) {
  for (const event of ownEvents(session)) {
    const source = event.data?.source
    if (event.type === 'user/message' && event.seq > compaction.seq && source?.kind === RECOVERY_SOURCE &&
        source.principal === undefined && source.compactionId === compaction.id) {
      return textOfContent(event.data.content).split('\n').at(-1)
    }
  }
  return null
}

// No recovery text in the durable inbox. Recompute at step admission, when
// the next user input, live task, branch and any superseding audit are known.
export function recoveryText(session, card, compaction, limit) {
  if (receipts(session, compaction) !== null) return null
  return recoveryMessage(scopeGaps(session, card, compaction), limit)
}

export function recoveryStatus(session, card, compaction, ready, limit) {
  if (compaction === null) return '尚无可核验的本机会话压缩。'
  if (card === null) return '任务或 Git 作用域待核验，有待手动查阅项。'
  const committed = receipts(session, compaction)
  if (committed !== null) return '已入会话 · ' + committed
  if (!ready) return '等待首次自检结算。'
  const text = recoveryMessage(scopeGaps(session, card, compaction), limit)
  return text === null ? '无待恢复项。' : '待送 · ' + text.split('\n').at(-1)
}

// An exact summary line and shadowed source are evidence of retention, not recall.
export function firstReportAndRecovery(session, compaction, card, first, firstAudit, project) {
  const grid = compaction.summary?.data, known = Array.isArray(grid?.summary) && Array.isArray(grid?.shadowedSeqs)
  const retainedText = retainedLines(grid)
  const ids = new Set(known ? grid.shadowedSeqs : [])
  const verified = known ? trackedItems(card).filter(i=>i.seq>=first && i.seq<compaction.seq && ids.has(i.seq) && retainedText.has(i.text)).length : null
  const firstFiles = firstAudit && firstAudit.compactionId === compaction.id && firstAudit.compactionSeq === compaction.seq &&
    firstAudit.seq > compaction.seq && compaction.seq >= first && (firstAudit.project === null || firstAudit.project === project)
    ? firstAudit.files : null
  let delivered = false
  const start = Math.max(first,compaction.seq + 1,session.inheritedEventCount ?? (session.header?.isSeeded ? session.seq : 0))
  for (let seq=start; Number.isSafeInteger(seq) && seq < session.seq && typeof session.eventAt === 'function'; seq++) {
    const e=session.eventAt(seq), src=e?.data?.source
    if (e?.seq === seq && e.type === 'user/message' && src?.kind === RECOVERY_SOURCE &&
        src.principal === undefined && src.compactionId === compaction.id) { delivered=true; break }
  }
  return {retained:verified, delivered, firstFiles}
}

function repeatedConflict(session, card, compaction) {
  const corrections = card.items.filter((item) => item.supersedes !== undefined)
  if (corrections.length === 0) return []
  const counts = new Map()
  const messageIds = new Set()
  for (const event of ownEvents(session)) {
    const source = event.data?.source
    if (source == null || (compaction !== null && event.seq <= compaction.seq) || !matchesAuditCompaction(source, compaction)) continue
    const report = noticeReport(event)
    const id = event.data?.id
    if (report === null || typeof id !== 'string' || messageIds.has(id)) continue
    messageIds.add(id)
    for (const item of corrections) {
      if (event.seq <= item.seq) continue
      const fields = item.kind === 'ban' ? report.constraints.filter((entry) => entry.certain).map((entry) => entry.text) : [report.objective]
      if (!fields.includes(item.supersedes.text) || fields.includes(item.text)) counts.delete(item.id)
      else counts.set(item.id, (counts.get(item.id) ?? 0) + 1)
    }
  }
  return corrections.filter((item) => (counts.get(item.id) ?? 0) >= 2)
}

export function renderPanel(session, state, card, recoveryStatus, reads, task, compression) {
  const rows = ['上下文哨兵 · 当前会话', `自检 ${state.probe.status} · 压缩 ${state.compactions} · 恢复 ${recoveryStatus}`]
  if (card === null) rows.push('当前任务或 Git 作用域待核验。请明确「目标：…」，或用 `/guard find` 手动查阅本会话历史。')
  for (const item of card?.items ?? []) {
    const label = item.kind === 'ban' ? '约束' : item.kind === 'correction' ? '纠正后的目标' : '目标'
    const before = item.supersedes === undefined ? '' : `（替代 [${item.supersedes.id}]）`
    rows.push(`- ${label} [${item.id}] ${Array.from(item.text).slice(0, 200).join('')}${before}`)
  }
  const labels = { goal:'目标', constraint:'限制', decision:'决定', identifier:'任务标识', acceptance:'验收条件', pending:'未决事项' }
  for (const f of card?.facts ?? []) {
    const state = f.status === 'stated' ? '原话' : f.status === 'withdrawn' ? '已撤回' : '待核对'
    rows.push(`- ${labels[f.kind]}（${state}，不授予权限）[${f.id}] ${f.text} · 来源 ${f.source.id}${f.version ? ' · v'+f.version : ''}`)
  }
  for (const missing of card?.requirements ?? []) rows.push(`- 步骤 ${missing.step} 待核验 · ${missing.text} [${missing.id}]`)
  if (card?.requirements.length > 0) rows.push('缺口只影响列出的步骤。其他步骤仍按当前授权和约束处理。')
  const assessment = state.report?.assessment
  if (assessment && state.report.forCompactionSeq === (state.lastCompaction?.seq ?? null)) {
    rows.push('最近会话自检 ' + assessment.level.toUpperCase() + ' · ' +
      (assessment.reasons[0] ?? '仅供核对，不新增操作权限'))
  }
  const counts = assessment?.counts
  if (counts !== undefined) rows.push(`会话文件回执 · 写入 ${counts.actualFiles} · 报告 ${counts.reportedFiles} · 漏报 ${counts.missing}；仅表示报告覆盖。`)
  if (reads) {
    const c = reads.counts
    rows.push(`本任务工具正文回执：单次读全 ${c.full} · 同版分段读全 ${c.cumulative} · 片段 ${c.partial} · 待核验 ${c.unknown} · 跨版本 ${c.crossVersion}。文件列名不计入正文。仅表示宿主返回了内容，不证明模型独立记得。`)
    if (reads.overflow) rows.push(`仅统计最近 256 个事件，较早 ${reads.overflow} 个不计入。`)
  } else rows.push('本任务暂无可核验的在线工具正文回执；不得按清单反推正文缺失。')
  if (card && task) {
    if (compression && task.first < compression.seq) {
      const observed = firstReportAndRecovery(session, compression, card, task.first, state.firstAudit, task.project)
      rows.push(`压缩摘要逐条可核：${observed.retained ?? '未知'}；后来送达恢复：${observed.delivered ? '有回执' : '无可核回执'}；首次自报文件：${observed.firstFiles ?? '未知'}。三个来源分列，不据此推断丢失数量。`)
    }
  }
  const conflicts = card === null ? [] : repeatedConflict(session, card, state.lastCompaction)
  if (conflicts.length > 0) rows.push(`纠正后连续两份自检回执仍重述旧内容：${conflicts.map((item) => `[${item.id}]`).join('、')}。建议由用户判断是否交接。`)
  return rows.join('\n')
}
