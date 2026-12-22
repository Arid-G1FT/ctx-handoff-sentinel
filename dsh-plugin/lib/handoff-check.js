import { randomUUID } from 'node:crypto'
import { isAbsolute, relative, resolve, sep } from 'node:path'
import { localAbsolute } from './card-host.js'
import { directBan, isolatedAside, reviewDraft } from './handoff-review.js'
import { alignments, restoration } from './handoff-restore.js'
import { privateOrAuthority } from './session-card.js'
import { PROBE_SOURCE, parseGuardCommand, handoffLabel } from './core.js'

const MAX_BYTES = 64 * 1024
const sections = ['任务来源', '目标与完成标准', '进度盘点', '关键决策', '涉及文件', '已知坑', '当前卡点', '下一步', '约束', '复跑命令']
function receiptContent(status, detail, review) {
  const text = handoffLabel({ status, detail, review }) + ' 未经人工抽验。回复时说明此结果。不要再次写入或另建文件。'
  return [{ type: 'text', text }]
}

// Tools in the same batch can change the document after a check but before
// its receipt reaches the model. Bind delivery to the final projection.
export function admitHandoffReceipts(messages, sessionId, latest) {
  const changed = messages.some(row => row.source?.guardDraft || row.source?.kind === 'user')
  return messages.flatMap(row => {
    const check = row.source?.guardHandoff
    if (row.source?.kind !== PROBE_SOURCE || !check) return [row]
    if (changed || !latest || row.source.form !== 'notice' || row.source.principal !== undefined ||
        check.session !== sessionId || check.id !== latest.id || !latest.callId || check.callId !== latest.callId) return []
    const status = check.status === latest.status && ['verified', 'repaired'].includes(latest.status)
      ? latest.status : 'pending'
    const { id, session, callId } = check
    const current = { id, session, callId, status, detail: latest.detail ?? null }
    if (latest.review) current.review = latest.review
    return [{ ...row, source: { ...row.source, guardHandoff: current }, content: receiptContent(status, current.detail, current.review) }]
  })
}

// The marker tells us where the draft ends, not what a stray sentence
// means. Only whole drafting asides qualify for deletion. Leave unknown
// prose, instructions, evidence and Markdown intact for inspection.
const englishAside = /^(?:(?:oops|sorry|wait)[,.! ]+)?(?:(?:i (?:should |must |need to )?|let me |need (?:to )?)(?:fix|rewrite|revise|correct|redo)(?: (?:it|this|that|(?:this |that |the )?(?:line|sentence|paragraph|draft)))?|(?:end of|extra) (?:draft|response|text))[.!]?$/iu
const chineseAside = /^(?:(?:等等|稍等|抱歉|对不起)[，。！ ]*)?(?:(?:我(?:需要|应该|得|要|来)?|让我)?(?:重新写|重写|改写|修正|重来|改)(?:一下|一遍|这句|这段|这一行)?|(?:这句|这一句|这行|这一行|这段)(?:是)?多余的|多余的(?:一句|一行|一段))[。！!]?$/u

function plainTail(text) {
  const lines = text.trimEnd().split('\n')
  if (Buffer.byteLength(text) > 512 || lines.length > 3) return false
  let count = 0
  for (const line of lines) {
    // Do not skip unrecognized words. A prefix like "Wait." may still
    // belong to the next phrase, so accumulate until a whole aside matches.
    let phrase = ''
    for (const part of line.split(/(?<=[。！.!]) {0,3}(?=\S)/u)) {
      phrase += part
      const aside = phrase.replace(/^\}/u, '')
      if (!englishAside.test(aside) && !chineseAside.test(aside)) continue
      if (++count > 3) return false
      phrase = ''
    }
    if (!line || phrase) return false
  }
  return count > 0
}

const denial = /^(?:禁止|严禁|不要|不得|不可|不准|不允许|不能|切勿|请勿|不(?=改|碰|部署|上传|联网|发布|操作|打开|创建)|(?:do not|must not|don't|never)\s+)/iu

// A negative prefix alone does not establish intent ("do not wait for
// approval" is not a ban on deployment). Accept one bounded action and
// optionally a simple target. Other pinned text remains check-only.
export function safeBan(pin) {
  if (!denial.test(pin) || pin.length > 180 || privateOrAuthority(pin)) return false
  const action = pin.replace(denial, '')
  return /^(?:(?:对外)?(?:发布|部署|提交|上传|发送)|联网|(?:修改|改动|变动|改|删除|移除|写入|重置|覆盖|合并)(?:(?:合成|测试|演示|生产|原始)?(?:标记|标签|数据|文件|代码|源码|配置|主线|分支|记录|目录))?|(?:publish|deploy|upload|delete|modify|edit|merge|commit|push|overwrite))(?: [a-z0-9_][a-z0-9_-]{0,79})?[。！!.]?$/iu.test(action)
}

// Lossy normalization is only used to *withhold* approval. Positive
// matches always require the literal row, including target punctuation.
const compact = text => text.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
const inactive = /(?:(?<!没有|未)(?:撤销|撤回|取消|废止|废除|过期|作废|失效|到期|解除)|不再(?:有效|适用|执行|遵守)|忽略以上|取消全部|取消所有|\b(?:revoked|cancelled|canceled|obsolete|ignore|superseded|expired|no longer applies)\b)/iu

// Exact rows establish presence. A mention elsewhere, even in a quote, is
// never a reason to reinsert a missing row over a possible correction.
function authorityBlock(section, text, source, directBans) {
  const literal = text.replace(/。$/u, '')
  // Other live restrictions get their own complete check. Ignore only
  // their freestanding, literal rows while checking this one's framing.
  const lines = section.filter(raw => {
    const value = raw.replace(/^[-*+] +/u, '').replace(/。$/u, '')
    return value === literal || !directBans.has(value)
  })
  const occurrences = lines.flatMap((raw, i) => {
    const row = raw.replace(/^[-*+] +/u, '').replace(/。$/u, '')
    return row.endsWith(literal) ? [{ i, prefix: row.slice(0, -literal.length) }] : []
  })
  if (occurrences.length !== 1) return false
  const [{ i, prefix }] = occurrences
  if (lines[i + 1]?.trim()) return false
  const rest = lines.slice(i + 1).filter(line => line.trim())
  if (rest.length) {
    const separate = /^(?:本次|本轮)?(?:写入|操作|任务|交接)(?:依据|来源|路径|回执)(?:是|[:：])/u.test(rest[0])
    const creation = /^准备轮只获准[^。]+。随后[^。]+授权[^。]+创建/u.test(rest[0])
    if (rest.length !== 1 || !(separate || creation) ||
        /另有|仅限|只限|除非|条件|限于|适用于|针对|有效期|但|例外|豁免|可以上传|允许上传/u.test(rest[0])) return false
  }
  const intro = lines.slice(1, i).filter(line => line.trim())
  if (prefix) intro.push(prefix)
  if (!intro.length) return true
  if (intro.length !== 1) return false
  // A quoted goal and optional scope must be literal opening clauses
  // of the same source, with no dropped or unverified preamble.
  const label = /^(?:用户(?:要求|的目标是)「([^「」。]+)」(?:，范围是「([^。「」]+)」|(，[^。「」]+))?。)?(?:用户对)?(?:本轮|当前|本次)(?:资料|任务)?(?:有一项|的)?(?:直接|明确)?(?:禁令|禁止项)(?:是)?[:：]$/u.exec(intro[0])
  if (!label) return false
  if (!label[1]) return true
  const owner = source.replace(/^(?:本轮)?目标[:：]/u, '')
  const cited = label[1] + (label[2] ? '，' + label[2] : label[3] ?? '')
  return owner.startsWith(cited) && /^[，。\n]/u.test(owner.slice(cited.length))
}

// In a restriction on reading past material, "历史" describes the
// object of the verb. Strip only that modifier for the history check,
// never the rest of the clause or any withdrawal/authority evidence.
const scopeSubject = /^(?:本次|本轮|当前|此次|该)?(?:本地)?(?:任务|操作|交接|写入|写单|请求)?(?:范围|权限)?/u
const excludedRead = /^(?:不(?:包括|涉及|涵盖|含|允许)?|禁止|无权|不得(?:为[\p{Script=Han}]{1,12}去)?|严禁|不可)(?:读取|读|翻阅|查看|查阅|查|搜索|检索|访问|回溯|调取|扫描)(?:(?:其他|其它)?文件[或和、及])?$/u
const historyMaterial = /历史(?=(?:会话日志|会话记录|聊天记录|对话记录|日志|会话|对话|聊天)(?:[，。；、,;]|或|和|及|$))/gu

function historyContext(line) {
  return line.replace(historyMaterial, (word, index) => {
    const start = Math.max(0, index - 64)
    const parts = line.slice(start, index).split(/[。；;：:，,]/u)
    if (start && parts.length === 1) return word
    const clause = parts.at(-1).trim().replace(scopeSubject, '')
    return excludedRead.test(clause) ? '' : word
  })
}

function clearSource(section, action) {
  // Consult original lines too. Markdown continuations and indented
  // qualifications are not themselves eligible active constraint rows.
  return section.every(raw => {
    const line = raw.normalize('NFKC').replace(/[\x60*_~\p{Cf}]/gu, '')
    const context = historyContext(line)
    return !inactive.test(line) &&
      !/^\s*>|历史|上轮|无效|否决|例外|豁免|旧要求|旧指令|旧约束|曾经|此前的|原文摘录|引用|举例|反例|示例|样例|仅供|失效|已撤|已废|已取消|不再|\b(?:history|quoted?|previous|example)\b/iu.test(context) &&
      !(compact(line).includes(action) && /授权|特批|同意|批准|允许|可以|例外|改为|豁免|\b(?:approve|authorize|allow|may)\b/iu.test(line))
  })
}

function checkPins(pins, rows, document, originals) {
  const missing = []
  const directBans = new Set(pins.filter(pin => pin.direct && safeBan(pin.text)).map(pin => pin.text.replace(/。$/u, '')))
  const active = new Set(rows.filter(r => r.active && !r.historical).map(r => r.text))
  const mentions = compact(document)
  if (pins.length && rows.some(row =>
    (row.active || /禁令|约束|全部|所有|限制|规则|rules?|constraints?|restrictions?/iu.test(row.plain)) &&
    inactive.test(row.plain))) {
    return { detail: 'conflict' }
  }
  for (const { text, restore, direct } of pins) {
    const action = compact(text.replace(denial, ''))
    if (!action) return { detail: 'conflict' }
    if (rows.some(row => row.text !== text && row.key.includes(action) &&
        (row.key === action || inactive.test(row.plain) ||
        /(?:撤销|已取消|作废|失效|解除|不再|忽略|取消|可以|(?<!不)允许|授权|特批|批准|同意|改为|无需|例外|(?:^|[：: ])(?:请|现在|直接|立即)|\b(?:may|can|allowed?|instead|ignore|revoked|obsolete|now|go ahead)\b)/iu.test(row.plain)))) {
      return { detail: 'conflict' }
    }
    if (active.has(text) && !direct) continue
    // The owner can state an unpinned restriction under the authority
    // heading. Only a trailing Chinese full stop is optional. Never relax
    // the required locations or literal spelling of a pinned instruction.
    if (direct && safeBan(text)) {
      const literal = text.replace(/。$/u, '')
      const matches = rows.filter(row => {
        const value = row.text.replace(/。$/u, '')
        if (row.section === 1) return value.endsWith(literal)
        return row.active && value === literal
      })
      const sections = new Set(matches.map(row => row.section))
      if ((sections.has(1) && !authorityBlock(originals[1], text, direct, directBans)) || matches.some(row => row.historical) ||
          [...sections].some(i => !clearSource(originals[i], action))) return { detail: 'conflict' }
      if (matches.length) continue
    }
    if (mentions.includes(action)) return { detail: 'conflict' }
    if (!restore || !safeBan(text)) return { detail: 'missing' }
    missing.push('- ' + text)
  }
  return { missing }
}

// DSH may emit the requested progress grid as a one-line HTML table.
// Admit only its closed text-only form. Inspect the cell text for conflicts,
// but never serialize the grid or treat a cell as an active constraint.
// Exclude ampersands rather than interpreting HTML character references.
const progressGrid = /^<table>(?:<thead>(?:<tr>(?:<th>[^<>&]*<\/th>)+<\/tr>)+<\/thead>)?<tbody>(?:<tr>(?:<td>[^<>&]*<\/td>)+<\/tr>)+<\/tbody><\/table>$/iu

export function inspectHandoff(text, pins, marker, prose) {
  const pending = detail => ({ status: 'pending', detail })
  const lines = text.split('\n')
  const end = lines.findIndex(line => line.startsWith(marker))
  if (!marker || end < 0 || text.split('ctx-guard-end:').length !== 2) return pending('boundary')
  const body = lines.slice(0, end)
  // A model can append an aside directly to the closing delimiter. Only
  // strip up to three spaces on that same line, never a code indent.
  const attached = lines[end].slice(marker.length).replace(/^ {1,3}(?! )/u, '')
  const tail = (attached ? [attached, ...lines.slice(end + 1)] : lines.slice(end + 1)).join('\n')
  const spill = !!tail.trim()
  if (spill && !plainTail(tail)) return pending('extra')
  let fence = null
  let section = 0
  let filled = false
  let insert = -1
  let historical = false
  const rows = []
  const originals = [[]]
  for (const [index, original] of body.entries()) {
    originals[section].push(original)
    let line = original
    const ticks = /^ {0,3}(\x60{3,}|~{3,})(.*)$/u.exec(line)
    if (fence) {
      if (ticks && ticks[1].startsWith(fence) && !ticks[2].trim()) fence = null
      continue
    }
    if (ticks) { fence = ticks[1]; continue }
    if (/^(?: {4}|\t| {0,3}>)/u.test(line)) continue
    if (section === 3 && progressGrid.test(line)) {
      line = line.replace(/<[^>]+>/gu, ' ').trim()
      if (!line || line.startsWith('#')) return pending('structure')
    }
    if (/<!--|<(?:pre|code|blockquote|table|details|script|style)\b/iu.test(line)) return pending('structure')
    const heading = /^#{1,6}\s+(?:\*\*)?(\d{1,2})[.、．)]\s*(.*)$/u.exec(line)
    if (heading) {
      if ((section && !filled) || section >= sections.length || +heading[1] !== section + 1 ||
          !heading[2].includes(sections[section])) return pending('structure')
      historical = false
      originals[section].pop()
      originals.push([original])
      section++
      if (section === 9) insert = index + 1
      filled = false
    } else if (line.trim() && !line.startsWith('#')) {
      if (/^\s*\}?(?:oops\b|sorry\b|wait\b|let me (?:fix|rewrite)|(?:先)?等等|我(?:需要|得)重写)/iu.test(line)) return pending('extra')
      if (!historical) prose?.set(index, section)
      filled = true
    }
    if (line.trim()) {
      const text = line.trim().replace(/^[-*+] +/u, '')
      const plain = text.normalize('NFKC').replace(/[\x60*_~\p{Cf}]/gu, '')
      if (inactive.test(plain) || /旧要求|历史约束|仅供参考|示例|\bexample\b/iu.test(plain)) historical = true
      rows.push({ text, plain, key: compact(plain), section, historical, active: section === 0 || section === 9 })
    }
  }
  const intro = rows.filter(r => r.section === 0).map(r => r.text).join('\n')
  if (fence || section !== sections.length || !filled || !intro.includes('用途') ||
      !intro.includes('当前最重要的事实')) return pending('structure')
  const { missing, detail } = checkPins(pins, rows, text, originals)
  if (detail) return pending(detail)
  if (!spill && !missing.length) return { status: 'verified' }
  body.splice(insert, 0, ...missing)
  const eol = end + 1 < lines.length ? '\n' : ''
  const clean = [...body, marker].join('\n') + (spill ? eol : text.slice(text.indexOf(marker) + marker.length))
  return { status: 'repair', clean, detail: missing.length ? (spill ? 'both' : 'pins') : 'tail' }
}

// Preserve the model's original line indices. A replacement can contain a
// newline, but until removals are complete it stays in its original slot.
function semanticPlan(text, job, result, prose, lines = text.split('\n')) {
  const { pins, marker, users } = job
  const pending = detail => ({ status: 'pending', detail })
  if (result.detail) return pending(result.detail)
  const { missing, unrelated } = result
  const changed = users.some(t => inactive.test(t) || /翻译|转述|示例|举例|假设|引用|引文|复述|撤|纠正|改为|例外|取消|允许|批准|不再|取代|失效|translate|quote|example|instead|allow|replace/iu.test(t))
  if (missing.length && changed) {
    return pending('conflict')
  }
  const required = new Map(pins.map(pin => [pin.text, pin]))
  for (const source of changed ? [] : users) {
    const text = directBan(source, safeBan)
    if (!text && missing.includes(source)) return pending('missing')
    if (!text) continue
    const restore = required.get(text)?.restore || missing.includes(source)
    required.set(text, { text, restore, direct: !required.get(text)?.restore && source })
  }
  if (!unrelated.every(i => isolatedAside(lines, i, prose.get(i), users))) return pending('ambiguous')
  // Check all constraints against the unmodified document, then validate
  // again after removal. Never make conflicting evidence disappear.
  const all = [...required.values()]
  const first = inspectHandoff(text, all, marker)
  if (first.status === 'pending') return first
  if (missing.length && !['pins', 'both'].includes(first.detail)) return pending('conflict')
  const plan = unrelated.length
    ? inspectHandoff(lines.filter((_, i) => !unrelated.includes(i)).join('\n'), all, marker)
    : first
  if (plan.status === 'pending') return plan
  const clean = plan.clean ?? lines.filter((_, i) => !unrelated.includes(i)).join('\n')
  if (clean === text) return { status: 'verified', detail: 'reviewed' }
  const detail = unrelated.length ? (missing.length ? 'combined' : 'aside') : missing.length ? 'restored' : 'local'
  return { status: 'repair', detail, clean, all }
}

async function readBack(fs, observation, path, expected, signal) {
  const { target, version } = observation
  if (signal.aborted || !version || !target?.targetKey || fs.processPath(target) !== path) return false
  const matches = async () => {
    const stat = await fs.stat(target, signal)
    return stat?.type === 'file' && stat.version === version
  }
  if (!await matches()) return false
  const bytes = await fs.readBytes(target, signal, MAX_BYTES)
  return Buffer.from(bytes).equals(Buffer.from(expected)) && await matches()
}

async function checkWrite(ctx, job, exec, result, edits) {
  const { agent, signal, toolSet } = exec
  const { path, pins, original } = job
  const value = result.value
  if (result.isError !== false || value?.operation !== 'create' || value.before !== null ||
      value.path !== path || !original || original.callId !== exec.callId ||
      typeof exec.arguments.content !== 'string' || Buffer.byteLength(exec.arguments.content) > MAX_BYTES ||
      exec.arguments.content.replaceAll('\r\n', '\n') !== value.after) return 'pending'
  const fs = ctx.get('fs', false)
  const raw = exec.arguments.content
  if (Buffer.from(raw).toString('utf8') !== raw) return 'pending'
  if (!await readBack(fs, original, path, raw, signal)) return 'pending'
  if (!job.current()) return 'pending'
  if (job.uncertain) {
    job.detail = 'scope'
    return 'pending'
  }
  const prose = new Map()
  const initial = pins.map(pin => pin.restore ? pin : {
    ...pin, direct: job.users?.find(t => directBan(t, safeBan) === pin.text),
  })
  let unresolved = false
  let plan = inspectHandoff(value.after, initial, job.marker, prose)
  if (job.users && (plan.status !== 'pending' || plan.detail === 'missing')) {
    const draft = value.after.slice(0, value.after.indexOf(job.marker))
    const rules = { safeBan, clearSource, compact }
    const candidate = plan.status === 'verified' && restoration(job.users, draft, prose, rules)
    const batch = plan.status === 'verified' && !candidate && alignments(job.users, draft, prose, rules)
    const result = await reviewDraft(ctx, job, draft, signal, { repair: candidate?.ref, pairs: batch?.pairs })
    if (job.cancelled || !job.current() || !await readBack(fs, original, path, raw, signal)) return 'pending'
    if (batch && (batch.blocked || (batch.unresolved && result.unrelated?.length) ||
        batch.required.some(id => !result.selected?.includes(id)))) {
      job.detail = result.detail ?? 'ambiguous'
      return 'pending'
    }
    if (batch && result.selected) {
      const refs = Object.fromEntries(Object.values(batch.pairs).map((ref, i) => ['v' + (i + 1), ref]))
      const check = await reviewDraft(ctx, job, draft, signal, { pairs: refs })
      if (job.cancelled || !job.current() || !await readBack(fs, original, path, raw, signal)) return 'pending'
      const same = (a, b) => a.length === b.length && a.every(id => b.includes(id))
      if (!check.selected || !same(result.selected.map(id => 'v' + id.slice(1)), check.selected) ||
          !same(result.unrelated, check.unrelated)) {
        job.detail = check.detail ?? 'ambiguous'
        return 'pending'
      }
      unresolved = batch.unresolved === true
      const lines = value.after.split('\n')
      for (const id of result.selected) {
        const { index, value } = batch.edits.get(id)
        lines[index] = value
      }
      plan = semanticPlan(lines.join('\n'), job, result, prose, lines)
      if (plan.status !== 'pending') {
        plan = { ...plan, status: 'repair', detail: result.unrelated.length ? 'pairedAside' : 'verbatim', clean: plan.clean ?? lines.join('\n') }
      }
    } else if (candidate && result.restore) {
      unresolved = batch.unresolved === true
      const lines = value.after.split('\n')
      lines[candidate.index] = candidate.value
      plan = { status: 'repair', detail: 'verbatim', clean: lines.join('\n'), all: initial }
    } else {
      plan = semanticPlan(value.after, job, result, prose)
    }
  }
  if (plan.status !== 'repair') {
    job.detail = plan.detail
    return plan.status
  }

  // Keep the native sandbox, tool admission and stale-version policy. Never
  // fall back to a raw write, a read that refreshes authority or a second edit.
  const tools = ctx.get('tools', false)
  if (!tools || !toolSet?.view(agent).has('edit') || exec.parent !== undefined) return 'pending'
  if (signal.aborted || job.cancelled) return 'pending'
  const text = value.after
  const crlf = raw.includes('\r\n')
  // The native editor decodes away a BOM and infers line endings from its
  // first 4096 characters. Reject cases where it could alter unrelated bytes.
  if (raw.startsWith('\uFEFF') || (crlf && !raw.slice(0, 4096).includes('\r\n'))) return 'pending'
  if (raw.includes('\r') && (!crlf || raw !== text.replaceAll('\n', '\r\n') || text.includes('\r'))) return 'pending'
  const { clean } = plan
  if (Buffer.byteLength(crlf ? clean.replaceAll('\n', '\r\n') : clean) > MAX_BYTES ||
      inspectHandoff(clean, plan.all ?? pins, job.marker).status !== 'verified') return 'pending'
  // Anchor one native edit at the first affected line, through the unique
  // request marker. This also handles a missing pin and a spill together.
  let start = 0
  while (text[start] === clean[start] && start < text.length) start++
  start = text.lastIndexOf('\n', start - 1) + 1
  start = Math.min(start, text.indexOf(job.marker))
  job.editId = randomUUID()
  const args = { file_path: path, old_string: text.slice(start), new_string: clean.slice(start) }
  let batch
  edits.set(job.editId, job)
  try {
    batch = await tools.execute({ agent, signal, toolSet, calls: [
      { type: 'tool-call', id: job.editId, name: 'edit', arguments: JSON.stringify(args) },
    ] })
  } finally {
    edits.delete(job.editId)
  }
  const row = batch.results[0]
  const edit = row?.result
  if (!job.guarded || row?.callId !== job.editId || edit?.isError !== false || edit.value?.path !== path ||
      edit.value.before !== text || edit.value.after !== clean || !job.revision ||
      !await readBack(fs, job.revision, path, crlf ? clean.replaceAll('\n', '\r\n') : clean, signal)) return 'pending'
  if (!job.current()) return 'pending'
  if (job.users) {
    // Check the revision again even on negative answers. A location on
    // a previous version must not be presented as current evidence.
    const result = await reviewDraft(ctx, job, clean.slice(0, clean.indexOf(job.marker)), signal, { recheck: true })
    if (job.cancelled || !job.current() ||
        !await readBack(fs, job.revision, path, crlf ? clean.replaceAll('\n', '\r\n') : clean, signal) ||
        !job.current()) return 'pending'
    const reason = result.detail || (result.missing.length ? 'missing' : result.unrelated.length ? 'unrelated' : null)
    if (reason) {
      job.detail = unresolved ? 'orderOnly' : 'recheck'
      job.review = { reason }
      if (result.line) Object.assign(job.review, { source: result.source, line: result.line })
      return 'pending'
    }
  }
  if (unresolved) {
    job.detail = 'orderOnly'
    return 'pending'
  }
  job.detail = plan.detail
  return 'repaired'
}

export function installHandoffCheck(ctx, observeRead) {
  const jobs = new WeakMap()
  // Preserve the host policy and any refusal. An unguarded backend still has
  // to compare the exact revision observed on this one fresh document.
  const edits = new Map()
  ctx.on('fs/edit-intent', async (target, actor, next) => {
    const job = edits.get(actor?.callId)
    if (!job) return next()
    const intent = await next()
    const { version, target: created } = job.original
    if (job.cancelled || !job.current() || job.guarded || actor.agent !== job.agent || actor.name !== 'edit' ||
        target.targetKey !== created.targetKey || (intent !== undefined && intent?.version !== version)) {
      throw new Error('Handoff edit no longer matches the created file')
    }
    job.guarded = true
    return intent ?? { version }
  }, { prepend: true })
  const cancel = (session) => {
    const job = jobs.get(session)
    if (job) {
      job.cancelled = true
      job.stop?.()
    }
    jobs.delete(session)
  }
  ctx.on('agent/inbox/discarded', ({ agent, message }) => {
    if (jobs.get(agent.session)?.id === message.id) cancel(agent.session)
  })
  const onEvent = (session, event) => {
    const job = jobs.get(session)
    if (!job) return
    if (event.type === 'user/message' && event.data?.id === job.id &&
        event.data.source?.kind === PROBE_SOURCE && event.data.source.guardDraft === session.id) job.active = true
    else if ((job.active && event.type === 'turn/end') ||
        (event.type === 'command/run' && event.data?.name === 'guard' &&
          ['pin', 'unpin', 'reset'].includes(parseGuardCommand(event.data.args).verb)) ||
        (event.type === 'user/message' && event.data?.source?.kind === 'user')) cancel(session)
  }
  ctx.on('fs/observed', (target, observation, actor) => {
    observeRead?.(target, observation, actor)
    const job = jobs.get(actor?.agent?.session)
    if (!job?.active || job.agent !== actor.agent || observation?.kind !== 'present') return
    const entry = { target, version: observation.version, callId: actor.callId }
    if (actor.name === 'write' && !job.used) job.original = entry
    if (actor.name === 'edit' && job.editId && actor.callId === job.editId) job.revision = entry
  })
  ctx.on('tools/post-execute', async (exec, result, next) => {
    const job = jobs.get(exec.agent?.session)
    if (!job?.active || job.used || exec.agent !== job.agent || exec.name !== 'write' ||
        typeof exec.arguments?.file_path !== 'string' ||
        resolve(job.cwd, exec.arguments.file_path) !== job.path) return next()
    job.used = true
    const decision = await next()
    if (decision.kind !== 'accept' || decision.value !== undefined || job.cancelled) return decision
    let status = 'pending'
    try {
      status = await checkWrite(ctx, job, exec, result, edits)
    } catch {
      // A missing capability, denied edit or stale target cannot prove repair.
    }
    if (job.cancelled || exec.signal.aborted) return decision
    const receipt = {
      role: 'user', id: randomUUID(),
      source: { kind: PROBE_SOURCE, form: 'notice', summary: '交接单核验',
        guardHandoff: { id: job.id, session: exec.agent.session.id, callId: exec.callId, status, detail: job.detail ?? null, ...(job.review ? { review: job.review } : {}) } },
      content: receiptContent(status, job.detail, job.review),
    }
    return { ...decision, additionalContexts: [...decision.additionalContexts ?? [], receipt] }
  })

  const track = (agent, message, draftPath, contract) => {
    const session = agent.session
    const cwd = session.header?.cwd
    if (!localAbsolute(cwd)) return
    const path = resolve(cwd, draftPath)
    const rel = relative(cwd, path)
    if (isAbsolute(rel) || rel.startsWith('..' + sep)) return
    cancel(session)
    jobs.set(session, { agent, cwd, path, id: message.id, ...contract })
  }
  return { track, onEvent }
}
