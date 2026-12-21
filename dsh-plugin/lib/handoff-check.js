import { randomUUID } from 'node:crypto'
import { isAbsolute, relative, resolve, sep } from 'node:path'
import { localAbsolute } from './card-host.js'
import { PROBE_SOURCE, parseGuardCommand } from './core.js'

const MAX_BYTES = 64 * 1024
const sections = ['任务来源', '目标与完成标准', '进度盘点', '关键决策', '涉及文件', '已知坑', '当前卡点', '下一步', '约束', '复跑命令']
const labels = {
  verified: '交接单已读回，结构和固定约束原文核验通过。',
  repaired: '交接单已自动移除文末纠错残句，重新读回核验通过。',
  pending: '交接单待核验。未能确认结构、固定约束或写入版本，不要宣称通过。',
}

function receiptContent(status) {
  return [{ type: 'text', text: labels[status] + ' 回复时说明此结果。不要再次写入或另建文件。' }]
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
    return [{ ...row, source: { ...row.source, guardHandoff: { ...check, status } }, content: receiptContent(status) }]
  })
}

// Only an isolated, unindented self-correction with a stray closing brace is
// eligible. Do not trim prose, examples, code, quotes or a whole unknown tail.
export function inspectHandoff(text, pins) {
  let fence = null
  let section = 0
  let filled = false
  const prose = []
  for (const line of text.split('\n')) {
    const ticks = /^ {0,3}(\x60{3,}|~{3,})(.*)$/u.exec(line)
    if (fence) {
      if (ticks && ticks[1].startsWith(fence) && !ticks[2].trim()) fence = null
      continue
    }
    if (ticks) { fence = ticks[1]; continue }
    if (/^(?: {4}|\t| {0,3}>)/u.test(line)) continue
    const heading = /^#{1,6}\s+(?:\*\*)?(\d{1,2})[.、．)]\s*(.*)$/u.exec(line)
    if (heading) {
      if (section && !filled) return 'pending'
      if (section >= sections.length || +heading[1] !== section + 1 ||
          !heading[2].includes(sections[section])) return 'pending'
      section++
      filled = false
    } else if (line.trim() && !/^#|^\}?(?:oops|sorry)\b/iu.test(line)) filled = true
    prose.push(line)
  }
  const body = prose.join('\n')
  if (fence || section !== sections.length || !filled || !body.includes('用途') ||
      !body.includes('当前最重要的事实') || pins.some(pin => !body.includes(pin))) return 'pending'
  const lines = text.trimEnd().split('\n')
  const last = lines.pop()
  if (/^\}(?:oops|sorry)[,.! ]+(?:i )?(?:need (?:to )?fix|let me fix)(?: (?:it|this|that))?[.!]?$/iu.test(last)) {
    // A lazy continuation can still be part of the preceding quote, list or
    // table without an explicit prefix of its own. Require plain prose.
    if (text.indexOf(last) !== text.lastIndexOf(last) || /<!--|<(?:pre|code|blockquote|table)\b/iu.test(text) ||
        !lines.at(-1)?.trim() || /[:：]\s*$/u.test(lines.at(-1))) return 'pending'
    for (let i = lines.length - 1; i >= 0 && lines[i].trim(); i--) {
      if (/^\s*(?:>|[-*+]\s|\d+[.)]\s)|\||^ {4}|^\t/u.test(lines[i])) return 'pending'
    }
    return 'repair'
  }
  if (!last.trimStart().startsWith('>') && /(?:^\s*|\})(?:oops|sorry)\b/iu.test(last)) return 'pending'
  return 'verified'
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
  const status = inspectHandoff(value.after, pins)
  if (status !== 'repair') return status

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
  const start = text.lastIndexOf('\n', text.trimEnd().length - 1) + 1
  const clean = text.slice(0, start)
  if (inspectHandoff(clean, pins) !== 'verified') return 'pending'
  job.editId = randomUUID()
  const args = { file_path: path, old_string: text.slice(start), new_string: '' }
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
  return 'repaired'
}

export function installHandoffCheck(ctx) {
  const jobs = new WeakMap()
  // Preserve the host policy and any refusal. An unguarded backend still has
  // to compare the exact revision observed on this one fresh document.
  const edits = new Map()
  ctx.on('fs/edit-intent', async (target, actor, next) => {
    const job = edits.get(actor?.callId)
    if (!job) return next()
    const intent = await next()
    const { version, target: created } = job.original
    if (job.cancelled || job.guarded || actor.agent !== job.agent || actor.name !== 'edit' ||
        target.targetKey !== created.targetKey || (intent !== undefined && intent?.version !== version)) {
      throw new Error('Handoff edit no longer matches the created file')
    }
    job.guarded = true
    return intent ?? { version }
  }, { prepend: true })
  const cancel = (session) => {
    const job = jobs.get(session)
    if (job) job.cancelled = true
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
        guardHandoff: { id: job.id, session: exec.agent.session.id, callId: exec.callId, status } },
      content: receiptContent(status),
    }
    return { ...decision, additionalContexts: [...decision.additionalContexts ?? [], receipt] }
  })

  const track = (agent, message, draftPath, pins) => {
    const session = agent.session
    const cwd = session.header?.cwd
    if (!localAbsolute(cwd)) return
    const path = resolve(cwd, draftPath)
    const rel = relative(cwd, path)
    if (isAbsolute(rel) || rel.startsWith('..' + sep)) return
    cancel(session)
    jobs.set(session, { agent, cwd, path, id: message.id, pins: pins.map(pin => pin.text) })
  }
  return { track, onEvent }
}
