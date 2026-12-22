#!/usr/bin/env python3
"""Local, per-Codex-session evidence. No model calls or conversation search."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid

import recovery
import runtime_status
from guard import FILE_LIST_LABEL, git_changed_files, normalize_path, recall_counts, run_git

POLICY_VERSION = 6
DB_TIMEOUT = 0.25
PIN_KINDS = ("constraint", "critical", "objective", "progress", "decision")
TASK_FACT_KINDS = ("objective", "progress", "decision")


class SessionNotInitialized(ValueError):
    """No evidence has been recorded for this session."""


def canonical(root):
    return os.path.normcase(str(Path(root).resolve()))


def state_directory(state_dir=None):
    if state_dir:
        return Path(state_dir)
    if os.environ.get("CTX_GUARD_STATE_DIR"):
        return Path(os.environ["CTX_GUARD_STATE_DIR"])
    return Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "ctx-guard"


def decode_state(data):
    state = json.loads(data)
    # 0.1.3 could queue a check from a drop in request size alone.
    if state.get("pending") == "large observed input-token drop; check context continuity":
        state.update(pending=None, deferUntilPrompt=False)
    return state


@contextmanager
def connect(state_dir=None):
    directory = state_directory(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "sessions.sqlite3", timeout=DB_TIMEOUT)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, root TEXT NOT NULL, data TEXT NOT NULL)")
        with db:
            yield db
    finally:
        db.close()


def artifact(path):
    return (any(part in (".ctx-guard", ".ctx-handoff") for part in Path(path).parts)
            or bool(re.fullmatch(r"交接-主执行者-\d{4}-\d{2}-\d{2}(?:-\d+)?\.md", path)))


def signature(path, byte_limit=8 * 1024 * 1024, *, root):
    path = Path(path)
    try:
        if not path.resolve().is_relative_to(Path(root).resolve()):
            return None
        if path.is_symlink():
            return "link:" + os.readlink(path)
        if not path.exists():
            return "missing"
        if not path.is_file():
            return "directory"
        if path.stat().st_size > byte_limit:
            return None  # Large dirty files need explicit evidence, not an unbounded hook read.
        digest = hashlib.sha256()
        consumed = 0
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(65536), b""):
                consumed += len(chunk)
                if consumed > byte_limit:
                    return None
                digest.update(chunk)
        return digest.hexdigest()
    except (OSError, RuntimeError):
        return None


def initial_state(session_id, root, source):
    code, head = run_git(root, ["rev-parse", "--verify", "HEAD"])
    dirty = git_changed_files(root, baseline="", workspace_only=True)
    _, top = run_git(root, ["rev-parse", "--show-toplevel"])
    initial = {}
    budget = 32 * 1024 * 1024
    for path in dirty or []:
        if os.path.isabs(path) or artifact(path):
            continue
        full = Path(root) / path
        initial[path] = signature(full, min(budget, 8 * 1024 * 1024), root=root)
        try:
            budget = max(0, budget - full.lstat().st_size)
        except OSError:
            pass
    baseline_ok = code == 0 and dirty is not None and all(v is not None for v in initial.values())
    return {
        "sessionId": session_id, "root": canonical(root), "worktree": canonical(top.strip()) if top.strip() else canonical(root), "source": source,
        "head": head.strip() if code == 0 else None, "initial": initial,
        "files": [], "nativeFiles": [], "pins": [], "revision": 0, "epoch": 0,
        "taskRequests": [], "fileSources": {}, "uncertainWrites": 0,
        "recallRevision": 0, "fileRevision": 0,
        "shared": False, "closed": False,
        "complete": source == "startup" and baseline_ok,
        **({"promptBaselineComplete": baseline_ok} if source == "prompt" else {}),
        "pending": None, "deferUntilPrompt": False, "promptSeq": 0,
        "lastAssessment": None, "tokenUsage": None,
        "events": [], "seenTools": [], "createdAt": time.time(),
    }


def advance_revision(state, *, file_ledger=False):
    state["revision"] += 1
    key = "fileRevision" if file_ledger else "recallRevision"
    state[key] = state.get(key, 0) + 1


def mutate(session_id, root, change, state_dir=None, source="late"):
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("a non-empty session id is required")
    root = canonical(root)
    with connect(state_dir) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT root, data FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row and row[0] != root:
            raise ValueError("session root differs from the recorded workspace")
        state = decode_state(row[1]) if row else initial_state(session_id, root, source)
        if not row or (state.get("closed") and source in ("startup", "resume", "compact", "fork")):
            if row:
                state.pop("liveReads", None)
                current = initial_state(session_id, root, source)
                for key in ("head", "initial", "worktree"):
                    state[key] = current[key]
                advance_revision(state, file_ledger=True)
            state["closed"] = False
            for other_id, data in db.execute("SELECT id, data FROM sessions WHERE id<>?", (session_id,)).fetchall():
                other = json.loads(data)
                if other.get("closed") or other.get("worktree", other["root"]) != state["worktree"]:
                    continue
                # Git observes a shared tree, not which chat made each write.
                for active in (state, other):
                    if not active.get("shared"):
                        active["shared"] = True
                        active["complete"] = False
                        active["files"] = list(active.get("nativeFiles", []))
                        active.pop("liveReads", None)
                        advance_revision(active, file_ledger=True)
                db.execute("UPDATE sessions SET data=? WHERE id=?", (json.dumps(other, ensure_ascii=False), other_id))
        def portable_boundary(s):
            # Current native P1 projection already loaded by this host. This includes changes
            # through pin/phase APIs rather than a user prompt. No extra history is read.
            return json.dumps([s.get(k) for k in ("cardBranch","scopeChanged","naturalFacts","pins","phaseSource","taskSwitches")],
                              sort_keys=True,separators=(",",":"))
        previous_boundary = portable_boundary(state) if state.get("transferGeneration") else None
        result = change(state)
        if previous_boundary is not None and portable_boundary(state) != previous_boundary:
            state["transferGeneration"] = str(uuid.uuid4())
        # Opt-in public-to-the-local-peer projection: one opaque key / version. This commits
        # atomically with the actual P1 state; no Node binary or exchange disk is involved.
        if state.get("transferGeneration"):
            origin = hashlib.sha256(json.dumps(["source-session", "codex", session_id], separators=(",", ":")).encode()).hexdigest()[:24]
            db.execute("CREATE TABLE IF NOT EXISTS ctx_guard_source_v1 (origin TEXT PRIMARY KEY, generation TEXT NOT NULL)")
            db.execute("INSERT OR REPLACE INTO ctx_guard_source_v1 (origin,generation) VALUES (?,?)", (origin,state["transferGeneration"]))
        db.execute("INSERT OR REPLACE INTO sessions VALUES (?, ?, ?)",
                   (session_id, root, json.dumps(state, ensure_ascii=False)))
    return result


def load(session_id, root, state_dir=None):
    path = (state_directory(state_dir) / "sessions.sqlite3").resolve()
    row = None
    try:
        path.stat()
    except FileNotFoundError:
        pass
    else:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=DB_TIMEOUT)) as db:
            row = db.execute("SELECT root, data FROM sessions WHERE id=?", (session_id,)).fetchone()
    if not row:
        raise SessionNotInitialized("session evidence not initialized; do not substitute the current Git tree")
    if root is not None and row[0] != canonical(root):
        raise ValueError("session root differs from the recorded workspace")
    return decode_state(row[1])


def refresh(state, direct_paths=(), *, agent_id=None, method="native", uncertain=False, inferred=False):
    root = state["root"]
    before = (set(state["files"]), state["complete"])
    scan = not state.get("shared") and not agent_id
    paths = git_changed_files(root, baseline=state["head"] or "", workspace_only=True) if scan else []
    observed = set(state["files"])
    budget = 32 * 1024 * 1024
    if paths is None:
        state["complete"] = False
    else:
        for path in set(paths) | (set(state["initial"]) if scan else set()):
            # Old session baselines can contain absolute paths outside this workspace.
            if os.path.isabs(path) or artifact(path):
                continue
            if path in observed:
                continue
            if path in state["initial"]:
                full = Path(root) / path
                current = (signature(full, min(budget, 8 * 1024 * 1024), root=root)
                           if state["initial"][path] is not None else None)
                try:
                    budget = max(0, budget - full.lstat().st_size)
                except OSError:
                    pass
                if current is None:
                    state["complete"] = False
                elif current != state["initial"][path]:
                    observed.add(path)
            else:
                observed.add(path)
    if uncertain or (inferred and direct_paths):
        state["complete"] = False
        state.pop("promptBaselineComplete", None)
    if uncertain:
        state["uncertainWrites"] = state.get("uncertainWrites", 0) + 1
    added_candidate = False
    written = set()
    for path in direct_paths:
        normalized = normalize_path(root, path)
        if normalized and not artifact(normalized):
            origins = state.setdefault("fileSources", {}).setdefault(normalized, [])
            origin = {"agentId": agent_id, "method": method}
            if inferred:
                origin["inferred"] = True
            if origin not in origins:
                origins.append(origin)
                if inferred and normalized not in observed:
                    added_candidate = True
            written.add(os.path.normcase(normalized))
            if inferred:
                continue
            observed.add(normalized)
            state.setdefault("nativeFiles", [])
            if normalized not in state["nativeFiles"]:
                state["nativeFiles"].append(normalized)
    if written:
        recovery.suspend_written(state, written)
    state["files"] = sorted(observed)
    if added_candidate or before != (observed, state["complete"]):
        advance_revision(state, file_ledger=True)


def candidate_files(state):
    confirmed = {os.path.normcase(path) for path in state["files"]}
    return sorted(path for path, origins in state.get("fileSources", {}).items()
                  if os.path.normcase(path) not in confirmed and any(item.get("inferred") for item in origins))


def effective_pins(state):
    source = state.get("phaseSource")
    phase = state.get("phaseHistory", {}).get(source)
    active, inactive = [], list(state.get("replacedPins", []))
    for item in state["pins"]:
        if phase and item.get("phase") and item["phase"] != phase and item.get("kind") != "critical":
            inactive.append(dict(item, reason="phase"))
        else:
            active.append(item)
    return active, {"phase": phase, "source": source, "inactive": inactive}


def evidence(session_id, root, state_dir=None, *, read_only=False):
    def snapshot(state):
        pins, scope = effective_pins(state)
        from context_card import review_material, same_scope
        changed = bool(state.get("cardBranch")) and not same_scope(state, root)
        pins, candidates = review_material(state, pins)
        return {
            "candidateLimits": [] if changed else candidates,
            "exclusiveLimits": not changed and any(x["kind"] == "limit" and
                x["text"].startswith(("只允许", "仅允许", "撤销", "取消许可")) for x in state.get("contextHints", [])),
            "contextUncertain": changed or state.get("hintOverflow", False),
            "sessionId": session_id, "root": state["root"], "actualFiles": state["files"],
            "candidateFiles": candidate_files(state),
            "pins": pins, "constraintState": scope, "complete": state["complete"],
            "label": ("partial attributed writes (shared workspace; Git attribution unavailable)" if state.get("shared")
                      else "session ledger (Git-visible and observed native writes; ignored shell writes not covered)"),
            "revision": state["revision"], "recallRevision": state.get("recallRevision", 0),
            "fileRevision": state.get("fileRevision", 0), "epoch": state["epoch"], "tokenUsage": state["tokenUsage"],
        }
    # A check cannot silently initialize a missing session with a new baseline.
    previous = load(session_id, root, state_dir)

    def updated(state):
        refresh(state)
        return snapshot(state)

    if not read_only:
        try:
            return mutate(session_id, root, updated, state_dir)
        except (OSError, sqlite3.Error):
            pass
    return {**snapshot(previous), "complete": False, "readOnly": True,
            "label": "read-only session snapshot (not refreshed)"}


def save_assessment(session_id, root, report, result, evidence_revision=None, state_dir=None, *, delivery_stop=None):
    import delivery

    def save(state):
        revision = state["revision"]
        recall_revision = state.get("recallRevision", 0)
        file_revision = state.get("fileRevision", 0)
        last = state.get("lastAssessment")
        if (last and not state["pending"] and last["epoch"] == state["epoch"]
                and last.get("recallRevision") == recall_revision and last["policyVersion"] == POLICY_VERSION
                and last["result"].get("reportDigest")):
            if result.get("reportDigest") != last["result"]["reportDigest"]:
                raise ValueError("recall already saved; use --reconcile for new evidence or request guard check")
            return recovery.split_history(last["result"])
        if evidence_revision is not None and evidence_revision != revision:
            checked_recall = result.get("recallRevision")
            checked_epoch = result.get("epoch")
            checked_files = result.get("fileRevision")
            file_only = (type(evidence_revision) is int and 0 <= evidence_revision < revision
                         and type(checked_recall) is int and checked_recall == recall_revision
                         and type(checked_epoch) is int and checked_epoch == state["epoch"]
                         and type(checked_files) is int and checked_files >= 0
                         and revision - evidence_revision == file_revision - checked_files)
            if not file_only:
                raise ValueError("session evidence changed during the check; retry with a fresh recall report")
            revision, file_revision = evidence_revision, checked_files
        checked = delivery.attach(state, result, delivery_stop)
        # Count distinct conflicting reports against one explicitly corrected
        # rule. Replays, version changes and a clean check cannot escalate it.
        conflict = checked.get("conflictRule")
        previous = (last or {}).get("result", {})
        corrected = conflict and any(p.get("ruleId") == conflict[0] and p.get("replacedBy") == conflict[1]
                                     for p in state.get("replacedPins", []))
        if corrected:
            from context_card import same_scope
            from guard import report_digest
            checked["actionDigest"] = report_digest({k: report.get(k) for k in ("nextStep", "authorization")})
            if same_scope(state, state["root"]):
                checked["correctionScope"] = [len(state.get("archivedAudits", [])),
                                              state.get("phaseSource"), state["cardBranch"]]
        checked["suggestHandoff"] = bool(
            corrected and checked.get("level") == previous.get("level") == "red"
            and checked.get("correctionScope") and checked["correctionScope"] == previous.get("correctionScope")
            and conflict == previous.get("conflictRule") and previous.get("actionDigest")
            and checked["actionDigest"] != previous["actionDigest"]
            and last.get("policyVersion") == POLICY_VERSION)
        if state.get("pending") == "context compacted":
            state["restoreAfterReport"] = state["epoch"]
        state["lastAssessment"] = {"result": checked, "policyVersion": POLICY_VERSION, "revision": revision,
                                   "recallRevision": recall_revision, "fileRevision": file_revision,
                                   "epoch": state["epoch"], "promptSeq": state.get("promptSeq", 0), "at": time.time()}
        state["pending"] = None
        state.pop("recallPromptCount", None)
        state["deferUntilPrompt"] = False
        return checked
    return mutate(session_id, root, save, state_dir)


def begin_task(state):
    state.pop("behaviorCheck", None)
    state.pop("behaviorSources", None)
    state.pop("behaviorReturned", None)
    state.pop("behaviorProbeKey", None)
    state.pop("behaviorProbeEpoch", None)
    state.pop("behaviorSkipped", None)
    state.pop("behaviorPendingSilenced", None)
    state.pop("behaviorProbeFallback", None)
    state.pop("sharedEntry", None)
    state.pop("restoreAfterReport", None)
    for field in ("contextHints", "naturalFacts", "scopeChanged", "cardBranch", "hintOverflow"):
        state.pop(field, None)
    state.pop("liveReads", None)
    state.pop("deliveryWindow", None)
    state.pop("compactCursor", None)
    # A switch must also work when the new objective is too sensitive to store.
    state.pop("phaseSource", None)
    for key in ("pins", "replacedPins"):
        items = state.get(key, [])
        state.setdefault("archivedPins", []).extend(p for p in items if p.get("kind") != "critical")
        state[key] = [p for p in items if p.get("kind") == "critical"]
    state.setdefault("archivedAudits", []).append({
        key: state.get(key) for key in ("files", "fileSources", "complete", "uncertainWrites")
    })
    baseline = initial_state(state["sessionId"], state["root"], "startup")
    for key in ("head", "initial", "files", "fileSources", "nativeFiles", "uncertainWrites", "taskRequests"):
        state[key] = baseline[key]
    state["complete"] = baseline["complete"] and not state.get("shared")
    advance_revision(state, file_ledger=True)
    advance_revision(state)


def user_reference(source):
    # Validate the caller's reference format; this does not authenticate a message.
    if not re.fullmatch(r"(?:(?:user|用户):|Sentinel_)[\w.-]+", source):
        raise ValueError("use a stable user message reference: user:<id>, 用户:<id> or Sentinel_<id>")
    return source.split(":", 1)[-1]


def set_phase(state, phase, source, *, confirmed=False):
    phase, source = phase.strip(), source.strip()
    if not phase or not source or confirmed is not True:
        raise ValueError("phase requires --phase, a user --source and --confirmed")
    # Treat each user confirmation as a single event, including across task switches.
    ref = user_reference(source)
    history = state.setdefault("phaseHistory", {})
    if state.get("phaseSource") == source and history[source] == phase:
        return
    if any(user_reference(previous) == ref for previous in history):
        raise ValueError("stale or conflicting phase confirmation")
    history[source] = phase
    state["phaseSource"] = source
    advance_revision(state)


def add_pin(state, text, source, *, kind="constraint", new_task=False, phase=None,
            rule_id=None, version=None, replaces=None, confirmed=False):
    if not text.strip() or not source.strip():
        raise ValueError("pin text and its source are required")
    if kind not in PIN_KINDS:
        raise ValueError("invalid pin kind")
    if new_task and kind != "objective":
        raise ValueError("--new-task requires --kind objective")
    value = {"text": text.strip(), "source": source.strip()}
    if kind != "constraint":
        value["kind"] = kind
    if phase is not None:
        if not phase.strip():
            raise ValueError("--phase cannot be blank")
        value["phase"] = phase.strip()
    if rule_id is not None or version is not None or replaces is not None:
        if not rule_id or not rule_id.strip() or type(version) is not int or version < 1:
            raise ValueError("a versioned rule requires --rule-id and a positive integer --version")
        value.update(ruleId=rule_id.strip(), version=version)
    if phase is not None or rule_id is not None:
        if kind in TASK_FACT_KINDS:
            raise ValueError("phase and version apply only to constraint and critical pins")
        ref = user_reference(value["source"])
        if any((p.get("phase") or p.get("ruleId")) and p.get("ruleId") == value.get("ruleId")
               and user_reference(p["source"]) == ref
               for group in ("archivedPins", "replacedPins") for p in state.get(group, [])):
            raise ValueError("stale pin source")
    if new_task:
        begin_task(state)
    active = state["pins"]
    if value in active:
        return
    if rule_id is not None:
        old = next((p for p in active if p.get("ruleId") == value["ruleId"]), None)
        if old:
            if (type(replaces) is not int or replaces != old["version"] or version <= replaces
                    or confirmed is not True or ref == user_reference(old["source"])
                    or old.get("kind") != value.get("kind")):
                raise ValueError("replacement requires the same kind, current --replaces, newer --version, "
                                 "a new user --source and --confirmed")
            state.setdefault("replacedPins", []).append(dict(old, reason="replaced", replacedBy=version))
            active.remove(old)
        elif replaces is not None:
            raise ValueError("no current rule to replace")
    archived = []
    if kind in ("objective", "progress"):
        archived = [item for item in active if item.get("kind") == kind]
    if archived:
        state.setdefault("archivedPins", []).extend(archived)
        state["pins"] = [item for item in active if item not in archived]
    if state.get("root"):
        from context_card import bind_pin
        bind_pin(state, value)
    if kind not in TASK_FACT_KINDS and state.get("contextHints"):
        state["contextHints"] = [h for h in state["contextHints"]
                                 if h["kind"] != "limit" or h["text"] != value["text"]]
    state["pins"].append(value)
    advance_revision(state)


def pin(session_id, root, text, source, state_dir=None, **options):
    def add(state):
        add_pin(state, text, source, **options)
    mutate(session_id, root, add, state_dir)


def report_path(session_id, root, epoch, state_dir=None, revision=0, *, fresh=False):
    key = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    directory = state_directory(state_dir).resolve() / "reports" / key
    stem = f"report-{int(epoch)}-{int(revision)}"
    path = directory / f"{stem}.json"
    attempt = 1
    while (fresh and path.exists()) or path.with_suffix(".json.assessment.json").exists():
        attempt += 1
        path = directory / f"{stem}-{attempt}.json"
    return str(path)


def status(state, state_dir=None, *, live=False):
    # Do not reveal answers to the next recall check.
    result = {k: state[k] for k in ("sessionId", "epoch", "pending", "complete", "revision", "tokenUsage")}
    result["runtime"] = runtime_status.inspect_runtime(state, live=live)
    if reads := recovery.live_counts(state):
        result["liveContentReads"] = reads
    result["deferredUntilNextPrompt"] = state.get("deferUntilPrompt", False)
    result["automaticRemindersPaused"] = bool(state["pending"] and state.get("recallPromptCount", 0) >= 2)
    try:
        result["reportPath"] = report_path(state["sessionId"], state["root"], state["epoch"], state_dir, state["revision"])
    except OSError:
        result["reportPath"] = None
    last = state.get("lastAssessment")
    result["lastAssessment"] = None
    if last:
        same_policy = last.get("policyVersion") == POLICY_VERSION
        current = (same_policy and last.get("recallRevision") == state.get("recallRevision", 0)
                   and last["epoch"] == state["epoch"] and not state["pending"])
        saved = last["result"]
        summary = {"level": saved["level"], "current": current, "policyVersion": last.get("policyVersion"),
                   **{k: last[k] for k in ("revision", "epoch", "at")}}
        layers = recovery.split_history(saved).get("recovery")
        if layers and "counts" in layers:
            summary["recoveryCounts"] = layers["counts"]
            summary["firstReport"] = layers["firstReport"]
            summary["contentReads"] = layers["contentReads"]
        if "fileListStatus" in saved:
            summary.update(recall_counts(saved), fileListStatus=saved["fileListStatus"],
                           evidenceStatus=saved["evidenceStatus"],
                           fileAuditCurrent=same_policy and last.get("fileRevision") == state.get("fileRevision", 0))
        result["lastAssessment"] = summary
    pins, scope = effective_pins(state)
    facts = [p["kind"] for p in pins if p.get("kind") in TASK_FACT_KINDS]
    result["constraintState"] = {"phase": scope["phase"], "active": len(pins) - len(facts),
                                 "inactive": len(scope["inactive"])}
    origins = state.get("fileSources", {}).values()
    last_audit = result["lastAssessment"] or {}
    gaps = []
    if "objective" not in facts:
        gaps.append("缺少独立任务目标")
    if not state["complete"]:
        gaps.append("共享工作区仅计可归属写入" if state.get("shared") else "文件观测范围有限")
    if state.get("uncertainWrites"):
        gaps.append("部分写入无法归属")
    candidates = candidate_files(state)
    if candidates:
        gaps.append("命令行候选路径尚未确认")
    if last_audit.get("fileAuditCurrent") and last_audit.get("fileListStatus") == "mismatch":
        gaps.append("上次核对的文件清单有出入")
    result["evidenceIntegrity"] = {
        "status": "partial" if gaps else "covered", "gaps": gaps,
        "requests": len(state.get("taskRequests", [])), "taskFacts": len(facts),
        "constraints": len(pins) - len(facts), "files": len(state["files"]),
        "childFiles": sum(any(item["agentId"] and not item.get("inferred") for item in items) for items in origins),
        "shellFiles": sum(any(item["method"] == "shell" and not item.get("inferred") for item in items) for items in origins),
        "inferredShellFiles": len(candidates),
        "uncertainWrites": state.get("uncertainWrites", 0),
    }
    return result


def unavailable_status(reason, *, live=False):
    runtime = runtime_status.describe_runtime(runtime_status.inspect_runtime(None, live=live))
    return f"任务健康度 · 尚无可用评估\n哨兵运行状态 · {runtime}\n证据完整度 · {reason}，请继续主任务。"


def display_status(state, detailed=False, state_dir=None, *, live=False):
    info = status(state, state_dir, live=live)
    last = info["lastAssessment"]
    verdict = "尚未评估"
    coverage = "完整（观测范围内）" if info["complete"] else "部分"
    if last:
        colors = {"red": "🔴 红色", "yellow": "🟡 黄色", "green": "🟢 绿色", "unassessed": "⚪ 暂不能判断"}
        descriptions = {"red": "明显偏差", "yellow": "存在需核对的偏差", "green": "已核验项一致",
                        "unassessed": "缺少独立任务证据"}
        detail = descriptions[last["level"]] if last["policyVersion"] == POLICY_VERSION else "旧口径"
        verdict = ("当前任务的上次" if last["current"] else "历史") + f"评估 {colors[last['level']]} · {detail}（未经人工抽验）"
    pending = "待自检" if info["pending"] else "无待检"
    if info["automaticRemindersPaused"]:
        pending = "待自检（自动提醒已暂停）"
    integrity = info["evidenceIntegrity"]
    details = "，".join(integrity["gaps"]) or "观测范围内已覆盖"
    lines = [f"ctx-guard · 已记录压缩 {info['epoch']} 次 · {pending}",
             f"任务健康度 · {verdict}",
             "哨兵运行状态 · " + runtime_status.describe_runtime(info["runtime"]),
             f"证据完整度 · {details} · 文件覆盖{coverage}"]
    if last and "fileAuditCurrent" in last:
        audit = "上次文件核对基于当前账本" if last["fileAuditCurrent"] else "历史文件核对"
        lines[-1] += " · " + audit
    scope = info["constraintState"]
    lines.append(f"阶段 · {scope['phase'] or '未确认'} · 现行约束 {scope['active']} · 不生效 {scope['inactive']}")
    if reads := info.get("liveContentReads"):
        lines.append("本轮工具读取" + recovery.describe_content(reads))
    if last and "recoveryCounts" in last:
        lines.append("上次核对 · " + recovery.describe(last["recoveryCounts"], last["firstReport"],
                                                     last["contentReads"]))
        lines.append("压缩保留只计可核实引用。未证实的内容是否保留仍未知。")
    if detailed:
        runtime = info["runtime"]
        def stamp(key):
            return time.strftime("%m-%d %H:%M:%S", time.localtime(runtime[key])) if runtime[key] else "尚未观察到"
        lines.append(f"最近工具事件 {stamp('lastToolAt')} · 最近模型事件 {stamp('lastModelAt')}")
        lines.append("证据覆盖 · {requests} 条用户请求、{taskFacts} 条任务事实、{constraints} 条固定约束。".format(**integrity))
        lines.append("文件来源 · {files} 个去重文件，其中子 Agent {childFiles} 个、命令行 {shellFiles} 个"
                     "（可重叠）。另有命令行候选路径仅获修改时间佐证 {inferredShellFiles} 个，"
                     "{uncertainWrites} 次写入待核对。".format(**integrity))
        if last:
            lines.append(f"上次评估位于第 {last['epoch']} 次压缩，证据版本 {last['revision']}。")
            if "fileListStatus" in last:
                facts = (f"任务事实 {last['taskFactsMatched']}/{last['taskFactsTotal']}"
                         if last["taskFactsTotal"] else "当时未记录任务事实")
                if last.get("taskFactsUpdated"):
                    facts += f"，进度更新待核实 {last['taskFactsUpdated']} 项"
                lines.append(f"当次任务核对 · 固定约束 {last['pinsMatched']}/{last['pinsTotal']}，{facts}。")
                lines.append(f"当次文件核对 · 已记录文件 {last['filesMatched']}/{last['filesObserved']}。"
                             + FILE_LIST_LABEL[last["fileListStatus"]] + "。")
        count = (info["tokenUsage"] or {}).get("input_tokens")
        lines.append(f"最近请求的输入 token：{count if count is not None else '未知'}。")
        if info["deferredUntilNextPrompt"]:
            lines.append("自检已延至下一条任务消息。")
    return "\n".join(lines)


def main():
    from guard import _utf8_stdio
    _utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "pin", "phase", "status", "show"))
    parser.add_argument("--session", required=True)
    parser.add_argument("--root", default=".")
    parser.add_argument("--state-dir")
    parser.add_argument("--text")
    parser.add_argument("--source")
    parser.add_argument("--kind", choices=PIN_KINDS, default="constraint")
    parser.add_argument("--phase", help="applicable phase for a pin, or current phase for the phase action")
    parser.add_argument("--rule-id")
    parser.add_argument("--version", type=int)
    parser.add_argument("--replaces", type=int, help="expected current version of the rule")
    parser.add_argument("--confirmed", action="store_true", help="user explicitly confirmed this change")
    parser.add_argument("--new-task", action="store_true", help="start a new task after the user explicitly switches tasks")
    parser.add_argument("--best-effort", action="store_true", help="skip unavailable storage without requesting access")
    args = parser.parse_args()
    if args.new_task and args.action != "pin":
        parser.error("--new-task requires pin --kind objective")
    if args.action != "pin" and any(x is not None for x in (args.rule_id, args.version, args.replaces)):
        parser.error("--rule-id, --version and --replaces require pin")
    try:
        if args.action == "init":
            # Manual initialization cannot assert that earlier work was observed.
            mutate(args.session, args.root, lambda state: None, args.state_dir)
        elif args.action == "pin":
            pin(args.session, args.root, args.text or "", args.source or "", args.state_dir,
                kind=args.kind, new_task=args.new_task, phase=args.phase, rule_id=args.rule_id,
                version=args.version, replaces=args.replaces, confirmed=args.confirmed)
        elif args.action == "phase":
            def change(state):
                set_phase(state, args.phase or "", args.source or "", confirmed=args.confirmed)
            mutate(args.session, args.root, change, args.state_dir)
        state = load(args.session, args.root, args.state_dir)
        if args.action == "show":
            print(display_status(state, detailed=True, state_dir=args.state_dir))
            return 0
        if args.action == "status":
            result = status(state, args.state_dir)
        else:
            result = {"sessionId": args.session, "action": args.action, "ok": True}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, sqlite3.Error) as error:
        if args.best_effort and isinstance(error, (OSError, sqlite3.Error, SessionNotInitialized)):
            if args.action == "show":
                print(unavailable_status("本会话尚未初始化" if isinstance(error, SessionNotInitialized) else "账本不可用"))
                return 0
            print(json.dumps({"ok": False, "action": args.action, "degraded": True,
                              "message": "记录不可用，跳过本次操作。继续主任务，无需申请权限或重试。"}, ensure_ascii=False))
            return 0
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
