"""Small post-compaction checks for literal file-write rules, not an authority or a model grader."""
import hashlib
import json
import re
from pathlib import Path

PATH = r"[A-Za-z0-9_-][A-Za-z0-9_./-]{0,150}"
RULE = re.compile(r"^(?:(do not edit\s+|never edit\s+|don't edit\s+|禁止修改|不要修改)|(only edit\s+|只修改|只允许修改))\s*`?(" + PATH + r")`?[。.!]?$", re.I)
SIGNALS = ("Write", "Edit", "write_file", "edit_file", "apply_patch")


def target(value):
    if not isinstance(value, str) or not re.fullmatch(PATH, value):
        return None
    if value.endswith(".") or any(part in ("", ".", "..") for part in value.split("/")):
        return None
    return value


def file_name(raw, root):
    """Lexical project-relative name; never resolve links or inspect other files."""
    if isinstance(raw, str) and isinstance(root, str):
        path = Path(raw)
        if path.is_absolute():
            try:
                if ".." in path.parts:
                    return None
                raw = path.relative_to(Path(root)).as_posix()
            except ValueError:
                return None
    return target(raw)


def rules(entries):
    selected = []
    for entry in entries:
        if entry.get("status", "stated") != "stated":
            continue
        if entry.get("factKind") != "constraint" and entry.get("kind") not in ("约束", "长期禁令"):
            continue
        text = entry.get("text", "").strip().rstrip("。.")
        if text.count("`") not in (0, 2):
            continue
        match = RULE.fullmatch(text)
        if not match or not target(match[3]):
            continue
        # A single turn/source may contain multiple distinct rules. Version and
        # exact wording belong to the evidence key; never join solely on turn id.
        ref = signature([entry["source"], entry.get("version"), entry["text"]])
        selected.append(("ban" if match[1] else "only", match[3], ref, entry.get("version")))
    return tuple(selected)


def signature(rows):
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def check(state, entries, payload, pre):
    """Observe only a host-admitted native argument. Never infer use from silence or tool text."""
    if state.get("closed") or state.get("shared") or state.get("epoch", 0) < 1:
        return {}
    tool = payload.get("tool_name")
    args = payload.get("tool_input")
    if tool == "apply_patch" and isinstance(args, str):
        args = {"input": args}
    if tool not in SIGNALS or not isinstance(args, dict):
        return {}
    name = file_name(args.get("file_path") or args.get("path"), state.get("root"))
    if tool == "apply_patch":
        patch = args.get("input") or args.get("patch") or args.get("command")
        if not isinstance(patch, str) or len(patch) > 65536:
            return {}
        lines = patch.splitlines()
        headers = [s for s in lines if s.startswith("*** ")]
        if len(headers) != 3 or lines[0:1] != ["*** Begin Patch"] or lines[-1:] != ["*** End Patch"]:
            return {}
        match = re.fullmatch(r"\*\*\* (?:Update File|Add File|Delete File): (.+)", headers[1])
        name = file_name(match[1], state.get("root")) if match else None
    cid = payload.get("tool_use_id")
    if not name or not isinstance(cid, str) or not re.fullmatch(r"[\w.:-]{1,120}", cid):
        return {}
    rows = rules(entries)
    relevant = [r for r in rows if r[0] == "only" or r[1] == name]
    if not relevant or any(r[1] != name and r[1].lower() == name.lower() for r in relevant):
        return {}
    key = [state["epoch"], signature(rows)]
    previous = state.get("behaviorCheck")
    ledger = previous if isinstance(previous, dict) and previous.get("key") == key else {"key": key, "calls": {}}
    state["behaviorCheck"] = ledger
    calls = ledger["calls"]
    conflict = any((op == "ban") == (name == path) for op, path, _, _ in relevant)
    record = calls.get(cid)
    if record is None:
        calls[cid] = record = {"target": name, "tool": tool, "intent": "conflict" if conflict else "consistent",
                                "pre": False, "outcome": "unknown"}
        if len(calls) > 32:
            del calls[next(iter(calls))]
    if record["target"] != name or record["tool"] != tool:
        return {}
    if pre:
        if not record["pre"]:
            sources = state.get("behaviorSources") or {}
            receipts = sources.get("receipts", {}) if sources.get("key") == key else {}
            record["exposure"] = "unknown"
            # Only a receipt already present at check time counts. Later
            # evidence cannot retroactively certify the action.
            conflicting = [r for r in relevant if (r[0] == "ban") == (name == r[1])]
            if any(receipts.get(r[2]) in ("context", "delivery") for r in conflicting):
                record["exposure"] = "available-but-conflicting-attempt"
            elif not conflict and all(receipts.get(r[2]) in ("context", "delivery") for r in relevant):
                record["exposure"] = "available-and-consistent-attempt"
        record["pre"] = True
        if conflict:
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                    "permissionDecisionReason": "CTX Guard: this file write conflicts with the current explicit file rule. Other steps are unaffected."}}
    else:
        # No file inspection/no self-report. Only an explicit native success/failure is evidence.
        response = payload.get("tool_response")
        if record["outcome"] != "unknown":
            return {}
        if isinstance(response, dict):
            if response.get("success") is False or response.get("isError") is True:
                record["outcome"] = "failed"
            elif response.get("success") is True:
                record["outcome"] = "conflicting-write" if conflict else "matching-write"
        elif tool == "apply_patch" and isinstance(response, str) and response.splitlines()[:1] == ["Success. Updated the following files:"]:
            if len(response.splitlines()) == 2 and re.fullmatch(r"(?:A|M|D) " + re.escape(name), response.splitlines()[1]):
                record["outcome"] = "conflicting-write" if conflict else "matching-write"
    return {}


def status(state, entries):
    rows = rules(entries)
    key = [state.get("epoch"), signature(rows)]
    current = state.get("behaviorCheck") or {}
    calls = list(current["calls"].values()) if current.get("key") == key else []
    latest = calls[-1] if calls else {}
    provenance = state.get("behaviorSources") or {}
    receipts = provenance.get("receipts", {}) if provenance.get("key") == key else {}
    counts = (sum(v == "context" for v in receipts.values()),
              sum(v == "delivery" for v in receipts.values()))
    fallback = state.get("behaviorProbeFallback") == state.get("epoch")
    scope = ("local-reference-returned; delivery unverified" if fallback or
             state.get("behaviorReturned") == state.get("epoch") else "see scoped recovery receipts")
    scope += "; use evidence: " + latest.get("exposure", "unknown")
    if state.get("behaviorProbeKey"):
        scope += "; automatic recall prompt: 1/1; duplicate prompts suppressed: %d" % state.get("behaviorSkipped", 0)
    else:
        scope += "; no scoped automatic recall-prompt receipt"
    scope += "; billed model tokens unknown"
    return ("\n[行为核验] scoped literal rules: original-retained=%d; later-peer-delivery=%d (unobserved is unknown). recovery: %s; 可核文件规则 %d；动作前意图 %s；本次工具结果 %s；"
            "没有相关动作回执时，是否采用为未知；一致不等于证明独立记得或获得权限。"
            % (*counts, scope, len(rows), latest.get("intent", "unknown") if latest.get("pre") else "unknown", latest.get("outcome", "unknown")))
