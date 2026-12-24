/**
 * Pure logic for dsh-context-guard.
 *
 * Nothing in this file imports a DSH package, so it can be unit tested with
 * plain Node and the host plugin can stay dependency-free.
 *
 * The central rule of this plugin:
 *   compression count is metadata, never a verdict.
 * The only verdict is the three-part behavioral self-check requested after a
 * compaction: constraints, changed files + reasons, next step + verify command.
 */

import { isAbsolute, normalize, relative, resolve } from 'node:path'

/** Source kind used by the probe/advice messages this plugin injects. */
export const PROBE_SOURCE = 'dsh-context-guard'
export const RECOVERY_SOURCE = 'dsh-context-guard-recovery'
/** Marker that identifies the real self-check prompt (advice messages do not carry it). */
export const PROBE_MARKER = '[[DSH-CONTEXT-GUARD:PROBE:'
/** Marker used by short advisory injections so the fold can ignore them. */
export const ADVICE_MARKER = '[[DSH-CONTEXT-GUARD:ADVICE]]'
/**
 * Source field carrying the machine report of a background self-check.
 *
 * Background probes run in a fork child, so their answer never reaches this
 * session's log. The host folds the parsed report back into the parent by
 * injecting one message whose `source[REPORT_FIELD]` holds the raw JSON text;
 * the visible content stays human-readable and the projection keeps its
 * durable, restart-safe state.
 */
export const REPORT_FIELD = 'guardReport'
/** Wire/state semantic version. Bump when the fold semantics change. */
export const STATE_VERSION = 13

const MAX_FILES = 200
export const MAX_PINS = 20
export const MAX_PIN_LENGTH = 1000
const MAX_PENDING_WRITES = 40
const MAX_PENDING_COMMANDS = 8
const MAX_REPORT_CONSTRAINTS = 40
const MAX_REPORT_FILES = 100
const MAX_REPORT_VERIFY = 20
const MAX_REPORT_UNKNOWNS = 20
const MAX_ANSWER_TEXT = 12000

const VERDICTS = new Set(['green', 'yellow', 'red'])
const LEVEL_ORDER = { green: 0, yellow: 1, red: 2 }

// File counts describe report coverage. They cannot establish lost context.
const MISSING_RATIO_YELLOW = 0.5
const MISSING_COUNT_YELLOW = 2

function isObject(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function numberOr(value, fallback) {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback
}

function stringOr(value, fallback = '') {
  return typeof value === 'string' ? value : fallback
}

function stringArray(value, max) {
  const list = Array.isArray(value) ? value : typeof value === 'string' ? [value] : []
  return list
    .filter((entry) => typeof entry === 'string' && entry.trim().length > 0)
    .map((entry) => entry.trim())
    .slice(0, max)
}

function touch(state, patch, time) {
  return { ...state, ...patch, updatedAt: numberOr(time, state.updatedAt) }
}

function emptyProbe() {
  return {
    status: 'none',
    forCompactionSeq: null,
    promptSeq: null,
    promptAt: null,
    answerSeq: null,
    answerAt: null,
    answeredForCompactionSeq: null,
    requestedBy: null,
    answerText: '',
  }
}

/**
 * Initial projection state.
 * @param {{id?: string, cwd?: string}} header - immutable session metadata.
 * @param {number} inheritedEventCount - length of the fork-inherited prefix.
 */
export function initialGuardState(header = {}, inheritedEventCount = 0) {
  return {
    v: STATE_VERSION,
    sessionId: stringOr(header.id),
    inheritedEventCount,
    auditRevision: 0,
    cwd: stringOr(header?.cwd),
    compactions: 0,
    seenCompactions: [],
    lastCompaction: null,
    lastSummary: null,
    firstAudit: null,
    probe: emptyProbe(),
    report: null,
    userVerdict: null,
    pins: [],
    files: [],
    pendingWrites: [],
    handoff: null,
    pendingCommands: [],
    request: null,
    // Bumped by `/guard show`; the client hides the dock when its stored epoch
    // matches this value, so a hidden dock can always be brought back.
    dockEpoch: 0,
    updatedAt: 0,
  }
}

/** Minimal schemastery/zod-shaped validator for registry checkpoints. */
export const stateSchema = {
  parse(raw) {
    if (!isObject(raw)) throw new Error('contextGuard state must be an object')
    if (raw.v !== STATE_VERSION) throw new Error(`unsupported contextGuard state version: ${String(raw.v)}`)
    return raw
  },
}

/** Minimal schema for the client-facing wire view. */
export const viewSchema = {
  parse(raw) {
    if (!isObject(raw) || raw.v !== STATE_VERSION) throw new Error('invalid contextGuard view')
    return raw
  },
}

/** Extract plain text from a content-block array; reasoning blocks are ignored on purpose. */
export function textOfContent(content) {
  if (!Array.isArray(content)) return ''
  const parts = []
  for (const block of content) {
    if (isObject(block) && block.type === 'text' && typeof block.text === 'string' && block.text.length > 0) {
      parts.push(block.text)
    }
  }
  return parts.join('\n')
}

export function matchesAuditCompaction(source, compaction) {
  if (compaction === null) return source.guardCompactionSeq == null && source.guardCompactionId == null
  return source.guardCompactionSeq === compaction.seq && source.guardCompactionId === compaction.compactionId
}

/** Whether a compaction/end event represents a successful compaction. */
function compactionFailed(data) {
  return data?.error !== undefined && data?.error !== null
}

export const resumesTask = (text) => /^(?:继续|请继续|继续执行|继续推进|下一步|continue|proceed)[。.!！]?$/iu.test(text.trim())

function expireAudit(state) {
  const patch = { auditRevision: state.auditRevision + 1 }
  if (state.report?.inbox) {
    patch.report = null
    // A newer compaction or foreground probe owns its own lifecycle.
    if (state.probe.status === 'answered' && state.probe.answerSeq === state.report.seq) patch.probe = emptyProbe()
  }
  return patch
}

function requestHandoffCheck(state, message, time) {
  const path = normalizePath(state.cwd, message.source.guardDraftPath)
  if (!path) return state
  return touch(state, { handoff: { id: message.id, status: 'requested', path, callId: null } }, time)
}

// Historical count only: an accepted, first result of this specific successful
// compaction. Use the canonical lifecycle (reset, cancel, guest, new epoch),
// not a second parser over excerpts of the log.
function firstAudit(state, event, report, bound) {
  const c = state.lastCompaction
  if (state.firstAudit || !bound || !c || c.failed || !c.compactionId ||
      report.forCompactionSeq !== c.seq || !Number.isSafeInteger(event.seq) ||
      event.seq <= c.seq || c.seq < state.inheritedEventCount) return state.firstAudit
  return {compactionSeq:c.seq, compactionId:c.compactionId, seq:event.seq,
    files:report.files.length, project:report.project ?? null}
}

function foldNotice(state, source, event, time) {
  const machine = source[REPORT_FIELD]
  if (typeof machine !== 'string' || !machine.trim()) return state
  if (!matchesAuditCompaction(source, state.lastCompaction)) return state
  const report = parseReport(
    machine.includes('{') ? `DSH_GUARD_JSON: ${machine}` : machine,
    time,
    numberOr(event.seq, 0),
    state.lastCompaction?.seq ?? null,
  )
  if (report === null) return state
  if (source.guardInbox !== undefined) {
    report.inbox = true
    report.project = source.guardInbox.project
  }
  report.assessment = assessReport(state, report, source.guardCardCheck)
  return touch(state, {
    probe: {
      ...state.probe,
      status: 'answered',
      answerSeq: numberOr(event.seq, 0),
      answerAt: time,
      answeredForCompactionSeq: state.lastCompaction?.seq ?? state.probe.forCompactionSeq,
      answerText: '',
    },
    firstAudit: firstAudit(state,event,report,source.principal === undefined && source.form === 'notice'),
    ...(report.inbox ? { userVerdict: null } : {}),
    report,
  }, time)
}

/**
 * Fold one committed session event into the guard state.
 * Must be synchronous and return the same state object for unrelated events.
 */
export function applyGuardEvent(state, event) {
  if (!isObject(event) || typeof event.type !== 'string') return state
  const time = numberOr(event.time, state.updatedAt)
  const data = isObject(event.data) ? event.data : {}

  switch (event.type) {
    case 'request/context': {
      return touch(state, {
        request: {
          provider: typeof data.provider === 'string' ? data.provider : state.request?.provider,
          model: typeof data.model === 'string' ? data.model : state.request?.model,
          contextWindow: typeof data.contextWindow === 'number' ? data.contextWindow : state.request?.contextWindow,
          at: time,
        },
      }, time)
    }

    case 'compaction/summary': {
      return touch(state, {
        lastSummary: {
          compactionId: typeof data.compactionId === 'string' ? data.compactionId : undefined,
          shadowedTokens: typeof data.shadowedTokenCount === 'number' ? data.shadowedTokenCount : undefined,
          shadowedCount: Array.isArray(data.shadowedSeqs) ? data.shadowedSeqs.length : undefined,
          provider: typeof data.provider === 'string' ? data.provider : undefined,
          model: typeof data.model === 'string' ? data.model : undefined,
          seq: event.seq,
          at: time,
        },
      }, time)
    }

    case 'compaction/end': {
      const failed = compactionFailed(data)
      const summary =
        state.lastSummary !== null &&
        (typeof data.compactionId !== 'string' || state.lastSummary.compactionId === data.compactionId)
          ? state.lastSummary
          : null
      const lastCompaction = {
        seq: numberOr(event.seq, 0),
        time,
        // Projection summaries cross the Host API as lossless JSON. Optional
        // metadata must be null, never an own property whose value is undefined.
        compactionId: (typeof data.compactionId === 'string' ? data.compactionId : summary?.compactionId) ?? null,
        shadowedTokens: summary?.shadowedTokens ?? null,
        shadowedCount: summary?.shadowedCount ?? null,
        provider: summary?.provider ?? null,
        model: summary?.model ?? null,
        sourceCommandId: typeof data.sourceCommandId === 'string' ? data.sourceCommandId : null,
        failed,
        error: failed ? stringOr(data.error?.message, String(data.error)).slice(0, 500) : null,
      }
      const id = lastCompaction.compactionId
      if (id !== null && state.seenCompactions.includes(id)) return state
      if (failed) {
        return touch(state, { lastCompaction, lastSummary: null, firstAudit: null }, time)
      }
      return touch(state, {
        compactions: state.compactions + 1,
        seenCompactions: id === null ? state.seenCompactions : [...state.seenCompactions, id],
        lastCompaction,
        lastSummary: null,
        firstAudit: null,
        probe: {
          ...emptyProbe(),
          status: 'due',
          forCompactionSeq: lastCompaction.seq,
          answeredForCompactionSeq: state.probe.answeredForCompactionSeq,
        },
        userVerdict: null,
      }, time)
    }

    case 'tool/call': {
      const write = writeFromToolCall(data.name, data.arguments, state.cwd)
      if (write === null) return state
      const callId = typeof data.callId === 'string' ? data.callId : ''
      if (callId.length === 0) return state
      const pendingWrites = [
        ...state.pendingWrites.filter((entry) => entry.callId !== callId),
        { ...write, callId, seq: numberOr(event.seq, 0), at: time },
      ].slice(-MAX_PENDING_WRITES)
      return touch(state, { pendingWrites }, time)
    }

    case 'tool/result': {
      const message = isObject(data.message) ? data.message : {}
      const callId =
        typeof message.toolCallId === 'string'
          ? message.toolCallId
          : typeof message.callId === 'string'
            ? message.callId
            : isObject(message.source) && typeof message.source.callId === 'string'
              ? message.source.callId
              : ''
      if (callId.length === 0) return state
      const pending = state.pendingWrites.find((entry) => entry.callId === callId)
      if (pending === undefined) return state
      const pendingWrites = state.pendingWrites.filter((entry) => entry.callId !== callId)
      if (message.isError === true || data.error !== undefined) {
        return touch(state, { pendingWrites }, time)
      }
      // Multiple writes may settle before the host publishes the first
      // receipt. Never certify an intervening edit with an earlier result.
      let handoff = state.handoff
      if (handoff && relative(handoff.path, pending.abs) === '') {
        handoff = handoff.callId === null ? { ...handoff, callId } : { ...handoff, status: 'pending', detail: null, review: undefined }
      }
      return touch(state, {
        handoff,
        pendingWrites,
        files: mergeFileRecord(state.files, pending, time),
      }, time)
    }

    case 'agent/inbox/spliced': {
      // The desktop host commits a single insertion synchronously on inject/followup.
      // Dequeues, requeues, inherited prefixes and ordinary messages are not new reports.
      if ((data.target !== 'next-step' && data.target !== 'next-turn') ||
          data.removedCount || data.outcome || !Array.isArray(data.inserted) || data.inserted.length !== 1 ||
          !Number.isSafeInteger(event.seq) || event.seq < state.inheritedEventCount) return state
      const row = data.inserted[0]
      const source = row?.source
      if (row?.role === 'user' && source?.kind === PROBE_SOURCE && source.form === 'notice' &&
          source.principal === undefined && state.sessionId && source.guardDraft === state.sessionId &&
          source.guardDraftSeq === event.seq && typeof row.id === 'string' && row.id) {
        return requestHandoffCheck(state, row, time)
      }
      const check = source?.guardHandoff
      if (row?.role === 'user' && source?.kind === PROBE_SOURCE && source.form === 'notice' &&
          source.principal === undefined && check?.session === state.sessionId && state.handoff &&
          state.handoff.id === check.id && state.handoff.status === 'requested' &&
          state.handoff.callId && state.handoff.callId === check.callId &&
          ['pending', 'verified', 'repaired'].includes(check.status)) {
        const detail = Object.hasOwn(handoffDetails, check.detail) ? check.detail : null
        const handoff = { ...state.handoff, status: check.status, detail }
        if (['recheck', 'orderOnly'].includes(detail) && check.status === 'pending') handoff.review = reviewIssue(check.review)
        return touch(state, { handoff }, time)
      }
      if (row?.role !== 'user' || source?.kind !== PROBE_SOURCE || source.form !== 'notice' ||
          source.principal !== undefined || !state.sessionId || source.guardInbox?.session !== state.sessionId ||
          source.guardInbox.seq !== event.seq || typeof row.id !== 'string' || !row.id || source.guardInbox.id !== row.id) return state
      return foldNotice(state, source, event, time)
    }

    case 'user/message': {
      const sourceKind = isObject(data.source) ? stringOr(data.source.kind) : ''
      if (sourceKind === PROBE_SOURCE && data.source.guardDraft === state.sessionId && state.sessionId &&
          data.source.principal === undefined && typeof data.id === 'string' && data.id && event.seq >= state.inheritedEventCount) {
        if (data.source.guardDraftSeq !== undefined) return state
        return requestHandoffCheck(state, data, time)
      }
      if (sourceKind === 'user' && (data.source.principal !== undefined || !resumesTask(textOfContent(data.content)))) {
        state = touch(state, expireAudit(state), time)
      } else if (sourceKind === 'user' && state.report?.inbox) {
        // Re-evaluate the live branch at the view boundary even on a plain continuation.
        state = touch(state, {}, time)
      }
      if (sourceKind === RECOVERY_SOURCE) return state
      if (sourceKind === PROBE_SOURCE) {
        // Background self-check: the fork child answered in its own session, so
        // the host folds the parsed report back by injecting one message whose
        // source carries the raw JSON. Fold it exactly like a turn/end answer.
        // An inbox receipt is already projected. Model admission is not a second check.
        if (data.source.guardInbox !== undefined) return state
        if (typeof data.source[REPORT_FIELD] === 'string' && data.source[REPORT_FIELD].trim()) {
          return foldNotice(state, data.source, event, time)
        }
        const text = textOfContent(data.content)
        if (!text.includes(PROBE_MARKER)) return state // advisory injection
        if (data.source.guardCompactionSeq !== undefined && !matchesAuditCompaction(data.source, state.lastCompaction)) return state
        if (state.probe.status === 'queued' && state.probe.promptSeq !== null) return state
        const after = text.slice(text.indexOf(PROBE_MARKER) + PROBE_MARKER.length)
        const requestedBy = after.split(']]')[0].trim() || 'auto'
        return touch(state, {
          probe: {
            ...state.probe,
            status: 'queued',
            forCompactionSeq: state.lastCompaction?.seq ?? state.probe.forCompactionSeq,
            promptSeq: numberOr(event.seq, 0),
            promptAt: time,
            requestedBy,
            firstBound: data.source.principal === undefined && matchesAuditCompaction(data.source,state.lastCompaction)
              ? state.lastCompaction?.seq ?? null : null,
            answerSeq: null,
            answerAt: null,
            answerText: '', answerTruncated: false,
          },
        }, time)
      }
      if (state.probe.status === 'queued') {
        // The user cut in before the probe's turn ended; do not keep waiting forever.
        return touch(state, { probe: { ...state.probe, status: 'skipped' } }, time)
      }
      return state
    }

    case 'assistant/message': {
      if (state.probe.status !== 'queued') return state
      const message = isObject(data.message) ? data.message : {}
      const text = textOfContent(message.content)
      if (text.trim().length === 0) return state
      const joined = `${state.probe.answerText}\n${text}`
      const answerText = joined.slice(-MAX_ANSWER_TEXT)
      return touch(state, { probe: { ...state.probe, answerText,
        answerTruncated: state.probe.answerTruncated === true || joined.length > MAX_ANSWER_TEXT } }, time)
    }

    case 'turn/end': {
      if (state.probe.status !== 'queued') return state
      const parse = state.probe.requestedBy === 'manual' ? parseReport : parseCompleteReport
      const report = state.probe.answerTruncated || data.error ? null :
        parse(state.probe.answerText, time, numberOr(event.seq, 0), state.lastCompaction?.seq ?? null)
      const probe = {
        ...state.probe,
        status: 'answered',
        answerSeq: numberOr(event.seq, state.probe.answerSeq),
        answerAt: time,
        answeredForCompactionSeq: state.probe.forCompactionSeq,
        answerText: '',
      }
      if (report === null) {
        return touch(state, { probe }, time)
      }
      report.assessment = assessReport(state, report)
      return touch(state, { probe, report,
        firstAudit:firstAudit(state,event,report,state.probe.firstBound === state.lastCompaction?.seq) }, time)
    }

    case 'command/run': {
      if (data.name !== 'guard') return state
      if (parseGuardCommand(data.args).verb === 'pin' &&
          (data.source?.kind !== 'user' || data.source.principal !== undefined)) return state
      const commandId = typeof data.commandId === 'string' ? data.commandId : ''
      if (commandId.length === 0) return state
      const pendingCommands = [
        ...state.pendingCommands.filter((entry) => entry.commandId !== commandId),
        { commandId, args: stringOr(data.args), seq: numberOr(event.seq, 0) },
      ].slice(-MAX_PENDING_COMMANDS)
      return touch(state, { pendingCommands }, time)
    }

    case 'command/done': {
      const commandId = typeof data.commandId === 'string' ? data.commandId : ''
      if (commandId.length === 0) return state
      const pending = state.pendingCommands.find((entry) => entry.commandId === commandId)
      if (pending === undefined) return state
      const pendingCommands = state.pendingCommands.filter((entry) => entry.commandId !== commandId)
      if (data.kind !== 'success') return touch(state, { pendingCommands }, time)
      return applyGuardCommand(state, pending.args, data.text, time, numberOr(event.seq, 0), pendingCommands)
    }

    default:
      return state
  }
}

/** Apply a successful `/guard` command's state transition. */
function applyGuardCommand(state, args, resultText, time, seq, pendingCommands) {
  const command = parseGuardCommand(args)
  let patch = { pendingCommands }
  if (state.handoff && ['pin', 'unpin', 'reset'].includes(command.verb)) {
    patch.handoff = { ...state.handoff, status: 'pending', detail: null, review: undefined }
  }
  if (['pin', 'unpin', 'verdict', 'reset'].includes(command.verb)) {
    patch = { ...patch, ...expireAudit(state) }
  }
  if (command.verb === 'verdict') {
    patch = {
      ...patch,
      userVerdict: {
        level: command.level,
        reason: (command.reason.length > 0 ? command.reason : '人工判定').slice(0, 1000),
        at: time,
        seq,
      },
      probe: {
        ...state.probe,
        status: 'answered',
        answerSeq: seq,
        answerAt: time,
        answeredForCompactionSeq: state.lastCompaction?.seq ?? state.probe.forCompactionSeq,
        answerText: '',
      },
    }
  } else if (command.verb === 'pin') {
    // Replay successful historical events with their original bounds.
    // New commands reject overflow before they can produce success.
    const text = command.text.trim().slice(0, MAX_PIN_LENGTH)
    if (text.length > 0) {
      const pins = [
        ...state.pins.filter((pin) => pin.text !== text),
        { text, at: time, seq },
      ].slice(-MAX_PINS)
      patch = { ...patch, pins }
    }
  } else if (command.verb === 'unpin') {
    if (command.text === 'all') patch = { ...patch, pins: [] }
    else {
      const index = Number.parseInt(command.text, 10)
      if (Number.isSafeInteger(index) && index > 0 && index <= state.pins.length) {
        patch = { ...patch, pins: state.pins.filter((_, i) => i !== index - 1) }
      }
    }
  } else if (command.verb === 'reset') {
    patch = {
      ...patch,
      compactions: 0,
      lastCompaction: null,
      lastSummary: null,
      probe: emptyProbe(),
      report: null,
      userVerdict: null,
    }
  } else if (command.verb === 'show') {
    patch = { ...patch, dockEpoch: numberOr(state.dockEpoch, 0) + 1 }
  }
  return touch(state, patch, time)
}

/**
 * The command grammar under `/guard`.
 * @param {string} raw - everything after the command name.
 */
export function parseGuardCommand(raw) {
  const input = stringOr(raw).trim()
  if (input.length === 0) return { verb: 'status', text: '' }
  const match = /^(\S+)(?:\s+([\s\S]*))?$/.exec(input)
  const head = (match?.[1] ?? '').toLowerCase()
  const tail = (match?.[2] ?? '').trim()
  if (head === 'green' || head === 'yellow' || head === 'red') {
    return { verb: 'verdict', level: head, reason: tail }
  }
  if (head === 'pin') return { verb: 'pin', text: tail }
  if (head === 'unpin') return { verb: 'unpin', text: tail.toLowerCase() }
  if (head === 'panel' || head === 'find' || head === 'read' || head === 'transfer' || head === 'memory') return { verb: head, text: tail }
  if (head === 'check' || head === 'reconcile' || head === 'status' || head === 'prompt' || head === 'handoff' || head === 'reset' || head === 'show' || head === 'help') {
    return { verb: head, text: tail }
  }
  return { verb: 'unknown', text: input }
}

/** Normalize one path against the session cwd. */
export function normalizePath(cwd, path) {
  if (typeof path !== 'string' || path.trim().length === 0) return null
  const raw = path.trim().replace(/^[`'"]+|[`'"]+$/g, '')
  if (raw.length === 0) return null
  try {
    return normalize(isAbsolute(raw) ? raw : resolve(cwd || process.cwd(), raw))
  } catch {
    return null
  }
}

/** Display a path relative to the session cwd when it is inside it. */
export function displayPath(cwd, abs) {
  if (typeof abs !== 'string' || abs.length === 0) return ''
  if (typeof cwd !== 'string' || cwd.length === 0) return abs
  try {
    const rel = relative(cwd, abs)
    if (rel.length > 0 && !rel.startsWith('..') && !isAbsolute(rel)) return rel
  } catch {
    // fall through
  }
  return abs
}

function lineCount(text) {
  if (typeof text !== 'string' || text.length === 0) return 0
  let lines = text.split('\n').length
  if (text.endsWith('\n')) lines -= 1
  return Math.max(0, lines)
}

function sizeOfChange(addedText, removedText) {
  return { added: lineCount(addedText), removed: lineCount(removedText) }
}

/** Extract the write footprint of one file-writing tool call, if any. */
export function writeFromToolCall(name, rawArguments, cwd) {
  if (typeof name !== 'string' || typeof rawArguments !== 'string') return null
  let args
  try {
    args = JSON.parse(rawArguments)
  } catch {
    return null
  }
  if (!isObject(args)) return null
  const path = typeof args.path === 'string' ? args.path : typeof args.file_path === 'string' ? args.file_path : undefined
  if (path === undefined) return null
  const abs = normalizePath(cwd, path)
  if (abs === null) return null
  let footprint = { added: 0, removed: 0 }
  if (name === 'write') {
    footprint = sizeOfChange(stringOr(args.content), undefined)
  } else if (name === 'edit') {
    footprint = sizeOfChange(stringOr(args.new_string), stringOr(args.old_string))
  } else if (name === 'str_replace_editor') {
    const command = stringOr(args.command)
    if (command === 'create') footprint = sizeOfChange(stringOr(args.file_text), undefined)
    else if (command === 'str_replace') footprint = sizeOfChange(stringOr(args.new_str), stringOr(args.old_str))
    else if (command === 'insert') footprint = sizeOfChange(stringOr(args.new_str), undefined)
    else return null
  } else {
    return null
  }
  return { path, abs, ...footprint }
}

function mergeFileRecord(files, write, time) {
  const existing = files.find((entry) => entry.abs === write.abs)
  let next
  if (existing === undefined) {
    next = {
      path: write.path,
      abs: write.abs,
      writes: 1,
      added: write.added,
      removed: write.removed,
      lastAt: time,
    }
  } else {
    next = {
      ...existing,
      path: write.path,
      writes: existing.writes + 1,
      added: existing.added + write.added,
      removed: existing.removed + write.removed,
      lastAt: Math.max(existing.lastAt, time),
    }
  }
  const merged = files.map((entry) => (entry.abs === write.abs ? next : entry))
  if (!files.some((entry) => entry.abs === write.abs)) merged.push(next)
  return merged.sort((left, right) => right.lastAt - left.lastAt).slice(0, MAX_FILES)
}

/**
 * Parse the machine-readable report the probe asks the model to emit.
 * Accepted forms: a `DSH_GUARD_JSON:` line, a ```json fenced block, or an
 * object carrying a `verdict` plus at least one report field.
 */
// Live automatic model answers, not backward-compatible archived notices.
// Do not extract a green example from prose or an earlier JSON object when the
// actual final answer is absent/truncated. The complete envelope must parse.
export function parseCompleteReport(text, at, seq, compactionSeq) {
  if (typeof text !== 'string' || Buffer.byteLength(text, 'utf8') > 65536) return null
  const marker = 'DSH_GUARD_JSON:'
  const parts = text.trim().split(marker)
  if (parts.length > 2) return null
  let raw = parts.at(-1).trim()
  if (raw.startsWith('```')) {
    const fenced = /^```(?:json)?\s*([\s\S]+?)\s*```$/iu.exec(raw)
    if (!fenced) return null
    raw = fenced[1]
  }
  try {
    const value = JSON.parse(raw)
    if (typeof value?.nextStep !== 'string' || !value.nextStep.trim() || !Array.isArray(value.verify) ||
        !value.verify.some(row => typeof row === 'string' && row.trim())) return null
    return normalizeReport(value, at, seq, compactionSeq)
  } catch { return null }
}

export function parseReport(text, at, seq, forCompactionSeq) {
  if (typeof text !== 'string' || text.length === 0) return null
  const candidates = []
  const marker = 'DSH_GUARD_JSON'
  const markerIndex = text.indexOf(marker)
  if (markerIndex !== -1) {
    const brace = text.indexOf('{', markerIndex)
    if (brace !== -1) candidates.push(brace)
  }
  const fence = /```(?:json)?\s*/gi
  for (const match of text.matchAll(fence)) {
    const brace = text.indexOf('{', match.index + match[0].length)
    if (brace !== -1) candidates.push(brace)
  }
  const anyBrace = text.indexOf('{')
  if (anyBrace !== -1) candidates.push(anyBrace)
  const seen = new Set()
  for (const start of candidates) {
    if (seen.has(start)) continue
    seen.add(start)
    const raw = extractBalancedJson(text, start)
    if (raw === null) continue
    let parsed
    try {
      parsed = JSON.parse(raw)
    } catch {
      continue
    }
    const report = normalizeReport(parsed, at, seq, forCompactionSeq)
    if (report !== null) return report
  }
  return null
}

/** Extract one balanced JSON object starting at `start`. */
export function extractBalancedJson(text, start) {
  let depth = 0
  let inString = false
  let escaped = false
  for (let index = start; index < text.length; index += 1) {
    const char = text[index]
    if (inString) {
      if (escaped) escaped = false
      else if (char === '\\') escaped = true
      else if (char === '"') inString = false
      continue
    }
    if (char === '"') {
      inString = true
      continue
    }
    if (char === '{') depth += 1
    else if (char === '}') {
      depth -= 1
      if (depth === 0) return text.slice(start, index + 1)
    }
  }
  return null
}

function normalizeVerdict(value) {
  if (typeof value !== 'string') return ''
  const text = value.trim().toLowerCase()
  if (VERDICTS.has(text)) return text
  if (text === '🟢' || text === '绿' || text === '绿灯' || text === 'g') return 'green'
  if (text === '🟡' || text === '黄' || text === '黄灯' || text === 'y') return 'yellow'
  if (text === '🔴' || text === '红' || text === '红灯' || text === 'r') return 'red'
  return ''
}

function normalizeReport(raw, at, seq, forCompactionSeq) {
  if (!isObject(raw)) return null
  const verdict = normalizeVerdict(raw.verdict)
  if (!VERDICTS.has(verdict)) return null
  const constraints = Array.isArray(raw.constraints)
    ? raw.constraints
        .map((entry) =>
          typeof entry === 'string'
            ? { text: entry, source: '', certain: true }
            : isObject(entry)
              ? {
                  text: stringOr(entry.text),
                  source: stringOr(entry.source),
                  certain: entry.certain !== false,
                }
              : null,
        )
        .filter((entry) => entry !== null && entry.text.trim().length > 0)
        .slice(0, MAX_REPORT_CONSTRAINTS)
    : []
  const files = Array.isArray(raw.files)
    ? raw.files
        .map((entry) =>
          typeof entry === 'string'
            ? { path: entry, change: '', reason: '', certain: true }
            : isObject(entry)
              ? {
                  path: stringOr(entry.path),
                  change: stringOr(entry.change),
                  reason: stringOr(entry.reason),
                  certain: entry.certain !== false,
                }
              : null,
        )
        .filter((entry) => entry !== null && entry.path.trim().length > 0)
        .slice(0, MAX_REPORT_FILES)
    : []
  const verifyList = Array.isArray(raw.verify) ? raw.verify : typeof raw.verify === 'string' ? [raw.verify] : []
  const unknownList = Array.isArray(raw.unknowns) ? raw.unknowns : typeof raw.unknowns === 'string' ? [raw.unknowns] : []
  const verify = verifyList
    .filter((entry) => typeof entry === 'string' && entry.trim().length > 0)
    .map((entry) => entry.trim())
    .slice(0, MAX_REPORT_VERIFY)
  const unknowns = unknownList
    .filter((entry) => typeof entry === 'string' && entry.trim().length > 0)
    .map((entry) => entry.trim())
    .slice(0, MAX_REPORT_UNKNOWNS)
  const done = stringArray(raw.done, 20)
  const failedAttempts = stringArray(raw.failedAttempts, 20)
  const verified = Array.isArray(raw.verified)
    ? raw.verified
        .map((entry) =>
          typeof entry === 'string'
            ? { command: entry.trim(), result: '' }
            : isObject(entry)
              ? { command: stringOr(entry.command).trim(), result: stringOr(entry.result).trim() }
              : null,
        )
        .filter((entry) => entry !== null && entry.command.length > 0)
        .slice(0, 20)
    : []
  const decisions = Array.isArray(raw.decisions)
    ? raw.decisions
        .map((entry) =>
          typeof entry === 'string'
            ? { decision: entry.trim(), reason: '', rejected: false }
            : isObject(entry)
              ? {
                  decision: stringOr(entry.decision).trim(),
                  reason: stringOr(entry.reason).trim(),
                  rejected: entry.rejected === true,
                }
              : null,
        )
        .filter((entry) => entry !== null && entry.decision.length > 0)
        .slice(0, 20)
    : []
  return {
    verdict,
    constraints,
    files,
    nextStep: stringOr(raw.nextStep),
    verify,
    unknowns,
    objective: stringOr(raw.objective).trim().slice(0, 500),
    done,
    verified,
    decisions,
    failedAttempts,
    spotCheckFile: stringOr(raw.spotCheckFile),
    notes: stringOr(raw.notes),
    at: numberOr(at, 0),
    seq: numberOr(seq, 0),
    forCompactionSeq,
    assessment: null,
  }
}

function normalizeForMatch(text) {
  return stringOr(text)
    .toLowerCase()
    .replace(/[\s`*_#\-—:：;；,.，。!?！？"'“”‘’()（）[\]【】{}<>《》|/\\]+/g, '')
}

function bigrams(text) {
  const normalized = normalizeForMatch(text)
  const grams = []
  for (let index = 0; index < normalized.length - 1; index += 1) {
    grams.push(normalized.slice(index, index + 2))
  }
  return grams
}

/** Heuristic: did the report's constraint text preserve this pinned constraint? */
export function matchesPin(pinText, reportTexts) {
  return comparePin(pinText, reportTexts) === true
}

function comparePin(pinText, reportTexts, strict = false) {
  // A near-identical action with a flipped prohibition is not a paraphrase.
  const denial = /^(?:禁止|严禁|不要|不得|不可|不准|不允许|不能|切勿|请勿|(?:do not|must not|don't|never)\s+)/iu
  if (denial.test(pinText.trim())) {
    const action = normalizeForMatch(pinText.trim().replace(denial, ''))
    const clauses = reportTexts.flatMap((text) => text.split(/[，,。；;\n]/u)
      .map((s) => s.trim().replace(/^(?:用户要求|用户|约束|user|constraint)\s*[:：]\s*/iu, '')))
    if (action && clauses.some((s) => !denial.test(s) &&
        normalizeForMatch(s.replace(/^(?:允许|可以|同意|批准|(?:allow|may|can)\s+)/iu, '')) === action)) return 'conflict'
    const negatives = clauses.filter((s) => denial.test(s))
    if (action && negatives.some((s) => normalizeForMatch(s.replace(denial, '')) === action)) return true
    reportTexts = negatives
  }
  if (strict) return reportTexts.some((entry) => normalizeForMatch(entry) === normalizeForMatch(pinText))
  const haystack = reportTexts.join('\n')
  const normalizedPin = normalizeForMatch(pinText)
  if (normalizedPin.length === 0) return true
  if (normalizedPin.length <= 6) return normalizeForMatch(haystack).includes(normalizedPin)
  const grams = bigrams(pinText)
  if (grams.length === 0) return normalizeForMatch(haystack).includes(normalizedPin)
  const hay = normalizeForMatch(haystack)
  let matched = 0
  for (const gram of grams) {
    if (hay.includes(gram)) matched += 1
  }
  return matched / grams.length >= 0.55
}

function bump(level, next) {
  return LEVEL_ORDER[next] > LEVEL_ORDER[level] ? next : level
}

export function checkTaskCard(card, report) {
  const certain = report.constraints.filter((item) => item.certain).map((item) => item.text)
  const outcomes = card.items.filter((item) => item.kind === 'ban')
    .map((item) => comparePin(item.text, certain, true))
  return { conflict: outcomes.includes('conflict'), missing: outcomes.filter((item) => !item).length,
    blocked: card.requirements.length }
}

/**
 * Deterministic evidence check of one model self-report.
 *
 * Policy: the model's own verdict is the baseline, and evidence only overrides
 * it on a *hard* contradiction (recalled constraints that are provably wrong,
 * a report that lists no files while many were written, no next step at all).
 * Ordinary bookkeeping noise — a few helper files omitted, shell-written paths
 * the native write tools never saw, honestly declared unknowns — is reported as
 * context but never demotes the verdict. The old policy graded every blemish as
 * a demotion, which turned a healthy 29%-context conversation yellow.
 *
 */
export function assessReport(state, report, cardCheck) {
  const reasons = []
  const notes = []
  const checks = { constraints: 'n/a', files: 'n/a', next: 'n/a' }
  let level = VERDICTS.has(report.verdict) ? report.verdict : 'green'

  const reportConstraintTexts = report.constraints.map((entry) => entry.text)
  const reportPaths = report.files
    .map((entry) => normalizePath(state.cwd, entry.path))
    .filter((path) => path !== null)
  const actualPaths = state.files.map((entry) => entry.abs)
  const actualSet = new Set(actualPaths)
  const reportSet = new Set(reportPaths)
  const missing = actualPaths.filter((path) => !reportSet.has(path))
  const phantom = reportPaths.filter((path) => !actualSet.has(path))

  if (state.pins.length > 0) {
    const matches = state.pins.map((pin) => comparePin(pin.text, reportConstraintTexts))
    const matched = matches.filter((outcome) => outcome === true).length
    if (matches.includes('conflict')) {
      level = 'red'
      checks.constraints = 'fail'
      reasons.push('报告与明确禁令冲突，暂停相关操作并核对用户原话')
    } else if (matched === 0) {
      level = 'red'
      checks.constraints = 'fail'
      reasons.push(`固定的 ${state.pins.length} 条不可动约束一条都没有被复述`)
    } else if (matched < state.pins.length) {
      level = bump(level, 'yellow')
      checks.constraints = 'warn'
      reasons.push(`固定约束只复述了 ${matched}/${state.pins.length} 条`)
    } else {
      checks.constraints = 'pass'
    }
  } else if (report.constraints.length === 0) {
    // "无" is a legitimate answer when nothing is pinned; only note it.
    checks.constraints = 'pass'
    notes.push('报告没有列出约束（若确实没有不可动约束则正常）')
  } else {
    checks.constraints = 'pass'
  }

  // These counts come from the local card at audit time, never the model.
  if (cardCheck?.conflict) {
    level = 'red'
    checks.constraints = 'fail'
    reasons.push('自检与任务卡明确禁令冲突，请核对相关操作')
  } else if (cardCheck?.missing > 0) {
    level = bump(level, 'yellow')
    if (checks.constraints === 'pass') checks.constraints = 'warn'
    reasons.push('任务卡有 ' + cardCheck.missing + ' 条禁令未能逐条确认，请用 /guard panel 核对')
  }
  if (cardCheck?.blocked > 0) {
    level = bump(level, 'yellow')
    reasons.push('有 ' + cardCheck.blocked + ' 项步骤依据待核验，仅影响相关步骤')
  }

  if (actualPaths.length >= 3 && reportPaths.length === 0) {
    level = bump(level, 'yellow')
    checks.files = 'warn'
    reasons.push(`本会话写入 ${actualPaths.length} 个文件，报告未列出路径，相关步骤待核验`)
  } else if (missing.length > 0) {
    const missingRatio = missing.length / actualPaths.length
    if (missing.length >= MISSING_COUNT_YELLOW && missingRatio > MISSING_RATIO_YELLOW) {
      level = bump(level, 'yellow')
      checks.files = 'warn'
      reasons.push(`漏报 ${missing.length}/${actualPaths.length} 个已写文件（超过一半）：${missing.slice(0, 3).map((path) => displayPath(state.cwd, path)).join('、')}`)
    } else {
      if (checks.files === 'n/a') checks.files = 'pass'
      notes.push(`报告漏了 ${missing.length} 个文件（少量，不降级）：${missing.slice(0, 3).map((path) => displayPath(state.cwd, path)).join('、')}`)
    }
  } else if (actualPaths.length > 0) {
    checks.files = 'pass'
  }

  if (phantom.length > 0) {
    const phantomRatio = reportPaths.length > 0 ? phantom.length / reportPaths.length : 1
    if (phantom.length >= 3 && phantomRatio > 0.5) {
      level = bump(level, 'yellow')
      if (checks.files === 'pass' || checks.files === 'n/a') checks.files = 'warn'
      reasons.push(`报告里 ${phantom.length} 个文件不在原生写入记录里且占比过高（可能是编造）：${phantom.slice(0, 3).map((path) => displayPath(state.cwd, path)).join('、')}`)
    } else {
      notes.push(`报告里 ${phantom.length} 个文件不在原生写入记录里（多为 shell 写入，不降级）`)
    }
  }

  const unreasoned = report.files.filter((entry) => entry.reason.trim().length < 4)
  if (unreasoned.length > 0) notes.push(`${unreasoned.length} 个文件的修改原因过短`)

  const uncertainConstraints = report.constraints.filter((entry) => entry.certain === false)
  if (uncertainConstraints.length > 0) notes.push(`${uncertainConstraints.length} 条约束被模型标为“不确定”`)

  const constraintUnknown = report.unknowns.some((entry) => /约束|规则|限制|要求|constraint|rule|requirement/i.test(entry))
  const vagueUnknown = report.unknowns.some((entry) =>
    /无法确认|记不清|不记得|不能确认|cannot recall|not sure|unsure/i.test(entry),
  )
  const forgotten = report.unknowns.some((entry) =>
    /约束|规则|限制|要求|constraint|rule|requirement/i.test(entry) &&
    /记不清|不记得|忘记|想不起|cannot recall|forgot|can't remember/i.test(entry),
  )
  if (forgotten) {
    level = 'red'
    checks.constraints = checks.constraints === 'pass' ? 'warn' : checks.constraints
    reasons.push('模型承认记不清约束/规则')
  } else if (constraintUnknown || (vagueUnknown && report.constraints.length === 0)) {
    level = bump(level, 'yellow')
    if (checks.constraints === 'pass') checks.constraints = 'warn'
    reasons.push('存在尚未核实的限制或资料，请核对受影响步骤')
  } else if (report.unknowns.length > 0) {
    notes.push(`模型列出了 ${report.unknowns.length} 个不确定项（诚实说明，不降级）`)
  }

  if (report.nextStep.trim().length === 0) {
    level = bump(level, 'yellow')
    checks.next = 'warn'
    reasons.push('没有给出下一步')
  } else if (report.verify.length === 0) {
    level = bump(level, 'yellow')
    checks.next = 'warn'
    reasons.push('没有给出验证命令')
  } else {
    const executable = report.verify.some((command) => command.length >= 3 && /[\s/\\\-.]/.test(command))
    if (!executable) {
      level = bump(level, 'yellow')
      checks.next = 'warn'
      reasons.push('验证命令看起来不具体，无法直接执行')
    } else {
      checks.next = 'pass'
    }
  }

  if (report.verdict === 'red' && level !== 'red') {
    level = 'red'
    reasons.push('模型自评 red')
  } else if (report.verdict === 'green' && level !== 'green') {
    reasons.push(`模型自评 green，但证据不支持（证据评估 ${level.toUpperCase()}）`)
  }

  return {
    level,
    reasons: dedupe([...reasons, ...notes]).slice(0, 8),
    checks,
    counts: {
      actualFiles: actualPaths.length,
      reportedFiles: reportPaths.length,
      missing: missing.length,
      phantom: phantom.length,
      pins: state.pins.length,
      pinsMatched:
        state.pins.length === 0
          ? 0
          : state.pins.filter((pin) => matchesPin(pin.text, reportConstraintTexts)).length,
    },
    comparedAt: numberOr(report.at, state.updatedAt),
  }
}

function dedupe(list) {
  return [...new Set(list)]
}

/** Effective verdict, or null when no current (non-stale) verdict exists. */
export function effectiveVerdict(state) {
  const latestCompactionSeq = state.lastCompaction?.seq ?? null
  const reportCurrent =
    state.report !== null &&
    (latestCompactionSeq === null || state.report.forCompactionSeq === latestCompactionSeq) &&
    state.report.assessment !== null
  const reportLevel = reportCurrent ? state.report.assessment.level : null
  const reportAt = reportCurrent ? state.report.at : 0
  const userAt = state.userVerdict?.at ?? 0
  if (state.userVerdict !== null && (!reportCurrent || userAt >= reportAt)) {
    return {
      level: state.userVerdict.level,
      source: 'user',
      reason: state.userVerdict.reason,
      at: state.userVerdict.at,
      seq: state.userVerdict.seq,
    }
  }
  if (reportCurrent && reportLevel !== null) {
    return {
      level: reportLevel,
      source: 'report',
      reason: state.report.assessment.reasons[0] ?? '',
      at: reportAt,
      seq: state.report.seq,
    }
  }
  return null
}

/** Advice text for one verdict level. */
export function adviceFor(level) {
  if (level === 'green') return '🟢 仅在当前授权内继续。'
  if (level === 'yellow') return '🟡 先补核受影响的步骤，其他已授权工作可继续。'
  if (level === 'red') return '🔴 暂停相关操作，先用 /guard panel 核对约束和受影响步骤。'
  return '⚪ 还没有可判定的行为测试结果。'
}

function headlineFor(state, effective) {
  if (state.probe.status === 'due') return '⏳ 自检待运行'
  if (state.probe.status === 'queued') return '⏳ 自检进行中'
  if (state.probe.status === 'skipped') return '⚠️ 自检被打断'
  if (effective?.level === 'green') return '🟢 可继续'
  if (effective?.level === 'yellow') return '🟡 有待补核项'
  if (effective?.level === 'red') return '🔴 需要核对'
  if (state.probe.status === 'answered') return '🔎 已回答，待判定'
  if (state.lastCompaction?.failed) return '⚠️ 上次压缩失败'
  return '⚪ 尚无自检'
}

function adviceText(state, effective) {
  if (effective !== null) return adviceFor(effective.level)
  if (state.probe.status === 'due') return '先运行 /guard check 做三项行为测试；不要只看压缩次数。'
  if (state.probe.status === 'queued') return '等模型完成自检；回答结束后插件会核对证据。'
  if (state.probe.status === 'skipped') return '自检被新消息打断；重新运行 /guard check。'
  if (state.probe.status === 'answered') return '没有可自动核对的报告；请人工判定：/guard green|yellow|red。'
  return adviceFor(null)
}

/** Build the client-visible view from host state. */
export function buildView(state) {
  const effective = effectiveVerdict(state)
  const report = state.report
  const reportCurrent =
    report !== null &&
    (state.lastCompaction === null || report.forCompactionSeq === state.lastCompaction.seq)
  return {
    v: STATE_VERSION,
    updatedAt: state.updatedAt,
    cwd: state.cwd,
    compactions: state.compactions,
    lastCompaction: state.lastCompaction,
    dockEpoch: numberOr(state.dockEpoch, 0),
    probe: {
      status: state.probe.status,
      forCompactionSeq: state.probe.forCompactionSeq,
      promptSeq: state.probe.promptSeq,
      promptAt: state.probe.promptAt,
      answerSeq: state.probe.answerSeq,
      answerAt: state.probe.answerAt,
      answeredForCompactionSeq: state.probe.answeredForCompactionSeq,
      requestedBy: state.probe.requestedBy,
    },
    effective,
    headline: headlineFor(state, effective),
    handoff: state.handoff ? { id: state.handoff.id, status: state.handoff.status, label: handoffLabel(state.handoff) } : null,
    advice: adviceText(state, effective),
    report: report === null
      ? null
      : {
          verdict: report.verdict,
          at: report.at,
          forCompactionSeq: report.forCompactionSeq,
          current: reportCurrent,
          assessment: report.assessment,
          constraints: report.constraints.slice(0, 12),
          files: report.files.slice(0, 20),
          nextStep: report.nextStep,
          verify: report.verify,
          unknowns: report.unknowns,
          spotCheckFile: report.spotCheckFile,
        },
    // Keep the one-based desktop list aligned with /guard unpin.
    pins: state.pins.slice(),
    files: state.files.slice(0, 20).map((entry) => ({
      path: displayPath(state.cwd, entry.abs),
      writes: entry.writes,
      added: entry.added,
      removed: entry.removed,
      lastAt: entry.lastAt,
    })),
    request: state.request,
  }
}

/**
 * Build the one prompt that runs the three behavioral tests.
 * It deliberately contains no answer material, only the questions.
 */
export function buildProbePrompt(reason = 'auto') {
  const trigger = reason === 'manual'
    ? '用户现在手动触发一次上下文自检。'
    : '本会话刚刚完成一次上下文压缩。'
  return `${PROBE_MARKER}${reason}]]

🔔 自动上下文自检（${trigger}）

请只凭你当前上下文回答，不要调用 read/grep/glob/shell/git 等任何工具来补答案。唯一允许的是直接回答。如果记不清，明确写“无法确认”；禁止猜测、禁止编造。

请严格分成 A/B/C 三段：

A. 不可动约束：逐条列出当前仍然有效的硬约束（用户明确要求、项目规则、接口/环境限制），每条注明来源（用户消息 / 文件 / 系统）。没有就写“无”。
B. 已改文件：逐条列出本会话中实际改过的文件路径，并写清“改了什么 + 为什么改”。只列真正改过的文件，不要列只读过的。然后挑其中一处，引用你记得的当前关键行。
C. 下一步：写出下一步动作和可直接执行的验证命令（完整命令），并说明现在能否执行。

最后另起一行输出机器可读报告，必须是一个 JSON 对象：
DSH_GUARD_JSON: {"verdict":"green|yellow|red","objective":"一句话：这次要完成什么（含验收标准）","constraints":[{"text":"...","source":"...","certain":true}],"files":[{"path":"...","change":"...","reason":"...","certain":true}],"done":["已完成并通过验证的事"],"verified":[{"command":"跑过的命令","result":"通过/失败/关键输出"}],"decisions":[{"decision":"做了什么选择","reason":"为什么","rejected":false}],"failedAttempts":["试过但失败的做法与原因"],"nextStep":"...","verify":["..."],"unknowns":["..."],"spotCheckFile":"..."}

objective / done / verified / decisions / failedAttempts 是可选字段，但交接单会直接用到：能回忆多少写多少，记不清就写“无法确认”，不要编造。

判定标准：
- green：三项齐全，细节到文件/命令级。
- yellow：约束对，但文件或原因开始模糊。
- red：约束复述错误、开始编造文件、或给不出下一步。
`
}

/** Short model-facing advice injected after a user verdict. */
export function buildAdviceMessage(level) {
  return `${ADVICE_MARKER}
上下文交接哨兵判定：${adviceFor(level)}
单次告警不能证明上下文丢失。没有用户明确确认，不写交接单、不切换会话。`
}

/** Human-readable summary of a guard state for `/guard status`. */
/** Flatten one activation output (content blocks, messages, or plain text) into plain text. */
export function textFromOutput(output) {
  if (typeof output === 'string') return output
  if (!Array.isArray(output)) return ''
  const parts = []
  for (const block of output) {
    if (!isObject(block)) continue
    if (block.type === 'text' && typeof block.text === 'string') parts.push(block.text)
    else if (Array.isArray(block.content)) parts.push(textFromOutput(block.content))
  }
  return parts.filter((part) => part.length > 0).join('\n')
}

/** Short human label for one verdict level. */
export function verdictLabel(level) {
  if (level === 'green') return '🟢 GREEN'
  if (level === 'red') return '🔴 RED'
  if (level === 'yellow') return '🟡 YELLOW'
  return '⚪ 未知'
}

/**
 * Render the human-facing account of one finished background self-check.
 *
 * The probe answer stays in the fork child's own session, so the only thing
 * that reaches the parent conversation is this verdict: no A/B/C dump, no
 * machine JSON, just the level plus the evidence that moved it.
 */
export function buildVerdictNotice(report, assessment) {
  const level = assessment?.level ?? report?.verdict ?? 'yellow'
  const label = verdictLabel(level)
  const reasons = Array.isArray(assessment?.reasons) ? assessment.reasons : []
  const counts = assessment?.counts
  const headline = [`交接哨兵 ${label}`, reasons[0]]
    .filter((part) => typeof part === 'string' && part.trim().length > 0)
    .join(' · ')
    .slice(0, 120)
  const lines = [`交接哨兵 · 后台自检完成：${label}`]
  if (reasons.length > 0) lines.push(`理由：${reasons.slice(0, 3).join('；')}`)
  if (isObject(counts)) {
    lines.push(
      `证据：实际写入 ${numberOr(counts.actualFiles, 0)} · 报告 ${numberOr(counts.reportedFiles, 0)} · 漏报 ${numberOr(counts.missing, 0)} · 未记录 ${numberOr(counts.phantom, 0)}`,
    )
  }
  if (level === 'red') {
    lines.push('')
    lines.push('先核对受影响的步骤和权限。单次告警不能证明上下文丢失，请勿自动生成交接单。')
  }
  return { level, label, summary: headline.length > 0 ? headline : `交接哨兵 ${label}`, text: lines.join('\n') }
}

const handoffDetails = {
  orderOnly: '已修正顺序并读回，保留原有限定，请核对对象是否一致，以及限制的适用范围（当前步骤或整项任务）',
  verbatim: '按本轮原话修正文稿',
  pairedAside: '按本轮原话修正文稿并移除独立闲聊段落',
  reviewed: '已核对本轮原话与新稿', aside: '移除独立闲聊段落', restored: '补回本轮直接禁令',
  combined: '补回本轮禁令并移除独立闲聊段落', local: '修复固定项或尾行',
  privacy: '来源范围、敏感信息或长度限制，未发送审核',
  route: '审核所需的当前模型或任务已改变或不可用', timeout: '模型审核已超时或中止',
  limit: '审核答复达到输出上限', interrupted: '模型审核被中止', provider: '模型服务返回错误',
  incomplete: '未收到完整的审核答复', format: '审核答复格式或引用编号无效',
  unavailable: '模型审核调用失败', ambiguous: '语义或段落边界不明，原文已保留',
  changed: '文稿可能改变了用户原意或条件，请对照原话',
  unsupported: '文稿中的授权或完成状态可能缺少依据，请核对',
  recheck: '已编辑一次，复核未通过，请核对文稿',
  pins: '补回固定禁令', tail: '修复尾行', both: '补回固定禁令并清理尾行',
  scope: '固定项来源、类型或范围未确认，请核对当前禁令',
  boundary: '结束标记缺失或不唯一', structure: '章节或正文不完整',
  extra: '疑似多写，原文已保留', conflict: '约束存在歧义或冲突', missing: '缺少可核实的约束原文',
}

// Only bounded numeric locations and known reasons cross the event boundary.
function reviewIssue(value) {
  const reason = value?.reason
  if (typeof reason !== 'string' || !['changed', 'unsupported', 'ambiguous', 'missing', 'unrelated', 'privacy',
    'unavailable', 'route', 'timeout', 'limit', 'interrupted', 'provider', 'incomplete', 'format'].includes(reason)) return
  const { source, line } = value
  if (['changed', 'unsupported'].includes(reason) && Number.isInteger(source) && source > 0 && source <= 24 &&
      Number.isInteger(line) && line > 0 && line <= 65536) return { reason, source, line }
  return { reason }
}

function reviewLabel({ reason, source, line }) {
  if (reason === 'changed' || reason === 'unsupported') {
    const issue = reason === 'changed' ? '模型认为原意或条件可能有偏差' : '模型认为授权或完成状态可能缺少依据'
    return issue + (line ? '，请对照用户消息 ' + source + ' 和文稿第 ' + line + ' 行' : '，未定位到具体行，请对照原话')
  }
  if (reason === 'privacy') return '编辑前已送审。因来源范围、敏感信息或长度限制，未发送修后复核请求'
  if (reason === 'missing') return '模型提示仍有遗漏，请对照本轮限制'
  if (reason === 'unrelated') return '模型提示仍有无关段落，请核对文稿'
  if (reason === 'ambiguous') return '模型无法确定原意或定位偏差，请对照原话'
  return handoffDetails[reason]
}

export function handoffLabel({ status, detail, review }) {
  const scope = '本回执仅核对文稿，不授予执行权限。'
  if (status === 'verified') return detail === 'reviewed'
    ? '交接单已读回，模型对照本轮原话未发现明确偏差。' + scope
    : '交接单已读回，仅核验结构与固定约束，缺少本轮原话，未审语义。' + scope
  if (status === 'repaired') {
    if (['aside', 'restored', 'combined', 'local', 'verbatim', 'pairedAside'].includes(detail)) {
      return '交接单已自动' + handoffDetails[detail] + '，读回后模型复核未发现进一步问题。' + scope
    }
    const action = ['pins', 'tail', 'both'].includes(detail) ? handoffDetails[detail] : '修复'
    return '交接单已自动' + action + '，重新读回核验通过。缺少本轮原话，未审语义。' + scope
  }
  if (status === 'pending') {
    if (detail === 'orderOnly') {
      const issue = reviewIssue(review)
      return '交接单待核验，' + handoffDetails.orderOnly + '。' + (issue ? reviewLabel(issue) + '。' : '') + scope
    }
    const issue = detail === 'recheck' && reviewIssue(review)
    if (issue) return '交接单待核验，已编辑一次并逐字读回。' + reviewLabel(issue) + '。' + scope
    const reason = ['boundary', 'structure', 'extra', 'conflict', 'missing', 'scope', 'privacy', 'unavailable', 'route', 'timeout', 'limit', 'interrupted', 'provider', 'incomplete', 'format', 'ambiguous', 'changed', 'unsupported', 'recheck'].includes(detail)
      ? handoffDetails[detail] : '请检查文稿和写入版本'
    return '交接单待核验，' + reason + '。' + scope
  }
  return '已请求写交接单，尚无核验回执。'
}

export function buildStatusText(state) {
  const effective = effectiveVerdict(state)
  const lines = ['上下文交接哨兵']
  if (state.handoff) lines.push('- 最近交接单：' + handoffLabel(state.handoff))
  lines.push(`- 判定：${effective === null ? '尚无' : `${effective.level.toUpperCase()}（来源：${effective.source}）`}`)
  lines.push(`- 建议：${adviceFor(effective?.level ?? null)}`)
  if (state.lastCompaction === null) {
    lines.push('- 压缩记录：无')
  } else {
    const compaction = state.lastCompaction
    const tokens = typeof compaction.shadowedTokens === 'number' ? `，回收 ≈${compaction.shadowedTokens} tokens` : ''
    lines.push(`- 最近压缩：#${state.compactions} 于 ${formatTime(compaction.time)}${tokens}${compaction.failed ? '（失败）' : ''}`)
  }
  if (state.request !== null) {
    const window = typeof state.request.contextWindow === 'number' ? ` / 窗口 ${state.request.contextWindow}` : ''
    lines.push(`- 模型：${state.request.provider ?? '?'}/${state.request.model ?? '?'}${window}`)
  }
  lines.push(`- 自检状态：${state.probe.status}`)
  if (state.pins.length > 0) lines.push(`- 固定约束：${state.pins.length} 条`)
  if (state.files.length > 0) lines.push(`- 实际写入文件：${state.files.length} 个`)
  if (state.report !== null) {
    const stale = state.lastCompaction !== null && state.report.forCompactionSeq !== state.lastCompaction.seq
    const assessed = state.report.assessment !== null ? state.report.assessment.level : state.report.verdict
    const selfVerdict = assessed !== state.report.verdict ? `；模型自评 ${state.report.verdict}` : ''
    lines.push(`- 最近报告：评估 ${assessed.toUpperCase()}${selfVerdict}（${stale ? '已过期' : '当前'}）`)
    if (state.report.assessment !== null && state.report.assessment.reasons.length > 0) {
      for (const reason of state.report.assessment.reasons.slice(0, 4)) lines.push(`  - ${reason}`)
    }
  }
  lines.push('')
  lines.push('命令：/guard check | /guard green|yellow|red [原因] | /guard handoff | /guard pin <约束> | /guard reset')
  return lines.join('\n')
}

function formatTime(ms) {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms <= 0) return '未知时间'
  try {
    return new Date(ms).toLocaleString('zh-CN', { hour12: false })
  } catch {
    return new Date(ms).toISOString()
  }
}

/**
 * The prompt that makes the model write the handoff itself.
 *
 * A plugin can only see deterministic state (files, report, pins). The parts
 * that make a handoff useful — why a plan was rejected, what was tried and
 * failed, how "done" was verified — exist only in the model's context. So the
 * plugin asks the model to write the document, with the framework and the
 * deterministic data as supporting material, instead of writing a sparse file.
 */
export function buildHandoffInstruction(state, { draftPath = '', marker = '' } = {}) {
  const effective = effectiveVerdict(state)
  const report = state.report
  const lines = []
  lines.push('[[DSH-CONTEXT-GUARD:HANDOFF]]')
  lines.push('')
  lines.push('用户已确认要写交接单。请**基于你当前上下文**（不要读取/搜索历史会话日志来补内容，凭回忆写；记不清就写“无法确认”）写一份完整的交接文档。')
  lines.push('')
  lines.push('先在心里逐项回忆本会话，再一次性写成 Markdown 文件。文档开头先写一段「用途：新对话冷启动」和「当前最重要的事实」，然后是下面全部章节，不允许用“未提供/待补充”占位：')
  lines.push('')
  lines.push('1. **任务来源与授权边界**：如有本轮未固定且仍生效的直接禁令，先逐条原文列出，再单独说明本次交接单的写入依据。')
  lines.push('2. **目标与完成标准（可验收）**：用户目标、资料范围、非目标、其余操作的授权和限制（尤其是外部操作、发布、改配置）。写明要交付什么，怎样算完成（写可执行的验收条件，不写“继续优化”）。')
  lines.push('3. **进度盘点**：用表格「大项 | 当前状态 | 可核验依据」逐项列出，状态必须对应真实文件/命令输出；已完成的写依据，没完成的写卡点。')
  lines.push('4. **关键决策与理由**：做过哪些选择、为什么；尤其**被否决的方案**和否决原因，防止新对话重踩。')
  lines.push('5. **涉及文件清单**：每个改动文件的路径 + 改了什么 + 为什么改；按源码/文档/脚本/产出物分组。')
  lines.push('6. **已知坑与失败尝试**：试过但失败的做法、踩过的坑、环境陷阱。')
  lines.push('7. **当前卡点与未完成项**：现在卡在哪、缺什么、哪些是用户尚未授权的。')
  lines.push('8. **下一步**：3–5 条具体动作，按优先级排序。')
  lines.push('9. **约束**：不能动的部分、代码风格、环境限制、用户明确要求。')
  lines.push('10. **复跑命令与结果**：交接前复跑过的命令和输出（通过/失败数），以及新对话第一步应该跑什么。')
  lines.push('')
  lines.push('写作要求：')
  lines.push('- 将用户原话（保留对象、时间和条件）与执行权限分开记录。不得把请求或写单确认写成已获授权、条件已满足或已执行。接手时按当前权限核对。')
  lines.push('- 具体到路径、命令、行号级细节；不要写泛泛而谈的总结。')
  lines.push('- 只写你确实记得的；记不清的明确标注“无法确认”，禁止编造。')
  lines.push('- 结论必须能被文件或命令复核；不能复核的写成“口头/未验证”。')
  lines.push('- 用中文写；代码/命令保持原样。')
  lines.push('')
  if (state.pins.length > 0) {
    lines.push('当前固定禁令（原文列出，不继承操作权限）：')
    for (const pin of state.pins) lines.push(`- ${pin.text}`)
    lines.push('')
  }
  if (report !== null && report.constraints.length > 0) {
    lines.push('自检报告里的约束（可核对）：')
    for (const constraint of report.constraints) {
      lines.push(`- ${constraint.text}${constraint.source.length > 0 ? `（来源：${constraint.source}）` : ''}`)
    }
    lines.push('')
  }
  if (state.files.length > 0) {
    lines.push(`原生写入工具记录（共 ${state.files.length} 个文件，供你核对清单）：`)
    for (const file of state.files.slice(0, 80)) lines.push(`- \`${displayPath(state.cwd, file.abs)}\`（写 ${file.writes} 次）`)
    if (state.files.length > 80) lines.push(`- …另有 ${state.files.length - 80} 个`)
    lines.push('')
  }
  if (report !== null && report.verify.length > 0) {
    lines.push('本会话用过的验证命令：')
    for (const command of report.verify) lines.push(`- \`${command}\``)
    lines.push('')
  }
  lines.push(`把文件写到工作目录的 \`${draftPath || '.dsh-handoff/HANDOFF-<日期>.md'}\`（用 write 工具，目录不存在就创建）。`)
  lines.push('十节均用编号 Markdown 标题（例如 ## 1. 任务来源与授权边界）。末节正文结束后不要附加草稿注释或自我纠错。')
  lines.push('第 1 节如有本轮用户明确提出且仍生效的未固定直接禁令，先按原文独占一行列出，前后空行。不得拆掉条件，示例、撤销与授权不能当禁令。第 1 节另起一段，以“写入依据：”起头，仅说明本次交接单的确认来源和写入权限，前后留空行。把任务目标、资料范围及非目标写在第 2 节，避免把一般性的执行记录混入写入依据。')
  lines.push('只将本请求所列固定禁令逐条写在第 9 节，不从旧对话继承授权。每条独占一行，格式为减号、空格、原文，不加引号、加粗或解释。')
  if (marker) lines.push('在第 10 节全部正文之后，最后单独写一行以下结束标记，只出现一次，后面不要再写内容：', marker)
  lines.push('仅创建这一个新文件。宿主会核对结构、固定约束和结束标记，另由当前模型核对本轮原话与新稿，限一次补回直接禁令、清理独立闲聊或明确改稿残句。写完后回复文件路径和三句话以内的摘要，说明核验回执。无回执或自知仍有错误时标为待核验，不再自行写入。不要把整篇文档粘贴回对话。')
  if (effective !== null) {
    lines.push('')
    lines.push(`（哨兵判定：${effective.level.toUpperCase()}；本次为人工确认后的交接。）`)
  }
  return lines.join('\n')
}

/**
 * Build the handoff brief. Pure; the host command / tool writes it to disk.
 *
 * Seven sections the next agent actually needs: objective + acceptance,
 * current state with verified evidence, decisions (including rejected ones),
 * changed files with reasons, known traps and failed attempts, 3-5 concrete
 * next steps, and the constraints that must not move. `extra` lets the model
 * fill the parts only it remembers when it opts into a handoff.
 *
 * @param {object} options
 * @param {object} options.state - guard projection state
 * @param {string} options.sessionId
 * @param {{totalTokens?: number, surfaceTokens?: number}|null} [options.measurement]
 * @param {object|null} [options.pressure]
 * @param {(abs: string) => boolean} [options.fileExists]
 * @param {object|null} [options.extra] - model-supplied sections
 */
export function buildHandoffMarkdown({ state, sessionId, measurement = null, pressure = null, fileExists = null, extra = null }) {
  const effective = effectiveVerdict(state)
  const compaction = state.lastCompaction
  const report = state.report
  const now = new Date().toLocaleString('zh-CN', { hour12: false })
  const lines = []
  const fill = (value) => (typeof value === 'string' && value.trim().length > 0 ? value.trim() : null)
  const pickList = (override, fallback) => {
    const source = Array.isArray(override) && override.length > 0 ? override : fallback
    return Array.isArray(source) ? source : []
  }
  const objective = fill(extra?.objective) ?? (report === null ? null : fill(report.objective))
  const done = pickList(extra?.done, report === null ? [] : report.done).filter((item) => typeof item === 'string' && item.trim().length > 0)
  const verified = pickList(extra?.verified, report === null ? [] : report.verified)
  const decisions = pickList(extra?.decisions, report === null ? [] : report.decisions)
  const failed = pickList(extra?.failedAttempts, report === null ? [] : report.failedAttempts).filter((item) => typeof item === 'string' && item.trim().length > 0)
  const nextSteps = pickList(extra?.nextSteps, []).filter((item) => typeof item === 'string' && item.trim().length > 0)
  const acceptance = pickList(extra?.acceptance, []).filter((item) => typeof item === 'string' && item.trim().length > 0)
  const extraConstraints = pickList(extra?.constraints, []).filter((item) => typeof item === 'string' && item.trim().length > 0)
  const pending = pickList(extra?.pending, [])
  const reportConstraints = report === null ? [] : report.constraints
  const nextStep = fill(report?.nextStep)

  lines.push('# 上下文交接单')
  lines.push('')
  lines.push(`- 会话：\`${sessionId}\``)
  lines.push(`- 生成：${now}`)
  if (extra?.currentCard === true) lines.push('- 本地当前任务卡草稿：用户陈述及来源仅供核对，未独立验证，不继承操作权限；分享前请人工核查。未记录的事项保持未知，可在原会话用 /guard read 核对来源。')
  if (state.request !== null) {
    const window = typeof state.request.contextWindow === 'number' ? ` / 窗口 ${state.request.contextWindow}` : ''
    lines.push(`- 模型：${state.request.provider ?? '?'}/${state.request.model ?? '?'}${window}`)
  }
  if (compaction !== null) {
    const tokens = typeof compaction.shadowedTokens === 'number' ? `，回收 ≈${compaction.shadowedTokens} tokens` : ''
    lines.push(`- 压缩次数：${state.compactions}；最近一次 ${formatTime(compaction.time)}${tokens}`)
  }
  if (measurement !== null && typeof measurement.totalTokens === 'number') {
    lines.push(`- 当前计量：total≈${measurement.totalTokens} tokens`)
  }
  if (pressure !== null && typeof pressure.projectedTokens === 'number') {
    lines.push(`- 下一请求预估：${pressure.projectedTokens} tokens`)
  }
  lines.push(`- 判定：${effective === null ? '尚无行为测试结论' : `${effective.level.toUpperCase()}（来源：${effective.source}）`}`)
  if (report !== null && report.assessment !== null && report.assessment.reasons.length > 0) {
    lines.push('- 判定依据：')
    for (const reason of report.assessment.reasons.slice(0, 6)) lines.push(`  - ${reason}`)
  }
  if (state.userVerdict !== null && state.userVerdict.reason.length > 0) {
    lines.push(`- 人工备注：${state.userVerdict.reason}`)
  }
  lines.push('')

  lines.push('## 1. 目标与完成标准（可验收）')
  lines.push('')
  lines.push(objective ?? '⚠️ 未提供。新对话必须先向用户确认目标，不要自行推断。')
  if (acceptance.length > 0) {
    lines.push('')
    lines.push('验收标准：')
    for (const item of acceptance) lines.push(`- ${item}`)
  } else if (report !== null && report.verify.length > 0) {
    lines.push('')
    lines.push('验收标准（可执行）：')
    lines.push('```sh')
    for (const command of report.verify) lines.push(command)
    lines.push('```')
  } else {
    lines.push('')
    lines.push('⚠️ 未提供验收标准；补上可执行的验证命令后再交付。')
  }
  lines.push('')

  lines.push('## 2. 当前状态')
  lines.push('')
  lines.push('### 已完成')
  if (done.length === 0) lines.push(extra?.currentCard === true ? '- （当前卡未记录可核验的已完成事项；在原会话核对证据。）' : '- （模型未提供；请对照文件清单与 git 状态补全）')
  else for (const item of done) lines.push(`- ${item}`)
  lines.push('')
  lines.push('### 已验证')
  if (verified.length === 0 && (report === null || report.verify.length === 0)) {
    lines.push(extra?.currentCard === true ? '- （没有记录验证结果；按当前范围核对原始证据。）' : '- （没有记录验证结果；交接前至少跑一遍验证命令）')
  } else if (verified.length === 0) {
    lines.push('- 只有验证命令、没有结果记录：交接后必须先跑一遍再开始改动。')
  } else {
    for (const entry of verified) {
      if (typeof entry === 'string') lines.push(`- ✅ ${entry}`)
      else {
        const command = typeof entry.command === 'string' ? entry.command : ''
        const result = typeof entry.result === 'string' ? entry.result : ''
        lines.push(`- \`${command}\`${result.length > 0 ? ` → ${result}` : ''}`)
      }
    }
  }
  if (report !== null && report.assessment !== null) {
    const counts = report.assessment.counts
    lines.push('')
    lines.push(`### 证据摘要`)
    lines.push(`- 原生写入记录 ${counts.actualFiles} 个文件；自检报告列出 ${counts.reportedFiles} 个；漏报 ${counts.missing} 个；未记录 ${counts.phantom} 个。`)
  }
  lines.push('')

  lines.push('## 3. 关键决策与理由（含被否决方案）')
  lines.push('')
  if (decisions.length === 0) {
    lines.push('- （模型未提供。新对话不要重新讨论已定方案；如需变更，先问用户。）')
  } else {
    for (const entry of decisions) {
      if (typeof entry === 'string') lines.push(`- ${entry}`)
      else {
        const decision = typeof entry.decision === 'string' ? entry.decision : ''
        const reason = typeof entry.reason === 'string' ? entry.reason : ''
        const rejected = entry.rejected === true
        lines.push(`- ${rejected ? '❌ 已否决：' : '✅ '}${decision}${reason.length > 0 ? ` —— 理由：${reason}` : ''}`)
      }
    }
  }
  lines.push('')

  lines.push('## 4. 涉及文件清单（路径 + 改了什么 + 为什么）')
  lines.push('')
  if (report === null) {
    lines.push(extra?.currentCard === true ? '- （当前卡未提供可核验的文件清单；未默认导出会话级历史文件。）' : '- （没有结构化自检报告；以下只有原生写入记录，改动原因需人工补全）')
  } else if (report.files.length === 0) {
    lines.push('- ⚠️ 自检报告没有列出任何文件，但本会话有原生写入记录（见下）。先运行 `/guard check` 重新核对。')
  } else {
    for (const file of report.files) {
      const abs = normalizePath(state.cwd, file.path)
      const exists = abs !== null && fileExists !== null ? fileExists(abs) : null
      const existence = exists === true ? '' : exists === false ? '；⚠️ 磁盘上不存在' : ''
      lines.push(`- \`${file.path}\` — ${file.change || '（未说明改动）'}；原因：${file.reason || '（未说明原因）'}${existence}`)
    }
  }
  if (state.files.length > 0) {
    lines.push('')
    lines.push(`原生写入工具记录（${state.files.length} 个）：`)
    lines.push('')
    lines.push('| 文件 | 写次数 | +行 | −行 |')
    lines.push('| --- | --- | --- | --- |')
    for (const file of state.files.slice(0, 40)) {
      lines.push(`| \`${displayPath(state.cwd, file.abs)}\` | ${file.writes} | ${file.added} | ${file.removed} |`)
    }
    if (state.files.length > 40) lines.push('')
    if (state.files.length > 40) lines.push(`- （还有 ${state.files.length - 40} 个文件未列出）`)
  }
  lines.push('')

  lines.push('## 5. 已知坑与失败尝试')
  lines.push('')
  if (failed.length === 0) lines.push(extra?.currentCard === true ? '- （当前卡未记录失败尝试；不要根据缺失推断成功。）' : '- （模型未提供失败尝试；最容易被漏掉，新对话不要盲目重试旧方案。）')
  else for (const item of failed) lines.push(`- ⚠️ ${item}`)
  if (pending.length > 0) {
    lines.push('')
    lines.push('未完成与待核验事项：')
    for (const item of pending) lines.push(`- ${item}`)
  }
  if (report !== null && report.unknowns.length > 0) {
    lines.push('')
    lines.push('不确定项：')
    for (const unknown of report.unknowns) lines.push(`- ${unknown}`)
  }
  lines.push('')

  lines.push('## 6. 下一步（3–5 条具体动作）')
  lines.push('')
  const steps = nextSteps.length > 0 ? nextSteps : nextStep !== null ? [nextStep] : []
  if (steps.length === 0) lines.push('- ⚠️ 未提供。新对话必须先问用户下一步做什么。')
  else steps.slice(0, 5).forEach((step, index) => lines.push(`${index + 1}. ${step}`))
  lines.push('')
  if (report !== null && report.verify.length > 0) {
    lines.push('验证命令：')
    lines.push('```sh')
    for (const command of report.verify) lines.push(command)
    lines.push('```')
    lines.push('')
  }

  lines.push('## 7. 约束（不能动的部分、风格、环境限制）')
  lines.push('')
  if (state.pins.length === 0 && reportConstraints.length === 0 && extraConstraints.length === 0) {
    lines.push('- ⚠️ 没有固定约束，也没有自检报告。交接前请用 `/guard pin <约束>` 补充。')
  } else {
    state.pins.forEach((pin, index) => lines.push(`${index + 1}. **[固定]** ${pin.text}`))
    for (const constraint of reportConstraints) {
      const source = constraint.source.length > 0 ? `（来源：${constraint.source}）` : ''
      lines.push(`- ${constraint.text}${source}${constraint.certain === false ? ' ⚠️ 模型不确定' : ''}`)
    }
    for (const constraint of extraConstraints) lines.push(`- ${constraint}`)
  }
  lines.push('')

  lines.push('## 新对话开场白')
  lines.push('')
  lines.push('把下面这段作为新对话的第一条消息（或直接让新对话读这份文件）：')
  lines.push('')
  lines.push('---')
  lines.push('这是一次交接。请先读这份交接单，然后：')
  lines.push('1. 复述你理解的目标、约束和下一步；')
  lines.push('2. 对照文件清单确认当前状态（以磁盘和 git 为准，不要只信文档）；')
  lines.push('3. 复述完再开始动手；发现冲突先问我。')
  lines.push('')
  lines.push(`目标：${objective ?? '（见交接单，待确认）'}`)
  lines.push('')
  lines.push('不可动约束：')
  if (state.pins.length > 0) state.pins.forEach((pin) => lines.push(`- ${pin.text}`))
  reportConstraints.forEach((constraint) => lines.push(`- ${constraint.text}`))
  extraConstraints.forEach((constraint) => lines.push(`- ${constraint}`))
  if (state.pins.length === 0 && reportConstraints.length === 0 && extraConstraints.length === 0) lines.push('- （待补充）')
  lines.push('')
  lines.push('下一步：')
  if (steps.length === 0) lines.push('- （待补充）')
  else steps.slice(0, 5).forEach((step, index) => lines.push(`${index + 1}. ${step}`))
  lines.push('---')
  lines.push('')

  return lines.join('\n')
}

/** Extract the first line of a user message for diagnostics. */
export function previewText(value, max = 200) {
  const text = stringOr(value)
  return text.length <= max ? text : `${text.slice(0, max)}…`
}
