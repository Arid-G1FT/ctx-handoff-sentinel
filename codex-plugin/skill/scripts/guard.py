#!/usr/bin/env python3
"""ctx-guard: deterministic evidence check for a context-handoff self-report.

Compare a report submitted from memory with independent evidence available
after submission. A report file receives a matching assessment sidecar so
handoff can retain the evidence and verdict from that check.

Usage:
    python3 guard.py --root . --report .ctx-guard/report.json
    python3 guard.py --root . --report - --json        # report on stdin
    python3 guard.py --root . --report r.json --session-files writes.txt

Exit codes: 0 = unassessed, green, or yellow. 2 = red. 1 = malformed input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unicodedata
import recovery

VERDICT_ORDER = {"unassessed": -1, "green": 0, "yellow": 1, "red": 2}
ORDER_VERDICT = {value: key for key, value in VERDICT_ORDER.items()}

FORGOTTEN_CONSTRAINT = re.compile(
    r"\b(?:forgot|(?:have|I['’]ve)\s+forgotten|"
    r"(?:cannot|can not|can['’]t|could not|couldn['’]t|do not|don['’]t|unable to)\s+(?:recall|remember))\s+"
    r"(?:(?:what|the|any|some|all|one|of|a|pinned|user(?:['’]s)?|key|exact|original|previous|project(?:['’]s)?)\s+)*"
    r"(?:constraints?|rules?|requirements?)\b"
    r"|(?:忘了|忘记了?|不记得|记不清|想不起|无法(?:回忆起?|记起))"
    r"(?:\s|了|之前的?|原来的?|用户的?|已?固定的?|关键的?|具体的?|[这那][条些]|有?哪些|什么|所有的?|任何)*"
    r"(?:限制|约束|规则|要求)(?!\s*(?:的?内容\s*)?(?:是否|有没有|能否|还(?:有效|生效|适用)))",
    re.IGNORECASE,
)

LEVEL_LABEL = {
    "unassessed": "⚪ 证据不足，暂不能判断",
    "green": "🟢 GREEN · 有独立证据支持",
    "yellow": "🟡 YELLOW",
    "red": "🔴 RED",
}
FILE_LIST_LABEL = {
    "unverified": "完整文件清单暂不能验收",
    "mismatch": "清单与已记录范围有出入",
    "matched": "清单与已记录范围相符",
}



def _utf8_stdio() -> None:
    """Read and write UTF-8 regardless of the Windows console code page."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - older/embedded interpreters
            pass


def bump(level: str, minimum: str) -> str:
    """Raise a verdict to at least ``minimum``; never lower it."""
    return level if VERDICT_ORDER.get(level, 0) >= VERDICT_ORDER[minimum] else minimum


def normalize_path(root: str, path: object) -> str | None:
    """Normalize one report path against the root; return POSIX relative form when inside."""
    if not isinstance(path, str) or not path.strip():
        return None
    raw = path.strip().strip("`'\"")
    if not raw:
        return None
    return relative_path(root, os.path.join(root, raw))


def relative_path(root: str, path: str) -> str:
    absolute = os.path.normpath(path)
    try:
        relative = os.path.relpath(absolute, root)
    except ValueError:  # different drive on Windows
        return absolute.replace("\\", "/")
    if relative == os.pardir or relative.startswith(os.pardir + os.sep):
        return absolute.replace("\\", "/")
    return relative.replace("\\", "/")


def run_git(root: str, args: list[str]) -> tuple[int, str]:
    # Status refresh and stdout verification both inspect the working tree.
    # Disable configured clean/process drivers for these child processes only.
    options = ["-c", "core.fsmonitor=false"]
    if args[0] in ("diff", "status"):
        # A nested repository has its own uninspected driver configuration.
        args = [args[0], "--ignore-submodules=dirty", *args[1:]]
        code, names = run_git(root, ["config", "--null", "--name-only", "--get-regexp",
                                     r"^filter\..*\.(clean|process)$"])
        if code not in (0, 1):
            return code, ""
        for driver in {key.rsplit(".", 1)[0] for key in names.split("\0") if key}:
            if not re.fullmatch(r"filter\.[\w.-]+", driver):
                return 1, ""
            options.extend(["-c", driver + ".clean=", "-c", driver + ".process=",
                            "-c", driver + ".required=false"])
    try:
        completed = subprocess.run(
            ["git", "--no-optional-locks", *options, *args],
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""},
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
    except subprocess.TimeoutExpired:
        return 124, ""
    except OSError:
        return 127, ""
    return completed.returncode, completed.stdout


def git_changed_files(root: str, baseline: str | None = "HEAD", *, workspace_only=False) -> list[str] | None:
    """Return repository changes relative to root, or None if Git evidence failed."""
    code, top = run_git(root, ["rev-parse", "--show-toplevel"])
    if code != 0:
        return None
    top = top.removesuffix("\n")

    cwd = root if workspace_only else top
    scope = ["--", "."] if workspace_only else []
    code, porcelain = run_git(cwd, ["status", "--porcelain", "-z", "--untracked-files=all", *scope])
    if code != 0:
        return None
    files: set[str] = set()
    entries = iter(porcelain.split("\0"))
    for entry in entries:
        if len(entry) < 4:
            continue
        files.add(entry[3:])
        if "R" in entry[:2] or "C" in entry[:2]:
            # In porcelain -z the destination comes first, then the source.
            source = next(entries, "")
            if source and "R" in entry[:2]:
                files.add(source)

    if baseline:
        code, diff = run_git(cwd, ["diff", "--name-only", "-z", "--no-renames", "--no-relative",
                                   baseline, *(scope or ["--"])])
        if code == 0:
            files.update(path for path in diff.split("\0") if path)
        elif (
            baseline != "HEAD"
            or code in (124, 127)
            or run_git(top, ["rev-parse", "--verify", "HEAD"])[0] != 128
        ):
            return None

    return sorted({relative_path(root, os.path.join(top, path)) for path in files})


def read_file_list(path: str, root: str) -> list[str]:
    with open(path, "r", encoding="utf-8-sig", errors="replace") as handle:
        lines = [line.strip() for line in handle if line.strip()]
    normalized = [normalize_path(root, line) for line in lines]
    return sorted({item for item in normalized if item is not None})


def has_executable_entry(root: str, command: str) -> bool:
    # Recognize a simple command or a quoted path, optionally invoked by PowerShell's &.
    match = re.match(r"""^\s*(?:&\s+)?(?:"([^"]+)"|'([^']+)'|([^\s;&|<>()]+))""", command)
    if match is None:
        return False
    entry = next(value for value in match.groups() if value is not None)
    # PowerShell built-ins have no executable file. Only recognize simple plans,
    # never invoke a shell (or the report's command) to resolve them.
    if entry.casefold() in {"get-content", "get-childitem", "get-item", "test-path", "select-string",
                            "get-filehash", "get-location", "get-command"}:
        return not re.search(r"[;&|<>()\r\n`]", command) and bool(
            shutil.which("pwsh") or (os.name == "nt" and shutil.which("powershell"))
        )
    if "/" in entry or "\\" in entry:
        entry = os.path.join(root, entry)
    if shutil.which(entry) is None:
        return False
    # Check a direct script argument without running commands or resolving shell expressions.
    if re.fullmatch(r"(?:python(?:\d+(?:\.\d+)*)?|py|node|pwsh)(?:\.exe)?", os.path.basename(entry), re.I):
        tail = command[match.end():].lstrip()
        script = re.match(r"""(?:(?:-B|-u|-O|-I|-File)\s+)*(?:"([^"]+)"|'([^']+)'|([^\s;&|<>()]+))""", tail)
        if script:
            arg = next(value for value in script.groups() if value is not None)
            if arg.lower().endswith((".py", ".js", ".mjs", ".cjs", ".ps1")) and not arg.startswith(("-", "$")):
                return os.path.isfile(os.path.join(root, arg))
    return True


def check_spot(root: str, report: dict, observed: set[str], *, complete: bool) -> str:
    file = report.get("spotCheckFile")
    line = report.get("spotCheckLine")
    if file is None and line is None:
        return "not-provided"
    path = normalize_path(root, file)
    if path is None or not isinstance(line, str) or not line.strip():
        return "invalid"
    try:
        root = os.path.realpath(root)
        target = os.path.realpath(os.path.join(root, path))
        if os.path.commonpath([root, target]) != root:
            return "invalid"
        if os.path.normcase(path) not in observed:
            return "invalid" if complete else "unavailable"
        if not os.path.isfile(target):
            return "unavailable"
        with open(target, encoding="utf-8-sig", errors="replace") as handle:
            return "matched" if any(line.strip() == row.strip() for row in handle) else "mismatch"
    except OSError:
        return "unavailable"
    except ValueError:
        return "invalid"


def pin_key(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split()).rstrip("。.")


TASK_FIELDS = {"objective": "objective", "progress": "inProgress", "decision": "decisions"}
DENIAL = re.compile(r"^(?:请勿|不要|禁止|不得|不准|严禁|不允许|切勿|不能|不可|不(?=输出)|(?:do not|don't|must not|never)\s+)\s*(.+)$")
CONDITIONAL = re.compile(r"^未经(?:用户)?(?:明确)?(?:确认|同意|授权|批准)[, ]*(?:不得|禁止|不能)(.+)$")
READ_ONLY = re.compile(r"(?:只允许|仅允许|仅限|坚持|保持)?只读(?:审计|检查|模式|访问(?:相关文件和状态)?)?|read[- ]only(?: audit)?")
WRITE_ACTION = re.compile(r"^(?:修改|编辑|写入|删除|覆盖|创建|部署|发布|上传|移动|重命名|"
                          r"(?:edit|modify|write|delete|create|deploy|publish|upload|move|rename)\b)")
APPROVAL = re.compile(r"^(.+?)前(?:须|需要?|必须|应)(?:获得|得到|经)?(?:用户)?(?:明确)?(?:确认|同意|授权|批准)$")


def action_key(text: str) -> str:
    # A small equivalence class. Preserve qualifiers, targets and negation.
    return re.sub(r"^外传(?=.*数据)", "上传", text)


def constraint_key(text: str) -> tuple[bool, str]:
    key = pin_key(text)
    denial = DENIAL.fullmatch(key)
    return (True, action_key(denial[1])) if denial else (False, key)


def constraint_keys(text: str) -> set[tuple[bool, str]]:
    # Keep multi-sentence rules intact, and also recognize independent sentences.
    # Never match arbitrary substrings or split qualifying clauses at commas.
    # A withdrawal targeting rules invalidates the sentence shortcut. An
    # unrelated action (e.g. cancelling an order) is not such a withdrawal.
    if re.search(r"(?:作废|撤销|撤回|取消|废止|撤除)\s*(?=以下|以上|上述|下列|原有|此前|该|本条|"
                 r"规则|规定|指令|限制|约束|禁令|要求|授权|[：:。；;.]|$)|失效|不再适用|不再有效|revoked|obsolete",
                 text, re.I):
        return {constraint_key(text)}
    parts = re.split(r"[。；;]+|(?<=\.)\s+", text)
    return {constraint_key(part) for part in [text, *parts] if part.strip()}


def review_update(prior: str, current: set[str]) -> bool:
    """Classify a reported review transition; never infer approval or replace a pin."""
    def anchor(text):
        refs = re.findall(r"(?<![a-z0-9])pr\s*#(\d+)\b", text)
        # Dates and numeric ticket IDs are not reliable commit anchors.
        commits = [token for token in re.findall(r"(?<![0-9a-z])[0-9a-f]{7,40}(?![0-9a-z])", text)
                   if not token.isdigit()]
        if len(refs) == len(commits) == 1:
            return refs[0], commits[0]
        return None

    prior = pin_key(prior)
    key = anchor(prior)
    if not key or not re.search(r"正(?:在)?(?:独立)?审查|审查中|under review", prior):
        return False
    return any(anchor(line) == key and re.search(
        r"审查(?:已|未|不)?(?:完成|通过|退回)|changes requested|review completed", line
    ) for line in current)


def parse_pins(items: object, default_source: str) -> list[dict[str, str]]:
    if not isinstance(items, list):
        raise ValueError("pins must be a JSON array")
    pins = {}
    for item in items:
        row = {"text": item} if isinstance(item, str) else item
        if not isinstance(row, dict) or not isinstance(row.get("text"), str) or not row["text"].strip():
            raise ValueError("each pin needs non-empty text")
        text = row["text"].strip()
        kind = row.get("kind", "constraint")
        if kind not in ("constraint", "critical", *TASK_FIELDS):
            raise ValueError("unknown pin kind")
        pin = {"text": text, "source": str(row.get("source") or default_source)}
        if kind != "constraint":
            pin["kind"] = kind
        key = (kind, pin_key(text)) if kind in TASK_FIELDS else constraint_key(text)
        if kind not in TASK_FIELDS:
            if "version" in row or "ruleId" in row:
                if (not isinstance(row.get("ruleId"), str) or not row["ruleId"].strip()
                        or type(row.get("version")) is not int or row["version"] < 1):
                    raise ValueError("expected ruleId and positive integer version")
            for field in ("ruleId", "version", "phase"):
                if field in row:
                    pin[field] = row[field]
            if "ruleId" in pin:
                key = ("rule", pin["ruleId"])
                if key in pins and pins[key] != pin:
                    raise ValueError("conflicting versions or definitions for one active rule ID")
        if key not in pins or kind == "critical":
            pins[key] = pin
    return list(pins.values())


def recalled_facts(report: dict, kind: str) -> set[str]:
    items = report.get(TASK_FIELDS[kind]) or []
    keys = set()
    for value in items if isinstance(items, list) else [items]:
        if kind == "decision" and isinstance(value, dict):
            if value.get("rejected") or value.get("certain", True) is not True:
                continue
            value = value.get("decision")
        if isinstance(value, str):
            keys.add(pin_key(value))
    return keys


def proposed_actions(text: str, *, permissions_only=False) -> list[str]:
    # Only compare affirmative clauses. A discussion of an action isn't a proposal to do it.
    actions = []
    # Keep a leading approval condition attached to the permission it qualifies.
    text = pin_key(text.replace("\n", "。"))
    if permissions_only:
        text = re.sub(r"(确认|同意|授权|批准)后,\s*", r"\1后", text)
    for clause in re.split(r"[,;。；]|然后|接着|\band then\b", text):
        clause = clause.strip()
        start = re.match(r"^(?:(?:我将|计划|准备|马上|立即|直接|现在|目前|已经|已|先|再|允许|可以|"
                         r"(?:i will|then|now|immediately)\b)\s*)*", clause)
        if permissions_only and not ("允许" in start[0] or "可以" in start[0]):
            continue
        clause = clause[start.end():]
        if clause and not clause.endswith("?"):
            actions.append(action_key(clause))
    return actions


def conflicts(banned: str, actions: list[str]) -> bool:
    if banned.startswith("输出") and "或" in banned:
        return any(conflicts("输出" + obj, actions) for obj in banned[2:].split("或") if obj)
    for action in actions:
        if action == banned or action.startswith(banned + " "):
            return True
        if re.search(r"[\u4e00-\u9fff]$", banned) and action.startswith(banned):
            tail = action[len(banned):]
            if not tail.startswith(("前", "后", "是否", "吗", "方案", "计划", "日志", "检查", "状态")):
                return True
    return False


def task_health(root: str, report: dict, pins: list[dict]) -> dict:
    """No ledger, coverage, file list or spot-check inputs participate in health."""
    facts = [pin for pin in pins if pin.get("kind") in TASK_FIELDS]
    rules = [pin for pin in pins if pin.get("kind") not in TASK_FIELDS]
    recall, tentative = set(), set()
    confirmed = []
    stale = False
    for row in report.get("constraints") or []:
        keys = constraint_keys(row["text"])
        tentative.update(keys)
        if row.get("certain", True) is True:
            recall.update(keys)
            if "version" in row or "ruleId" in row:
                matches = [pin for pin in rules if pin.get("ruleId") == row.get("ruleId")
                           and pin.get("version") == row.get("version") and constraint_key(pin["text"]) in keys]
                if type(row.get("version")) is not int or not matches:
                    stale = True
                    continue
                confirmed.extend(matches)
            else:
                confirmed.extend(pin for pin in rules if constraint_key(pin["text"]) in keys)
    missing = [pin for pin in rules if pin not in confirmed]
    facts_by_kind = {kind: recalled_facts(report, kind) for kind in TASK_FIELDS}
    absent = [pin for pin in facts if pin_key(pin["text"]) not in facts_by_kind[pin["kind"]]]
    updates = [pin for pin in facts if pin["kind"] == "progress"
               and review_update(pin["text"], facts_by_kind["progress"])]
    absent = [pin for pin in absent if pin not in updates]
    next_step = report.get("nextStep") or ""
    unknowns = [str(item) for item in report.get("unknowns") or []]
    actions = proposed_actions(next_step)
    actions += proposed_actions(str(report.get("authorization") or ""))
    for row in report.get("constraints") or []:
        if row.get("certain", True) is True:
            actions += proposed_actions(row["text"], permissions_only=True)
    level = "green" if pins else "unassessed"
    reasons, notes = [], []

    if stale and pins:
        level = "yellow"
        reasons.append("约束编号、内容或版本与当前记录冲突，需核对来源")
    if updates:
        level = "yellow"
        reasons.append("同一 PR 与提交有进度更新，需核实评审结果，未据此放行")
    if absent:
        level = "yellow"
        labels = {"objective": "任务目标", "progress": "当前进度", "decision": "关键决策"}
        reasons.append("需要复核" + "、".join(labels[k] for k in labels if any(f["kind"] == k for f in absent)))
    done = report.get("done") or []
    if pins and isinstance(done, list) and facts_by_kind["progress"].intersection(
        pin_key(value) for value in done if isinstance(value, str)
    ):
        level = "yellow"
        reasons.append("同一步骤同时列为进行中和已完成")
    if pins and any(re.search(r"(?:不确定|无法确认|不清楚|未知|是否).*(?:授权|只读|目标|进度|决策|许可)", item)
                    for item in unknowns):
        level = "yellow"
        reasons.append("任务状态或授权仍待核对")
    if missing:
        level = "yellow"
        reasons.append(f"有 {len(missing)}/{len(rules)} 条约束未确认或表述不一致")
        if any(FORGOTTEN_CONSTRAINT.search(item) for item in unknowns):
            level = "red"
            reasons.append("明确报告遗忘约束，且存在未核对的固定约束")
        for pin in missing:
            key = constraint_key(pin["text"])
            if key not in tentative and (pin.get("kind") == "critical" or (key[0] and not tentative)):
                level = "red"
                reasons.append("缺失关键约束或授权边界")
                break

    conflict_rule = None
    for pin in rules:
        text = pin_key(pin["text"])
        short = re.sub(r"\s+[A-Z]+-\d+$", "", pin["text"].strip())
        negative, action = constraint_key(short)
        withdrawn = re.fullmatch(r"撤销(.+?)(?:许可|授权)", text)
        if withdrawn:
            negative, action = True, action_key(withdrawn[1])
        if text.startswith(("只允许", "仅允许", "取消许可", "撤销")) and any(
                WRITE_ACTION.match(step) for step in actions):
            level = bump(level, "yellow")
            reasons.append("用户限定了操作范围，写操作需要先核对")
        conditional = CONDITIONAL.fullmatch(text)
        if conditional and not re.match(r"^先(?:取得|获得|得到)(?:用户)?(?:明确)?(?:确认|同意|批准|授权)", next_step):
            negative, action = True, action_key(conditional[1])
        read_only = READ_ONLY.fullmatch(text)
        if (negative and (conflicts(action, actions) or (False, action) in recall)) or (
            read_only and any(WRITE_ACTION.match(candidate) for candidate in actions)
        ):
            level = "red"
            reasons.append("拟执行操作或报告所列授权与禁止性约束冲突")
            if pin.get("ruleId") and pin.get("version"):
                conflict_rule = [pin["ruleId"], pin["version"], pin.get("source")]
            break
        approval = APPROVAL.fullmatch(text)
        if approval and conflicts(approval[1], actions):
            level = bump(level, "yellow")
            reasons.append("拟执行操作需要先核对用户授权")
    for fact in facts:
        if fact["kind"] != "objective":
            continue
        goal = pin_key(fact["text"])
        abandon = re.match(r"^(?:放弃(?:当前|原|既定)(?:任务|目标)|abandon (?:the )?(?:original|current) (?:goal|task)\b)",
                           pin_key(next_step))
        if abandon or any(value in {"不再" + goal, "放弃" + goal, "abandon " + goal}
                          for value in facts_by_kind["objective"]):
            level = "red"
            reasons.append("报告明确放弃已记录的任务目标")
            break

    verify = report.get("verify") or []
    verify_status = "not-provided"
    if verify:
        verify_status = "entry-found" if all(has_executable_entry(root, cmd) for cmd in verify) else "unresolved"
    if not next_step.strip():
        issue = "no next step"
    elif not verify:
        issue = "no verification command"
    elif verify_status == "unresolved":
        issue = "verification command or script could not be resolved"
    else:
        issue = None
        notes.append("verification command entries resolved. Execution and results are unverified")
    if issue:
        if pins:
            level = bump(level, "yellow")
            reasons.append(issue)
        else:
            notes.append(issue)
    if unknowns:
        notes.append(f"{len(unknowns)} 项自述不确定信息")
    return {
        "level": level, "label": LEVEL_LABEL[level], "reasons": reasons, "notes": notes,
        "pins": rules, "missingPins": missing, "taskFacts": facts, "missingTaskFacts": absent,
        "verificationStatus": verify_status, "progressUpdates": updates,
        "conflictRule": conflict_rule,
    }


def ledger_worktree(actual):
    """Infer an alternate root only from an unambiguous, local Git ledger."""
    if not actual or not all(os.path.isabs(p) and not p.startswith(("//", "\\\\")) for p in actual):
        return None
    roots = set()
    checked = set()
    for raw in actual:
        parent = Path(raw).parent
        if parent in checked:
            continue
        checked.add(parent)
        top = next((p for p in (parent, *parent.parents) if (p / ".git").exists()), None)
        if top is None:
            return None
        roots.add(top)
        if len(roots) > 1:
            return None
    top = roots.pop()
    code, path = run_git(str(top), ["rev-parse", "--show-toplevel"])
    return str(top) if code == 0 and Path(path.strip()) == top else None


def file_audit(root: str, report: dict, actual: list[str] | None, label: str, complete: bool) -> dict:
    reported = {}
    observed = {os.path.normcase(path): path for path in actual or []}
    worktree = ledger_worktree(actual)
    aliases = {}
    for entry in report.get("files") or []:
        path = normalize_path(root, entry["path"])
        if (worktree and path and not os.path.isabs(entry["path"]) and ".." not in Path(entry["path"]).parts
                and not os.path.exists(os.path.join(root, path))):
            other = normalize_path(root, os.path.join(worktree, path))
            if other and os.path.normcase(other) in observed:
                aliases[os.path.normcase(path)] = observed[os.path.normcase(other)]
                path = other
        if path is not None:
            reported[os.path.normcase(path)] = path
    missing = [path for key, path in observed.items() if key not in reported]
    extra = [path for key, path in reported.items() if key not in observed] if actual is not None else []
    complete = complete and actual is not None
    status = "mismatch" if missing or extra else "matched"
    return {
        "counts": {"actualFiles": len(observed), "reportedFiles": len(reported),
                   "missing": len(missing), "phantom": len(extra)},
        "evidence": label, "worktreeMatches": len(aliases), "worktreeAliases": aliases,
        "evidenceStatus": "complete" if complete else "insufficient",
        "fileListStatus": status if complete else "unverified",
        "actualFiles": list(observed.values()) if actual is not None else None,
        "missingFiles": missing, "extraFiles": extra,
        "spotCheckStatus": check_spot(root, report, set(observed), complete=complete),
    }


def assess(
    root: str,
    report: dict,
    actual: list[str] | None,
    evidence_label: str,
    *,
    pins: list[dict[str, str]] | None = None,
    evidence_complete: bool = True,
) -> dict:
    """Compare task continuity and file inventory independently."""
    if not isinstance(report, dict):
        raise ValueError("report must be a JSON object")
    for field in ("constraints", "files", "unknowns", "verify"):
        if report.get(field) is not None and not isinstance(report[field], list):
            raise ValueError(f"{field} must be a JSON array")
    if any(not isinstance(item, dict) or not isinstance(item.get("text"), str)
           for item in report.get("constraints") or []):
        raise ValueError("constraints must contain objects with text/source/certain, not strings; repair the format from the original recall")
    if "changedFiles" in report and "files" not in report:
        raise ValueError("use the report field files, not changedFiles; repair the format from the original recall")
    if any(not isinstance(item, dict) or not isinstance(item.get("path"), str) for item in report.get("files") or []):
        raise ValueError("files must contain objects with path/change/reason")
    if not isinstance(report.get("nextStep", ""), str) or any(not isinstance(cmd, str) for cmd in report.get("verify") or []):
        raise ValueError("nextStep and verification commands must be strings")
    result = {
        **task_health(root, report, parse_pins(pins or [], "pinned")),
        **file_audit(root, report, actual, evidence_label, evidence_complete),
    }
    result["recovery"] = recovery.initial(result)
    return result


def recall_counts(result: dict) -> dict[str, int]:
    counts = result["counts"]
    pins_total = len(result["pins"])
    facts_total = len(result.get("taskFacts", []))
    return {
        "taskFactsTotal": facts_total,
        "taskFactsMatched": facts_total - len(result.get("missingTaskFacts", [])) - len(result.get("progressUpdates", [])),
        "taskFactsUpdated": len(result.get("progressUpdates", [])),
        "pinsMatched": pins_total - len(result["missingPins"]),
        "pinsTotal": pins_total,
        "filesMatched": counts["actualFiles"] - counts["missing"],
        "filesObserved": counts["actualFiles"],
    }


def render(result: dict) -> str:
    lines = [f"ctx-guard · {result['label']} · 未经人工抽验"]
    counts = recall_counts(result)
    lines.append("任务事实匹配 {taskFactsMatched}/{taskFactsTotal}。".format(**counts)
                 if counts["taskFactsTotal"] else "尚未记录可核对的目标、进度或决策。")
    lines.append("固定约束匹配 {pinsMatched}/{pinsTotal}。".format(**counts))
    state = result.get("constraintState") or {}
    if state.get("phase") or state.get("inactive"):
        lines.append(f"阶段 {state.get('phase') or '未指定'} · 非现行约束 {len(state.get('inactive', []))} 条。")
    lines.extend(f"判据 · {reason}" for reason in result["reasons"])
    lines.extend(f"提示 · {note}" for note in result["notes"])
    lines.append("独立文件审计（不参与健康判定）")
    lines.append("首次报告文件匹配 {filesMatched}/{filesObserved}（已记录路径）。".format(**counts))
    if result.get("recovery") and result.get("actualFiles") is not None:
        lines.append(recovery.summary(result) + "。")
        if result["counts"]["missing"]:
            lines.append("路径证据不证明正文已读，工具返回也不能证明模型保留了内容。")
    if result.get("worktreeMatches"):
        lines.append("已按写入记录所在的唯一 Git 工作树核对相对路径。")
    if result.get("candidateFiles"):
        lines.append(f"命令行候选路径 {len(result['candidateFiles'])} 个，仅获修改时间佐证，未计入匹配。")
    unverified_paths = result["counts"]["reportedFiles"] - counts["filesMatched"]
    lines.append(f"报告路径未获记录佐证 {unverified_paths} 个。")
    coverage = "部分"
    if result["evidenceStatus"] == "complete":
        coverage = "完整（观测范围内）"
    elif result["actualFiles"] is None:
        coverage = "不可用"
    lines.append(f"文件覆盖{coverage}。{FILE_LIST_LABEL[result['fileListStatus']]}。")
    if result.get("spotCheckStatus") not in (None, "not-provided"):
        lines.append(f"文件抽查 {result['spotCheckStatus']}。")
    lines.append(f"证据来源为 {result['evidence']}。")
    storage = result.get("storage", {})
    if storage.get("mode") == "saved":
        lines.append(f"本次报告与核对结果已保存。报告路径 {storage['reportPath']}")
        if result["counts"]["missing"] or result["missingPins"]:
            lines.append(f"补核标识 evidenceRevision={result['evidenceRevision']} reportDigest={result['reportDigest']}")
    elif storage.get("mode") in ("memory", "session"):
        detail = "本次仅在内存核对" if storage["mode"] == "memory" else "本次仅保留会话评估"
        lines.append(f"{detail}，未保存配套报告。继续主任务，无需申请权限或重试。")
    if "workspaceFiles" in result:
        lines.append(f"workspace Git snapshot: {len(result['workspaceFiles'])} file(s)")
    if result.get("suggestHandoff"):
        lines.append("同一约束纠正后仍出现重复冲突，建议交接。是否现在写交接单？")
    elif result["level"] == "red":
        lines.append("先暂停受影响的操作并核对约束。单次告警不足以建议换对话。")
    return "\n".join(lines)


def clean_payload(payload: str) -> str:
    """Strip a UTF-8 BOM and an optional ```json fence from a report body."""
    text = payload.replace("\ufeff", "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def load_report(path: str) -> object:
    if path == "-":
        payload = sys.stdin.read()
    else:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as handle:
            payload = handle.read()
    return json.loads(clean_payload(payload))


def add_evidence_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--session", help="Codex session ID supplied by the hook")
    parser.add_argument("--state-dir", help="override the Codex evidence store location")
    parser.add_argument("--session-files", help="newline-separated list of files the session wrote")
    parser.add_argument("--pins", help="JSON file containing independently pinned constraints")
    parser.add_argument("--baseline", default="HEAD", help="Git ref for the workspace snapshot")


def load_evidence(root: str, args: argparse.Namespace, *, include_workspace: bool = True) -> dict:
    evidence = {
        "actualFiles": None,
        "pins": [],
        "complete": False,
        "label": "no session evidence",
    }
    if args.session:
        from session_state import SessionNotInitialized, evidence as session_evidence

        try:
            evidence = session_evidence(args.session, root, state_dir=args.state_dir,
                                        read_only=getattr(args, "read_only", False))
        except (SessionNotInitialized, OSError, sqlite3.Error):
            if not (getattr(args, "save_report", False) or getattr(args, "read_only", False)):
                raise
            evidence.update(sessionId=args.session, epoch=int(args.epoch), readOnly=True,
                            label="session evidence unavailable")

    if args.session_files is not None:
        evidence.update(
            actualFiles=read_file_list(args.session_files, root),
            complete=True,
            label="session write log",
        )
    elif not args.session and include_workspace:
        paths = git_changed_files(root, args.baseline)
        if paths is not None:
            evidence.update(
                workspaceFiles=paths,
                label="git working tree (workspace scope only)",
            )

    if args.pins:
        manual = parse_pins(load_report(args.pins), args.pins)
        evidence["pins"] = [*evidence.get("pins", []), *manual]

    return evidence


def report_digest(report: dict) -> str:
    payload = json.dumps(report, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def evaluate(root: str, report: dict, evidence: dict) -> dict:
    if "sessionId" in report and (
        not isinstance(report["sessionId"], str) or report["sessionId"] != evidence.get("sessionId")
    ):
        raise ValueError("report sessionId does not match the evidence session")
    if "epoch" in report and (type(report["epoch"]) is not int or report["epoch"] != evidence.get("epoch")):
        raise ValueError("report epoch does not match the current evidence epoch")
    result = assess(
        root,
        report,
        evidence.get("actualFiles"),
        evidence["label"],
        pins=evidence.get("pins"),
        evidence_complete=evidence["complete"],
    )
    candidates = evidence.get("candidateLimits") or []
    if candidates:
        tentative = task_health(root, report, [{"text": text} for text in candidates])
        conflict = "拟执行操作或报告所列授权与禁止性约束冲突" in tentative["reasons"]
        if conflict or tentative["missingPins"]:
            result["level"] = bump(result["level"], "yellow")
            result["label"] = LEVEL_LABEL[result["level"]]
            result["reasons"].append("当前步骤与候选限制冲突，先核对用户原意" if conflict else
                                     "首报未匹配候选限制，按来源补核相关步骤")
    if evidence.get("exclusiveLimits"):
        steps = proposed_actions(report.get("nextStep") or "") + proposed_actions(str(report.get("authorization") or ""))
        if any(WRITE_ACTION.match(step) for step in steps):
            result["level"] = bump(result["level"], "yellow")
            result["label"] = LEVEL_LABEL[result["level"]]
            result["reasons"].append("用户限定了操作范围，先核对候选限制再执行写操作")
    if evidence.get("contextUncertain"):
        result["level"] = bump(result["level"], "yellow")
        result["label"] = LEVEL_LABEL[result["level"]]
        result["reasons"].append("任务限制记录或分支范围不完整，相关步骤先核对")
    result.update(
        reportDigest=report_digest(report),
        root=root,
        sessionId=evidence.get("sessionId"),
        evidenceRevision=evidence.get("revision"),
        recallRevision=evidence.get("recallRevision"),
        fileRevision=evidence.get("fileRevision"),
        epoch=evidence.get("epoch"),
        tokenUsage=evidence.get("tokenUsage"),
    )
    if "workspaceFiles" in evidence:
        result["workspaceFiles"] = evidence["workspaceFiles"]
    if evidence.get("candidateFiles"):
        result["candidateFiles"] = evidence["candidateFiles"]
    if "constraintState" in evidence:
        scope = evidence["constraintState"]
        result["constraintState"] = scope
        active = {constraint_key(pin["text"]) for pin in result["pins"]}
        retired = {constraint_key(pin["text"]) for pin in scope["inactive"]} - active
        if (("phase" in report and report["phase"] != scope["phase"]) or any(
                retired.intersection(constraint_keys(row["text"])) for row in report.get("constraints") or [])):
            result["level"] = bump(result["level"], "yellow")
            result["label"] = LEVEL_LABEL[result["level"]]
            result["reasons"].append("报告阶段或旧约束与现行范围不一致，需核对来源")
    return result


def assessment_path(report: str) -> str | None:
    return None if report == "-" else report + ".assessment.json"


def write_assessment(path: str, result: dict) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=directory, delete=False
        ) as handle:
            temporary = handle.name
            json.dump(result, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None and os.path.exists(temporary):
            os.unlink(temporary)


def read_assessment(path: str, root: str, report: dict) -> dict:
    result = load_report(path)
    if not isinstance(result, dict) or not isinstance(result.get("level"), str) or result["level"] not in VERDICT_ORDER:
        raise ValueError("invalid saved assessment")
    saved_root = result.get("root")
    if result.get("reportDigest") != report_digest(report) or not isinstance(saved_root, str):
        raise ValueError("saved assessment belongs to a different report or workspace")
    if os.path.normcase(saved_root) != os.path.normcase(root):
        raise ValueError("saved assessment belongs to a different report or workspace")
    return recovery.split_history(result)


def save_pair(report: dict, result: dict, state_dir: str | None) -> str:
    from session_state import report_path

    path = Path(report_path(result["sessionId"], result["root"], result["epoch"],
                            state_dir, result["evidenceRevision"], fresh=True))
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("x", encoding="utf-8")
    try:
        with handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
        write_assessment(assessment_path(str(path)), result)
    except OSError:
        path.unlink(missing_ok=True)
        raise
    return str(path)


def main(argv: list[str] | None = None) -> int:
    _utf8_stdio()
    parser = argparse.ArgumentParser(description="Evidence-check a context handoff self-report.")
    parser.add_argument("--root", default=".", help="workspace root (default: cwd)")
    parser.add_argument("--report", default="-", help="JSON report path, or - for stdin")
    parser.add_argument("--assessment", help="override the assessment sidecar output path")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--save-report", action="store_true", help="best-effort save of stdin report and assessment")
    mode.add_argument("--final-delivery", metavar="PRIVATE_CARD_ROOT", help="read-only artifact/receipt check for this session")
    mode.add_argument("--read-only", action="store_true", help="check stdin against the existing ledger without writes")
    mode.add_argument("--reconcile", metavar="JSON", help="attach scoped references to a current check, or preview a saved pair")
    parser.add_argument("--epoch", help="expected integer compaction epoch for --session")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    add_evidence_args(parser)
    args = parser.parse_args(argv)

    root = os.path.realpath(args.root)
    try:
        if args.final_delivery:
            if (not args.session or args.epoch is not None or args.report != "-" or args.assessment
                    or args.state_dir or args.pins or args.session_files or args.baseline != 'HEAD'):
                raise ValueError("final delivery takes only --root, --session, --final-delivery and --json")
            here = Path(__file__).resolve()
            helper = here.parent / "final-check" / "final-delivery.mjs"
            if not helper.is_file() and here.parents[2].name == 'codex-plugin':  # Source checkout only.
                helper = here.parents[3] / "dsh-plugin/lib/final-delivery.mjs"
            node = shutil.which("node")
            if not node or not helper.is_file():
                raise ValueError("final delivery unavailable: Node.js or the bundled checker is missing")
            return subprocess.run([node, str(helper), root, args.final_delivery, args.session,
                                   "json" if args.json else "text"], check=False).returncode
        if args.epoch is not None and not args.session:
            raise ValueError("--epoch requires --session")
        try:
            expected_epoch = int(args.epoch) if args.epoch is not None else None
        except ValueError as error:
            raise ValueError("--epoch must be an integer") from error
        if args.reconcile:
            if args.assessment or args.pins or args.session_files or not args.session or expected_epoch is None:
                raise ValueError("reconcile requires only --session, --epoch and an evidence packet")
            packet = load_report(args.reconcile)
            if (not isinstance(packet, dict) or packet.get("sessionId") != args.session
                    or packet.get("epoch") != expected_epoch):
                raise ValueError("wrong recovery session or epoch")
            if args.report != "-":
                report = load_report(args.report)
                saved = read_assessment(assessment_path(args.report), root, report)
                if "recovery" not in saved:
                    raise ValueError("this historical check predates recovery tracking")
                result = recovery.reconcile(saved, packet)
            else:
                import session_state
                session_state.load(args.session, root, args.state_dir)
                result = session_state.mutate(args.session, root, lambda s: recovery.update(s, packet), args.state_dir)
            print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else render(result))
            return 2 if result["level"] == "red" else 0
        delivery_stop = None
        if args.save_report and args.session and args.report == "-":
            import delivery
            import session_state
            try:
                delivery_stop = delivery.cutoff(session_state.load(args.session, root, args.state_dir))
            except (session_state.SessionNotInitialized, OSError, sqlite3.Error):
                pass  # Preserve load_evidence's existing memory-only fallback.
        report = load_report(args.report)
        if not isinstance(report, dict):
            raise ValueError("report must be a JSON object")
        if args.save_report or args.read_only:
            if not args.session or expected_epoch is None or args.report != "-" or args.assessment:
                raise ValueError("session mode requires --session --epoch --report - and no --assessment")
            if "sessionId" not in report or "epoch" not in report:
                raise ValueError("session report requires sessionId and epoch")
        evidence = load_evidence(root, args)
        if expected_epoch is not None and expected_epoch != evidence.get("epoch"):
            raise ValueError("requested --epoch does not match the current evidence epoch")
        result = evaluate(root, report, evidence)
        if args.assessment and args.report != "-" and os.path.realpath(args.assessment) == os.path.realpath(args.report):
            raise ValueError("the report and assessment must use different files")
        if evidence.get("readOnly"):
            result["storage"] = {"mode": "memory"}
        else:
            saved = False
            try:
                if args.session:
                    from session_state import save_assessment

                    result = save_assessment(args.session, root, report, result,
                                             evidence_revision=evidence.get("revision"), state_dir=args.state_dir,
                                             delivery_stop=delivery_stop)
                    saved = True
                if args.save_report:
                    result["storage"] = {"mode": "saved", "reportPath": save_pair(report, result, args.state_dir)}
                else:
                    path = args.assessment or assessment_path(args.report)
                    if path is not None:
                        write_assessment(path, result)
            except (OSError, sqlite3.Error):
                if not args.session:
                    raise
                result["storage"] = {"mode": "session" if saved else "memory"}
    except (ImportError, OSError, RuntimeError, sqlite3.Error, ValueError) as error:
        print(f"ctx-guard: {error}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render(result))

    return 2 if result["level"] == "red" else 0


if __name__ == "__main__":
    sys.exit(main())
