"""Bounded local evidence for peer deliveries between compact and first report."""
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


def begin(state, raw):
    try:
        path = checked_path(state["sessionId"], raw)
        info = path.stat()
        state["deliveryWindow"] = {"file": str(path), "identity": identity(info),
                                   "offset": info.st_size, "epoch": state["epoch"]}
    except (OSError, RuntimeError, ValueError, TypeError):
        pass  # Ephemeral sessions may have no rollout.


def cutoff(state):
    """Freeze the end before reading stdin or refreshing the Git ledger."""
    window = state.get("deliveryWindow")
    if not window or window["epoch"] != state["epoch"]:
        return None
    try:
        info = checked_path(state["sessionId"], window["file"]).stat()
        if identity(info) == window["identity"] and 0 < info.st_size - window["offset"] <= MAX_WINDOW:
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


def references(state, window, end):
    path = checked_path(state["sessionId"], window["file"])
    with path.open("rb") as stream:
        if identity(os.fstat(stream.fileno())) != window["identity"]:
            return {}
        stream.seek(window["offset"])
        data = stream.read(end - window["offset"])
    if len(data) != end - window["offset"] or not data.endswith(b"\n"):
        return {}
    refs = {}
    for line in data.split(b"\n"):
        if (b"guard.py" in line and (b"--save-report" in line or b"--read-only" in line)
                and (b'"custom_tool_call"' in line or b'"function_call"' in line)):
            break
        if b'"agent_message"' not in line and b"multi_agent.subagent_notification" not in line:
            continue
        try:
            item = json.loads(line)
            text = peer_text(item, state["sessionId"])
            if not isinstance(text, str):
                continue
            for token in text.split("`")[1:-1:2]:
                match = re.fullmatch(r"([^\r\n:]{1,512})(?::\d[\d,:–-]*)?", token)
                if match:
                    path = Path(match[1])
                    if ".." not in path.parts and not path.anchor:
                        refs.setdefault(path.as_posix(), item["payload"]["id"])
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
        refs = references(state, window, stop[1])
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
        events = [{"kind": "delivery", "ref": ref, "paths": [known[name]]}
                  for name, ref in refs.items() if name in known]
        return recovery.reconcile(result, {**{k: result[k] for k in recovery.BINDING}, "events": events})
    except (OSError, ValueError, TypeError, RuntimeError, KeyError):
        return result
