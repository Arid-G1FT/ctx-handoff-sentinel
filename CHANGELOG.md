# Changelog

All notable changes to this project. The plugin and the skill share a version
until they diverge.

## Unreleased

### DSH 0.4.20 · local candidate

- Separate an unambiguous ordering error from an uncertain task boundary. Retain the disputed text and flag it even after the order is fixed. Restore explicit owner prerequisites with the original two-step request. Recognize emphasized qualifiers, unique shorthand and a separate color instruction when their references are unambiguous. Preserve two reviews, one guarded edit and full readback.

### DSH 0.4.19 · local candidate

- Check task summaries and ordered steps together before the single handoff edit. Require two complete, matching votes on related conflicts, retain descriptive detail, then review the saved document. Keep uncertain limits and permissions out of automatic scope fixes.

### DSH 0.4.18 · local candidate

- Match quotes to the edited draft, then review the whole document for conflicting scope and unsupported claims. Separate a successful readback from a remaining model concern or review failure. Report validated message and line numbers when available, discard stale locations and keep the one-edit limit.

### DSH 0.4.17 · local candidate

- Distinguish requests to inspect a condition and descriptions of previously used items from statements of authorization or completion. Keep attribution checks when an ordered request is restated as two clauses. Recognize closed introductions to the current task.

### DSH 0.4.16 · local candidate

- Compare independent statements with the current user's message. The reviewer may select multiple source references for a single guarded correction. Keep equivalent paraphrases, protect ambiguous or qualified text and recheck the saved document without offering another edit.

### DSH 0.4.15 · local candidate

- Restore uniquely located handoff discrepancies from the current owner's words after a separate model check. Preserve time, conditions, scope and withdrawals. Never generate replacement text from the reviewer or infer that an action was authorized or completed. Retain one guarded edit and a fresh readback review.

### DSH 0.4.14 · local candidate

- Separate fidelity to user instructions from permission to act. Flag changed conditions and unsupported claims of approval or completion. Pass matching line IDs alongside the existing review input and retain the original text on a discrepancy. Handoff receipts grant no authority.

### DSH 0.4.13 · local candidate

- Separate write authority from task scope when drafting. Classify excluded history access by the clause subject, read restriction and object. Check adjacent live prohibitions individually. Keep double negatives and historical qualifications pending.

### DSH 0.4.12 · local candidate

- Distinguish prohibitions on reading historical material from statements that a prohibition is historical. Preserve independent revocation and conflict checks.

### DSH 0.4.11 · local candidate

- Resolve a supported reasoning level for semantic checks on the current route. Distinguish interrupted responses, output limits and provider failures.
- Recognize a literal unpinned prohibition after an explicit current label on the same line. Verify quoted task and scope against the same live owner message.
- Prefer a standalone layout for new drafts. No package release. Automated results are not human-verified.

### DSH 0.4.10 · local candidate

- Recognize live unpinned prohibitions in the authority section even if the final Chinese full stop is omitted. Preserve stricter checks for pins.
- Distinguish model selection, call, timeout, incomplete response and invalid reference failures without exposing response content.

### DSH 0.4.9 · local candidate

- Review confirmed handoffs using the current DSH model, with only live task user text and the new document as data. Keep the deterministic draft offline.
- Check returned references locally. Combine narrowly eligible missing prohibitions, unrelated paragraphs and existing structural fixes into one guarded edit. Read back and review again or flag for inspection. Automated results are not human-verified.

### DSH 0.4.8 · local candidate

- Check short sequences of drafting asides even when concatenated on one line. Preserve the entire suffix if any part is ambiguous. Accept closed single-line text-only HTML progress grids without rewriting them.

### DSH 0.4.7 · local candidate

- Detect a drafting aside appended directly to the request marker. Preserve ambiguous same-line text and require the marker at the start of a line.

### DSH 0.4.6 · local candidate

- Report the actual pin position after deduplication. Reject excess pins, oversized text and malformed removal indices before changing the list. Preserve historical event replay.

### DSH 0.4.5 · local candidate

- Delimit generated handoffs per request. Check the outline, pinned rows and explicit task bans, leaving ambiguous content pending.
- Permit a single host edit for standalone drafting asides outside the boundary and missing, still applicable owner-pinned prohibitions. Verify the final bytes and report the change or uncertainty. Projection version 12.

### DSH 0.4.4 · local candidate

- Verify the newly created handoff against the native write receipt, the on-disk version, the ten-section outline and pinned text.
- Repair a narrowly recognized trailing drafting slip once through the host edit tool. Read back the result before acknowledging repair. Preserve uncertain output and show a pending receipt.
- Bind the desktop receipt to the original request. Projection version 11.

### DSH 0.4.3 · local candidate

- Display the completed check when the desktop commits its inbox receipt. Green and yellow do not wake the parent model.
- Keep the same verdict when the notice enters model history, reject superseded checks and rebuild projection state at version 10.

### DSH 0.4.2 · local candidate

- Scope dock visibility to each session and handoff prompts to each effective verdict.
- Clear stale confirmations and prevent late or mismatched replies from dismissing new alerts.
- Older global visibility and ambiguous dismissal keys are ignored on upgrade. An existing red verdict may prompt once again.

### DSH 0.4.1 · local candidate

- Adapt root identity and background activation to the DSH 0.2.2 host.
- Check task scope at step admission. Delay fork audits until the compression is in the completed-turn prefix.
- Separate missing evidence from forgotten constraints and check current task bans before accepting a green report.
- Rebuild the session projection at version 9 for the updated assessment rules.

### Local beta candidates · Codex 0.2.0 and DSH 0.4.0

- Native task cards, scoped lookup, compact summaries, recovery after initial assessment and explicit project notes.
- Single-recipient sharing where Codex provides matching identities. DSH rejects non-owner access and stale probe receipts.
- A status panel distinguishes missing evidence from repeated conflicts. A sparse file list alone cannot request handoff.
- [Usage and host boundaries](docs/ctx-guard-beta.md). These versions have no dependency on other memory plugins.

- **Local task cards.** The standalone skill and DSH plugin can compare a
  scoped checklist against structured handoff observations. Each step reports
  its missing prerequisites. Test, acceptance and release receipts are evaluated
  separately. The integration is opt-in and does not send card data to a model.

- **External compression is detected and re-checked.** Proxy-level compressors
  (billion-context and friends) fold history without emitting DSH's
  `compaction/end`, so the post-compaction probe never fired. At each `turn/end`
  the sentinel now compares the measured request size and treats a ≥40% drop of
  a ≥10k-token request as a compression, re-running the check. The cooldown
  suppresses duplicates when a native compaction also fired.
- **billion-context alignment.** Its `compress.maxContextLimit` defaults to
  `"75%"`; docs recommend `pressureThreshold: 0.70` so the behavioral check
  runs before the fold, then again after it. Compression-triggered probes
  (native compaction and compression-drop) bypass the cooldown, because a fold
  rewrites working memory; pressure and step probes keep it.
- **Red verdicts are committed immediately.** `inject()` only lands on the next
  model step, so a manual `/guard check` that ended the turn left the projection
  empty: no red state, no popup, no dock. When the agent is not running, a red
  verdict is now delivered with `followup`, which wakes one step and writes the
  notice immediately. Green/yellow stay zero-cost injections.
- **The red popup survives a hidden dock.** It used to be rendered inside the
  dock component, which returns `null` after the user dismisses the status bar;
  the prompt now renders independently, and only the status bar stays hidden
  until `/guard show`.
- **Pressure and step triggers.** Besides compaction, a background check now
  fires at `pressureThreshold` (70% of the model window by default) or every
  `stepProbeInterval` steps. Explicit profile values take priority. The trigger
  decides when to check and has no effect on the grade.
- **Red shows a yes/no handoff popup.** On 🔴 a small dialog appears above the
  composer ("写交接单" / "稍后"). Confirming calls the plugin's
  `POST /api/dsh-context-guard/handoff` endpoint, so the user types no command;
  the host wakes the model with a framework prompt and the model writes the
  document itself. `/guard handoff` does the same, and `/guard handoff draft`
  keeps the deterministic fallback.
- **Model-authored handoff.** The old flow wrote a sparse file from projection
  state, so the sections came out as "未提供". The instruction now demands the
  full session content (objective/acceptance, state with verified commands and
  results, decisions incl. rejected options, files with reasons, traps and failed
  attempts, 3–5 next steps, constraints), forbids "未提供/待补充" placeholders,
  and supplies the deterministic data (write log, pins, verify commands) as a
  cross-check. A 66-file session that produced an empty handoff now gets one with
  real content.
- **Seven-section handoff framework (fallback).** `buildHandoffMarkdown` emits
  objective/acceptance, current state with verified commands and results,
  decisions (including rejected options), files with reasons, known traps and
  failed attempts, 3–5 next steps, and constraints. The probe's optional machine
  fields (`objective`, `done`, `verified`, `decisions`, `failedAttempts`) feed it;
  the skill's `handoff.py` mirrors the same sections.
- Projection `STATE_VERSION` 5 → 6 so existing sessions re-fold with the richer
  report fields.
- **One-command installers.** `install.sh` (macOS/Linux) and `install.cmd` /
  `install.ps1` (Windows) copy the skill into `~/.claude/skills/ctx-guard`,
  `~/.codex/skills/ctx-guard`, or both. They honour `CLAUDE_SKILLS_DIR` and
  `CODEX_HOME`, skip `__pycache__`, and refuse to overwrite without `--force`.
- **Download docs** for people who do not clone: GitHub ZIP, manual copy, and
  the "no Node / no Python required" note.
- **Critical file-memory tier (recalibration).** Omitting ≥90% of the written
  files with at least 10 files now returns 🔴 instead of 🟡, and a report that
  lists no files when ≥10 were written is also 🔴. Real case: a kimi session
  wrote 64 files, the self-check listed 5 (92% omitted) and still self-reported
  green; obvious degradation was passing as a yellow warning. Few small
  omissions stay notes. Projection `STATE_VERSION` 4 → 5 so existing sessions
  are re-assessed on load. The portable skill's `guard.py` mirrors the tier.

## 0.2.0 — 2026-11-02

### Plugin (`dsh-plugin`)

- **Background self-check.** `/guard check` and the post-compaction probe now run
  in a fork subagent that inherits the conversation's completed turns. The A/B/C
  answer stays in the child session; only the verdict is injected back into the
  parent chat.
- **`/guard check` returns the full status.** Check and status are merged: one
  command shows verdict, advice, report reasons and evidence counts. `/guard
  status` remains as a read-only view that spends no model call.
- **Evidence policy rebalanced.** The model's own verdict is the baseline; only
  hard contradictions (constraint amnesia, majority file omission, missing next
  step) demote it. Bookkeeping noise no longer turns a healthy conversation
  yellow.
- **Dock can be dismissed.** `×` hides the dock completely — no pill, no
  placeholder — while checks keep running in the background; `/guard show`
  restores it via a `dockEpoch` bump.
- **Fixes.** Resolve `subagents` through `ctx.get()` instead of a property
  access that cordis rejects without `inject`; always send `role: 'user'` with a
  stable `id` when injecting messages, so providers stop rejecting requests with
  `messages[n]: missing field role`.
- Projection `STATE_VERSION` 3 → 4 (fold semantics changed).

### Skill (`skill`)

- New portable Agent Skill for Claude Code / Codex and other Agent Skills
  harnesses: `SKILL.md`, `scripts/guard.py`, `scripts/handoff.py`,
  `references/policy.md`, python unit tests.
- Same verdict policy as the plugin; git working tree is the evidence baseline,
  with `--session-files` for harnesses that can list what they wrote.

## 0.1.0 — 2026-11-02

- Initial plugin: periodic three-test self-check after compaction, evidence
  cross-check, `/guard` commands, dock, handoff documents.
