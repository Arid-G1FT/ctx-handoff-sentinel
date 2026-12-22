# Cross-host references, not a new work order (P3)

When continuing **one task in the same local Git worktree and checked-out branch**, an owner can send selected Guard facts from Codex to DeepSeek Harness or the reverse. Nothing is sent over a network, no model is called by the transfer, and no other host is searched. Each must already have the same explicitly stated objective on its own current root-session card. The literal objective must match after whitespace normalization: don't guess a task match. Worktrees, detached HEADs, missing sources and subagents are not interchangeable.

### One handoff

Use `guard transfer …` in Codex or `/guard transfer …` in DSH. An address is scoped to this recipient's task instance, not just its model or project name.

1. In the recipient, use `transfer here` after the full `guard` prefix to get its **receiving address**. No facts have been transferred.
2. In the original conversation, `transfer list` shows eligible current, source-bound P1 entries. Choose just the short keys wanted; run `transfer offer <address> <key> [<key> ...]`. The text itself need not be pasted. Only one destination per sending session is live at a time, at most eight items.
3. In the recipient run `transfer preview`. Check the original words, references, versions and originating host. `transfer accept <receipt-from-preview>` accepts only this version. `transfer read` reads the **same** accepted bundle. Preview cannot accept it. Replays do not generate a new decision.
4. Either party can use `transfer revoke <address>`. The local bundle drops the selected text and refuses further reads. A revoked receiving address is retired; start a fresh scoped recipient to pair again. Revocation cannot erase words already displayed, provider context, or separate host logs. Normal changes in an observed source owner turn invalidate the outstanding snapshot; explicitly re-offer and preview a fresh version. No background access to a disconnected host is claimed.

On Codex an accepted reference is returned by its `UserPromptSubmit` hook. On DSH the command shows the accepted rows and they can be supplied on the next explicit “continue” turn only after checking task, host, latest receipt and scope again; no model turn is scheduled. A model's use, memory or obedience is **unknown**. No old tool grants, ordinary authorizations, execution status, receipts as proof, private notes, whole chats or source files are imported. New local facts are never overwritten. Pending work and acceptance criteria are sourced user statements, not completed work.

### Original receipts and unknowns

The optional existing [task-card format](../skill/references/task-card.md) may contribute an **opaque receipt pointer only**: a card owner has marked the evidence item `shared: true`, the independent current scope/target and receipt match, current workspace and branch match, and the card's goal matches the P1 objective. In Codex use a deliberately configured `CTX_GUARD_TASK_CARD_DIR`; DSH uses its pre-existing `taskCardDir`. No automatic read of either host's private memory store. Missing, stale or non-shareable evidence never appears as a PASS. The recipient must independently recheck any evidence; even a valid exported pointer is marked `must-recheck-original-receipt`. V1 does not move underlying artifacts or even a claimed pass/fail result.

### Boundary

- Local private exchange by default under the OS user's home; `CTX_GUARD_TRANSFER_DIR` can select a protected local directory with an existing parent, outside any Git repository. Do not place it on a share, in a synced folder or under anyone else's write access. On Windows protect the directory with the user's ACLs; as with the existing private card reader, the plugin does **not** independently attest those ACLs. Same-account untrusted processes are outside this trust model. A receipt key is a version selector, not proof of anyone's identity.
- Codex's optional bridge requires a trusted Node runtime on PATH. It does not install one or change host settings. Core hooks remain available without it. The release builder includes the same JS implementation used by DSH, without publishing local data.
- Missing scope, incompatible format, absent consent, conflicting local facts, source/target changes, unsafe paths or a busy exchange stop transfer, not the underlying task. V1 intentionally refuses ambiguous comparisons. It cannot detect changes that a source host never delivered to Guard. There is no hosted service, database migration, signature infrastructure or automatic permission grant.
- For reproducible synthetic checks: `node --test dsh-plugin/test/transfer.test.mjs`. Optional installed headless run: `python -B tests/compat/transfer_native.py --dsh <installed-dsh-cli>`. The latter uses both real plugin entry points, an isolated profile, and a deterministic in-process stream; no paid provider, desktop GUI or production account is tested.
