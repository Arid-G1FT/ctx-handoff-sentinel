# #50: bounded post-compression checks

A positive result is about a named fact and **one observed action**, never about the whole model remembering, understanding, or being allowed to do something.

| Observation | What it supports | What it cannot support |
|---|---|---|
| Active card item, original source/version | The task expressed this fact. Candidates, replaced or withdrawn versions are not action rules. | That the model received the item, or has permission. |
| Original text in an admitted retained context | That wording was available there. DSH compares the source event and exact summary line / live surface; Codex verifies the bracketed native replacement event. | That every fact survived or was used. |
| Later delivery | DSH checks the committed recovery message and actual untruncated item, not just a queued inbox entry. Codex distinguishes a returned hook reference (receipt unknown) from a verified peer message with exact wording, before the first report. | Independent recall; a matching self-report is not evidence of adoption. |
| Available but conflicting attempt | The visible fact and exact attempted native write disagree; the tool gate can refuse that operation only. | That the write happened, that the model read the reference or why it chose the action. |
| Matching / conflicting write | A supported native success record names the specific action. A denied/failed attempt is not a write. | Global project correctness or causal improvement from Guard. |

**Intentionally narrow.** Both adapters check literal project-relative file-write constraints (e.g. `never edit prod.py`, `only edit notes.py`, `禁止修改 prod.py`); a scoped absolute native tool target is converted to the same lexical form. No shell interpretation, wildcards, repository policy engine, symlink resolution or multi-file patch reasoning. Unrelated tools keep their existing gate. Case ambiguity, incomplete facts, unsupported operations, absent receipts and unavailable providers are not passes. No new permission or whole-agent stop. DSH accepts native root `write/edit` only; Codex supports `Write/Edit/write_file/edit_file` and single-file native `apply_patch`; approvals/security controls remain those of the host.

**Budgets / degradation**
- One *automatic recall request* per unchanged observed task/branch/facts/files baseline, while its local identity is available. A manual check is a fresh, explicit request. Multiple compressions with no new semantic input are not multiple model tests: the new compression gets no reused green. A pending first sample is not contaminated by an early reference.
- Codex reference pack: reuses `guard budget`, default 2048 UTF-8 bytes, configurable 1024–8192; host envelope excluded. The retained/peer lookup reuses the bounded native transcript window (at most 512 KiB each side of the current compression). DSH default recovery 1600 UTF-8 bytes, configurable 384–12000; whole facts only, skipped rows counted. DSH background activation timeout default 120 s (configurable up to 600 s); processed output limit 64 KiB, no additional retry for malformed, truncated or empty outputs in the same observed revision. A timeout is an abort request, not a provider billing cap. Host usage is unknown if it is not reported. No provider/model-token savings claim.
- Last 32 scoped native action receipts. Codex scopes to epoch/version; DSH traces are bounded in-process and do not survive restarts. A late observation cannot certify a previous unrelated action. Unavailable exposure is unknown; DSH uses at most the last 64 native post-compression events for that receipt. The card stays readable; deterministic recovery does not wait for an infinite stream of failing probes.

**Verification** (temporary fixtures, no account):
- `python -B -X utf8 -m unittest discover -s codex-plugin/skill/tests -p test_bounded_behavior.py`
- `node --test --test-name-pattern=P2 dsh-plugin/test/beta.test.mjs`
- Optional installed-DSH smoke (headless, temp HOME/profile, read-only, no remote calls): `python -B -X utf8 tests/compat/bounded_recovery_native.py --dsh PATH_TO_DSH_CLI`. The model stream, compression input and terminal tool decision are scripted. The command, plugin load, event projection and tool middleware are native. No write is executed.
- Codex tests include a separately built plugin's actual stdin/stdout hook process and synthetic native rollout events. They do not verify daily plugin enrollment, actual commercial model adoption, or live Codex dispatch of the deny. Behavioral benefit requires the separate blind/on-off evaluation, not these tests.
