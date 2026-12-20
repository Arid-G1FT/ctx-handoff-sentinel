"""Classify corroborating references without changing the first recall or its verdict."""
import codecs
import hashlib
import os
from pathlib import Path
import re
import stat

import shell_writes

LABELS = {"unattributed": "首报来源未明", "retained": "已证实压缩保留", "delivered": "压缩后送达",
          "reidentified": "路径重新识别", "unverifiable": "不可核验"}
PRIORITY = ("retained", "delivered", "unattributed", "reidentified", "unverifiable")
SOURCES = {"context": "retained", "delivery": "delivered", "path": "reidentified"}
BINDING = ("sessionId", "epoch", "reportDigest", "evidenceRevision")


def split_history(result):
    """Project pre-split rows without rewriting saved reports or inferring missing sources."""
    old = result.get("recovery")
    if not old:
        return result
    if "reread" not in old.get("counts", {}):
        if "partial" in old.get("contentReads", {}):
            return result
        # A saved full receipt survives the upgrade. Missing evidence stays unknown.
        if "files" in old:
            files = [dict(row) for row in old["files"]]
            return {**result, "recovery": {**old, "files": files, "contentReads": content_counts(files)}}
        return {**result, "recovery": {**old, "contentReads": no_reads(sum(old["counts"].values()))}}
    counts = dict(old["counts"])
    counts["reidentified"] = counts.pop("reread")
    mixed = "delivered" not in old["counts"]
    if "files" not in old or len(old["files"]) != sum(old["counts"].values()):
        if mixed and "retained" in counts:
            counts["legacyMixed"] = counts.pop("retained")
        first = old.get("firstReport")
        if "recalled" in counts:
            counts["legacyReported"] = counts.pop("recalled")
            first = dict(matched=counts["legacyReported"], activeRecall="unverified", legacy=True)
        return {**result, "recovery": {"counts": counts, "firstReport": first,
                                       "contentReads": no_reads(sum(counts.values()))}}

    def convert(row):
        row = dict(row)
        row.pop("contentRef", None)
        row.pop("partialRead", None)
        row.pop("otherReads", None)
        if row["layer"] == "reread":
            row.update(layer="reidentified", kind="path")
        if "recalled" not in counts:
            return row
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

    legacy = "recalled" in counts or old.get("firstReport", {}).get("legacy", False)
    return {**result, "recovery": inventory([convert(row) for row in old["files"]],
                                            [convert(row) for row in old.get("constraints", [])], legacy=legacy)}


def describe(counts, first, content):
    labels = {**LABELS, "legacyMixed": "旧版来源未区分", "legacyReported": "旧版首报列出"}
    summary = f"首报匹配 {first['matched']}"
    if first.get("legacy"):
        summary += "（旧版未记录首报与先前引用的交集）"
    else:
        summary += "（保留 {retained}、送达 {delivered}、来源未明 {unattributed}）".format(**first)
    summary += "。主动回忆无法核验。路径去重后，" + "、".join(
        f"{label} {counts[key]}" for key, label in labels.items() if key in counts)
    if op := content.get("lastOperation"):
        labels = {"unread": "Git 路径块仅列名，未读正文", "partial": "部分读取", "full": "完整读取", "unknown": "不可核验"}
        summary += f"。最近一次可识别的操作（{op['ref']}）{labels[op['status']]} {op['files']}"
        if "firstLine" in op:
            summary += f"（第 {op['firstLine']}–{op['lastLine']} 行）"
    return summary + "。按文件汇总工具回执，部分读取 {partial}，完整读取 {full}，不可核验 {unknown}".format(**content)


def summary(result):
    layers = split_history(result)["recovery"]
    return describe(layers["counts"], layers["firstReport"], layers["contentReads"])


def initial(result):
    def entry(reported, **key):
        return {**key, "reported": reported, "layer": "unattributed" if reported else "unverifiable"}

    missing = set(result["missingFiles"])
    files = [entry(path not in missing, path=path) for path in result["actualFiles"] or []]
    rules = [entry(pin not in result["missingPins"], index=i) for i, pin in enumerate(result["pins"])]
    return inventory(files, rules)


def no_reads(total):
    # Keep the old binary fields for consumers counting verified full reads only.
    return dict(verified=0, unverified=total, full=0, partial=0, unknown=total)


def content_counts(files):
    counts = no_reads(len(files))
    for row in files:
        status = "full" if row.get("contentRef") else "partial" if row.get("partialRead") else "unknown"
        row["contentStatus"] = status
        if status != "unknown":
            counts[status] += 1
            counts["unknown"] -= 1
    counts.update(verified=counts["full"], unverified=len(files) - counts["full"])
    return counts


def inventory(files, rules, *, legacy=False, operation=None):
    # Report membership is observable. Neither overlap nor lack of it proves independent recall.
    reported = [row["layer"] for row in files if row["reported"]]
    first = dict(matched=len(reported), activeRecall="unverified")
    if legacy:
        first["legacy"] = True
    else:
        first.update({k: reported.count(k) for k in ("retained", "delivered", "unattributed")})
    reads = content_counts(files)
    if operation:
        reads["lastOperation"] = operation
    return {"files": files, "constraints": rules, "firstReport": first,
            "contentReads": reads,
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
        if not isinstance(event, dict) or event.get("kind") not in ("context", "delivery", "path", "read"):
            raise ValueError("expected context, delivery or path evidence")
        # Older callers use 'read' for a path receipt. No packet can attest a body.
        kind = "path" if event["kind"] == "read" else event["kind"]
        ref = event.get("ref")
        if not isinstance(ref, str) or not re.fullmatch(r"[\w.:-]{1,160}", ref):
            raise ValueError("each source requires a short reference ID")
        if kind != "path" and result["epoch"] <= 0:
            continue
        if kind == "path" and event.get("success") is not True:
            continue
        paths, texts = event.get("paths", []), event.get("constraints", [])
        for values in (paths, texts):
            if not isinstance(values, list) or not all(isinstance(s, str) for s in values):
                raise ValueError("recovery paths and constraints must be arrays of strings")
        for path in paths:
            if ".." not in Path(path).parts and (row := index.get(os.path.normcase(path))):
                attach(row, kind, ref)
        if event["kind"] == "path":
            continue
        for row in rules:
            pin = result["pins"][row["index"]]
            if (pin["text"] in texts and type(pin.get("version")) is type(event.get("version"))
                    and pin.get("version") == event.get("version") and pin.get("ruleId") == event.get("ruleId")):
                attach(row, kind, ref)
    return {**result, "recovery": inventory(files, rules, legacy=old["firstReport"].get("legacy", False),
                                             operation=old["contentReads"].get("lastOperation"))}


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


def read_prefix(stream, lines, powershell, size):
    """Stop at the requested record boundary, without buffering later lines."""
    data = bytearray()
    while len(data) < size:
        byte = stream.read(1)
        if not byte:
            raise ValueError("file shortened")
        if byte == b"\n" and not (powershell and data.endswith(b"\r")):
            lines -= 1
        elif powershell and byte == b"\r":
            lines -= 1
        data.extend(byte)
        if not lines:
            # Resolve a possible final CRLF without treating LF as another record.
            if byte == b"\r" and len(data) + 1 == size and stream.read(1) == b"\n":
                data.extend(b"\n")
            break
    return bytes(data)


def match_return(request, data, size, output):
    """Resolve the command's bounds, then match that slice, never search by substring."""
    text = data.decode("utf-8-sig").replace("\r\n", "\n")
    if request.style == "raw":
        expected = text
        first, last = 0, None
        complete = True
    else:
        if request.style != "posix":
            text = text.replace("\r", "\n")
        # Only LF separates POSIX records. A terminal delimiter is not an extra line.
        records = text.removesuffix("\n").split("\n")
        if request.style == "index" and len(records) == 1:
            # (Get-Content ...)[i] indexes a character for a single string.
            return None
        first, last, _ = slice(request.start, request.stop).indices(len(records))
        if first >= last:
            return None
        expected = "\n".join(records[first:last])
        if last < len(records) or text.endswith("\n"):
            expected += "\n"
        complete = first == 0 and last == len(records) and len(data) == size
    if not expected.strip() or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", text):
        return None
    if first == 0 and data.startswith(codecs.BOM_UTF8):
        output = output.removeprefix("\ufeff")
    can_append = request.style == "raw" or (request.style != "posix" and not expected.endswith("\n"))
    if output != expected and not (can_append and output == expected + "\n"):
        return None
    return {} if complete else dict(firstLine=first + 1, lastLine=last)


def verified_body(request, output):
    """Return the checked range, {} for full, or None if the receipt is inconclusive."""
    path = request.path
    prefix = (request.style in ("lines", "posix") and request.start == 0
              and request.stop is not None and request.stop > 0)
    limit = 64 * 1024
    if len(output) > limit + 1 or not path.is_absolute() or str(path).startswith(("//", "\\")):
        return None
    if any(":" in part or part.endswith((" ", ".")) for part in path.parts[1:]):
        return None
    try:
        for parent in reversed(path.parents):
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return None
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= limit
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return None
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags), "rb", buffering=0) as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                return None
            if prefix:
                data = read_prefix(stream, request.stop, request.style != "posix", info.st_size)
            else:
                data = stream.read(info.st_size)
            after = os.fstat(stream.fileno())
        if after.st_size != info.st_size or after.st_mtime_ns != info.st_mtime_ns:
            return None
        if not prefix and len(data) != info.st_size:
            return None
        return match_return(request, data, info.st_size, output)
    except (OSError, ValueError, RuntimeError):
        return None


def read_target(state, tool_id):
    if state.get("closed") or not isinstance(tool_id, str) or not re.fullmatch(r"[\w.:-]{1,160}", tool_id):
        return None
    return current(state)


def record_part(row, part):
    # Preserve distinct recent observations without joining spans across file versions.
    def bounds(item):
        return item["firstLine"], item["lastLine"]

    earlier = row.get("otherReads", []) + ([row["partialRead"]] if row.get("partialRead") else [])
    parts = [item for item in earlier if bounds(item) != bounds(part)] + [part]
    best = max(reversed(parts), key=lambda item: item["lastLine"] - item["firstLine"])
    row["partialRead"] = best
    others = [item for item in parts if item is not best][-7:]
    if others:
        row["otherReads"] = others


def observe_content(state, request, response, tool_id):
    result = read_target(state, tool_id)
    if not result:
        return
    root = Path(state["root"])
    old = result["recovery"]
    for row in old.get("files", []):
        if root / row["path"] != request.path or row["path"] not in state["files"]:
            continue
        output = shell_writes.read_output(response)
        span = verified_body(request, output) if output else None
        status = "unknown" if span is None else "partial" if span else "full"
        if span is not None:
            attach(row, "path", tool_id)
            if not span:
                row["contentRef"] = tool_id
                row.pop("partialRead", None)
                row.pop("otherReads", None)
            elif not row.get("contentRef"):
                record_part(row, dict(ref=tool_id, **span))
        operation = dict(status=status, ref=tool_id, files=1, **(span or {}))
        result["recovery"] = inventory(old["files"], old["constraints"], legacy=old["firstReport"].get("legacy", False),
                                       operation=operation)
        state["lastAssessment"]["result"] = result
        return


def observe_shell(state, arguments, response, cwd, tool_id):
    """Keep path evidence separate from a verified return of file text."""
    from guard import ledger_worktree

    result = read_target(state, tool_id)
    if not result:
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
    event = {"kind": "path", "ref": tool_id, "paths": rows, "success": True}
    live = update(state, {**{key: result[key] for key in BINDING}, "events": [event]})["recovery"]
    names = {os.path.normcase(name) for name in rows if ".." not in Path(name).parts}
    matched = sum(os.path.normcase(row["path"]) in names for row in live["files"])
    if matched:
        live["contentReads"]["lastOperation"] = dict(status="unread", ref=tool_id, files=matched)
