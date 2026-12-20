"""Classify corroborating references without changing the first recall or its verdict."""
import os
from pathlib import Path
import re

import shell_writes

LABELS = {"recalled": "主动回忆", "retained": "上下文保留", "reread": "重新读取恢复", "unverifiable": "不可核验"}
BINDING = ("sessionId", "epoch", "reportDigest", "evidenceRevision")


def summary(result):
    counts = result["recovery"]["counts"]
    return "、".join(f"{label} {counts[key]}" for key, label in LABELS.items())


def initial(result):
    missing = set(result["missingFiles"])
    files = [{"path": path, "layer": "unverifiable" if path in missing else "recalled"}
             for path in result["actualFiles"] or []]
    rules = [{"index": i, "layer": "unverifiable" if pin in result["missingPins"] else "recalled"}
             for i, pin in enumerate(result["pins"])]
    return inventory(files, rules)


def inventory(files, rules):
    return {"files": files, "constraints": rules,
            "counts": {k: sum(row["layer"] == k for row in files) for k in LABELS}}


def attach(row, kind, ref):
    # The first report is immutable. A pre-report reference outranks a later lookup.
    if row["layer"] == "unverifiable" or (row["layer"] == "reread" and kind != "read"):
        row.update(layer="reread" if kind == "read" else "retained", kind=kind, ref=ref)


def reconcile(result, packet):
    """Join independently supplied, scoped references. Never accept a self-reported layer."""
    if not isinstance(packet, dict) or not isinstance(packet.get("events"), list):
        raise ValueError("expected a recovery evidence packet with events")
    for key in BINDING:
        value = result.get(key)
        expected = int if key in ("epoch", "evidenceRevision") else str
        if type(value) is not expected or type(packet.get(key)) is not expected or packet[key] != value:
            raise ValueError(f"recovery evidence does not match {key}")
    old = result["recovery"]
    files = [dict(row) for row in old["files"]]
    rules = [dict(row) for row in old["constraints"]]
    index = {os.path.normcase(row["path"]): row for row in files}
    for event in packet["events"]:
        if not isinstance(event, dict) or event.get("kind") not in ("context", "delivery", "read"):
            raise ValueError("expected context, delivery or read evidence")
        kind, ref = event["kind"], event.get("ref")
        if not isinstance(ref, str) or not re.fullmatch(r"[\w.:-]{1,160}", ref):
            raise ValueError("each source requires a short reference ID")
        if kind == "read" and event.get("success") is not True:
            continue
        paths, texts = event.get("paths", []), event.get("constraints", [])
        for values in (paths, texts):
            if not isinstance(values, list) or not all(isinstance(s, str) for s in values):
                raise ValueError("recovery paths and constraints must be arrays of strings")
        for path in paths:
            if ".." not in Path(path).parts and (row := index.get(os.path.normcase(path))):
                attach(row, kind, ref)
        for row in rules:
            pin = result["pins"][row["index"]]
            if (pin["text"] in texts and type(pin.get("version")) is type(event.get("version"))
                    and pin.get("version") == event.get("version") and pin.get("ruleId") == event.get("ruleId")):
                attach(row, kind, ref)
    return {**result, "recovery": inventory(files, rules)}


def current(state):
    last = state.get("lastAssessment")
    if not last or state.get("pending"):
        return None
    result = last["result"]
    if ("recovery" in result and result.get("epoch") == state["epoch"]
            and result.get("evidenceRevision") == state["revision"]
            and result.get("sessionId") == state["sessionId"]):
        return result
    return None


def update(state, packet):
    result = current(state)
    if not result:
        raise ValueError("no current assessment for this task and ledger")
    updated = reconcile(result, packet)
    state["lastAssessment"]["result"] = updated
    return updated


def observe_diff(state, arguments, response, cwd, tool_id):
    """Only a completed single Git path listing in this exact workspace qualifies."""
    result = current(state)
    if not result or not isinstance(tool_id, str) or not re.fullmatch(r"[\w.:-]{1,160}", tool_id):
        return
    listing = shell_writes.diff_listing(arguments, response, cwd)
    # Git lists paths relative to the repository, not a nested session directory.
    if not listing or state.get("worktree") != state["root"] or listing[0] != state["root"]:
        return
    event = {"kind": "read", "ref": tool_id, "paths": listing[1], "success": True}
    update(state, {**{key: result[key] for key in BINDING}, "events": [event]})
