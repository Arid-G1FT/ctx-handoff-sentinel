"""Classify corroborating references without changing the first recall or its verdict."""
import codecs
import hashlib
import os
from pathlib import Path
import re

import shell_writes

LABELS = {"unattributed": "首报来源未明", "retained": "已证实压缩保留", "delivered": "压缩后送达",
          "reread": "重新读取恢复", "unverifiable": "不可核验"}
PRIORITY = ("retained", "delivered", "unattributed", "reread", "unverifiable")
SOURCES = {"context": "retained", "delivery": "delivered", "read": "reread"}
BINDING = ("sessionId", "epoch", "reportDigest", "evidenceRevision")


def split_history(result):
    """Project pre-split rows without rewriting saved reports or inferring missing sources."""
    old = result.get("recovery")
    if not old or "recalled" not in old.get("counts", {}):
        return result
    mixed = "delivered" not in old["counts"]
    if "files" not in old or len(old["files"]) != sum(old["counts"].values()):
        counts = dict(old["counts"])
        if mixed and "retained" in counts:
            counts["legacyMixed"] = counts.pop("retained")
        counts["legacyReported"] = counts.pop("recalled")
        first = dict(matched=counts["legacyReported"], activeRecall="unverified", legacy=True)
        return {**result, "recovery": {"counts": counts, "firstReport": first}}

    def convert(row):
        if row["layer"] == "recalled":
            return {**row, "reported": True, "layer": "unattributed"}
        row = {**row, "reported": False}
        if not mixed or row["layer"] != "retained":
            return row
        # Legacy context meant any visible reference, without a compact event binding.
        if (result.get("epoch") and row.get("kind") == "delivery"
                and isinstance(row.get("ref"), str) and re.fullmatch(r"[\w.:-]{1,160}", row["ref"])):
            return {**row, "layer": "delivered"}
        return {**row, "layer": "unverifiable"}

    return {**result, "recovery": inventory([convert(row) for row in old["files"]],
                                            [convert(row) for row in old.get("constraints", [])], legacy=True)}


def describe(counts, first):
    labels = {**LABELS, "legacyMixed": "旧版来源未区分", "legacyReported": "旧版首报列出"}
    summary = f"首报匹配 {first['matched']}"
    if first.get("legacy"):
        summary += "（旧版未记录首报与先前引用的交集）"
    else:
        summary += "（保留 {retained}、送达 {delivered}、来源未明 {unattributed}）".format(**first)
    return summary + "。主动回忆无法核验。路径去重后，" + "、".join(
        f"{label} {counts[key]}" for key, label in labels.items() if key in counts)


def summary(result):
    layers = split_history(result)["recovery"]
    return describe(layers["counts"], layers["firstReport"])


def initial(result):
    def entry(reported, **key):
        return {**key, "reported": reported, "layer": "unattributed" if reported else "unverifiable"}

    missing = set(result["missingFiles"])
    files = [entry(path not in missing, path=path) for path in result["actualFiles"] or []]
    rules = [entry(pin not in result["missingPins"], index=i) for i, pin in enumerate(result["pins"])]
    return inventory(files, rules)


def inventory(files, rules, *, legacy=False):
    # Report membership is observable. Neither overlap nor lack of it proves independent recall.
    reported = [row["layer"] for row in files if row["reported"]]
    first = dict(matched=len(reported), activeRecall="unverified")
    if legacy:
        first["legacy"] = True
    else:
        first.update({k: reported.count(k) for k in ("retained", "delivered", "unattributed")})
    return {"files": files, "constraints": rules, "firstReport": first,
            "counts": {k: sum(row["layer"] == k for row in files) for k in LABELS}}


def attach(row, kind, ref):
    # Earlier evidence can explain an overlap. A later read cannot explain a first report.
    layer = SOURCES[kind]
    if PRIORITY.index(layer) < PRIORITY.index(row["layer"]):
        row.update(layer=layer, kind=kind, ref=ref)


def reconcile(result, packet):
    """Join independently supplied, scoped references. Never accept a self-reported layer."""
    if not isinstance(packet, dict) or not isinstance(packet.get("events"), list):
        raise ValueError("expected a recovery evidence packet with events")
    for key in BINDING:
        value = result.get(key)
        expected = int if key in ("epoch", "evidenceRevision") else str
        if type(value) is not expected or type(packet.get(key)) is not expected or packet[key] != value:
            raise ValueError(f"recovery evidence does not match {key}")
    old = split_history(result)["recovery"]
    if "files" not in old:
        raise ValueError("historical aggregate has no per-path evidence")
    files = [dict(row) for row in old["files"]]
    rules = [dict(row) for row in old["constraints"]]
    index = {os.path.normcase(row["path"]): row for row in files}
    for event in packet["events"]:
        if not isinstance(event, dict) or event.get("kind") not in ("context", "delivery", "read"):
            raise ValueError("expected context, delivery or read evidence")
        kind, ref = event["kind"], event.get("ref")
        if not isinstance(ref, str) or not re.fullmatch(r"[\w.:-]{1,160}", ref):
            raise ValueError("each source requires a short reference ID")
        if kind != "read" and result["epoch"] <= 0:
            continue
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
    return {**result, "recovery": inventory(files, rules, legacy=old["firstReport"].get("legacy", False))}


def current(state):
    last = state.get("lastAssessment")
    if not last or state.get("pending"):
        return None
    result = last["result"]
    if ("recovery" in result and result.get("epoch") == state["epoch"]
            and result.get("evidenceRevision") == state["revision"]
            and result.get("sessionId") == state["sessionId"]):
        return split_history(result)
    return None


def update(state, packet):
    result = current(state)
    if not result:
        raise ValueError("no current assessment for this task and ledger")
    updated = reconcile(result, packet)
    state["lastAssessment"]["result"] = updated
    return updated


def verified_listing(root, rows, revision, commit):
    """Return only a complete, independently reproduced Git path block."""
    from guard import run_git

    code, top = run_git(root, ["rev-parse", "--show-toplevel"])
    if code or os.path.normcase(os.path.normpath(top.rstrip("\n"))) != root:
        return []
    flags = ["--no-ext-diff", "--no-textconv", "--no-relative", "--name-only", "-z"]
    if commit:
        # A batch has no per-command status. Bind to the logged commit, not
        # incidental dirty paths or text emitted by a subsequent command.
        code, head = run_git(root, ["rev-parse", "--verify", "HEAD"])
        head = head.strip()
        if code or not head.startswith(commit) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head):
            return []
        args = ["diff-tree", "--no-commit-id", "-r", *flags, head + "^", head, "--"]
    else:
        args = ["diff", *flags, *([revision] if revision else []), "--"]
    code, output = run_git(root, args)
    if code or not output.endswith("\0") or "\ufffd" in output:
        return []
    names = output[:-1].split("\0")
    # Git's display format C-quotes UTF-8 bytes. The -z check returns raw names.
    if commit:
        rows = rows[:len(names)]
    try:
        displayed = [codecs.escape_decode(row[1:-1].encode())[0].decode()
                     if row.startswith('"') and row.endswith('"') else row for row in rows]
    except ValueError:
        return []
    return names if names == displayed else []


def observe_diff(state, arguments, response, cwd, tool_id):
    """Attach a completed listing or a separate Git receipt to this check only."""
    from guard import ledger_worktree

    result = current(state)
    if not result or not isinstance(tool_id, str) or not re.fullmatch(r"[\w.:-]{1,160}", tool_id):
        return
    listing = shell_writes.diff_listing(arguments, response, cwd)
    if not listing:
        return
    base, rows, revision, commit = listing
    external = base != state["root"]
    if external:
        # Never probe an arbitrary command directory. Only a single existing
        # ledger worktree with absolute paths can supply an alternate root.
        top = ledger_worktree(result["actualFiles"])
        if not top or os.path.normcase(top) != base:
            return
    elif state.get("worktree") != base:
        return
    if revision is not None:
        rows = verified_listing(base, rows, revision, commit)
        if not rows:
            return
        if len(tool_id) > 150:
            tool_id = hashlib.sha256(tool_id.encode()).hexdigest()
        tool_id = "git-check:" + tool_id
    if external:
        rows = [(Path(base) / path).as_posix() for path in rows if not Path(path).anchor]
    event = {"kind": "read", "ref": tool_id, "paths": rows, "success": True}
    update(state, {**{key: result[key] for key in BINDING}, "events": [event]})
