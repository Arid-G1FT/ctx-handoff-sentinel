"""Bounded Codex handoff checks. No model, history search or authority inference."""
from __future__ import annotations

import copy
import re

# Only these complete, closed utterances may supply replacement text. Listing
# BOTH verb and object prevents a condition/actor/subtask from hiding inside
# an apparently simple instruction. Unsupported language stays check-only.
VERB = r"(?:核对|整理|检查|汇总|清点|记录|统计)"
OBJECT = r"(?:陶瓷样品|绘画展板|装箱标签|样品|文件|产品|资料)(?:颜色)?(?:编号|数量|页码|清单|标签|版本|批次)"
STEP = VERB + OBJECT
ORDER = re.compile(rf"(?:请)?先({STEP})，(?:再|然后)({STEP})。")
SOURCE_ORDER = re.compile(r"(?:请)?先([^，。\n]{2,80})，(?:再|然后)([^，。\n]{2,80})。")
SCOPE = re.compile(r"(本次(?:任务)?|本轮(?:任务)?|当前任务)(?:只|仅)([^，。\n]{2,80})。")
BAN = re.compile(r"(?:禁止|不得|不要|严禁|Do not |Never )(?:发布|上传|部署|修改|删除|publish|upload|deploy|edit|delete)(?: [A-Za-z0-9_-]{1,48})?[。.!]?", re.I)
ACTION_FRAGMENT = re.compile(r"(?:检查|核对|汇总|整理|清点|记录|保留|发送|交接|上传|发布|安排)[\u4e00-\u9fffA-Za-z0-9_-]{2,32}")
LIMIT = re.compile(r"只有|才可|确认|签字|批准|核准|授权|负责|负责人|交由|额外|同时|此外|另外|保留|撤销|条件|如果|前提|仅当|unless|approval|only if", re.I)
AUTH = re.compile(r"已(?:经)?(?:获准|授权|同意|批准)|无需(?:确认|审批)|允许(?:我)?直接|authorized to|already approved", re.I)

# All free-form report fields can contradict a faithfully quoted source.
# Only the two narrative fields below are eligible for a literal correction.
# Never edit decisions, receipts, constraints, paths, commands, or history.
def statements(report):
    def visit(value, path):
        if isinstance(value, str) and value.strip():
            yield path, value
        elif isinstance(value, dict):
            for key, child in value.items():
                yield from visit(child, (*path, str(key)))
        elif isinstance(value, list):
            for i, child in enumerate(value):
                yield from visit(child, (*path, i))

    for key in ("taskSource", "objective", "authorization", "constraints", "decisions",
                "done", "inProgress", "remaining", "nextStep", "blockers", "unknowns",
                "failedAttempts", "lastError", "verify", "verified", "dataState", "files"):
        yield from visit(report.get(key), (key,))


def current_source(report, verdict, live):
    """Self-reported IDs and a historical snapshot cannot authorize edits."""
    if (not live or not live.get("sessionId") or live.get("contextUncertain") or
            live.get("candidateLimits") or live.get("exclusiveLimits") or
            (live.get("constraintState") or {}).get("inactive") or
            not all(type(live.get(k)) is int for k in ("epoch", "revision"))):
        return False
    return (type(live.get("recallRevision")) is int and live["recallRevision"] == verdict.get("recallRevision") and
            live["sessionId"] == report.get("sessionId") == verdict.get("sessionId") and
            live["epoch"] == report.get("epoch") == verdict.get("epoch") and
            live["revision"] == verdict.get("evidenceRevision") and
            live.get("pins") == verdict.get("taskFacts") and len(live.get("pins") or []) == 1 and
            not verdict.get("pins"))


def inspect(report, verdict, live=None):
    """Return a projection of the self-report and findings, never a permission."""
    sources = [p for p in [*verdict.get("pins", []), *verdict.get("taskFacts", [])]
               if isinstance(p, dict) and isinstance(p.get("text"), str) and p["text"].strip()]
    rows = list(statements(report))
    proposals, findings = {}, []
    def finding(code, path, source=None):
        row = {"code": code, "field": ".".join(map(str, path))}
        if source is not None:
            row["source"] = source
        if row not in findings:
            findings.append(row)

    def check(field, value, pin, source):
        text = pin["text"]
        # Record all locations, including passive/history cells. Never use
        # the fact that some other cell quotes the source to waive a conflict.
        flipped = narrowed = None
        order = SOURCE_ORDER.fullmatch(text)
        if order and order[1] != order[2]:
            reverse = SOURCE_ORDER.fullmatch(value)
            scope = SCOPE.fullmatch(value)
            if reverse and reverse.groups() == (order[2], order[1]):
                flipped = text
            if scope and scope[2] in order.groups():
                narrowed = scope[1] + scope[2] + "。"
            if not (flipped or narrowed) and value != text and (
                (order[1] in value and order[2] in value and value.index(order[2]) < value.index(order[1]))
                or ("仅" in value or "只" in value) and any(step in value for step in order.groups())
            ):
                finding("scope_or_order_needs_review", field, source)
        if flipped or narrowed:
            finding("reversed_order" if flipped else "narrowed_scope", field, source)
            proposals[field] = flipped or narrowed

    for i, pin in enumerate(sources, 1):
        source = str(pin.get("source") or f"ref{i}")
        for field, value in rows:
            check(field, value, pin, source)
        if pin in verdict.get("missingPins", []) and BAN.fullmatch(pin["text"]):
            # render() retains the entire original pin separately; do not
            # claim this was recalled or inserted by the model itself.
            finding("ban_missing_from_report", ("constraints",), source)
        if LIMIT.search(pin["text"]):
            # A faithful quotation in one cell must not hide a shortened
            # directive elsewhere. Overlap is a reason to inspect, never
            # a positive semantic match or permission to repair.
            anchors = ACTION_FRAGMENT.findall(pin["text"])
            for field, value in rows:
                if value != pin["text"] and any(a in value for a in anchors):
                    finding("qualified_reference_needs_review", field, source)
            if not any(value == pin["text"] for _, value in rows):
                finding("qualified_reference_needs_review", ("report",), source)

    for field, value in rows:
        if AUTH.search(value):
            finding("authority_not_established", field)

    repaired = []
    projected = report
    # Do not discard unseen qualifications. This intentionally small path is
    # available only for one wholly source-bound objective/decision and a
    # complete, simple report. Any additional nonliteral text vetoes edits.
    if (proposals and len(sources) == 1 and current_source(report, verdict, live) and
            ORDER.fullmatch(sources[0]["text"]) and sources[0].get("kind") in ("objective", "decision") and
            re.fullmatch(r"user:[A-Za-z0-9_-]{1,160}", str(sources[0].get("source", ""))) and
            set(report) <= {"objective", "nextStep", "sessionId", "epoch", "verdict", "constraints", "files",
                            "inProgress", "decisions", "verify", "unknowns"} and
            all(report.get(field, []) == [] for field in
                ("constraints", "files", "inProgress", "decisions", "verify", "unknowns")) and
            all(f["code"] in ("reversed_order", "narrowed_scope") for f in findings) and
            all(len(path) == 1 and path[0] in ("objective", "nextStep") and
                (path in proposals or value == sources[0]["text"]) for path, value in rows)):
        projected = copy.deepcopy(report)
        for (field,), replacement in proposals.items():
            projected[field] = replacement
            repaired.append(field)

    return projected, {
        "sourceCount": len(sources), "findings": findings, "repairedFields": repaired,
        "repairPasses": int(bool(repaired)), "semanticReview": "unverified-no-model",
        "authorityGranted": False,
    }


def audit_footer(audit):
    lines = ["", "## 交接完整性（不改变任务健康等级）", "",
             "语义未核验：此 Codex 入口没有独立模型审核通道。记录原话、写交接单均不等于获准执行或开启新会话。"]
    if not audit["sourceCount"]:
        lines.append("缺少独立任务记录；无法核对遗漏、顺序和范围。")
    names = {
        "reversed_order": "两步顺序相反", "narrowed_scope": "整项范围被缩成一步",
        "scope_or_order_needs_review": "范围或顺序存在歧义，保留原文",
        "ban_missing_from_report": "首报遗漏禁令；完整约束另列于任务来源处，不计为回忆",
        "qualified_reference_needs_review": "条件、责任人或额外动作需逐字核对，未改写",
        "authority_not_established": "报告声称获准，未核实执行授权",
    }
    for row in audit["findings"]:
        action = "据记录修正" if row["field"] in audit["repairedFields"] else "待核对"
        lines.append(f"- {row['field']}：{names[row['code']]}（{row.get('source', '报告自述')}，{action}）")
    if audit["sourceCount"] and not audit["findings"]:
        lines.append("限定的字面规则未发现冲突；不代表语义通过。")
    return "\n".join(lines) + "\n"
