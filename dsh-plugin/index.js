/**
 * dsh-context-guard — host half.
 *
 * Works beside dsh-context: dsh-context tells you what the context is made of;
 * this plugin decides when the context can no longer prove itself, by running
 * the three behavioral tests after every compaction, and by making the handoff
 * cheap (`/guard handoff`).
 *
 * Design rule: the number of compactions is only a timestamp. The verdict is
 * always behavioral:
 *   A. can it recite the immovable constraints?
 *   B. can it list changed files with reasons, at file level?
 *   C. can it give the next step and a runnable verify command?
 */

import { fileRules, makeBehaviorLedger } from './lib/behavior-check.js'
import { createHash, randomUUID } from 'node:crypto'
import { admitHandoffReceipts, installHandoffCheck, safeBan } from './lib/handoff-check.js'
import { reviewScope } from './lib/handoff-review.js'
import { existsSync } from 'node:fs'
import { mkdir, writeFile } from 'node:fs/promises'
import { isAbsolute, resolve } from 'node:path'
import { reconcileTaskCard } from './lib/card-host.js'
import { finalDelivery, describe as describeDelivery } from './lib/final-delivery.mjs'
import { createReadLedger } from './lib/read-evidence.js'
import { projectScope } from './lib/project-scope.js'
import { dshSourceWitnesses } from './lib/transfer-witness.js'
import { dshRows, runTransfer } from './lib/transfer.js'
import { defaultMemoryDir, executeMemory } from './lib/project-memory.js'
import { explicitCommand, failure, lookupSession, readSessionCard, success, captureTaskBoundary, userText } from './lib/session-card.js'
import { availableRules, probeInputs, recoveryStatus, recoveryText, latestCompaction, noticeReport, renderPanel } from './lib/session-recovery.js'
import {
  ADVICE_MARKER,
  PROBE_MARKER,
  PROBE_SOURCE,
  RECOVERY_SOURCE,
  REPORT_FIELD,
  resumesTask,
  STATE_VERSION,
  MAX_PINS,
  MAX_PIN_LENGTH,
  adviceFor,
  applyGuardEvent,
  assessReport,
  buildAdviceMessage,
  buildHandoffInstruction,
  buildHandoffMarkdown,
  buildProbePrompt,
  buildStatusText,
  buildVerdictNotice,
  buildView,
  checkTaskCard,
  initialGuardState,
  matchesAuditCompaction,
  parseGuardCommand,
  parseReport,
  parseCompleteReport,
  stateSchema,
  textFromOutput,
  viewSchema,
} from './lib/core.js'

export const name = 'dsh-context-guard'
export const inject = ['commands', 'agents', 'sessionProjections']

const DEFAULTS = {
  enabled: true,
  autoProbe: true,
  probeDelayMs: 1200,
  cooldownMs: 10 * 60 * 1000,
  rootsOnly: true,
  injectAdvice: true,
  handoffDir: '.dsh-handoff',
  // Run the self-check in a fork child so the A/B/C answer never lands in the
  // user's conversation; only the verdict comes back.
  backgroundProbe: true,
  probeProvider: 'fork',
  probeTimeoutMs: 120_000,
  // Structural triggers decide *when* to test; they never grade the result.
  // Fire a background check when the next request would use this much of the
  // window, and/or every N steps. No compaction required.
  pressureProbe: true,
  pressureThreshold: 0.7,
  stepProbeInterval: 0,
  recoveryMaxBytes: 1600,
}

const VIEW_CACHE = new WeakMap()

/** Client -> host endpoint used by the red-verdict handoff popup. */
const HANDOFF_ROUTE = '/api/dsh-context-guard/handoff'

/** Read a small JSON body from a Node request; returns null on malformed input. */
function readJsonBody(request) {
  return new Promise((resolve) => {
    const chunks = []
    let bytes = 0
    request.on('data', (chunk) => {
      const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk)
      bytes += buffer.length
      if (bytes > 64 * 1024) return
      chunks.push(buffer)
    })
    request.on('end', () => {
      try {
        const parsed = JSON.parse(Buffer.concat(chunks).toString('utf8'))
        resolve(parsed !== null && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : null)
      } catch {
        resolve(null)
      }
    })
    request.on('error', () => resolve(null))
  })
}

/** Same-origin check for the popup endpoint; non-browser callers (no Origin) pass. */
function isSameOriginRequest(request) {
  const origin = request.headers?.origin
  if (typeof origin !== 'string' || origin.length === 0) return true
  const host = request.headers?.host
  if (typeof host !== 'string' || host.length === 0) return false
  try {
    return new URL(origin).host === host
  } catch {
    return false
  }
}

function boolOption(value, fallback) {
  if (typeof value === 'boolean') return value
  if (value === 'true') return true
  if (value === 'false') return false
  return fallback
}

function numberOption(value, fallback, min, max) {
  const parsed = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(parsed)) return fallback
  return Math.min(max, Math.max(min, parsed))
}

function normalizeOptions(config) {
  const raw = config !== null && typeof config === 'object' ? config : {}
  return {
    enabled: boolOption(raw.enabled, DEFAULTS.enabled),
    autoProbe: boolOption(raw.autoProbe, DEFAULTS.autoProbe),
    probeDelayMs: numberOption(raw.probeDelayMs, DEFAULTS.probeDelayMs, 0, 60_000),
    cooldownMs: numberOption(raw.cooldownMs, DEFAULTS.cooldownMs, 0, 24 * 60 * 60 * 1000),
    rootsOnly: boolOption(raw.rootsOnly, DEFAULTS.rootsOnly),
    taskCardDir: typeof raw.taskCardDir === 'string' ? raw.taskCardDir : null,
    memoryDir: typeof raw.memoryDir === 'string' ? raw.memoryDir : defaultMemoryDir,
    recoveryMaxBytes: Math.floor(numberOption(raw.recoveryMaxBytes, DEFAULTS.recoveryMaxBytes, 384, 12_000)),
    injectAdvice: boolOption(raw.injectAdvice, DEFAULTS.injectAdvice),
    handoffDir:
      typeof raw.handoffDir === 'string' && raw.handoffDir.trim().length > 0
        ? raw.handoffDir.trim()
        : DEFAULTS.handoffDir,
    backgroundProbe: boolOption(raw.backgroundProbe, DEFAULTS.backgroundProbe),
    probeProvider:
      typeof raw.probeProvider === 'string' && raw.probeProvider.trim().length > 0
        ? raw.probeProvider.trim()
        : DEFAULTS.probeProvider,
    probeTimeoutMs: numberOption(raw.probeTimeoutMs, DEFAULTS.probeTimeoutMs, 5_000, 10 * 60 * 1000),
    pressureProbe: boolOption(raw.pressureProbe, DEFAULTS.pressureProbe),
    pressureThreshold: numberOption(raw.pressureThreshold, DEFAULTS.pressureThreshold, 0.1, 0.95),
    stepProbeInterval: numberOption(raw.stepProbeInterval, DEFAULTS.stepProbeInterval, 0, 1000),
  }
}

// Keep the log fold deterministic. Check the current Git scope only at read
// boundaries, including restored snapshots and live projection updates.
function scopedState(state) {
  if (!state.report?.inbox || state.report.project === projectScope({ header: { cwd: state.cwd } })) return state
  const probe = state.probe.answerSeq === state.report.seq
    ? { ...state.probe, status: '历史自检，当前任务待核验' } : state.probe
  return { ...state, report: null, probe }
}

function cacheView(state) {
  const visible = scopedState(state)
  const cached = VIEW_CACHE.get(state)
  if (cached && cached.report === visible.report) return cached.view
  const view = buildView(visible)
  VIEW_CACHE.set(state, { report: visible.report, view })
  return view
}

/**
 * Project one just-finished background verdict into a state snapshot that
 * `buildStatusText` can render.
 *
 * Older hosts fold the notice only on the next model step. This snapshot
 * makes the command response independent of the host's inbox support.
 */
function withFreshReport(state, outcome) {
  const now = Date.now()
  return {
    ...state,
    probe: {
      ...state.probe,
      status: 'answered',
      answerAt: now,
      answeredForCompactionSeq: state.lastCompaction?.seq ?? state.probe.forCompactionSeq,
      answerText: '',
    },
    report: { ...outcome.report, assessment: outcome.assessment },
  }
}

/**
 * @param {import('@deepseek-ai/cordis').Context} ctx - host plugin context
 * @param {object} config - row config from the bundle patch / profile patch
 */
export function apply(ctx, config) {
  const options = normalizeOptions(config)
  const logger = typeof ctx.logger === 'function' ? ctx.logger('dsh-context-guard') : console
  if (!options.enabled) {
    logger.info('dsh-context-guard is disabled by config')
    return
  }

  const timers = new Map()
  const lastAutoAt = new Map()
  const stepCounts = new Map()
  const lastTotals = new Map()
  const tasks = new WeakMap()
  // A single in-process provenance boundary, not a card/cache, permission, or source of active task state.
  const priorTasks = new WeakMap()
  const priorResetReceipts = new WeakMap() // only live, host-recorded reset attempts
  const retirePrior = (session) => {
    priorTasks.delete(session)
    const active = tasks.get(session)
    if (active) active.priorEligible = false // does not change current-task or action eligibility
  }
  const compactTasks = new WeakMap()
  const pendingAudits = new WeakMap()
  const reportedAudits = new WeakMap()
  const activeAudits = new WeakMap()
  const autoAttempts = new WeakMap() // one attempt per unchanged evidence version; never store conversations
  const behavior = makeBehaviorLedger()
  const behaviorCache = new WeakMap()
  const guestTurns = new WeakSet()
  const approvedPins = new WeakMap()
  const pinReceipts = new WeakMap()
  // Keep live scope proof separate from the persistent pin list. Loss of
  // proof requires confirmation, never propagation of an old permission.
  const restorablePins = new WeakMap()
  const scheduledCompactions = new WeakMap()

  /** Read the guard projection state; never throw into a command or event handler. */
  const readState = (session) => {
    try {
      return scopedState(ctx.sessionProjections.stateOf(session, 'contextGuard') ?? initialGuardState(session.header))
    } catch (error) {
      logger.warn(`dsh-context-guard: cannot read projection state: ${String(error)}`)
      return initialGuardState(session.header)
    }
  }

  /** Whether this session belongs to a runtime root agent (not a subagent). */
  const isRootSession = (session, strict = false) => {
    if (!strict && !options.rootsOnly) return true
    if (session.header?.origin === 'subagent' || session.header?.delegationDepth > 0) return false
    try {
      const agent = agentOf(session)
      if (!agent || agent.session !== session) return false
      // DSH 0.2.2 omits depth on top-level sessions and moved tree lookup.
      const trees = serviceOf('subagents')
      if (typeof trees?.rootOf === 'function') return trees.rootOf(agent) === agent
      if (typeof ctx.agents.roots === 'function') {
        return ctx.agents.roots().includes(agent)
      }
    } catch {
      return false
    }
    return (session.header?.delegationDepth ?? (strict ? null : 0)) === 0
  }

  /** Resolve the live agent for one session. */
  const agentOf = (session) => {
    try {
      return ctx.agents.get(session.id) ?? undefined
    } catch {
      return undefined
    }
  }

  /**
   * Build one host-shaped inbox message.
   *
   * The host splices `agent.followup()`/`agent.inject()` payloads into the
   * request as they are, and only assigns an identity — it does not infer a
   * role. A bare `{ content, source }` therefore reaches the provider with no
   * `role`, and the whole request fails to deserialize (`messages[n]: missing
   * field role`). Mirror `createUserMessage()` from `@deepseek-ai/dsh-llm`:
   * always carry a role and a stable id.
   */
  const createInboxMessage = (input) => ({
    ...input,
    role: 'user',
    id: randomUUID(),
  })

  const isMainSession = (session) => session.header?.origin !== 'subagent' &&
    !(session.header?.delegationDepth > 0) && isRootSession(session, true)

  const currentTask = (session) => {
    const task = tasks.get(session)
    if (task === undefined) {
      const prior = priorTasks.get(session)
      if (prior && (prior.project !== projectScope(session) || session.seq <= prior.before)) priorTasks.delete(session)
      return null
    }
    if (task.project === projectScope(session)) return task
    tasks.delete(session)
    priorTasks.delete(session)
    return null
  }

  const review = reviewScope(safeBan)
  const observeTask = (session, event) => {
    review.observe(session, event)
    if (typeof session.eventAt !== 'function' || !Number.isSafeInteger(event.seq)) return
    const committed = session.eventAt(event.seq)
    if (committed === undefined || committed.seq < (session.inheritedEventCount ?? 0)) return
    if (committed.data?.source?.kind === 'user' && committed.data.source.principal !== undefined) {
      guestTurns.add(session)
      retirePrior(session)
      compactTasks.delete(session)
      pendingAudits.delete(session)
      return
    }
    const text = userText(committed)
    if (text === '') return
    const afterGuest = guestTurns.delete(session)
    const plainOwnerText = committed.data.content.every(b => b?.type === 'text' && typeof b.text === 'string')
    const existing = currentTask(session)
    const boundary = plainOwnerText ? captureTaskBoundary(text, Boolean(existing)) : { kind:'unknown' }
    if (boundary.kind === 'unknown') {
      // Keep only where a declared task started and where its established interval ended.
      // Do not count the unresolved turn as part of that interval or attach its text.
      if (existing?.priorEligible && !afterGuest && committed.seq === event.seq &&
          Number.isSafeInteger(existing.first) && event.seq > (existing.changed ?? existing.first)) {
        priorTasks.set(session, Object.freeze({project:existing.project, first:existing.first,
          line:existing.line, clause:existing.clause, before:event.seq}))
      }
      tasks.delete(session)
    }
    if (existing && !resumesTask(text)) existing.changed = event.seq
    if (boundary.kind === 'start') {
      priorTasks.delete(session)
      const project = existing?.project ?? projectScope(session)
      if (project !== null) tasks.set(session, { project, first: event.seq, line: boundary.line, clause: boundary.clause ?? 0, priorEligible: boundary.declared === true })
    }
  }

  const isOwner = () => {
    const principal = ctx.invocation?.peer?.principal
    return principal === undefined || principal.kind === 'owner'
  }

  const ownerCommand = (agent, invocation, rootOnly = true) => {
    if (!isOwner() || agentOf(agent.session) !== agent || (rootOnly && !isMainSession(agent.session))) return null
    return explicitCommand(agent.session, invocation)
  }

  const trustedPins = (session, state) => state.pins.filter((pin) => approvedPins.get(session)?.has(pin.seq))

  const auditScope = (session) => {
    const task = currentTask(session)
    return { task, changed: task?.changed, project: projectScope(session), revision: readState(session).auditRevision }
  }
  const matchesScope = (session, scope) => {
    if (!scope || guestTurns.has(session) || scope.revision !== readState(session).auditRevision) return false
    const task = currentTask(session)
    return scope.task === task && scope.changed === task?.changed && scope.project === projectScope(session)
  }

  const actionInput = exec => {
    if (!['edit', 'write'].includes(exec?.name)) return null
    const session = exec.agent?.session
    if (!session || exec.agent !== agentOf(session) || !isMainSession(session) || guestTurns.has(session)) return null
    const task = currentTask(session)
    const compact = compactTasks.get(session)
    if (!task || compact?.task !== task || !compact.id) return null
    const state = readState(session)
    // Cache historical extraction across unrelated tool calls. A changed task,
    // pin revision, or compression must never reuse these rows.
    const revision = JSON.stringify([compact.seq, task.changed ?? null, state.auditRevision])
    let saved = behaviorCache.get(task)
    if (saved?.revision !== revision) {
      const current = latestCompaction(session)
      if (current?.id !== compact.id || current.seq !== compact.seq) return null
      const card = readSessionCard(session, trustedPins(session, state), task)
      saved = { revision, current, card, rows: fileRules(card) }
      behaviorCache.set(task, saved)
    }
    return [task, compact.id, saved.rows, availableRules(session, saved.card, saved.current, saved.rows)]
  }
  ctx.on('tools/pre-execute', async (exec, next) => {
    const gate = await next()
    if (gate?.kind !== 'allow') return gate
    const inputs = actionInput(exec)
    if (inputs && behavior.observe(...inputs, exec, undefined)) {
      return { kind: 'deny', reason: 'CTX Guard: this file write conflicts with the current explicit file rule. Other steps are unaffected.' }
    }
    return gate
  }, { prepend: true })
  ctx.on('tools/post-execute', async (exec, result, next) => {
    const decision = await next()
    const inputs = decision?.kind === 'accept' && decision.value === undefined && actionInput(exec)
    if (inputs) behavior.observe(...inputs, exec, result ?? null)
    return decision
  }, { prepend: true })

  const auditTarget = (session) => {
    const compaction = readState(session).lastCompaction
    return { guardCompactionId: compaction?.compactionId ?? null, guardCompactionSeq: compaction?.seq ?? null }
  }

  // The native fork copies only through the last completed turn. A manual
  // /compact may be newer than that turn. Never score its pre-compression seed.
  const waitingForTurn = (session) => {
    if (!options.backgroundProbe || options.probeProvider !== 'fork' ||
        typeof serviceOf('subagents')?.rootOf !== 'function') return false
    const compaction = readState(session).lastCompaction
    if (!compaction || compaction.failed || typeof session.eventAt !== 'function') return false
    for (let i = session.seq - 1; i > compaction.seq; i--) {
      if (session.eventAt(i)?.type === 'turn/end') return false
    }
    return true
  }

  const transferBoundaries = (session,task) => {
    const state=readState(session),card=readSessionCard(session,trustedPins(session,state),task)
    const local=new Set(card.facts.filter(r=>r.status==='stated').map(r=>r.text))
    const unresolved=card.items.some(r=>['ban','correction'].includes(r.kind)&&!local.has(r.text)) ||
      state.pins.length!==trustedPins(session,state).length
    return {rows:dshRows(card.facts,session.id),localUnresolved:unresolved}
  }
  const acceptedTransfers = new WeakMap()
  const senderWitnesses = dshSourceWitnesses()
  ctx.effect(()=>()=>senderWitnesses.close())
  // Register separately: invalidation never alters P2's task/recovery flow.
  ctx.on('session/event',(session,e)=>{
    if(!isMainSession(session) || session.eventAt?.(e.seq)?.seq!==e.seq || e.seq<(session.inheritedEventCount??0) ||
       e.data?.source?.kind!=='user')return
    if((e.type==='user/message' && !resumesTask(userText(e))) ||
       (e.type==='command/run' && e.data?.name==='guard' && ['pin','unpin','reset'].includes(parseGuardCommand(e.data.args??'').verb)))
      senderWitnesses.retire(session.id)
  })
  const finishRecovery = (session, compaction) => {
    if (!options.autoProbe || compaction === null || !isMainSession(session)) return
    const captured = compactTasks.get(session)
    if (captured?.id === compaction.id && captured.task !== null && captured.task === currentTask(session)) {
      captured.ready = true
    }
  }

  // The driver can claim a queued notice and an unrelated new task together.
  // Wait until the final admitted batch. Never append inside session/event.
  ctx.on('agent/pre-step', async ({ agent, signal }, next) => {
    let decision = await next()
    // Do not queue model work. On the next explicitly continuing owner turn only, re-read
    // this very receipt, after final user-batch admission, from the two-host private store.
    const marker = acceptedTransfers.get(agent.session)
    if (marker) {
      acceptedTransfers.delete(agent.session)
      const s=agent.session, task=currentTask(s)
      const continuing=decision.kind!=='reject' && !signal.aborted && decision.messages.length>0 &&
        decision.messages.every(m=>m.source?.kind==='user' && m.source.principal===undefined &&
          resumesTask(userText({type:'user/message',data:m})))
      const current=()=>!signal.aborted && currentTask(s)===task && isMainSession(s) && !guestTurns.has(s) && agentOf(s)===agent
      if(continuing && task===marker.task && task?.changed===marker.changed && current()){
        const now=await runTransfer({host:'dsh',session:s.id,cwd:s.header.cwd,...transferBoundaries(s,task)},'read',current)
        if(current() && now.status==='accepted-reference' && now.receipt===marker.receipt){
          decision={...decision,messages:[...decision.messages,createInboxMessage({
            source:{kind:'ctx-guard-transfer-reference'},content:[{type:'text',text:
              'Owner-selected reference data. No actions authorized; original evidence unverified.\n'+JSON.stringify(now)}],
          })]}
        }
      }
    }
    if (decision.kind === 'reject' || signal.aborted) return decision
    const session = agent.session
    if (decision.messages.some(row => row.source?.guardHandoff)) {
      const admitted = admitHandoffReceipts(decision.messages, session.id, readState(session).handoff)
      decision = { ...decision, messages: admitted }
    }
    const captured = compactTasks.get(session)
    const messages = decision.messages
    const notice = (row) => row.source?.kind === PROBE_SOURCE && row.source.form === 'notice' &&
      typeof row.source[REPORT_FIELD] === 'string'
    const legacy = (row) => row.source?.kind === RECOVERY_SOURCE
    if (!captured?.ready && !messages.some((row) => notice(row) || legacy(row))) return decision
    const users = messages.filter((row) => row.source?.kind === 'user')
    const continuing = users.length > 0 && users.every((row) => resumesTask(userText({ type: 'user/message', data: row })))
    const task = currentTask(session)
    const sameScope = isMainSession(session) && continuing && task === captured?.task
    const active = readState(session).lastCompaction
    const pending = pendingAudits.get(session)
    const filtered = messages.filter((row) => !legacy(row) && (!notice(row) ||
      (pending?.id === row.id && (continuing || (users.length === 0 && pending.wake)) &&
        matchesScope(session, pending.scope) && matchesAuditCompaction(row.source, active))))
    const accepted = filtered.length === messages.length ? decision : { ...decision, messages: filtered }
    if (!sameScope || task === null || !captured.ready || filtered.length === 0 || active?.compactionId !== captured.id) return accepted
    const compaction = latestCompaction(session)
    if (compaction?.id !== captured.id) return accepted
    const card = readSessionCard(session, trustedPins(session, readState(session)), task)
    const text = recoveryText(session, card, compaction, options.recoveryMaxBytes)
    if (text === null) return accepted
    const reference = createInboxMessage({
      content: [{ type: 'text', text }],
      source: { kind: RECOVERY_SOURCE, compactionId: captured.id },
    })
    return { ...accepted, messages: [...filtered, reference] }
  }, { prepend: true })

  /** Queue the three-test probe through the agent's ordinary next-turn inbox. */
  const queueProbe = (agent, reason) => {
    if (typeof agent?.followup !== 'function') {
      throw new Error('the live agent does not accept follow-up messages')
    }
    agent.followup(
      createInboxMessage({
        content: [{ type: 'text', text: buildProbePrompt(reason) }],
        source: { kind: PROBE_SOURCE, ...auditTarget(agent.session) },
      }),
    )
  }

  /** Resolve an optional host service without failing when it is absent. */
  const serviceOf = (serviceName) => {
    try {
      if (typeof ctx.get !== 'function') return undefined
      return ctx.get(serviceName, false) ?? undefined
    } catch {
      return undefined
    }
  }

  /** The subagent service, when this composition exposes fork/activation slots. */
  const subagentService = () => {
    // Never touch `ctx.subagents` as a property: cordis throws
    // `cannot get property "subagents" without inject` unless the service is
    // declared in `inject`, and declaring it would make the plugin refuse to
    // load at all in compositions without subagents. `ctx.get()` is the
    // declaration-free accessor (same one used for `tokenMeter`).
    const service = serviceOf('subagents')
    if (service === undefined || service === null) return undefined
    return typeof service.startActivation === 'function' ? service : undefined
  }

  /**
   * Run one self-check in a fork child instead of in this conversation.
   *
   * The child inherits the parent's completed turns, so it is measured on
   * exactly the same working memory, but it answers in its own session. Nothing
   * it writes reaches the user's transcript: only the verdict comes back.
   *
   * @returns {{report: object, assessment: object}|null} null when the backend
   * is unavailable, times out, or the child produced no parsable report.
   */
  const runBackgroundProbe = async (session, agent, reason, attempted) => {
    const subagents = subagentService()
    if (subagents === undefined) return null
    const controller = typeof AbortController === 'function' ? new AbortController() : undefined
    const timer = setTimeout(() => {
      try {
        controller?.abort()
      } catch {
        // ignore
      }
    }, options.probeTimeoutMs)
    if (typeof timer.unref === 'function') timer.unref()
    let activation
    try {
      // Current hosts accept a flat spec. Keep the same input for older hosts
      // without retrying a potentially billable activation.
      const scope = auditScope(session)
      const request = { prompt: [{ type: 'text', text: buildProbePrompt(reason) }], parent: agent }
      attempted?.()
      activation = await subagents.startActivation({
        provider: options.probeProvider,
        label: `context-guard-probe:${session.id}`,
        ...request,
        request,
        delivery: 'caller',
        signal: controller?.signal,
      })
      const result = await activation.result
      const stopReason = result?.stopReason
      if (typeof stopReason === 'string' && stopReason !== 'completed') {
        logger.warn(`dsh-context-guard: background probe stopped with ${stopReason}`)
        return null
      }
      const answer = textFromOutput(result?.output)
      if (typeof answer !== 'string' || Buffer.byteLength(answer, 'utf8') > 65536) return null
      const state = readState(session)
      const parse = reason !== 'manual' && scope.task ? parseCompleteReport : parseReport
      const report = parse(answer, Date.now(), 0, state.lastCompaction?.seq ?? null)
      if (report === null || (reason !== 'manual' && scope.task &&
          stopReason !== 'completed')) {
        logger.warn('dsh-context-guard: background probe answered without a parsable report')
        return null
      }
      if (!matchesScope(session, scope)) return null
      const task = scope.task
      const cardCheck = task === null ? null : checkTaskCard(readSessionCard(session, [], task), report)
      return { report, scope, cardCheck, assessment: assessReport(state, report, cardCheck) }
    } finally {
      clearTimeout(timer)
      try {
        await activation?.dispose?.()
      } catch {
        // disposal is best effort; the activation already settled
      }
    }
  }

  const durableInbox = (agent) => {
    const session = agent.session
    if (!agent.inbox || !session.id || session.header?.id !== session.id || !Number.isSafeInteger(session.seq)) return false
    try {
      const inbox = ctx.sessionProjections.stateOf(session, 'inbox')
      return Array.isArray(inbox?.['next-turn']) && Array.isArray(inbox?.['next-step'])
    } catch {
      return false
    }
  }

  /**
   * Fold one background verdict back into the session.
   *
   * `inject()` adds model-facing context without waking the driver, so the
   * verdict lands in the durable log (and the dock) without spending a turn.
   * The machine report rides in `source[REPORT_FIELD]`; the visible text is the
   * human account only.
   */
  const deliverVerdict = (agent, outcome, target) => {
    if (agent === undefined || !matchesScope(agent.session, outcome.scope)) return false
    const notice = buildVerdictNotice(outcome.report, outcome.assessment)
    const message = createInboxMessage({
      content: [{ type: 'text', text: notice.text }],
      source: {
        kind: PROBE_SOURCE,
        form: 'notice',
        summary: notice.summary,
        [REPORT_FIELD]: JSON.stringify(outcome.report),
        guardCardCheck: outcome.cardCheck,
        ...target,
      },
    })
    // Bind the notice to this insertion, not to a future model turn. Older
    // hosts without a durable inbox keep the user/message delivery path.
    const session = agent.session
    if (durableInbox(agent)) {
      message.source.guardInbox = { session: session.id, seq: session.seq, id: message.id, project: outcome.scope.project }
    }
    // Preserve the existing red wake-up policy. Quiet reports cost no extra turn.
    const red = outcome.assessment !== null && outcome.assessment !== undefined && outcome.assessment.level === 'red'
    const running = agent.status === 'running'
    pendingAudits.set(agent.session, { scope: outcome.scope, id: message.id, wake: red && !running })
    if (red && !running && typeof agent.followup === 'function') {
      try {
        agent.followup(message)
        return 'followup'
      } catch (error) {
        logger.warn(`dsh-context-guard: followup delivery failed, falling back to inject: ${String(error)}`)
      }
    }
    if (typeof agent.inject !== 'function') return false
    agent.inject(message)
    return 'inject'
  }

  /**
   * Ask the model to write the handoff itself.
   *
   * The plugin only knows the deterministic state; the reasons, rejected
   * alternatives and failed attempts live in the model's context. So instead of
   * emitting a sparse file, the request wakes the model with a framework prompt
   * and lets it write the document with its own tools.
   */
  const requestHandoff = (session, agent) => {
    if (agent === undefined || typeof agent.followup !== 'function') return false
    const state = readState(session)
    const stamp = new Date().toISOString().replace(/[:.]/g, '-') + '-' + randomUUID().slice(0, 8)
    const draftPath = `${options.handoffDir}/HANDOFF-${stamp}.md`
    try {
      const marker = '<!-- ctx-guard-end:' + stamp.slice(-8) + ' -->'
      const project = projectScope(session, { localDirectory: true })
      const sources = restorablePins.get(session)
      const active = state.pins.filter(pin => project !== null && sources?.get(pin.seq) === project && safeBan(pin.text))
      const uncertain = active.length !== state.pins.length
      // Do not let report text reintroduce suppressed pins in the prompt.
      const report = state.report && { ...state.report, constraints: [] }
      const draft = { ...state, pins: active, report }
      const message = createInboxMessage({
        content: [{ type: 'text', text: buildHandoffInstruction(draft, { draftPath, marker }) }],
        source: { kind: PROBE_SOURCE, form: 'notice', summary: '交接单请求', guardDraft: session.id, guardDraftPath: draftPath },
      })
      if (durableInbox(agent)) message.source.guardDraftSeq = session.seq
      if (isOwner() && isMainSession(session) && !guestTurns.has(session)) {
        const task = currentTask(session)
        const pins = active.map(({ text }) => ({ text, restore: true }))
        // Explicit task bans are check-only. Never restore an inferred rule,
        // a probe report, or a project memory as if it were an owner pin.
        if (task) {
          for (const item of readSessionCard(session, [], task).items) {
            if (item.kind === 'ban' && !pins.some(pin => pin.text === item.text)) pins.push({ text: item.text })
          }
        }
        const current = () => !guestTurns.has(session) && currentTask(session) === task &&
          session.header.cwd === state.cwd && projectScope(session, { localDirectory: true }) === project
        const users = review.capture(session, project)
        let route
        try {
          const selected = agent.model?.current?.()
          if (selected) route = { provider: selected.provider, model: selected.model }
        } catch { /* unavailable */ }
        handoffCheck.track(agent, message, draftPath, { pins, marker, current, uncertain, users, route })
      }
      agent.followup(message)
      return message.id
    } catch (error) {
      logger.warn(`dsh-context-guard: cannot ask the model to write a handoff: ${String(error)}`)
      return false
    }
  }

  /** Register the client -> host decision endpoint used by the red-verdict popup. */
  const registerHandoffRoute = () => {
    const install = (server) => {
      if (server === undefined || server === null || typeof server.register !== 'function') return false
      try {
        server.register({
          kind: 'exact',
          path: HANDOFF_ROUTE,
          handler: async (request, response) => {
            const send = (code, value) => {
              response.writeHead(code, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' })
              response.end(JSON.stringify(value))
            }
            if (request.method !== 'POST') return send(405, { ok: false, error: 'POST only' })
            if (!isSameOriginRequest(request)) return send(403, { ok: false, error: 'forbidden' })
            const body = await readJsonBody(request)
            const sessionId = body !== null && typeof body.sessionId === 'string' ? body.sessionId : ''
            const decision = body !== null && (body.decision === 'yes' || body.decision === 'no') ? body.decision : ''
            if (sessionId.length === 0 || decision.length === 0) {
              return send(400, { ok: false, error: 'sessionId and decision are required' })
            }
            if (decision === 'no') return send(200, { ok: true, decision })
            const agent = ctx.agents.get(sessionId)
            if (agent === undefined) return send(404, { ok: false, error: 'session is not live' })
            const requested = requestHandoff(agent.session, agent)
            return send(requested ? 200 : 500, { ok: Boolean(requested), decision, requestId: requested })
          },
        })
        logger.info('dsh-context-guard: handoff decision endpoint registered')
        return true
      } catch (error) {
        logger.warn(`dsh-context-guard: cannot register the handoff endpoint: ${String(error)}`)
        return false
      }
    }

    if (install(serviceOf('webServer'))) return
    // The web server may mount after this plugin. Cordis's dynamic injection
    // calls back once it is available; otherwise the dock falls back to the
    // copy-command button.
    if (typeof ctx.inject === 'function') {
      try {
        ctx.inject(['webServer'], (webCtx) => {
          install(webCtx.webServer)
        })
        return
      } catch (error) {
        logger.warn(`dsh-context-guard: cannot wait for webServer: ${String(error)}`)
      }
    }
    logger.info('dsh-context-guard: no webServer service; the handoff popup falls back to /guard handoff')
  }

  /**
   * One automatic self-check, shared by every structural trigger (compaction,
   * context pressure, step interval). The trigger only decides *when*; the
   * verdict never depends on it.
   */
  const runAutoProbe = (session, reason = 'auto', force = false) => {
    const agent = agentOf(session)
    if (agent === undefined) return
    if (!isRootSession(session) || waitingForTurn(session) || guestTurns.has(session)) return
    if (reason !== 'compaction' && timers.has(session.id)) return
    const now = Date.now()
    const state = readState(session)
    if (state.probe.status === 'queued') return
    const epoch = state.lastCompaction?.seq ?? null
    if (activeAudits.get(session) === epoch) return
    const pending = pendingAudits.get(session)
    if (pending && matchesScope(session, pending.scope) &&
        agent.inbox?.nextStep?.some((row) => row.id === pending.id &&
          matchesAuditCompaction(row.source, state.lastCompaction))) return
    // A compression rewrites working memory, so its probe must not be skipped
    // just because a pressure/steps probe ran minutes earlier. Pressure and
    // step triggers keep the cooldown; compaction and compression-drop force.
    if (!force) {
      if (state.probe.answerAt !== null && now - state.probe.answerAt < options.cooldownMs) return
      const last = lastAutoAt.get(session.id) ?? 0
      if (now - last < options.cooldownMs) return
    }
    lastAutoAt.set(session.id, now)

    const run = async () => {
      // `backgroundProbe` is an explicit mode switch, not a "try background
      // first" hint: when it is on, a self-check never dumps the A/B/C
      // questionnaire into the conversation. Only an explicit `false` uses the
      // legacy in-conversation probe.
      const compaction = latestCompaction(session)
      const task = currentTask(session)
      let budget
      if (compaction && task) {
        const card = readSessionCard(session, trustedPins(session, state), task)
        // auditRevision/task.changed deliberately protect delivery of an old
        // report after *any* owner intervention. They are not a spending key.
        const revision = createHash('sha256').update(JSON.stringify(
          probeInputs(session, task, state, card, compaction)
        )).digest('hex')
        const prior = autoAttempts.get(task)
        if (prior?.revision === revision) {
          prior.skipped = Math.min(65535, prior.skipped + 1)
          finishRecovery(session, compaction)
          return // no automatic model request; prior verdict is never reused for this compaction
        }
        budget = {revision, issued:0, skipped:0}
        autoAttempts.set(task, budget)
      }
      if (options.backgroundProbe) {
        if (subagentService() === undefined) {
          finishRecovery(session, compaction)
          logger.warn('dsh-context-guard: backgroundProbe is on but the subagents service is unavailable; leaving the probe due')
          return
        }
        try {
          const target = auditTarget(session)
          const outcome = await runBackgroundProbe(session, agent, reason, () => { if (budget) budget.issued = 1 })
          if (outcome !== null && matchesAuditCompaction(target, readState(session).lastCompaction) &&
              deliverVerdict(agent, outcome, target)) {
            finishRecovery(session, compaction)
            logger.info(`dsh-context-guard: background verdict delivered for ${session.id} (${reason})`)
            return
          }
          // The missing verdict is still unknown. Recovery of scoped facts is deterministic.
          finishRecovery(session, compaction)
          logger.warn('dsh-context-guard: background probe produced no verdict; leaving the probe due')
          return
        } catch (error) {
          finishRecovery(session, compaction)
          logger.warn(`dsh-context-guard: background probe failed: ${String(error)}`)
          return
        }
      }
      try {
        queueProbe(agent, 'auto')
        if (budget) budget.issued = 1
        logger.info(`dsh-context-guard: auto probe queued for ${session.id} (${reason})`)
      } catch (error) {
        logger.warn(`dsh-context-guard: auto probe failed: ${String(error)}`)
      }
    }
    activeAudits.set(session, epoch)
    void run().finally(() => {
      if (activeAudits.get(session) === epoch) activeAudits.delete(session)
    }).catch((error) => {
      logger.warn(`dsh-context-guard: auto probe crashed: ${String(error)}`)
    })
  }

  /** Run the auto-probe after a compaction settles. */
  const maybeAutoProbe = (session, compactionSeq) => {
    const state = readState(session)
    if (state.probe.status !== 'due') return
    if (state.probe.forCompactionSeq !== compactionSeq) return
    if (state.lastCompaction?.seq !== compactionSeq) return
    if (state.lastCompaction?.failed === true) return
    // Compaction rewrote memory: probe even if a pressure check just ran.
    runAutoProbe(session, 'compaction', true)
  }

  /** Current request size as a fraction of the model window, when measurable. */
  const pressureOf = (session, state) => {
    const meter = serviceOf('tokenMeter')
    if (meter === undefined || typeof meter.measure !== 'function') return null
    let measurement
    try {
      measurement = meter.measure(session)
    } catch {
      return null
    }
    const total = typeof measurement?.totalTokens === 'number' ? measurement.totalTokens : null
    const window = typeof state.request?.contextWindow === 'number' ? state.request.contextWindow : null
    if (total === null || window === null || window <= 0) return null
    return total / window
  }

  /** Structural trigger: context pressure or step interval, no compaction needed. */
  const maybePressureProbe = (session) => {
    if (!options.pressureProbe) return
    if (agentOf(session) === undefined || !isRootSession(session)) return
    const state = readState(session)
    const ratio = pressureOf(session, state)
    if (ratio === null || ratio < options.pressureThreshold) return
    logger.info(`dsh-context-guard: pressure ${Math.round(ratio * 100)}% crossed threshold, running a check`)
    runAutoProbe(session, 'pressure')
  }

  /**
   * Structural trigger for compression that happens outside DSH's own session
   * events.
   *
   * billion-context and other proxy-level compressors fold history in front of
   * the host, so `compaction/end` never arrives and the normal post-compaction
   * probe would not fire. The observable trace is a sudden, large drop in the
   * measured request size; re-test after it. The cooldown in `runAutoProbe`
   * suppresses duplicates when a native compaction event also fired.
   */
  const maybeCompressionDropProbe = (session) => {
    if (agentOf(session) === undefined || !isRootSession(session)) return
    const meter = serviceOf('tokenMeter')
    if (meter === undefined || typeof meter.measure !== 'function') return
    let total = null
    try {
      const measurement = meter.measure(session)
      total = typeof measurement?.totalTokens === 'number' ? measurement.totalTokens : null
    } catch {
      return
    }
    if (total === null) return
    const previous = lastTotals.get(session.id)
    lastTotals.set(session.id, total)
    if (previous === undefined) return
    const dropped = previous - total
    // Estimates move by a few percent on their own; a real fold removes at
    // least 40% of a 10k+ request.
    if (dropped < 10000 || total > previous * 0.6) return
    logger.info(
      `dsh-context-guard: request shrank ${previous} -> ${total} tokens, treating it as an external compression and re-checking`,
    )
    runAutoProbe(session, 'compression-drop', true)
  }

  /** Defer the probe so the compaction turn has a chance to settle. */
  const scheduleAutoProbe = (session, compactionSeq) => {
    if (!options.autoProbe) return
    const existing = timers.get(session.id)
    if (existing !== undefined) clearTimeout(existing)
    const timer = setTimeout(() => {
      timers.delete(session.id)
      try {
        maybeAutoProbe(session, compactionSeq)
      } catch (error) {
        logger.warn(`dsh-context-guard: deferred auto probe failed: ${String(error)}`)
      }
    }, options.probeDelayMs)
    if (typeof timer.unref === 'function') timer.unref()
    timers.set(session.id, timer)
  }

  // The projection is the durable truth: it folds compactions, file writes,
  // probe messages, answers, and /guard verdicts from the session log.
  ctx.sessionProjections.register({
    key: 'contextGuard',
    stateSchema,
    stateVersion: STATE_VERSION,
    init: initialGuardState,
    apply: applyGuardEvent,
    wire: {
      viewSchema,
      view: cacheView,
    },
  })

  // The red-verdict popup calls this endpoint; it never asks the user to type
  // a command. No webServer? The dock falls back to copying /guard handoff.
  const liveReads = createReadLedger()
  const readScope = session => session && isMainSession(session) && !guestTurns.has(session) ? currentTask(session) : null
  const handoffCheck = installHandoffCheck(ctx, (target, observation, actor) => {
    if (actor?.name === 'read') liveReads.observed(readScope(actor.agent?.session), serviceOf('fs'), target, observation, actor)
  })
  registerHandoffRoute()

  // Triggers: a successful compaction means working memory was rewritten;
  // context pressure and the step interval catch long sessions that never
  // compact. All three only decide *when* to test — never how to grade.
  ctx.on('session/event', (session, event) => {
    handoffCheck.onEvent(session, event)
    if ((event.type === 'tool/call' || event.type === 'tool/result') && Number.isSafeInteger(event.seq) &&
        event.seq >= (session.inheritedEventCount ?? 0) && session.eventAt?.(event.seq)?.seq === event.seq) {
      liveReads.event(readScope(session), session.header?.cwd, event)
    }
    const type = event?.type
    if (type === 'goal/change' && isMainSession(session) && Number.isSafeInteger(event.seq) &&
        session.eventAt?.(event.seq)?.type === 'goal/change') retirePrior(session)
    if (type === 'agent/inbox/spliced') {
      const pending = pendingAudits.get(session)
      if (pending && event.data?.inserted?.[0]?.id === pending.id && readState(session).report?.seq === event.seq) {
        reportedAudits.set(session, { scope: pending.scope, seq: event.seq })
      }
    }
    if (type === 'user/message' && isMainSession(session)) {
      observeTask(session, event)
      if (event.data?.source?.kind === 'user' && !resumesTask(userText(event))) restorablePins.delete(session)
      const pending = pendingAudits.get(session)
      if (pending && pending.id === event.data?.id) {
        if (!event.data.source?.guardInbox) reportedAudits.set(session, { scope: pending.scope, seq: event.seq })
        pendingAudits.delete(session)
      }
      const captured = compactTasks.get(session)
      if (captured && event.data?.source?.kind === RECOVERY_SOURCE &&
          captured.id === event.data.source.compactionId) captured.ready = false
    }
    if (type === 'turn/end') {
      const captured = compactTasks.get(session)
      if (captured?.waiting) {
        captured.waiting = false
        if (captured.task === currentTask(session)) scheduleAutoProbe(session, captured.seq)
      }
    }
    if (type === 'command/run') {
      // A new run cannot complete an earlier attempt with the same identifier.
      priorResetReceipts.get(session)?.delete(event.data?.commandId)
    }
    if (type === 'command/done') {
      const id = event.data?.commandId
      const resets = priorResetReceipts.get(session)
      const reset = resets?.get(id)
      if (reset && Number.isSafeInteger(event.seq) && event.seq > reset.seq && event.seq === session.seq - 1) {
        const done = session.eventAt?.(event.seq)
        if (done?.seq === event.seq && done.type === 'command/done' && done.data?.commandId === id) {
          resets.delete(id)
          const boundary = currentTask(session) ?? priorTasks.get(session)
          if (done.data.kind === 'success' && !reset.signal?.aborted &&
              boundary?.first === reset.first && boundary.project === reset.project) retirePrior(session)
        }
      }
      const pending = pinReceipts.get(session)
      const finished = pending && pending.command === event.data?.commandId
      if (finished) pinReceipts.delete(session)
      if (finished && pending.verb === 'pin' && event.data.kind === 'success') {
        const pins = approvedPins.get(session) ?? new Set()
        pins.add(event.seq)
        approvedPins.set(session, pins)
        const sources = restorablePins.get(session) ?? new Map()
        sources.set(event.seq, projectScope(session, { localDirectory: true }))
        restorablePins.set(session, sources)
      }
    }
    if (isMainSession(session) && (type === 'turn/end' || type === 'user/message')) {
      const noticeId = event.data?.source?.guardCompactionId
      const committedNotice = typeof noticeId === 'string' && noticeReport(event) !== null &&
        matchesAuditCompaction(event.data.source, readState(session).lastCompaction)
      const receipt = type === 'turn/end' ? readState(session).report : null
      const completedLocalProbe = receipt?.seq === event.seq
      if (committedNotice || completedLocalProbe) {
        const compaction = latestCompaction(session)
        if (compaction !== null && (committedNotice ? noticeId === compaction.id : receipt.forCompactionSeq === compaction.seq)) {
          finishRecovery(session, compaction)
        }
      }
    }
    if (type === 'compaction/end') {
      if (event.data?.error !== undefined && event.data?.error !== null) return
      const id = event.data?.compactionId
      if (readState(session).lastCompaction?.seq === event.seq && scheduledCompactions.get(session) !== event.seq) {
        scheduledCompactions.set(session, event.seq)
        lastTotals.delete(session.id)
        const waiting = waitingForTurn(session) && isMainSession(session)
        if (isMainSession(session)) {
          // In the gap before a fork can see this checkpoint, use the local
          // card/summary comparison only. A later audit observes assisted context.
          compactTasks.set(session, { id, seq: event.seq, task: currentTask(session), waiting, ready: waiting && options.autoProbe })
        }
        if (!waiting) scheduleAutoProbe(session, event.seq)
      }
      if (options.taskCardDir !== null && options.autoProbe && typeof id === 'string' && id.trim().length > 0 &&
          isRootSession(session, true)) {
        return reconcileTaskCard(options.taskCardDir, session, id)
      }
      return
    }
    if (type === 'step/end') {
      const count = (stepCounts.get(session.id) ?? 0) + 1
      stepCounts.set(session.id, count)
      if (options.stepProbeInterval > 0 && count % options.stepProbeInterval === 0) {
        try {
          runAutoProbe(session, 'steps')
        } catch (error) {
          logger.warn(`dsh-context-guard: step trigger failed: ${String(error)}`)
        }
      }
      return
    }
    if (type === 'turn/end') {
      try {
        maybePressureProbe(session)
      } catch (error) {
        logger.warn(`dsh-context-guard: pressure trigger failed: ${String(error)}`)
      }
      try {
        maybeCompressionDropProbe(session)
      } catch (error) {
        logger.warn(`dsh-context-guard: compression-drop trigger failed: ${String(error)}`)
      }
    }
  })

  ctx.commands.register({
    name: 'guard',
    description:
      '上下文交接哨兵：压缩后做三项行为自检（约束 / 已改文件 / 下一步+验证命令），判定 🟢🟡🔴 并生成交接单',
    input: {
      hint: '[panel|find <文本>|read <id>|memory|transfer|status|check|reconcile|pin <约束>|handoff|reset]',
    },
    handler: async (invocation) => {
      const { agent, rawInput } = invocation
      if (agent === undefined || agent === null) {
        return { kind: 'error', text: '当前没有可用的 agent。' }
      }
      const session = agent.session
      const command = parseGuardCommand(rawInput)

      if (command.verb === 'reconcile') {
        if (!isOwner() || !isMainSession(session)) return failure('任务卡核对只接受主会话的所有者命令。')
        if (command.text === 'final') {
          if (ownerCommand(agent, invocation) === null) return failure('最终核对只接受当前主会话的机主命令。')
          const report = await finalDelivery(options.taskCardDir, session)
          return { kind: report.status === 'checked' ? 'success' : 'error', text: describeDelivery(report) }
        }
        if (command.text !== '') return { kind: 'error', text: '用法：`/guard reconcile` 或 `/guard reconcile final`' }
        const summary = await reconcileTaskCard(options.taskCardDir, session)
        if (summary === null) {
          return { kind: 'error', text: '本地任务卡待核验：未启用、作用域不匹配，或材料目录不可用。' }
        }
        const { restored, omitted, conflict, unverifiable } = summary.counts
        const stateText = summary.needsReview ? '存在待核验项。' : ''
        return {
          kind: 'success',
          text: `已恢复 ${restored}，遗漏 ${omitted}，冲突 ${conflict}，不可核验 ${unverifiable}，步骤受限 ${summary.blocked}。${stateText}本次为手动核对，自动入口未验证。结果 ${summary.filename}。`,
        }
      }
      const state = readState(session)

      if (command.verb === 'transfer') {
        const source = ownerCommand(agent, invocation)
        const task = currentTask(session)
        if (!source || !task || guestTurns.has(session) || invocation.signal?.aborted)
          return failure('Transfer requires an explicit current root owner command.')
        const changed = task.changed
        const current = () => !invocation.signal?.aborted && task === currentTask(session) &&
          changed === task.changed && !guestTurns.has(session) && agentOf(session) === agent
        const data = {host:'dsh',session:session.id,cwd:session.header.cwd,cardDirectory:options.taskCardDir,
          issueWitness:(origin,target)=>senderWitnesses.issue(session.id,origin,target,()=>task===currentTask(session) &&
            changed===task.changed && isMainSession(session) && !guestTurns.has(session) && agentOf(session)===agent),...transferBoundaries(session,task)}
        let reply = await runTransfer(data,command.text,current)
        const revoking=/^revoke ([0-9a-f]{24})$/u.exec(command.text)
        if(revoking && senderWitnesses.retire(session.id,revoking[1]) && reply.status!=='revoked')
          reply={status:'revoked-at-source',exchangeCleanup:'unknown'}
        if (!current()) return failure('Scope changed; do not use this response.')
        if(command.text.startsWith('accept ') && reply.status==='accepted-reference' && !reply.alreadyAccepted){
          acceptedTransfers.set(session,{task,changed,receipt:reply.receipt})
        }
        return (reply.status === 'blocked' ? failure : success)(JSON.stringify(reply))
      }
      if (command.verb === 'memory') {
        const source = ownerCommand(agent, invocation)
        if (source === null) return failure('项目记忆只接受当前主会话的所有者命令。')
        return executeMemory(options.memoryDir, session, invocation, command.text, source)
      }
      if (command.verb === 'panel' || command.verb === 'find' || command.verb === 'read') {
        if (ownerCommand(agent, invocation) === null) return failure('会话资料只接受当前主会话的所有者命令。')
        const pins = trustedPins(session, state)
        if (command.verb !== 'panel') {
          const scoped = currentTask(session)
          const legacy = readSessionCard(session, pins)
          legacy.facts = scoped ? readSessionCard(session, pins, scoped).facts : []
          return lookupSession(session, legacy, command.verb, command.text)
        }
        if (command.text !== '') return failure('用法：`/guard panel`')
        const compaction = latestCompaction(session)
        const task = currentTask(session)
        const card = task === null ? null : readSessionCard(session, pins, task)
        const captured = compactTasks.get(session)
        const same = task !== null && captured?.task === task && captured.id === compaction?.id
        const status = options.autoProbe
          ? recoveryStatus(session, same ? card : null, compaction, captured?.ready, options.recoveryMaxBytes)
          : '自动恢复未启用。'
        const issued = pendingAudits.get(session)
        const pending = matchesScope(session, issued?.scope) && agent.inbox?.nextStep?.some((row) => row.id === issued.id &&
          row.source.form === 'notice' && matchesAuditCompaction(row.source, state.lastCompaction))
        let visible = state
        const previous = reportedAudits.get(session)
        if (state.report && ((previous?.seq === state.report.seq && !matchesScope(session, previous.scope)) ||
          (task && state.report.seq < task.first))) {
          visible = { ...state, report: null, probe: { ...state.probe, status: '历史自检，当前任务待核验' } }
        }
        if (pending || (captured?.waiting && options.autoProbe)) {
          const label = pending ? '已返回，待送达模型' : '本地核对，等待压缩后回合结束再复核'
          visible = { ...visible, probe: { ...state.probe, status: label } }
        }
        const scope = readScope(session)
        const reads = await liveReads.snapshot(scope)
        if (scope !== readScope(session)) return failure('当前任务已切换，请重新打开面板。')
        const budget = task && autoAttempts.get(task)
        return success(renderPanel(session, visible, card, status, reads, task, compaction) +
          (!task && !guestTurns.has(session) && priorTasks.has(session)
            ? '\n先前登记的任务仍保留来源标记。本轮未归入，未恢复其内容或权限。' : '') +
            (compaction && task ? '\n' + behavior.describe(task, compaction.id, fileRules(card)) +
              (budget ? ' Automatic probe attempts: ' + budget.issued + '/1; duplicates skipped: ' + budget.skipped :
                ' No scoped automatic probe-attempt receipt') + '; charged model tokens unknown.' : ''))
      }

      if (command.verb === 'status' || command.verb === 'help') {
        const usage = [
          '',
          '用法：',
          '- `/guard panel`：显示任务卡、自检、缺口和受影响步骤',
          '- `/guard memory save|list|find|read|revoke|delete`：显式管理当前项目分支的本地事实，删除不清除宿主命令日志。',
          '- `/guard find <文本>` 或 `/guard read <id>`：检索当前会话用户材料',
          '- `/guard check`：立即触发一次三项行为自检',
          '- `/guard reconcile`：手动核对本地任务卡',
          '- `/guard green|yellow|red [原因]`：人工记录判定',
          '- `/guard pin <约束>`：固定一条不可动约束（会出现在交接单里）',
          '- `/guard unpin <序号|all>`：删除固定约束',
          '- `/guard handoff`：生成交接单文件 + 新对话开场白',
          '- `/guard reset`：清空当前自检/判定（保留固定约束和文件记录）',
          '- `/guard show`：恢复被 × 隐藏的哨兵条（后台自检一直在跑）',
        ].join('\n')
        return { kind: 'success', text: `${buildStatusText(state)}${usage}` }
      }

      if (command.verb === 'prompt') {
        return { kind: 'success', text: buildProbePrompt('manual') }
      }

      if (command.verb === 'check') {
        if (state.probe.status === 'queued') {
          return {
            kind: 'success',
            text: '已经有一次自检在等待模型回答；等它结束，或先发一条消息打断它。',
          }
        }
        if (options.backgroundProbe) {
          if (waitingForTurn(session)) return failure('等待压缩后回合结束。后台审核只能继承已结束的回合，暂不能判定。')
          if (subagentService() === undefined) {
            return {
              kind: 'error',
              text: [
                '后台自检不可用：当前组合没有加载 `subagents` 服务（或没有 startActivation）。',
                '把插件配置里的 `backgroundProbe` 设为 false 可以退回旧的“在对话里回答 A/B/C”模式。',
              ].join('\n'),
            }
          }
          const epoch = state.lastCompaction?.seq ?? null
          if (activeAudits.get(session) === epoch) return failure('当前会话已有后台自检正在运行，请等待本次结果。')
          activeAudits.set(session, epoch)
          try {
            const compaction = latestCompaction(session)
            const target = auditTarget(session)
            const outcome = await runBackgroundProbe(session, agent, 'manual')
            if (outcome === null) {
              return {
                kind: 'error',
                text: [
                  '后台自检没有产出可解析的报告（子 agent 没给出 DSH_GUARD_JSON，或后端被取消/超时）。',
                  '对话里不会出现 A/B/C 内容；可以再试一次。',
                ].join('\n'),
              }
            }
            if (!matchesAuditCompaction(target, readState(session).lastCompaction)) return failure('自检期间发生了新压缩，旧回执未写入。')
            if (!deliverVerdict(agent, outcome, target)) return failure('自检作用域已变更或无法送达，请重新核对。')
            finishRecovery(session, compaction)
            // `/guard check` returns the full state of record: a separate
            // `/guard status` run is no longer needed to see the verdict.
            return { kind: 'success', text: buildStatusText(withFreshReport(state, outcome)) }
          } catch (error) {
            logger.warn(`dsh-context-guard: background self-check failed: ${String(error)}`)
            return { kind: 'error', text: `后台自检失败：${String(error)}` }
          } finally {
            if (activeAudits.get(session) === epoch) activeAudits.delete(session)
          }
        }
        try {
          queueProbe(agent, 'manual')
        } catch (error) {
          return { kind: 'error', text: `无法把自检排入下一轮：${String(error)}` }
        }
        return {
          kind: 'success',
          text: [
            '三项行为自检已排入下一轮。',
            '模型会先回答 A 约束 / B 已改文件+原因 / C 下一步+验证命令，再输出 DSH_GUARD_JSON。',
            '回答结束后运行 `/guard status` 查看证据核对结果；不要只看压缩次数。',
          ].join('\n'),
        }
      }

      if (command.verb === 'verdict') {
        const level = command.level
        if (options.injectAdvice) {
          try {
            if (typeof agent.inject === 'function') {
              agent.inject(
                createInboxMessage({
                  content: [{ type: 'text', text: buildAdviceMessage(level) }],
                  source: { kind: PROBE_SOURCE },
                }),
              )
            }
          } catch (error) {
            logger.warn(`dsh-context-guard: could not inject advice: ${String(error)}`)
          }
        }
        const reason = command.reason.length > 0 ? `原因：${command.reason}` : '（未填写原因）'
        return {
          kind: 'success',
          text: `已记录人工判定：${level.toUpperCase()}\n${adviceFor(level)}\n${reason}`,
        }
      }

      if (command.verb === 'pin' || command.verb === 'unpin') {
        const source = ownerCommand(agent, invocation, false)
        if (!isOwner() || (source === null && typeof session.eventAt === 'function')) {
          return failure('固定或删除约束需要可核实的当前会话所有者命令。')
        }
        // Only live changes may contend here. An interrupted historical
        // command can survive in the projection without a completion event.
        if (source !== null && (pinReceipts.has(session) ||
            !state.pendingCommands.some(row => row.commandId === source.command && row.seq === source.seq))) {
          return failure('固定约束列表尚未同步，请稍后核对。')
        }
        const accept = text => {
          if (source !== null) pinReceipts.set(session, { command: source.command, verb: command.verb })
          return success(text)
        }
        if (command.verb === 'unpin') {
          if (command.text === 'all') return accept('已清空固定约束。')
          if (!/^[1-9][0-9]*$/u.test(command.text) || Number(command.text) > state.pins.length) {
            return failure('请输入现有固定约束的完整序号，未删除任何条目。')
          }
          return accept(`已请求删除固定约束 #${command.text}。`)
        }
        const text = command.text.trim()
        if (text.length === 0) return { kind: 'error', text: '用法：`/guard pin <约束正文>`' }
        if (text.length > MAX_PIN_LENGTH) return failure(`单条固定约束超过 ${MAX_PIN_LENGTH} 个 UTF-16 单元，未记录。`)
        const duplicate = state.pins.some(pin => pin.text === text)
        const position = state.pins.length + (duplicate ? 0 : 1)
        if (position > MAX_PINS) return failure(`固定约束已满 ${MAX_PINS} 条，未替换旧条目。请先核对仍然有效的约束。`)
        return accept(`已记录第 ${position} 条固定约束：\n> ${text}\n\n重复固定会移至末尾。交接时另核对来源与适用范围。`)
      }

      if (command.verb === 'reset') {
        // The legacy self-check reset result is unchanged. Only the separate task hint
        // needs both the live root owner's command and its successful committed receipt.
        const source = ownerCommand(agent, invocation)
        const boundary = source && (currentTask(session) ?? priorTasks.get(session))
        if (boundary && !invocation.signal?.aborted &&
            state.pendingCommands.some(r => r.commandId === source.command && r.seq === source.seq && r.args === rawInput)) {
          const resets = priorResetReceipts.get(session) ?? new Map()
          for (const [id, row] of resets) {
            if (!state.pendingCommands.some(r => r.commandId === id && r.seq === row.seq)) resets.delete(id)
          }
          resets.set(source.command, {seq:source.seq, first:boundary.first, project:boundary.project, signal:invocation.signal})
          priorResetReceipts.set(session, resets)
        }
        return {
          kind: 'success',
          text: '已清空自检/判定/压缩记录；固定约束和文件记录保留。',
        }
      }

      if (command.verb === 'show') {
        return {
          kind: 'success',
          text: '哨兵条已恢复显示（它是自己隐藏的，后台自检从未停止）。',
        }
      }

      if (command.verb === 'handoff') {
        // Default: the model writes the document. It is the only participant
        // that knows why plans were rejected and what was tried and failed, so
        // asking it beats emitting a sparse file from deterministic state.
        // `/guard handoff draft` still writes the deterministic fallback.
        if (command.text !== 'draft' && requestHandoff(session, agent)) {
          return {
            kind: 'success',
            text: [
              '已把写交接单的请求交给模型。当前模型将另行审核本轮用户原话与新稿，可能经云端并计费。',
              '它会按十段框架写一份完整文档（授权边界 / 目标与验收 / 进度盘点 / 决策与被否决 / 文件清单 / 坑与失败 / 卡点 / 下一步 / 约束 / 复跑命令），完成后回复文件路径。',
              '想要不依赖模型的确定性草稿，用 `/guard handoff draft`。',
            ].join('\n'),
          }
        }
        const cwd = typeof session.header?.cwd === 'string' && session.header.cwd.length > 0 ? session.header.cwd : process.cwd()
        let measurement = null
        try {
          const meter = ctx.get('tokenMeter', false)
          if (meter !== undefined && typeof meter.measure === 'function') {
            measurement = meter.measure(session)
          }
        } catch (error) {
          logger.warn(`dsh-context-guard: token meter unavailable: ${String(error)}`)
        }
        let pressure = null
        try {
          pressure = ctx.sessionProjections.stateOf(session, 'contextPressure') ?? null
        } catch {
          pressure = null
        }
        const markdown = buildHandoffMarkdown({
          state,
          sessionId: session.id,
          measurement,
          pressure,
          fileExists: (abs) => existsSync(abs),
        })
        const dir = isAbsolute(options.handoffDir) ? options.handoffDir : resolve(cwd, options.handoffDir)
        const stamp = new Date().toISOString().replace(/[:.]/g, '-')
        const file = resolve(dir, `${session.id}-${stamp}.md`)
        try {
          await mkdir(dir, { recursive: true })
          await writeFile(file, markdown, 'utf8')
          return {
            kind: 'success',
            text: `交接单已写入：\n${file}\n\n---\n${markdown}`,
          }
        } catch (error) {
          return {
            kind: 'success',
            text: `交接单文件写入失败：${String(error)}\n下面是完整内容，请手动保存：\n\n---\n${markdown}`,
          }
        }
      }

      return {
        kind: 'error',
        text: `未知的 /guard 子命令：${command.text}\n可用：check / reconcile / green / yellow / red / pin / unpin / handoff / status / reset`,
      }
    },
  })

  ctx.effect(() => () => {
    for (const timer of timers.values()) clearTimeout(timer)
    timers.clear()
    lastAutoAt.clear()
    lastTotals.clear()
  }, 'dsh-context-guard: timers')

  logger.info(
    `dsh-context-guard ready (autoProbe=${String(options.autoProbe)}, rootsOnly=${String(options.rootsOnly)}, cooldown=${options.cooldownMs}ms)`,
  )
}

// Keep unused imports referenced in a way bundlers can see intent; these are
// the markers the client/host share.
export const markers = { PROBE_MARKER, ADVICE_MARKER }
