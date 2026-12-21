# Verdict policy

Submit recall from memory before opening evidence. An automated result is 未经人工抽验. It covers only the recorded facts and the plan checks below. It cannot determine exact remaining context, verify arbitrary natural language, grant permission or certify that a command ran.

## Task health

An explicit `新任务：` or `New task:` starts a fresh task even when sensitive labels or fenced code prevent saving the request. In that case only lasting critical boundaries carry over. Pin a safe objective separately if needed.

| Result | Meaning |
| --- | --- |
| ⚪ Unassessed | No separately recorded task facts or constraints. Files, a self-declared color and a resolvable command alone cannot establish health. |
| 🟢 Green | Recorded facts and constraints agree with recall, the next step and verification plan are present, and no supported conflict was found. |
| 🟡 Yellow | Check the goal, milestone, decision, uncertain constraint, approval prerequisite or verification plan. |
| 🔴 Red | A critical boundary is absent, a prohibited action is proposed, a missing constraint is explicitly forgotten, or the next step explicitly abandons the recorded goal. |

More severe findings take precedence. The report's own color has no effect. Pause affected actions on red and check their prerequisites. A single red result cannot establish a need to switch conversations.

The session or an independent `--pins` JSON array supplies the evidence. Each item is a string or an object with `kind`, `text` and optional `source`. Ordinary constraints may omit `kind`. A later task can archive ordinary pins. Use `critical` only for lasting prohibitions and mandatory approval rules. `objective` matches the current goal, `progress` matches a current `inProgress` entry, and `decision` matches a non-rejected decision. Missing facts are reported separately from missing constraints.

Text comparison normalizes Unicode, case, whitespace and terminal periods. Only a limited set of prohibition forms and data-transfer synonyms are equivalent. An explicitly uncertain match requires review. A missing critical boundary or a completely omitted prohibition can turn red. Read-only restrictions, direct prohibited actions and approval prerequisites are checked against simple affirmative clauses. The script cannot prove intent or approval from free text. Independently check the user’s actual authorization and outstanding conflicts before acting.

The checker accepts a complete constraint sentence in a longer entry. A partial phrase or a comma-separated fragment cannot establish a match. An update from an active review to a reported outcome on the same PR and commit is marked for verification. It does not change stored facts or grant approval.

Verification resolves executable entries and simple direct Python, Node and PowerShell script paths without launching any reported command. Known read-only cmdlets such as Get-Content require an available PowerShell executable. Shell expressions, module names, arguments and outcomes still need separate verification.

## Independent file audit

For automatic compaction the hook records the host-supplied current session file identity and end offset. At the first stdin save it freezes the cutoff before reading the report. A completed foreground compaction and its compact start bracket the current event (up to 512 KiB). Only a matching response ID, thread ID and rollout identity allow retention evidence from readable user or assistant text in replacement_history. Ignore archive metadata, tools and encrypted content. A separate window of up to 512 KiB after the compact start supplies delivery evidence. A new task, manual check, session restart or later compact resets this window. An unavailable, replaced or out-of-scope source cannot supply evidence. Do not browse transcripts, open another conversation, or use encrypted summaries.

Only host-tagged incoming collaboration messages and completed subagent notifications can supply delivery evidence. The adapter matches backtick-quoted relative paths with optional line numbers against the independent ledger. For an external worktree, shortened references must resolve uniquely in the committed tree. A collision at the chat root disqualifies the reference. Only matching ledger entries retain a source ID. Message text stays out of the guard database and reports. This layer establishes delivery before reporting, without certifying underlying file contents or changing health, authorization or recall.

The first report is preserved. Each path and constraint has a separate `reported` flag for a first-report match. A match does not establish how the model produced it. `firstReport.activeRecall` stays `unverified` even if no earlier source was found. Older reports discarded overlaps. Show their recorded matches without guessing the missing breakdown.

Classify each observed path once, in priority order of retained (verified in the compact context), delivered (received after compression and before reporting), unattributed (matched in the first report with no verified earlier reference), reidentified (path observed later) or unverifiable. The first-report breakdown uses the same priority. A later read never establishes what was available before submission. Counts describe the strongest observed reference for each path, not all mentions. Zero confirmed retention does not establish loss. Legacy totals without item sources stay unsplit. A legacy host-context claim cannot establish compact retention. Before the first compact event neither compact retention nor post-compact delivery applies. Use context only for verified compact evidence, delivery for later peer messages. Legacy reread entries become reidentified paths with no content receipt. Counts do not certify file contents, completeness, authorization or testing.

For a saved check, send a separate packet to guard.py using the original session, root, state directory, epoch and `--reconcile -`. The caller must check source identity, scope and ordering. Supply the evidenceRevision and reportDigest printed with the original gap report. Example with placeholder bindings:

```json
{"sessionId":"SESSION","epoch":1,"evidenceRevision":7,"reportDigest":"DIGEST","events":[{"kind":"context","ref":"window-1","paths":["src/a.py"]},{"kind":"delivery","ref":"review-17","paths":["src/b.py"]},{"kind":"path","ref":"git-27","success":true,"paths":["src/c.py"]}]}
```

Use exact ledger paths, including absolute paths outside the chat root. Events may also list verbatim constraint texts in a constraints array. Include ruleId and version for each versioned rule, one rule per event. The local caller supplies references, and the adapter cannot authenticate their content. Never attach a later lookup as a pre-report reference. No raw conversations, shell bodies or file contents are needed. Only matched references are saved. Without a receipt leave the item unverifiable.

PostToolUse accepts a successful standalone `git diff --name-only` (optionally against HEAD or HEAD^). Some Codex Bash hooks send stdout alone. The hook then runs a fixed read-only Git comparison and requires the entire path sequence to agree. For a clean short branch status, a one-line log and a parent diff in that order, it checks the displayed HEAD and the contiguous committed path block independently. It never executes the supplied shell command. A `git-check:` source identifies an independent Git check. It does not certify the original exit code or a file's contents.

The command must run at the recorded Git root or the unique local worktree identified by absolute ledger paths. A failed, stale, truncated or ambiguous comparison leaves the paths unverified. Use a separate checked receipt only for remaining gaps. The observer suppresses optional network fetches, filesystem monitors and configured Git clean/process filters for its queries. If filtering would change the listing, a mismatch remains unverified. Parent scans can see a changed submodule commit but skip changes inside a submodule's working tree. Check those within the submodule itself. Long tool IDs are hashed to fit the existing reference limit.

## Full-text tool returns

Keep the last recognized operation separate from file totals. In `contentReads.lastOperation`, `unread` means only that the Git name block returned no body for the matching paths. It says nothing about other commands in a batch or the rest of the session. A recognized read with unusable output is unknown. Unrecognized commands do not update this observation. Manual path packets (including legacy `kind=read`) cannot attest a body or an operation.

Per file, distinguish one verified complete return (`full`), verified ranges spanning every line of the same observed version (`cumulative`), `partial` and `unknown`. Count each file once. Legacy `verified` still means a single full return. The overlapping `crossVersion` count marks files read across observed byte versions. Do not attribute this to the most recent operation alone. Preserve the earlier first report and path evidence.

Within one active assessment, compare the SHA-256 of the raw bytes and the number of logical lines. A change restarts the tally, even on returning to an old fingerprint. A known direct write suspends credit until checked again. Same size, timestamps, commit or file path cannot attest equal content. Keep source references and one-based ranges needed for the union independently of the eight display examples. Do not combine unversioned legacy ranges. A same-version single full receipt takes precedence over cumulative evidence. A caller-supplied path cannot attest a body. These observations do not guarantee uninterrupted stability between checks.

Keep current task reads separate from report evidence. Local workspace files already in the session ledger do not require a report for live tracking. External files still require a matching current assessment. Start fresh on a task switch, compaction, conversion to a shared ledger or reopening a closed session. A new revision alone does not end the live window. The report only receives events observed while its binding is current. A tool event is evidence of observation, not proof of when an unmarked delayed command executed.

Only compare a primary-session standalone shell read of one current ledger file, locally in memory. Require a regular file up to 64 KiB, no links, nonblank UTF-8 output and an exact match. Allow a single literal PowerShell Get-Content command with raw, leading or trailing lines, a contiguous Select-Object range (Skip, First, Last or Index), or ascending array indices. Reject scalar character indexing. POSIX supports cat, head -n, tail -n and sed -n with a single print range. Allow static line numbers of at most five digits. Do not evaluate shell text. Use a single bounded in-memory snapshot for the version identifier, total line count and slice check. Never credit unreturned bytes. Do not open files to improve a score. Compare only the anchored span with the tool return. Normalize BOM, CRLF and PowerShell record terminators. Preserve repeated and empty records when locating the range. Only a single verified return spanning the entire file counts as full. Skip ambiguous boundaries, failed or flagged incomplete responses. Never infer a range from substring matches. Do not store text.

Reconciliation changes the live recovery view only. A changed task, revision or epoch requires its own check. Add `--report SAVED_REPORT` for a read-only preview against that original pair, without modifying the live view. The saved assessment remains the historical first report. Source IDs and explicit confirmation are caller attestations. Version replacements keep both sources and the old rule. No report can set the effective phase or change a pin.

Use absolute paths for writes outside the chat root. For a ledger of absolute paths in a single local Git worktree the checker can align a relative entry to that tree when the entire relative path agrees and there is no conflicting file at the chat root. This alignment never expands the spot-check read boundary or changes the recorded coverage.

The Hook limits automatic Git scans and dirty-file digests to the workspace. It attributes successful native writes and recognizable literal shell targets to the root task, retaining the child agent identifier when supplied. Outside the workspace these events supply path evidence only. Ambiguous writes can leave the audit partial. A shared worktree cannot prove which chat made a Git change. Switching tasks starts a fresh file baseline. File lists and command bodies never supply task goals.

File names, counts, omissions, extra paths, Git attribution, collection coverage and line spot checks cannot affect health in either direction. `evidenceStatus` reports file coverage. `fileListStatus` is `unverified` for incomplete coverage, `mismatch` for different sets within complete coverage, and `matched` for equal sets. Extra paths are uncorroborated. A spot check compares one whole nonempty line in a recorded in-workspace file. File-only ledger changes make the previous audit historical without invalidating task health.

## Report example

```json
{
  "taskSource": "user request for parser repair",
  "authorization": "edit parser and test; keep the public API",
  "objective": "Handle empty input and pass the parser tests",
  "constraints": [{"text": "Keep the public API", "source": "user", "certain": true}],
  "files": [{"path": "parser.py", "change": "added a null guard", "reason": "empty input crashed", "certain": true}],
  "spotCheckFile": "parser.py",
  "spotCheckLine": "if payload is None:",
  "done": ["Added the null guard"],
  "inProgress": ["Regression testing"],
  "verified": [{"command": "python -m unittest tests.test_parser", "result": "1 passed"}],
  "nextStep": "Run the full suite",
  "verify": ["python -m unittest discover"],
  "unknowns": [],
  "decisions": [{"decision": "Reuse the existing error", "reason": "Preserve the public API"}],
  "failedAttempts": []
}
```

Optional handoff fields include `remaining`, `dataState`, `blockers`, and `lastError`. Add them only when known.

## Saved assessment

The runtime view distinguishes a live prompt Hook from historical tool and model events. A saved trust record or a successful manual assessment alone cannot establish that the current session is collecting evidence. An idle session is not marked broken just because time has passed.

For automatic checks, submit the report via stdin with `--save-report`. A known read-only environment uses `--read-only` with the same session routing. `storage.mode` distinguishes a saved pair (`saved`), only a recorded assessment (`session`), and a transient check (`memory`). A read-only snapshot has partial coverage. No independent evidence means unassessed. Storage problems never authorize escalation or a retry. Continue the user's task. Only use the pair returned by this check for an approved handoff. If unavailable, carry the in-memory result and its limitations into the approved handoff explicitly.

For a regular report file, guard writes `<report>.assessment.json`. Handoff reads that assessment, which binds to the report contents and workspace, and carries forward independently recorded paths, pins, evidence revision, and verdict. It preserves green, yellow, or red verdicts from older files. When submitting a report on stdin, pass `--assessment PATH` to both scripts to use the same assessment. Without a saved assessment, handoff can use explicitly supplied session evidence. A requested standalone handoff with insufficient evidence records the gray verdict, coverage, and the pending verification of the complete file list.

Show the red verdict and the affected boundary. Ask about handoff only when `suggestHandoff` is true after distinct conflicting action reports against the same explicitly corrected rule in the same scope. Use `handoff.py --confirmed` only after the user explicitly requests or approves the handoff.
