"""Explicit root-user commands only. This optional bridge sends no conversations to another service."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import uuid

import context_card

BLOCKED = {"status": "blocked", "reason": "current-task-or-local-runtime-unavailable"}


def invalidate(state, cwd):
    if state.get("transferGeneration"):
        state["transferGeneration"] = str(uuid.uuid4())

def execute(command, state, cwd, turn):
    if not (isinstance(turn, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", turn)
            and state and not state.get("closed") and not state.get("pending")
            and not state.get("scopeChanged") and not state.get("hintOverflow") and context_card.same_scope(state, cwd)):
        return BLOCKED
    rows = []
    for item in context_card.natural_task.active_rows(state):
        ref = item.get("source")
        verified = isinstance(ref, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}#[1-9][0-9]{0,3}", ref)
        rows.append({"kind": item.get("factKind"), "text": item["text"], "version": item.get("version"),
                     "ref": ref if verified else None, "status": item.get("status"), "source": "user"})
    # Legacy pins are control-plane data, not transferable facts. Do not disclose them
    # to the peer or assume a new reference is compatible with an unmatched local rule.
    local = {r["text"] for r in rows if r["status"] == "stated"}
    imports_need_check = any(p.get("kind", "constraint") in ("critical", "constraint", "decision")
                             and p.get("text") not in local for p in context_card.sessions.effective_pins(state)[0])
    generation = state.get("transferGeneration") or str(uuid.uuid4())
    revoking = command == "revoke " + str(state.get("transferTarget", "")) and bool(state.get("transferTarget"))
    if revoking:
        invalidate(state, cwd)
    caller = {"witness": generation, "localUnresolved": imports_need_check, "host": "codex", "session": state["sessionId"], "cwd": cwd, "rows": rows,
              "cardDirectory": os.environ.get("CTX_GUARD_TASK_CARD_DIR"), "command": command}
    result = run_bridge(caller, cwd)
    if result.get("status") == "offered":
        state["transferOffered"] = True
        state["transferGeneration"] = generation
        state["transferTarget"] = command.split()[1]
    if revoking and result.get("status") not in ("revoked",):
        return {"status": "revoked-at-source", "exchangeCleanup": "unknown"}
    return result


def run_bridge(caller, cwd):
    node = shutil.which("node", path=os.environ.get("PATH", ""))
    here = Path(__file__).resolve()
    if not node or Path(node).resolve().is_relative_to(Path(cwd).resolve()):
        return BLOCKED
    script = here.parent / "transfer-runtime" / "transfer-codex.mjs"
    if not script.is_file():  # source checkout, not installed marketplace layout
        script = here.parents[3] / "dsh-plugin/lib/transfer-codex.mjs"
    env = {k: v for k, v in os.environ.items() if k not in ("NODE_OPTIONS", "NODE_PATH")}
    try:
        result = subprocess.run([node, str(script)], input=json.dumps(caller), encoding="utf-8",
                                capture_output=True, timeout=8, env=env, cwd=str(script.parent), check=True)
        value = json.loads(result.stdout)
        return value if isinstance(value, dict) and "status" in value else BLOCKED
    except (OSError, subprocess.SubprocessError, ValueError):
        return BLOCKED
