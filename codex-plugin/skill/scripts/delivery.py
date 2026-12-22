"""Separate readable compact references from subsequent peer deliveries."""
import json
import os
from pathlib import Path
import re
import stat

import recovery


MAX_WINDOW = 512 * 1024
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"


def checked_path(session, raw):
    """Only the host's exact current rollout. Never discover files by searching."""
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    path = Path(raw)
    if not re.fullmatch(UUID, session) or not path.is_absolute():
        raise ValueError
    relative = path.relative_to(home).as_posix()
    if not re.fullmatch(r"sessions/(\d{4})/(\d\d)/(\d\d)/rollout-\1-\2-\3T\d\d-\d\d-\d\d-" +
                        session + r"\.jsonl", relative):
        raise ValueError
    if path.resolve(strict=True) != home.resolve(strict=True) / relative:
        raise ValueError
    return path


def identity(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_ino:
        raise ValueError
    return [info.st_dev, info.st_ino]


def cursor(state, raw):
    try:
        path = checked_path(state["sessionId"], raw)
        info = path.stat()
        return {"file": str(path), "identity": identity(info), "offset": info.st_size}
    except (OSError, RuntimeError, ValueError, TypeError):
        return None  # Ephemeral sessions may have no rollout.


def compact_response(state, payload):
    if payload.get("kind") != "foreground_compaction":
        return
    state.pop("compactCursor", None)
    if payload.get("status") == "completed":
        state.pop("deliveryWindow", None)
    ref = payload.get("response_id")
    if (payload.get("status") == "completed" and payload.get("thread_id") == state["sessionId"]
            and isinstance(ref, str) and re.fullmatch(r"resp_[\w.-]{1,155}", ref)):
        start = cursor(state, payload.get("transcript_path"))
        if start:
            state["compactCursor"] = {**start, "ref": ref}


def begin(state, raw):
    start = state.pop("compactCursor", None)
    window = cursor(state, raw)
    if not window:
        return
    # Bracket just this compact event. No search backwards through the session.
    if (start and start["file"] == window["file"] and start["identity"] == window["identity"]
            and 0 < window["offset"] - start["offset"] <= MAX_WINDOW):
        window.update(compactOffset=start["offset"], compactRef=start["ref"])
    state["deliveryWindow"] = {**window, "epoch": state["epoch"]}


def cutoff(state):
    """Freeze the end before reading stdin or refreshing the Git ledger."""
    window = state.get("deliveryWindow")
    if not window or window["epoch"] != state["epoch"]:
        return None
    try:
        info = checked_path(state["sessionId"], window["file"]).stat()
        if identity(info) == window["identity"] and info.st_size >= window["offset"]:
            return window, info.st_size
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def peer_text(item, session):
    """Only native collaboration deliveries and host-authored completion notices."""
    p = item["payload"]
    if item["type"] != "response_item" or item.get("metadata", {}).get("client_authored") is not False:
        return
    meta = p.get("internal_chat_message_metadata_passthrough", {})
    content = p.get("content")
    if not isinstance(content, list) or len(content) != 1 or content[0].get("type") != "input_text":
        return
    text = content[0]["text"]
    provenance = meta["content_item_metadata"][0]["provenance"]
    if provenance.get("type") != "tool":
        return
    if (provenance.get("namespace") == "collaboration" and p["type"] == "agent_message"
            and p["recipient"] == "/root" and re.fullmatch(r"/root/[\w.-]+", p["author"])
            and re.fullmatch("amsg_" + UUID, p["id"])):
        return text
    if (provenance.get("namespace") == "multi_agent_v1" and p["type"] == "message"
            and p["role"] == "user" and re.fullmatch("msg_" + UUID, p["id"])
            and meta.get("content_item_kinds") == ["multi_agent.subagent_notification"]):
        match = re.fullmatch(r"<subagent_notification>\s*(.+?)\s*</subagent_notification>", text, re.S)
        if match:
            notice = json.loads(match[1])
            if re.fullmatch(UUID, notice["agent_path"]) and notice["agent_path"] != session:
                return notice["status"].get("completed")


def citations(text):
    for token in text.split("`")[1:-1:2]:
        match = re.fullmatch(r"([^\r\n:]{1,512})(?::\d[\d,:–-]*)?", token)
        if match:
            path = Path(match[1])
            if ".." not in path.parts and not path.anchor:
                yield path.as_posix()


def retained(stream, state, window, select=citations):
    """Use readable replacement messages, never encrypted summaries or archive-only fields."""
    if "compactOffset" not in window:
        return {}
    stream.seek(window["compactOffset"])
    ref = window["compactRef"]
    size = window["offset"] - window["compactOffset"]
    data = stream.read(size)
    if len(data) != size or not data.endswith(b"\n"):
        return {}
    try:
        # A missed hook can leave multiple compactions between the cursors.
        events = [json.loads(line) for line in data.split(b"\n") if b'"compacted"' in line]
        payload, = [event["payload"] for event in events if event["type"] == "compacted"]
        if (payload["compaction_response_id"] != ref
                or payload["retained_context"]["message_retention"]["thread_id"] != state["sessionId"]):
            return {}
        return {name: ("context", ref)
                for item in payload["replacement_history"]
                if item.get("type") == "message" and item.get("role") in ("user", "assistant")
                for part in item["content"] if part.get("type") in ("input_text", "output_text")
                for name in select(part["text"])}
    except (KeyError, AttributeError, TypeError, ValueError, RecursionError):
        return {}


def references(state, window, end, select=citations):
    path = checked_path(state["sessionId"], window["file"])
    with path.open("rb") as stream:
        if identity(os.fstat(stream.fileno())) != window["identity"]:
            return {}
        refs = retained(stream, state, window, select)
        if not 0 < end - window["offset"] <= MAX_WINDOW:
            return refs
        stream.seek(window["offset"])
        data = stream.read(end - window["offset"])
    if len(data) != end - window["offset"] or not data.endswith(b"\n"):
        return refs
    for line in data.split(b"\n"):
        if (b"guard.py" in line and (b"--save-report" in line or b"--read-only" in line)
                and (b'"custom_tool_call"' in line or b'"function_call"' in line)):
            break
        if b'"compacted"' in line:
            try:
                if json.loads(line)["type"] == "compacted":
                    break
            except (KeyError, TypeError, ValueError, RecursionError):
                break
        if b'"agent_message"' not in line and b"multi_agent.subagent_notification" not in line:
            continue
        try:
            item = json.loads(line)
            text = peer_text(item, state["sessionId"])
            if not isinstance(text, str):
                continue
            for name in select(text):
                refs.setdefault(name, ("delivery", item["payload"]["id"]))
        except (KeyError, IndexError, AttributeError, TypeError, ValueError, RecursionError):
            continue
    return refs


def suffixes(name):
    return (name[i + 1:] for i, c in enumerate(name) if c == "/")


def attach(state, result, stop):
    """Enrich only the recovery layer. Never add paths to the independent ledger."""
    from guard import ledger_worktree, relative_path, run_git

    window = state.pop("deliveryWindow", None)
    if not stop or stop[0] != window or state["revision"] != result["evidenceRevision"]:
        return result
    try:
        # Piggyback exact fact matches on the pre-existing, bounded, validated
        # compact/peer scan. Never read a different log or persist message text.
        import behavior_check
        import context_card
        import natural_task
        rows = list(context_card.entries(state))
        rules = behavior_check.rules(rows)
        by_text = {}
        for row in rows:
            matched = behavior_check.rules([row])
            if matched:
                by_text.setdefault(row["text"].strip(), set()).add(matched[0][2])
        # An exact line with multiple active source versions is ambiguous.
        known = {line: ("file-rule", next(iter(ids))) for line, ids in by_text.items() if len(ids) == 1}
        def select(text):
            yield from citations(text)
            for line in text.splitlines():
                line = line.strip()
                if (key := known.get(line)) is not None:
                    yield key
                # P1 keeps exact clauses rather than full paragraphs. Apply its
                # same conservative segment/qualifier rules to a small line.
                if len(line) <= 512:
                    for _, kind, sentence, _, uncertain in natural_task.extract(line):
                        if kind == "constraint" and not uncertain and (key := known.get(sentence)) is not None:
                            yield key
        all_refs = references(state, window, stop[1], select=select)
        state["behaviorSources"] = {"key": [state["epoch"], behavior_check.signature(rules)],
                                    "receipts": {key[1]: value[0] for key, value in all_refs.items()
                                                 if isinstance(key, tuple)}}
        refs = {key: value for key, value in all_refs.items() if isinstance(key, str)}
        if not refs:
            return result
        actual = result["actualFiles"]
        top = ledger_worktree(actual)
        known = {relative_path(top, p) if top else p: p for p in actual}
        if top:
            known = {k: v for k, v in known.items() if not os.path.lexists(Path(state["root"]) / k)}
        if top:
            # Resolve only cited suffixes of recorded paths. A second match
            # anywhere in the committed tree makes a short citation ambiguous.
            short = {suffix for name in known for suffix in suffixes(name) if suffix in refs} - known.keys()
            if short:
                code, names = run_git(top, ["ls-tree", "-r", "--name-only", "-z", "HEAD"])
                if not code and "\ufffd" not in names:
                    matches = {}
                    for path in names.split("\0"):
                        for key in (path, *suffixes(path)):
                            if key in short:
                                matches[key] = None if key in matches else path
                    for key, path in matches.items():
                        if path in known and not os.path.lexists(Path(state["root"]) / key):
                            known[key] = known[path]
        events = [{"kind": kind, "ref": ref, "paths": [known[name]]}
                  for name, (kind, ref) in refs.items() if name in known]
        return recovery.reconcile(result, {**{k: result[k] for k in recovery.BINDING}, "events": events})
    except (OSError, ValueError, TypeError, RuntimeError, KeyError):
        return result
