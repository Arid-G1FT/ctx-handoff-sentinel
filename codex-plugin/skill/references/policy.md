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

More severe findings take precedence. The report's own color has no effect. A red result requires a handoff question. It never creates a document automatically.

The session or an independent `--pins` JSON array supplies the evidence. Each item is a string or an object with `kind`, `text` and optional `source`. Ordinary constraints may omit `kind`. A later task can archive ordinary pins. Use `critical` only for lasting prohibitions and mandatory approval rules. `objective` matches the current goal, `progress` matches a current `inProgress` entry, and `decision` matches a non-rejected decision. Missing facts are reported separately from missing constraints.

Text comparison normalizes Unicode, case, whitespace and terminal periods. Only a limited set of prohibition forms and data-transfer synonyms are equivalent. An explicitly uncertain match requires review. A missing critical boundary or a completely omitted prohibition can turn red. Read-only restrictions, direct prohibited actions and approval prerequisites are checked against simple affirmative clauses. The script cannot prove intent or approval from free text. Independently check the user’s actual authorization and outstanding conflicts before acting.

The checker accepts a complete constraint sentence in a longer entry. A partial phrase or a comma-separated fragment cannot establish a match. An update from an active review to a reported outcome on the same PR and commit is marked for verification. It does not change stored facts or grant approval.

Verification resolves executable entries and simple direct Python, Node and PowerShell script paths without launching any reported command. Known read-only cmdlets such as Get-Content require an available PowerShell executable. Shell expressions, module names, arguments and outcomes still need separate verification.

## Independent file audit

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

Show the red verdict and ask whether to write the handoff now. Use `handoff.py --confirmed` after the user explicitly requests or approves the handoff.
