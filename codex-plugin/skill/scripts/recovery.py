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
        if "cumulative" in old.get("contentReads", {}):
            return result
        # Keep unversioned receipts as history only.
        if "files" in old:
            files = [dict(row) for row in old["files"]]
            reads = content_counts(files)
            if op := old.get("contentReads", {}).get("lastOperation"):
                reads["lastOperation"] = op
            return {**result, "recovery": {**old, "files": files, "contentReads": reads}}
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
        for key in ("readCoverage", "previousRead", "crossVersion", "readPending"):
            row.pop(key, None)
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
    return summary + describe_content(content)


def describe_content(content):
    summary = ""
    if op := content.get("lastOperation"):
        labels = {"unread": "Git 路径块仅列名，未读正文", "partial": "部分读取", "full": "单次读全", "unknown": "不可核验"}
        summary += f"。最近一次可识别的操作（{op['ref']}）{labels[op['status']]} {op['files']}"
        if "firstLine" in op:
            summary += f"（第 {op['firstLine']}–{op['lastLine']} 行）"
        if "coveredLines" in op:
            summary += f"，当次本版已核 {op['coveredLines']}/{op['totalLines']} 行"
    summary += ("。按文件最近核对的版本，部分读取 {partial}，单次读全 {full}，"
                "同版分段读全 {cumulative}，不可核验 {unknown}。其中跨版本读取 {crossVersion}（不跨版累计）").format(**content)
    if content.get("legacyFull") or content.get("legacyPartial"):
        summary += (f"。无版本历史回执，单次读全 {content.get('legacyFull', 0)}，"
                    f"部分读取 {content.get('legacyPartial', 0)}，不计入本版")
    if content.get("pending"):
        summary += f"。其中 {content['pending']} 个文件的版本待核验"
    return summary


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
    return dict(verified=0, unverified=total, full=0, partial=0, cumulative=0, crossVersion=0, unknown=total)


def read_status(row):
    if row.get("readPending") or not row.get("readCoverage", {}).get("version"):
        return "unknown"
    if row.get("contentRef"):
        return "full"
    if not row.get("partialRead"):
        return "unknown"
    coverage = row.get("readCoverage")
    if coverage["coveredLines"] == coverage["totalLines"] > 0:
        return "cumulative"
    return "partial"


def content_counts(files):
    counts = no_reads(len(files))
    for row in files:
        status = read_status(row)
        if row.get("crossVersion"):
            counts["crossVersion"] += 1
        if row.get("readPending"):
            counts["pending"] = counts.get("pending", 0) + 1
        if not row.get("readCoverage") and (row.get("contentRef") or row.get("partialRead")):
            key = "legacyFull" if row.get("contentRef") else "legacyPartial"
            counts[key] = counts.get(key, 0) + 1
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


def match_return(request, text, output, *, bom=False):
    """Resolve the command's bounds, then match that slice, never search by substring."""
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
        complete = first == 0 and last == len(records)
    if not expected.strip() or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", text):
        return None
    if first == 0 and bom:
        output = output.removeprefix("\ufeff")
    can_append = request.style == "raw" or (request.style != "posix" and not expected.endswith("\n"))
    if output != expected and not (can_append and output == expected + "\n"):
        return None
    return {} if complete else dict(firstLine=first + 1, lastLine=last)


def verified_body(request, output):
    """Bind the return, fingerprint and line count to the same bounded local snapshot."""
    path = request.path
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
            def unchanged(other):
                return (os.path.samestat(info, other) and other.st_nlink == 1
                        and (info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                        == (other.st_size, other.st_mtime_ns, other.st_ctime_ns))

            if not unchanged(os.fstat(stream.fileno())):
                return None
            data = stream.read(info.st_size)
            if len(data) != info.st_size or not unchanged(os.fstat(stream.fileno())) or not unchanged(path.lstat()):
                return None
        text = data.decode("utf-8-sig").replace("\r\n", "\n")
        records = text if request.style == "posix" else text.replace("\r", "\n")
        total = records.count("\n") + int(not records.endswith("\n"))
        span = match_return(request, text, output, bom=data.startswith(codecs.BOM_UTF8))
        return span, hashlib.sha256(data).hexdigest(), total
    except (OSError, ValueError, RuntimeError):
        return None


def eligible_tool(state, tool_id):
    return not state.get("closed") and isinstance(tool_id, str) and re.fullmatch(r"[\w.:-]{1,160}", tool_id)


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


def extend_coverage(coverage, part):
    # Retain contributing receipts separately from the eight displayed examples.
    # Sorting by start makes a gap visible even when the raw line counts add up.
    parts = sorted([*coverage["ranges"], part], key=lambda p: (p["firstLine"], -p["lastLine"]))
    proof = []
    covered = end = 0
    for item in parts:
        if item["lastLine"] <= end:
            continue
        covered += item["lastLine"] - max(end, item["firstLine"] - 1)
        end = item["lastLine"]
        proof.append(item)
    coverage.update(ranges=proof, coveredLines=covered)


def retire_read(row):
    """An interrupted tally must not come back even if the old bytes reappear."""
    if not (row.get("contentRef") or row.get("partialRead")):
        return
    version = row.get("readCoverage", {}).get("version")
    status = read_status(row) if version else ("full" if row.get("contentRef") else "partial")
    row["previousRead"] = dict(status=status, ref=row.get("contentRef") or row["partialRead"]["ref"],
                               version=version)
    for key in ("contentRef", "partialRead", "otherReads", "readCoverage"):
        row.pop(key, None)
    row["readPending"] = True


def record_snapshot(row, snapshot, tool_id):
    span, version, total = snapshot
    coverage = row.get("readCoverage")
    # A different line convention (e.g. lone CR on POSIX) also starts a new
    # tally. Only byte changes count as a version change.
    if not coverage or (coverage["version"], coverage["totalLines"]) != (version, total):
        retire_read(row)
        coverage = None
    if span is None:
        return
    row.pop("readPending", None)
    previous = row.get("previousRead", {}).get("version")
    if previous and previous != version:
        row["crossVersion"] = True
    if not coverage:
        coverage = row["readCoverage"] = dict(version=version, totalLines=total, coveredLines=0, ranges=[])
    if not span:
        row["contentRef"] = tool_id
        coverage.update(coveredLines=total, ranges=[])
        row.pop("partialRead", None)
        row.pop("otherReads", None)
    elif not row.get("contentRef"):
        part = dict(ref=tool_id, **span)
        extend_coverage(coverage, part)
        record_part(row, part)


def suspend_written(state, paths):
    """A write is a reason to recheck, not permission to read the changed file."""
    for path, row in state.get("liveReads", {}).get("rows", {}).items():
        if os.path.normcase(path) in paths:
            retire_read(row)
    result = current(state)
    if not result:
        return
    old = result["recovery"]
    if "files" not in old:
        return
    for row in old["files"]:
        if os.path.normcase(row["path"]) in paths:
            retire_read(row)
    reads = content_counts(old["files"])
    if op := old["contentReads"].get("lastOperation"):
        reads["lastOperation"] = op
    old["contentReads"] = reads
    state["lastAssessment"]["result"] = result


def live_counts(state):
    """Count only this ledger's observations. Never seed them from a report."""
    live = state.get("liveReads")
    if not live or state.get("closed"):
        return None
    counts = content_counts([dict(live["rows"].get(path, {})) for path in state["files"]])
    return dict(counts, lastOperation=live["lastOperation"])


def observe_content(state, request, response, tool_id):
    if not eligible_tool(state, tool_id):
        return
    root = Path(state["root"])
    if ".." in request.path.parts:
        return
    path = next((p for p in state["files"] if root / p == request.path), None)
    if not path:
        return
    result = current(state)
    old = result["recovery"] if result else None
    row = next((r for r in old.get("files", []) if r["path"] == path), None) if old else None
    # An absolute external path still needs the existing assessment binding.
    if row is None and not request.path.is_relative_to(root):
        return

    output = shell_writes.read_output(response)
    snapshot = verified_body(request, output) if isinstance(output, str) else None
    span = snapshot[0] if snapshot else None
    status = "unknown" if span is None else "partial" if span else "full"

    def record(target):
        if snapshot:
            record_snapshot(target, snapshot, tool_id)
        elif output is not None:
            retire_read(target)
        operation = dict(status=status, ref=tool_id, files=1, **(span or {}))
        if span:
            coverage = target["readCoverage"]
            operation.update(coveredLines=coverage["coveredLines"], totalLines=coverage["totalLines"])
        return operation

    # A tool event can inform two different windows. Only the current report
    # gets a path reference, and only from its own post-report observations.
    live = state.setdefault("liveReads", {"rows": {}})
    live["lastOperation"] = record(live["rows"].setdefault(path, {}))
    if row is not None:
        operation = record(row)
        if span is not None:
            attach(row, "path", tool_id)
        result["recovery"] = inventory(old["files"], old["constraints"], legacy=old["firstReport"].get("legacy", False),
                                       operation=operation)
        state["lastAssessment"]["result"] = result


def observe_shell(state, arguments, response, cwd, tool_id):
    """Keep path evidence separate from a verified return of file text."""
    from guard import ledger_worktree

    result = current(state) if eligible_tool(state, tool_id) else None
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
