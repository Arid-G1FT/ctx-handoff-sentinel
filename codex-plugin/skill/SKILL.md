---
name: ctx-guard
description: Show Codex task health, check recall of goals and constraints, audit files independently, or write an approved handoff. Use for guard status, guard show, guard check, compaction reminders, or context health and handoff requests.
allowed-tools: Bash(python3:*), Bash(python:*), Read, Write
---

# Context handoff sentinel

Automatic bookkeeping is optional. Keep the user's task moving with the current permissions. Never request access, escalate, change sandbox settings, or redirect a denied write elsewhere for an automatic check. When a pin is needed use `session_state.py pin --best-effort` with the hook's routing arguments. If storage is known unwritable or a pin fails, keep constraints in context and skip further pins. An older hook may ask to create a report file first. Use the stdin protocol below with this skill's scripts instead.

## Read Codex status or request a check

- `guard`, `guard 状态`, or `guard status` as the whole message requests a brief status. `guard show` expands the details in the current reply. These are read-only queries that skip the recall check, even when a check is pending. `guard show` does not open a persistent panel.
- A leading `/` works if Codex passes the message to the hook. If the host intercepts a slash command, use the plain form or invoke `$ctx-guard status` or `$ctx-guard show`.
- Use the live hook's status if supplied. If it did not respond, use the managed skill's current scripts with the host's session ID (`CODEX_THREAD_ID` or `CODEX_SESSION_ID`), workspace root and state directory. Run `python3 -B "$SKILL_DIR/scripts/session_state.py" show --best-effort --session "$SESSION" --root "$ROOT"` or use `status` for JSON. Include `--state-dir` when the hook provides it. Never guess an ID or search transcripts.
- Show task health, Hook runtime and evidence integrity separately. Label historical checks. Show the last observed version and time, installed version, saved trust record count and whether this query reached the Hook. A CLI check does not prove that automatic collection works. If the running version differs or events are missing, suggest reopening the conversation or using a new one. Do not change trust, edit history or start a new chat.
- `guard check` explicitly requests a recall check. Follow the steps below.
- Report silent shell writes supported only by recent modification times as candidates. Do not count these as confirmed writes or assign them to an agent without independent evidence.

## Record the task before a check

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

1. **Record recall before opening evidence.** From memory, draft the constraints and sources, files changed and why, and the next action and planned verification. If you can recall a line from one of the files, include the file and exact line. Record uncertainty in `unknowns`. Avoid reading or searching the repository, Git state, session evidence, or prior reports before submitting the report. A Codex compaction event triggers an automatic check. Token counts are diagnostic. The result measures consistency with the evidence available to the script.
2. **Keep the report in memory.** Include the exact `sessionId` and integer `epoch` supplied by the hook. For a manual check with a known session ID, use `session_state.py status --best-effort` with the same routing arguments to obtain the epoch. Never guess a session or reconstruct the report from evidence. See the [report example and scoring policy](references/policy.md).
3. **Pass JSON directly to stdin.** Use this skill's absolute path and the hook's workspace and state directory. Omit `--state-dir` if unspecified. When writes are known to be unavailable, replace `--save-report` with `--read-only` before running. Standalone checks omit session routing fields and use `--root` and `--report -`, optionally with independent `--session-files` and `--pins`.

   ```sh
   printf '%s' "$JSON" | python3 -B "$SKILL_DIR/scripts/guard.py" --root "$ROOT" --session "$SESSION" --epoch "$EPOCH" --state-dir "$STATE_DIR" --report - --save-report
   ```

   In PowerShell pipe a literal UTF-8 JSON string to `& "path-to-python.exe" -B ...`. Exit codes are `0` for green, yellow or unassessed, `2` for red, and `1` for an input or runtime error. Correct a format error once from the same recall. If execution or storage is denied, skip retries and continue. Ignore automatic reminders for an epoch already checked without storage. Answer explicit checks with the available verdict and limits. If the check could not run, say there is no new assessment. Never present an older result as this check's outcome.
4. **Report health and file audit separately.** Show matched task facts and constraints. Green only covers the checked facts and never grants permission. Gray means no independent task evidence. Explain the discrepancy for yellow or red. File counts, missing or extra paths, and spot checks never affect health. For an inventory, report `fileListStatus` and whether the last audit is current. A partial ledger leaves the full list unverified. On red, ask whether to write a handoff now unless already requested. Wait for explicit approval. A deferral, decline, or silence leaves it unwritten. Do not invoke the handoff skill before approval or start a new chat on your own.

   ```sh
   python3 -B "$SKILL_DIR/scripts/handoff.py" --root "$ROOT" --report "$REPORT" --assessment "$REPORT.assessment.json" --confirmed
   ```

   Use only the saved pair returned by this check. Pass `--confirmed` only after a direct request or explicit approval to write the handoff. If the pair is unavailable, preserve the verdict and limitations from this turn in the approved handoff using the handoff skill. Never substitute an older report. The default destination is `交接-主执行者-YYYY-MM-DD.md` in the workspace, with a numeric suffix to preserve a different existing handoff. If that write is denied, provide the approved content inline and make clear no file was saved. A request for a handoff does not authorize starting a new chat.
