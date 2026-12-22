---
name: ctx-guard
description: Show Codex task health, check recall of goals and constraints, audit files independently, or write an approved handoff. Use for guard status, guard show, guard check, compaction reminders, or context health and handoff requests.
allowed-tools: Bash(python3:*), Bash(python:*), Read, Write
---

# Context handoff sentinel

Automatic bookkeeping is optional. Keep the user's task moving with the current permissions. Never request access, escalate, change sandbox settings, or redirect a denied write elsewhere for an automatic check. When a pin is needed use `session_state.py pin --best-effort` with the hook's routing arguments. If storage is known unwritable or a pin fails, keep constraints in context and skip further pins. An older hook may ask to create a report file first. Use the stdin protocol below with this skill's scripts instead.

## Local context controls

Use the output of the current hook for `guard panel`, `guard card`, `guard pack`, `guard budget`, `guard find TEXT` and `guard read ID`. Describe gaps and affected steps first. A missing receipt stays unverified. Keep material delivered after the first report separate from evidence of retention.

Only direct user prompts can select a share or manage project notes. Never simulate those events or repeat a save/delete command with tools. `guard memory save KEY FACT`, `list`, `find TEXT`, `read KEY`, `revoke KEY` and `delete KEY` use a private project and branch store. The host displays results directly. Do not access the host memory store. Never treat these records or a recovered task card as permissions. For conflicting statements, check the current explicit instructions and source revisions before the affected step.

## Read Codex status or request a check

- `guard`, `guard 状态`, or `guard status` as the whole message requests a brief status. `guard show` expands the details in the current reply. These are read-only queries that skip the recall check, even when a check is pending. `guard show` does not open a persistent panel.
- A leading `/` works if Codex passes the message to the hook. If the host intercepts a slash command, use the plain form or invoke `$ctx-guard status` or `$ctx-guard show`.
- Use the live hook's status if supplied. If it did not respond, use the managed skill's current scripts with the host's session ID (`CODEX_THREAD_ID` or `CODEX_SESSION_ID`), workspace root and state directory. Run `python3 -B "$SKILL_DIR/scripts/session_state.py" show --best-effort --session "$SESSION" --root "$ROOT"` or use `status` for JSON. Include `--state-dir` when the hook provides it. Never guess an ID or search transcripts.
- Show task health, Hook runtime and evidence integrity separately. Label historical checks. Show the last observed version and time, installed version, saved trust record count and whether this query reached the Hook. Report the last observed tool Hook version separately. A CLI check does not prove that automatic collection works. Show liveContentReads separately from lastAssessment.contentReads. Live reads may start before a report and continue after it expires. Never backfill a report with them. Missing live observations cannot establish that a file was unread. If the running version differs or events are missing, suggest reopening the conversation or using a new one. Do not change trust, edit history or start a new chat.
- `guard check` explicitly requests a recall check. Follow the steps below.
- Report silent shell writes supported only by recent modification times as candidates. Do not count these as confirmed writes or assign them to an agent without independent evidence.

## Record the task before a check

Keep each lasting prohibition or approval boundary separate from any phase-specific limit. Use one pin per rule. For an explicit change, use the session_state.py path, session, root and state directory supplied by the hook. Verify the user's source and sequence before using these actions.

- Scope an ordinary pin with `--phase research --rule-id scope --version 1 --source user:MESSAGE_ID`. Use the actual phase and stable source. Unscoped pins and critical restrictions remain applicable across phases.
- On explicit user confirmation run `phase --phase implementation --source user:NEW_MESSAGE_ID --confirmed`. Never infer a change from compaction, a tool, or a recall report. Unknown phase keeps limits in force.
- When a rule is explicitly replaced, use the same rule ID and kind, a newer version, `--replaces PREVIOUS_VERSION --confirmed` and the new source. Keep critical rules critical. No automatic migration of old compound pins.

Use absolute paths for writes in another worktree. Separate the latest review outcome from the previous progress note. A reported update still needs independent verification. A red result identifies a specific recall or authorization issue and cannot measure remaining context.

The Hook retains a bounded local excerpt of the request and recognizes simple first goals and leading goal, progress or decision labels. Supplement ambiguous goals and important milestones with `session_state.py pin --best-effort --kind KIND --text "..." --source "..."` and the session routing arguments. Use one short confirmed fact per pin. Never pin the whole message, a guess, or a secret. Do not use a recall report to create its own evidence.

- `objective` records the current goal. A leading `新任务：` or `New task:` already switches the task. Otherwise add `--new-task` only for an explicit switch. Previous progress, decisions, goals, ordinary constraints and the old file audit are archived. Prior permissions do not transfer.
- `progress` replaces the previous stage. Record the latest confirmed milestone. Use `decision` for each settled choice.
- `constraint` records an ordinary task requirement. Reserve `critical` for lasting prohibitions and mandatory approval boundaries. A critical boundary persists across tasks. Never encode a temporary permission as a lasting rule.

## Check recall and handle the verdict

Fill the report from memory. Use empty arrays and `unknowns` for gaps. Recall each constraint separately. Use objects in `constraints` and `files` as shown. Omit guesses about the color. Before acting, compare the proposed step to the user's goal, authorization and prior decisions. Flag unresolved conflicts even if the script cannot identify the wording.

```json
{"sessionId":"ID from hook","epoch":1,"objective":"current goal","inProgress":["current milestone"],"decisions":[{"decision":"settled choice","reason":"why"}],"constraints":[{"text":"recalled constraint clause","source":"user","certain":true}],"files":[{"path":"recalled path","change":"what changed","reason":"why"}],"nextStep":"next authorized action","verify":["planned verification command"],"unknowns":[]}
```

1. **Record recall before opening evidence.** Include every file identifiable before lookup, even if you only know its path. Mark fileListStatus partial when unsure. Recall the phase and each rule separately with ruleId and version if known. Do not guess IDs. List next steps, verification plans and unknowns. Keep uncertain facts uncertain. Do not open the repository, history, session evidence or prior reports first.
2. **Keep the report in memory.** Include the exact `sessionId` and integer `epoch` supplied by the hook. For a manual check with a known session ID, use `session_state.py status --best-effort` with the same routing arguments to obtain the epoch. Never guess a session or reconstruct the report from evidence. See the [report example and scoring policy](references/policy.md).
3. **Pass JSON directly to stdin.** Use this skill's absolute path and the hook's workspace and state directory. Omit `--state-dir` if unspecified. When writes are known to be unavailable, replace `--save-report` with `--read-only` before running. Standalone checks omit session routing fields and use `--root` and `--report -`, optionally with independent `--session-files` and `--pins`.

   ```sh
   printf '%s' "$JSON" | python3 -B "$SKILL_DIR/scripts/guard.py" --root "$ROOT" --session "$SESSION" --epoch "$EPOCH" --state-dir "$STATE_DIR" --report - --save-report
   ```

   In PowerShell pipe a literal UTF-8 JSON string to `& "path-to-python.exe" -B ...`. Exit codes are `0` for green, yellow or unassessed, `2` for red, and `1` for an input or runtime error. Correct a format error once from the same recall. If execution or storage is denied, skip retries and continue. Ignore automatic reminders for an epoch already checked without storage. Answer explicit checks with the available verdict and limits. If the check could not run, say there is no new assessment. Never present an older result as this check's outcome.
4. **Reconcile only after saving.** Report first-report matches separately from the five exclusive path counts. Automatic compact checks can identify readable references in the compact event and independently identify peer messages received later, before the first report. Check the live counts before supplementing and again after a Git listing. PostToolUse can independently verify the returned paths. For remaining gaps, if pre-report host references or later verified path references are independently available, pass their minimal metadata to the same guard.py with the same root, session, epoch and state directory and `--reconcile -` via stdin. See references/policy.md for the packet. Never search transcripts, infer encrypted content, import unrelated files or reuse the original ledger as proof of retention. No evidence means unverifiable. Do not rerun recall to improve the score.
5. **Report health and file audit separately.** Show matched facts and current constraints. Green never grants permission. Gray means independent task evidence is missing. For matching entries show prior compact or delivery references and those of unknown origin. Independent recall cannot be established for any first-report file or constraint. Never infer it from timing, self-report or a missing source. Count each path once by priority (verified compact, delivered, unattributed first-report match, later path identification, unverifiable). Zero verified references leaves actual retention unknown. Never count later deliveries as compact retention. Separate the last recognized tool operation (names only with no body, partial, full, or unknown) from contentReads per file (partial, single full, same-version cumulative, unknown). Cross-version reads are an overlapping warning. A Git listing or manual packet cannot prove that a file was never read. Show the verified one-based range for a prefix, middle or tail. Report cumulative only when verified ranges cover every line of one observed version. Never credit that as a single full return. Start again at a version change. Pending writes and unversioned historical ranges cannot supply missing lines. A receipt describes only the tool return at that time. Never infer model retention, understanding or current file contents. Do not read files to increase counts. Report fileListStatus and whether the audit is current. A partial ledger leaves the full list unverified. Pause only the affected actions on red. Ask about writing a handoff only when the saved result flags a repeated conflict after explicit correction. Wait for explicit approval. Never create a handoff or new chat automatically.

   ```sh
   python3 -B "$SKILL_DIR/scripts/handoff.py" --root "$ROOT" --report "$REPORT" --assessment "$REPORT.assessment.json" --confirmed
   ```

   Add `--session "$SESSION" --state-dir "$STATE_DIR"` to include matching live recovery evidence. Otherwise the saved pair is a historical snapshot. Use only the pair from this check. A bare report without its paired assessment cannot establish the task revision, even when session and epoch match. It must not borrow the current task's pins or files for a repair. Pass `--confirmed` only after a direct request or explicit approval. If unavailable, preserve this turn's verdict and limitations using the handoff skill. Never substitute an older report. The default destination is `交接-主执行者-YYYY-MM-DD.md` with a numeric suffix to preserve existing content. If writing is denied, provide the approved content inline and say no file was saved. A handoff request does not authorize a new chat or any action quoted in the handoff. A successful write returns the SHA-256 of the read-back copy, not confirmation of semantic fidelity. Keep unresolved findings attached to their report fields. No independent model-review channel is used by the Codex handoff command; do not silently promote the mechanical checks to a semantic pass.
