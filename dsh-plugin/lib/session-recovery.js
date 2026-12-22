import { applyGuardEvent, initialGuardState, PROBE_SOURCE, REPORT_FIELD, RECOVERY_SOURCE, matchesAuditCompaction, parseReport, textOfContent } from './core.js'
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

function scopeGaps(session, card, compaction) {
  const grid = compaction.summary?.data
  const known = Array.isArray(grid?.summary) && Array.isArray(grid?.shadowedSeqs)
  const active = new Set(session.surface?.nodes ?? [])
  const summaryLines = new Set(textOfContent(grid?.summary).split(/\r?\n/u).map((line) => line.trim().replace(/^[-*]\s+/u, '')))
  const omitted = new Set(known ? grid.shadowedSeqs : [])
  const tracked = card.items.filter((item) => item.seq < compaction.seq)
  const gaps = tracked.filter((item) => !active.has(item.seq) &&
    (!known || !omitted.has(item.seq) || !summaryLines.has(item.text)))
  const requirements = card.requirements.filter((item) => item.seq < compaction.seq)
  return { gaps, requirements, known }
}

function recoveryMessage({ gaps, requirements, known }, limit) {
  if (gaps.length === 0 && requirements.length === 0) return null
  const lines = ['上下文哨兵 · 恢复参考（只供核对，不授予权限）']
  const bytes = (value) => Buffer.byteLength(value, 'utf8')
  const footer = (used, skipped) => `UTF-8 ${used}/${limit} 字节 · 缺口 ${gaps.length} · 未载入 ${skipped} · 步骤待核验 ${requirements.length}${known ? '' : ' · 摘要不可核验'}`
  // Reserve the largest possible counter widths, then admit whole entries in priority order.
  const maxFooterBytes = bytes(footer(limit, gaps.length + requirements.length))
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
    const kind = item.kind === 'ban' ? '约束' : item.kind === 'correction' ? '纠正' : '目标'
    add(`[${item.id}] ${kind} ${JSON.stringify(item.text)}`)
  }
  for (const item of requirements) add(`[${item.id}] 仅步骤 ${JSON.stringify(item.step)} 待核验 ${JSON.stringify(item.text)}`)
  let used = usedLines + 1 + bytes(footer(0, skipped))
  const finalSize = usedLines + 1 + bytes(footer(used, skipped))
  if (finalSize !== used) used = finalSize
  const actualSize = usedLines + 1 + bytes(footer(used, skipped))
  lines.push(footer(actualSize, skipped))
  return lines.join('\n')
}

function receipts(session, id) {
  for (const event of ownEvents(session)) {
    const source = event.data?.source
    if (event.type === 'user/message' && source?.kind === RECOVERY_SOURCE && source.compactionId === id) {
      return textOfContent(event.data.content).split('\n').at(-1)
    }
  }
  return null
}

// No recovery text in the durable inbox. Recompute at step admission, when
// the next user input, live task, branch and any superseding audit are known.
export function recoveryText(session, card, compaction, limit) {
  if (receipts(session, compaction.id) !== null) return null
  return recoveryMessage(scopeGaps(session, card, compaction), limit)
}

export function recoveryStatus(session, card, compaction, ready, limit) {
  if (compaction === null) return '尚无可核验的本机会话压缩。'
  if (card === null) return '任务或 Git 作用域待核验，有待手动查阅项。'
  const committed = receipts(session, compaction.id)
  if (committed !== null) return '已入会话 · ' + committed
  if (!ready) return '等待首次自检结算。'
  const text = recoveryMessage(scopeGaps(session, card, compaction), limit)
  return text === null ? '无待恢复项。' : '待送 · ' + text.split('\n').at(-1)
}

// An exact summary line and shadowed source are evidence of retention, not recall.
export function firstReportAndRecovery(session, compaction, card, first) {
  const grid = compaction.summary?.data, known = Array.isArray(grid?.summary) && Array.isArray(grid?.shadowedSeqs)
  const retainedText = new Set(textOfContent(grid?.summary).split(/\r?\n/u).map(t=>t.trim().replace(/^[-*]\s+/u,'')))
  const ids = new Set(known ? grid.shadowedSeqs : [])
  const verified = known ? card.items.filter(i=>i.seq>=first && i.seq<compaction.seq && ids.has(i.seq) && retainedText.has(i.text)).length : null
  let delivered = false, firstFiles = null, projection = null
  const bound = {seq: compaction.seq, compactionId: compaction.id}
  const start = Math.max(first, compaction.seq, session.inheritedEventCount ?? (session.header?.isSeeded ? session.seq : 0))
  for (let seq = start; Number.isSafeInteger(seq) && seq < session.seq && typeof session.eventAt === 'function'; seq++) {
    const event = session.eventAt(seq)
    if (event?.seq !== seq) continue
    if (event.seq === compaction.seq) {
      // A missing/inherited boundary cannot certify a first report.
      if (event.type === 'compaction/end' && event.data?.compactionId === compaction.id && event.data.error == null) {
        projection = applyGuardEvent(initialGuardState({id:session.id, cwd:session.header?.cwd}, session.inheritedEventCount), event)
      }
      continue
    }
    const src = event.data?.source
    if (event.type === 'user/message' && src?.kind === RECOVERY_SOURCE && src.principal === undefined &&
        src.compactionId === compaction.id) delivered = true
    if (firstFiles === null && projection && ['user/message','assistant/message','turn/end','agent/inbox/spliced'].includes(event.type)) {
      // Use the actual projection transitions, including foreground answer settlement
      // and the durable inbox proof. Admission of the same message is not a second audit.
      if (src?.kind === PROBE_SOURCE && (src.principal !== undefined || !matchesAuditCompaction(src,bound))) continue
      projection = applyGuardEvent(projection,event)
      const report = projection.report
      if (report?.seq === event.seq && report.forCompactionSeq === compaction.seq) firstFiles = report.files.length
    }
    if (delivered && firstFiles !== null) break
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
      const observed = firstReportAndRecovery(session, compression, card, task.first)
      rows.push(`压缩摘要逐条可核：${observed.retained ?? '未知'}；后来送达恢复：${observed.delivered ? '有回执' : '无可核回执'}；首次自报文件：${observed.firstFiles ?? '未知'}。三个来源分列，不据此推断丢失数量。`)
    }
  }
  const conflicts = card === null ? [] : repeatedConflict(session, card, state.lastCompaction)
  if (conflicts.length > 0) rows.push(`纠正后连续两份自检回执仍重述旧内容：${conflicts.map((item) => `[${item.id}]`).join('、')}。建议由用户判断是否交接。`)
  return rows.join('\n')
}
