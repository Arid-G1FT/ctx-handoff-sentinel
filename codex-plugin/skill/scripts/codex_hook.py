#!/usr/bin/env python3
"""Codex lifecycle adapter: collect evidence and request recall, never call a model."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sqlite3
import sys
import time

import session_state as sessions
import runtime_status
import shell_writes
import recovery
import delivery
import behavior_check
import context_card


def plain_request(prompt):
    """Only plain user requests. Never collect tool output, attachments or approval envelopes."""
    if not isinstance(prompt, str):
        return ""
    text = prompt.strip()
    # Only the host-style leading envelope may delimit the user's request.
    # A quoted marker in ordinary prose is not a role boundary.
    if "## My request:" in text:
        if not text.startswith(("<", "# Files mentioned", "## My request:")):
            return ""
        _, _, text = text.partition("## My request:")
        text = text.strip()
        if "## My request:" in text:
            return ""
    if not text or text.startswith(("<", "/", "# AGENTS.md", "~~~", "# Files mentioned")):
        return ""
    text = re.split(r"\n\s*<(?:image|file|attachment|environment_context)\b", text, maxsplit=1)[0].strip()
    return text


def task_request(text):
    from project_notes import SENSITIVE
    if len(text) >= 512 or SENSITIVE.search(text):
        return ""
    if "```" in text or "~~~" in text:
        return ""
    if re.fullmatch(r"(?:继续(?:开发|执行|工作)?|好的?|收到|确认|同意|可以|是|否|ok|yes|no|continue|go on)[。.!！]*", text, re.I):
        return ""
    # Skip sensitive labels even when the value is short or has no separator.
    if re.search(r"(?i)\bpin\s*[:=]?\s*\d{4,}|\S+@\S+\.\S+|api[_ -]?key|password|passwd|secret|token|"
                 r"authorization|bearer|密码|口令|密钥|凭据|验证码|(?:sk-|ghp_|github_pat_)[\w-]{8,}|BEGIN .*PRIVATE KEY", text):
        return ""
    return text


def record_request(state, text, turn_id, switch):
    if turn_id and (turn_id in state.get("taskSwitches", []) or
                    any(r.get("turn") == turn_id for r in state.get("taskRequests", []))):
        return
    if switch:
        sessions.begin_task(state)
        if turn_id:
            state["taskSwitches"] = (state.get("taskSwitches", []) + [turn_id])[-16:]
    if not text:
        return
    if switch and len(switch[1]) <= 160 and not context_card.natural_task.mentions_reference(switch[1]):
        sessions.add_pin(state, switch[1], "UserPromptSubmit", kind="objective")
    # Store these fields only in the versioned typed slot; never duplicate
    # an old or rejected value in a pinned goal or unversioned request record.
    if context_card.natural_task.mentions_reference(text):
        text = "\n".join(s for _, s in context_card.natural_task.segments(text)
                         if not context_card.natural_task.mentions_reference(s))
        if not text:
            return
    requests = state.setdefault("taskRequests", [])
    requests.append({"text": text.splitlines()[0], "turn": turn_id, "at": time.time()})
    del requests[:-16]
    # A user-provided label is authoritative. Never infer progress or decisions from a tool call.
    labels = {"目标": "objective", "任务目标": "objective", "进度": "progress", "当前进度": "progress",
              "决策": "decision", "决定": "decision", "objective": "objective", "goal": "objective",
              "progress": "progress", "decision": "decision"}
    for line in text.splitlines()[:16]:
        match = re.fullmatch(r"\s*([\w ]+?)\s*[:：]\s*(.{1,160})", line)
        if not match or not (kind := labels.get(match[1].casefold())) or not match[2].strip():
            break  # Do not interpret a pasted note below the user's own request.
        sessions.add_pin(state, match[2], "UserPromptSubmit", kind=kind)
    if any(p.get("kind") == "objective" for p in state["pins"]):
        return
    clause = re.split(r"[，。；,;\n]", text, 1)[0].strip()
    goal = re.fullmatch(r"(?:本次)?(?:任务)?目标是\s*(.+)", clause)
    clause = goal[1] if goal else re.sub(r"^(?:请(?:你)?|帮我|按这个方案|please\s+)", "", clause, flags=re.I)
    if 2 <= len(clause) <= 160 and (goal or re.match(
        r"^(?:修复|实现|增加|新增|开发|重构|更新|检查|审核|审查|完善|生成|创建|编写|修改|优化|分析|测试|排查|设计|整理|"
        r"(?:fix|add|implement|build|create|update|review|audit|write|test|refactor|analyze)\b)", clause, re.I
    )) and not clause.endswith(("?", "？")):
        sessions.add_pin(state, clause, "UserPromptSubmit", kind="objective")


def natural_revision(state):
    return tuple((f["source"], f["status"]) for f in state.get("naturalFacts", ()))


def direct_writes(tool, arguments):
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            arguments = {"patch": arguments}
    if not isinstance(arguments, dict):
        return []
    if tool in ("Write", "Edit", "write_file", "edit_file", "str_replace_editor"):
        path = arguments.get("file_path") or arguments.get("path")
        return [path] if isinstance(path, str) else []
    if tool == "apply_patch":
        patch = arguments.get("patch") or arguments.get("input") or arguments.get("command") or ""
        if not isinstance(patch, str):
            return []
        prefixes = ("*** Add File: ", "*** Update File: ", "*** Delete File: ", "*** Move to: ")
        return [line[len(prefix):] for line in patch.splitlines() for prefix in prefixes if line.startswith(prefix)]
    return []


def failed(response):
    if isinstance(response, dict):
        return response.get("isError") is True or response.get("success") is False or response.get("exit_code", 0) not in (0, None)
    if isinstance(response, str):
        code = re.search(r"(?m)^(?:Exit code: |Process exited with code )(-?\d+)", response)
        return bool(code and code[1] != "0")
    return False


def patch_succeeded(response):
    if isinstance(response, dict):
        return not failed(response) and (response.get("success") is True or response.get("exit_code") == 0)
    return isinstance(response, str) and not failed(response) and "Success. Updated the following files:" in response


def context(event, text):
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def prompt(session_id, reason, root, epoch, state_dir=None):
    script = Path(__file__).resolve().with_name("guard.py")
    directory = sessions.state_directory(state_dir).resolve()
    # Do not reveal the stored evidence in the recall prompt.
    return (
        f"[ctx-guard] {reason}. Draft a JSON report in memory before reading files, history, pins or evidence. "
        f'Include "sessionId": "{session_id}", "epoch": {epoch}, '
        '"objective" (string), "inProgress" (array), "decisions" (array of strings or objects with "decision"), '
        '"constraints" (array of objects with "text", "source", "certain"), '
        '"nextStep" (string), "verify" (array of planned command strings), and "unknowns" (array). '
        'Recall each fact and constraint separately in its recorded wording. Compare the next step with user authorization. '
        'Include phase and constraint ruleId/version if known. A report cannot change the confirmed phase or rules. '
        'List every write you can identify before lookup in "files" (objects with "path", "change", "reason"), not just examples. '
        'Use [] if none, mark fileListStatus partial when unsure. Never add later lookups to this first report. '
        'For other worktrees give absolute paths. Distinguish later progress from missing facts. '
        "Pass the in-memory JSON to stdin in one tool call. In the current shell and sandbox, pass arguments literally. "
        f'Run "{sys.executable}" -B "{script}" --root "{root}" --session "{session_id}" --epoch {epoch} '
        f'--state-dir "{directory}" --report - --save-report. '
        "If storage is known unwritable, use --read-only in place of --save-report. "
        "If this epoch was checked without storage, skip automatic reminders. "
        "For a format error, make one correction using the same recall. On a stale epoch, await the current check. "
        "Continue authorized work during pending checks or storage failures, without retries, access requests or escalation. "
        "Report health separately from fileListStatus and the five file counts. "
        "Show first-report matches and their overlap with earlier references separately. Independent recall is unverified. "
        "Separate verified compact references from post-compact deliveries. Zero confirmed does not imply loss. "
        "Git names only reidentify paths. Separate the last observed operation (names only, partial, full or unknown) from per-file single full, same-version cumulative, partial and unknown. Show ranges and cross-version warnings. Never mix versions or label a cumulative result as one full return. Missing evidence is unknown. Use --reconcile only for remaining independently verified gaps. "
        "Do not search chats, infer encrypted content, or backfill recall. "
        "If unassessed, say independent task evidence is missing. "
        "On red, identify the specific conflict or missing boundary. Do not infer context exhaustion. "
        "Pause only affected actions on red. Ask about handoff only for a repeated conflict flagged by the report. "
        "Wait for explicit confirmation before writing or invoking a handoff skill."
    )


def handle(payload, state_dir=None):
    event = payload.get("hook_event_name")
    agent = payload.get("agent_id")
    # Subagents share the parent's session id, but only contribute attributed file writes.
    if agent is not None and (not isinstance(agent, str) or not agent or event != "PostToolUse"):
        return {}
    session_id = payload.get("session_id")
    root = payload.get("cwd")
    if not isinstance(session_id, str) or not isinstance(root, str):
        raise ValueError("Codex hook input must include session_id and cwd")
    tool_cwd = root
    shell = event == "PostToolUse" and payload.get("tool_name") in ("Bash", "exec_command", "shell", "shell_command")
    read = shell_writes.read_request(payload.get("tool_input"), tool_cwd) if shell else None
    command = None
    query = None
    share = None
    budget = None
    if event == "UserPromptSubmit" and isinstance(payload.get("prompt"), str):
        budget = re.fullmatch(r"(?:/?guard|\$ctx-guard) budget(?: (.*))?", payload["prompt"].strip(), re.I)
        share = re.fullmatch(r"(?:/?guard|\$ctx-guard) share(?: (.*))?", payload["prompt"].strip(), re.I)
        # An explicit project note belongs to a separate store. It must never
        # flow through task_request, a recall answer, or automatic recovery.
        memory = re.fullmatch(r"(?:/?guard|\$ctx-guard) memory(?:\s(.*))?", payload["prompt"].strip(), re.I | re.S)
        transfer = re.fullmatch(r"(?:/?guard|\$ctx-guard) transfer(?: (.*))?", payload["prompt"].strip(), re.I)
        if transfer:
            from portable_transfer import execute
            try:
                state = sessions.load(session_id, root, state_dir)
            except (ValueError, OSError, sqlite3.Error, sessions.SessionNotInitialized):
                state = None
            reply = (sessions.mutate(session_id, root, lambda s: execute(
                transfer[1] or "", s, tool_cwd, payload.get("turn_id")), state_dir)
                if state else {"status": "blocked", "reason": "current-task-unknown"})
            # Previews and selection lists are for the owner, not model context.
            result = json.dumps(reply, ensure_ascii=False)
            if reply.get("status") == "accepted-reference" and not (transfer[1].startswith("accept ") and reply.get("alreadyAccepted")):
                return context(event, "Owner-selected reference data. No actions authorized; original evidence unverified.\n" + result)
            return {"systemMessage": result}
        if memory:
            from project_notes import execute
            try:
                state = sessions.load(session_id, root, state_dir)
            except (ValueError, OSError, sqlite3.Error, sessions.SessionNotInitialized):
                return {"systemMessage": "当前项目范围未确认，未访问项目记忆。"}
            if state.get("pending") or state.get("closed"):
                return {"systemMessage": "请在首报完成后的当前主会话中查询项目记忆。"}
            return {"systemMessage": execute(memory[1] or "", state, state_dir)}
        if re.search(r"(?:\bguard|\$ctx-guard)\s+memory\b", payload["prompt"], re.I):
            return {"systemMessage": "项目记忆命令须单独输入。未处理或加入任务卡。"}
        query = re.fullmatch(r"(?:/?guard|\$ctx-guard) (card|pack|panel|(?:find|read)(?: .*)?)", payload["prompt"].strip(), re.I)
        match = re.fullmatch(r"(?:/?guard|\$ctx-guard)(?:\s+(status|状态|show|check))?",
                             payload["prompt"].strip(), re.IGNORECASE)
        if match:
            command = (match[1] or "status").casefold()
    plain = plain_request(payload.get("prompt")) if event == "UserPromptSubmit" and not command else ""
    switch, task_text, source_offset = context_card.natural_task.owned_scope(plain)
    request = task_request(task_text) if task_request(plain) else ""
    source = payload.get("source", "late") if event == "SessionStart" else "late"

    def request_check(state):
        # Structural triggers can recur without any new task input or file evidence.
        # Cap automatic model requests for that same observed baseline. A manual check stays available.
        if state.get("pending") == "context compacted" and context_card.same_scope(state, tool_cwd):
            rows = list(context_card.entries(state))
            if rows:
                key = behavior_check.signature([state.get("cardBranch"), rows, state.get("fileRevision", 0)])
                if state.get("behaviorProbeKey") == key:
                    state["behaviorSkipped"] = min(65535, state.get("behaviorSkipped", 0) + 1)
                    if state.get("behaviorProbeEpoch") == state["epoch"]:
                        # Never leak the card into a pending first measurement.
                        # Suppress reminders, not the outstanding report or unrelated work.
                        state["behaviorPendingSilenced"] = state["epoch"]
                        return {}
                    state["pending"] = None
                    state.pop("restoreAfterReport", None)
                    state["behaviorProbeFallback"] = state["epoch"]
                    return context(event, "[ctx-guard] Unchanged scope; no additional automatic model check. "
                                   "Recall and use are unverified. Current references only:\n" + context_card.pack(state))
                state["behaviorSkipped"] = 0
                state["behaviorProbeKey"] = key
                state["behaviorProbeEpoch"] = state["epoch"]
        state["recallPromptCount"] = state.get("recallPromptCount", 0) + 1
        state["lastRecallPromptSeq"] = state.get("promptSeq", 0)
        return context(event, prompt(session_id, state["pending"], state["root"], state["epoch"], state_dir))

    def update(state):
        if event == "UserPromptSubmit" and not command and not query and state.get("transferOffered") and not re.fullmatch(
                r"(?:continue|proceed|继续|请继续|继续执行|继续推进|下一步)[.!！。]?", str(payload.get("prompt", "")).strip(), re.I):
            from portable_transfer import invalidate
            invalidate(state, tool_cwd)
        if agent and state.get("closed"):
            return {}
        if not agent:
            record = {"event": event, "source": source, "at": time.time(), "version": runtime_status.VERSION}
            state["events"] = (state["events"] + [record])[-40:]
            state.setdefault("hookObservations", {})[event] = record
        if event in ("SessionStart", "SessionEnd") or command == "check":
            state.pop("sharedEntry", None)
            state.pop("deliveryWindow", None)
            if source != "compact":
                state.pop("compactCursor", None)
        if event == "SessionStart":
            if source == "startup" and state["source"] == "prompt":
                state["source"] = "startup"
                state["complete"] = (not state["shared"] and bool(state["head"])
                                     and state.pop("promptBaselineComplete", False))
            if source == "compact":
                state.pop("behaviorProbeFallback", None)
                state.pop("restoreAfterReport", None)
                seq = state.get("promptSeq", 0)
                checked = (state.get("lastAssessment") or {}).get("promptSeq") == seq
                prompted = state.get("lastRecallPromptSeq") == seq
                already_deferred = state.get("deferUntilPrompt", False)
                state.pop("liveReads", None)
                state["epoch"] += 1
                delivery.begin(state, payload.get("transcript_path"))
                sessions.advance_revision(state)
                state["pending"] = "context compacted"
                state["recallPromptCount"] = 0
                state["deferUntilPrompt"] = checked or prompted
                if state["deferUntilPrompt"]:
                    if already_deferred:
                        return {}
                    stale = ("ctx-guard: another compaction made the previous check stale. "
                             "Continue authorized work and defer the automatic recheck until the next user message.")
                    return {"systemMessage": stale, **context(event, stale)}
                return request_check(state)
            elif source in ("startup", "resume", "fork"):
                script = Path(__file__).resolve().with_name("session_state.py")
                directory = sessions.state_directory(state_dir).resolve()
                text = (
                    "[ctx-guard] User requests and simple goals are collected locally. Clarify the objective if needed. "
                    "Pin important constraints. "
                    "At milestones, record the current progress and key decisions, one fact per pin. "
                    f'Use "{sys.executable}" -B "{script}" pin --session "{session_id}" --root "{state["root"]}" '
                    f'--state-dir "{directory}" --best-effort --kind KIND --text "..." --source "...". '
                    "Use objective, progress, decision, constraint (verbatim), or critical (verbatim lasting prohibition "
                    "or approval requirement). Use --new-task with objective only when the user explicitly switches tasks. "
                    "Pin phase limits separately from lasting restrictions. With explicit user evidence only, use "
                    "phase --phase NAME --source user:ID --confirmed. Scope pins via --phase NAME and version them "
                    "with --rule-id ID --version N. Replacements require --replaces OLD --confirmed and a new user source. "
                    "Previous task authorizations do not carry over. Pass arguments literally in the current sandbox. "
                    "For unavailable storage, keep facts in context and skip pins, retries, access requests and escalation. "
                    "Automatic recall follows compaction. Use guard status or guard show to display status, "
                    "and guard check for a manual check."
                )
                if source == "resume" and not state["pending"] and context_card.same_scope(state, tool_cwd):
                    state.pop("restoreAfterReport", None)
                    text += "\n[ctx-guard] 同一会话恢复参考，未经人工抽验\n" + context_card.pack(state)
                return context(event, text)
        elif event == "PreToolUse":
            if not state.get("closed") and context_card.same_scope(state, tool_cwd):
                return behavior_check.check(state, context_card.entries(state), payload, True)
        elif event == "PostToolUse":
            if not agent and payload.get("tool_name") in behavior_check.SIGNALS and not state.get("closed") and context_card.same_scope(state, tool_cwd):
                behavior_check.check(state, context_card.entries(state), payload, False)
            tool_id = payload.get("tool_use_id")
            if agent and tool_id:
                tool_id = f"{agent}:{tool_id}"
            if not tool_id or tool_id not in state["seenTools"]:
                tool = payload.get("tool_name")
                response = payload.get("tool_response")
                arguments = payload.get("tool_input")
                if read:
                    # A literal read needs no workspace refresh, even if its output is unusable.
                    if not agent:
                        recovery.observe_content(state, read, response, tool_id)
                elif shell:
                    prompt_event = state.get("hookObservations", {}).get("UserPromptSubmit", {})
                    paths, uncertain = shell_writes.collect(arguments, response, tool_cwd,
                                                            since=prompt_event.get("at", state.get("createdAt")))
                else:
                    success = patch_succeeded(response) if tool == "apply_patch" else not failed(response)
                    paths = direct_writes(tool, arguments) if success else []
                    paths = [str(Path(tool_cwd) / path) for path in paths]
                    uncertain = success and not paths
                if not read:
                    sessions.refresh(state, paths, agent_id=agent, method="shell" if shell else "native",
                                     uncertain=uncertain, inferred=shell and isinstance(response, str) and not response.strip())
                    if shell and not agent:
                        recovery.observe_shell(state, arguments, response, tool_cwd, tool_id)
                if tool_id:
                    state["seenTools"] = (state["seenTools"] + [tool_id])[-512:]
                    if (agent and isinstance(payload.get("tool_use_id"), str) and payload["tool_use_id"].strip()
                            and (sent := context_card.consume(state, agent, tool_cwd))):
                        return context(event, sent)
                if (not agent and not state.get("closed") and not state["pending"]
                        and state.get("restoreAfterReport") == state["epoch"]
                        and context_card.same_scope(state, tool_cwd)):
                    state.pop("restoreAfterReport")
                    state["behaviorReturned"] = state["epoch"]
                    return context(event, "[ctx-guard] 首报后补回的任务参考，未经人工抽验。不得回填首报。\n"
                                   + context_card.pack(state))
        elif event == "PostModelRequest":
            delivery.compact_response(state, payload)
            usage = payload.get("token_usage")
            if isinstance(usage, dict):
                state["tokenUsage"] = {key: value for key, value in usage.items()
                                       if type(value) is int and value >= 0}
        elif event == "UserPromptSubmit":
            duplicate = (payload.get("turn_id") in state.get("taskSwitches", []) or
                         any(r.get("turn") == payload.get("turn_id") for r in state.get("taskRequests", [])))
            record_request(state, request, payload.get("turn_id"), switch)
            if request and (not payload.get("turn_id") or not duplicate):
                before = (list(state.get("contextHints", [])), natural_revision(state), state.get("hintOverflow"))
                context_card.collect(state, request, payload.get("turn_id"), tool_cwd, source_offset)
                if before != (state.get("contextHints", []), natural_revision(state), state.get("hintOverflow")):
                    sessions.advance_revision(state)
            state["promptSeq"] = state.get("promptSeq", 0) + 1
            state["deferUntilPrompt"] = False
            if command == "check":
                state.pop("restoreAfterReport", None)
                # Give each explicitly requested report its own path.
                sessions.advance_revision(state)
                state["pending"] = "user requested a manual check"
                state["recallPromptCount"] = 0
                return request_check(state)
            if (state["pending"] and state.get("recallPromptCount", 1) < 2 and not (
                    state["pending"] == "context compacted" and state.get("behaviorPendingSilenced") == state["epoch"])):
                # Legacy pending checks already had an initial notification.
                state.setdefault("recallPromptCount", 1)
                return request_check(state)
        elif event == "SessionEnd":
            state["closed"] = True
        return {}

    try:
        try:
            state = sessions.load(session_id, None, state_dir)
            root = state["root"]
        except sessions.SessionNotInitialized:
            state = None
            if agent or read or event == "PreToolUse":
                return {}
            if event == "UserPromptSubmit" and command is None and not query:
                if not request:
                    return {}
                source = "prompt"
        if budget:
            if not state or state.get("closed") or state.get("pending") or not context_card.same_scope(state, tool_cwd):
                return context(event, "当前任务范围或首报尚未确认，未计算摘要用量。")
            if budget[1] is None:
                return context(event, context_card.budget(state))
            return sessions.mutate(session_id, root, lambda s: context(
                event, context_card.budget(s, budget[1])), state_dir)
        if share:
            if not state or sessions.canonical(tool_cwd) != state["root"]:
                return context(event, "当前会话范围未确认，未共享。")
            return sessions.mutate(session_id, root, lambda s: context(
                event, context_card.share(s, share[1] or "", tool_cwd, payload.get("turn_id"))), state_dir)
        if query:
            if state and state.get("closed"):
                return context(event, "会话已关闭，历史状态不能作为当前依据。")
            if state and state["pending"]:
                return context(event, "先完成首报，再查看当前任务材料。")
            if not state or not context_card.same_scope(state, tool_cwd):
                return context(event, "任务或分支范围未确认。请在原范围核对，切换任务用 新任务：目标。")
            answer = context_card.show(state, query[1])
            if query[1] == "panel" and state.get("epoch", 0) > 0:
                answer += behavior_check.status(state, context_card.entries(state))
            return context(event, answer)
        if command in ("status", "状态", "show"):
            summary = (sessions.display_status(state, detailed=command == "show", state_dir=state_dir, live=True)
                       if state else sessions.unavailable_status("本会话尚未初始化", live=True))
            return context(event, "Reply with this read-only ctx-guard status. Skip recall and handoff for this query. "
                                  "If storage failed since that record, qualify it as historical.\n" + summary)
        if command == "check" and state is None:
            return context(event, "ctx-guard: this session has not been initialized. Continue authorized work. "
                                  "A manual check is available once the startup hook records session evidence.")
        return sessions.mutate(session_id, root, update, state_dir, source=source)
    except (OSError, sqlite3.Error, ValueError, RuntimeError, AttributeError, KeyError, TypeError):
        if command in ("status", "状态", "show"):
            return context(event, "Reply with this status. Storage unavailable, skip retries and permission requests.\n"
                           + sessions.unavailable_status("账本不可用", live=True))
        if command or query or (event == "SessionStart" and source in ("startup", "resume", "fork", "compact")):
            return context(event, "ctx-guard: session evidence is unavailable. Skip the check and continue authorized work. "
                                  "Treat earlier assessments as historical. Do not retry or request permissions.")
        return {}


def main():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        result = handle(json.load(sys.stdin))
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception:
        # Malformed input or an unexpected observer failure cannot block Codex.
        print("{}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
