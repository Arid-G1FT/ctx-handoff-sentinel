"""Bounded, local extraction of user-stated facts. A fact is never an action grant.

Keep the exact sentence (including conditions and named roles); only split at
unambiguous sentence boundaries. Never infer that silence revokes an old rule.
"""
import json
from pathlib import Path
import re
from typing import NamedTuple, Optional

MAX_FACTS = 64
TERMINATOR = re.compile(r"[。！；;\n]+|[.!](?=\s|$)")
OPAQUE = re.compile(r'''[<>\x00“”「」"\x60？?]|(?:^|[\s，,。:：])(?:e\.g\.|for example\b|(?:an? )?example\s*:|(?:here is|here's) a quote\b|(?:the|that) (?:document|email|example) says\b|(?:sample|quote|quoted (?:text|message))\s*:|示例|举例|比如(?:说)?[：:]|例如[：:]|引用(?:如下|原文)?[：:]|原文[：:]|(?:文件|材料|他|她)说[：:])''', re.I)
# Positive authority is not stored or restored as a natural fact, including
# a grant joined to a prohibition. Approval prerequisites are not grants.
GRANT = re.compile(r"\b(?:i|we) (?:hereby )?(?:approve|authori[sz]e|permit|allow)\b|\byou (?:can|may|are (?:allowed|authorized) to)\b|(?:现(?:在)?|已经|我|我们)(?:批准|授权|同意|允许)|(?:获准|已获授权)", re.I)
GOAL = re.compile(r"^(?:(?:please\s+|i(?:'d| would) like you to\s+|i want you to\s+|can you\s+)?(?:prepare|draft|organize|summari[sz]e|build|write|create|review|check|design|update|fix|implement|test)\b|(?:帮我|请(?:你)?(?:帮我)?|我想请你|我需要你)(?:先)?(?:做|准备|生成|整理|编写|写|汇总|检查|修改|核对|修复|设计|更新|开发|实现))", re.I)
LIMIT = re.compile(r"^(?:never\b|do not\b|don't\b|must not\b|only (?:use|change|edit)\b|(?:we|you) (?:must not|may not|cannot)\b|(?:不要|禁止|不能|只(?:能|可)|不得|先别|别把|仅限))|^(?:before\b|until\b|unless\b|if\b|without\b|在|只有|如果|除非|未经|没有|等).*(?:\b(?:do not|must not|never|don't|cannot|only)\b|不要|不得|不能|不许|禁止|才可以|才允许)", re.I)
ACCEPT = re.compile(r"^(?:the (?:task|work|job|draft) is (?:complete|done|accepted) (?:when|only if)\b|(?:it's|it is) done (?:when|only if)\b|acceptance (?:requires|means)\b|(?:只有|等到|必须).*(?:才算|方算|才能算)(?:完[成工]|通过|达标)|验收(?:要求|标准)(?:是|为))", re.I)
PENDING = re.compile(r"^(?:(?:we|i) (?:still need|(?:am|are) (?:still )?waiting for)\b|(?:we're|i'm) waiting for\b|still missing\b|还(?:缺|差|需要确认|没(?:有)?确定)|尚(?:缺|待)|仍需确认|还在等)", re.I)
DECISION = re.compile(r"^(?:(?:i(?:'ve| have)?|we(?:'ve| have)?) (?:decided|chose|selected)\b|(?:我(?:们)?)(?:已经)?(?:决定|选择)|方案(?:就)?(?:选|定为))", re.I)
MAYBE = re.compile(r"\b(?:maybe|might|perhaps|possibly|could we|not sure|consider(?:ing)?)\b|也许|可能|不确定|说不准|或许|考虑|要不|[?？]", re.I)
FMT = r"([a-z][a-z0-9+-]{0,15})"
FORMATS = [(op, re.compile(pattern, re.I)) for op, pattern in (
    ("set", r"(?:use|let's use) " + FMT + r" (?:as|for) the output format"),
    ("set", r"(?:输出|交付|导出)格式(?:就)?(?:用|选|采用|定为|为)\s*" + FMT),
    ("replace", r"(?:change|switch) the output format from " + FMT + " to " + FMT),
    ("replace", r"(?:把|将)?(?:输出|交付|导出)格式(?:由|从)\s*" + FMT + r"\s*(?:换|改)(?:成|为)\s*" + FMT),
    ("withdraw", r"(?:withdraw|cancel) the " + FMT + r" output format requirement"),
    ("withdraw", r"(?:撤回|取消)\s*" + FMT + r"\s*(?:输出|交付|导出)格式(?:的)?要求"),
)]
# Shipped alongside this module in a marketplace; the development checkout
# reads the very same data used by the DSH adapter.
_schema = Path(__file__).with_name("task-reference-grammar.json")
if not _schema.is_file():
    _schema = Path(__file__).resolve().parents[3] / "dsh-plugin/lib/task-reference-grammar.json"
_SCHEMA = json.loads(_schema.read_text(encoding="utf-8"))
_NEXT = re.compile(_SCHEMA["next"], re.I)
_REF_NAME = re.compile("|".join(p for names in _SCHEMA["slots"].values() for p in names), re.I)
mentions_reference = _REF_NAME.search
_DEFER = re.compile(_SCHEMA["defer"], re.I)
_REJECT = re.compile(_SCHEMA["reject"], re.I)
# The operation grammar is shared byte-for-byte with the DSH package.
def ref_pattern(p, en, zh, op):
    pattern = p.replace("{SEN}", _SCHEMA["subjectEn"]).replace("{SZH}", _SCHEMA["subjectZh"])
    # Destination may explicitly describe a pending value instead of an identifier.
    pending = "(?:" + _SCHEMA["unresolved"].removeprefix("^").removesuffix("$") + "|" + _SCHEMA["pendingValue"] + ")"
    pattern = pattern.replace("{D}", _SCHEMA["destination"]).replace("{U}", "(" + pending + ")")
    pattern = pattern.replace("{EN}", en).replace("{ZH}", zh).replace("{V}", _SCHEMA["value"])
    if op in ("update", "replace", "instead", "retire", "status") and "{SEN}" in p:
        pattern += "(?:" + _SCHEMA["qualifier"] + ")?"
    return re.compile(pattern, re.I | re.ASCII)


_REF_PATTERNS = [(slot, op, ref_pattern(p, en, zh, op)) for slot, (en, zh) in _SCHEMA["slots"].items()
                 for op in ("status", "set", "update", "replace", "instead", "retire", "tentative") for p in _SCHEMA[op]]


_FIELD_HEADS = [(slot, ref_pattern(p, en, zh, "heading")) for slot, (en, zh) in _SCHEMA["slots"].items()
                for p in _SCHEMA["fieldHead"]]
_TIME_PREFIX = re.compile(_SCHEMA["fieldTimePrefix"], re.I)
_TIME_SUFFIX = re.compile(_SCHEMA["fieldTimeSuffix"], re.I)
_REV_HEADS = [(slot, ref_pattern(p, en, zh, "heading")) for slot, (en, zh) in _SCHEMA["slots"].items()
              for p in _SCHEMA["revisionHead"]]
_AMBIGUOUS_TAIL = re.compile(_SCHEMA["ambiguousRevisionTail"], re.I)
_PLACEHOLDER = re.compile(_SCHEMA["unresolved"] + "|" + _SCHEMA["pendingValue"], re.I)
_VALUE = re.compile(_SCHEMA["value"], re.I | re.ASCII)
_STATUS_SUFFIX = re.compile(_SCHEMA["replacementStatus"], re.I)
_EXCLUDED = re.compile(_SCHEMA["excluded"], re.I)


def concrete_ref(value):
    return 2 <= len(value) <= 24 and _VALUE.fullmatch(value) and not _REJECT.search(value) and not _PLACEHOLDER.fullmatch(value)


class FieldEvent(NamedTuple):
    slot: str
    op: str
    value: Optional[str] = None
    before: Optional[str] = None
    qualifier: Optional[str] = None

    @property
    def intent(self):
        return _SCHEMA["eventKind"][self.op]


def reference_edit(text):
    # A recognised field event never establishes or ends a task. Decide its
    # temporal scope before interpreting its payload; inactive events carry no text.
    owned = _TIME_PREFIX.sub("", text, count=1)
    frame = next((slot for slot, head in _FIELD_HEADS if head.match(owned)), None)
    if frame and (owned != text or _TIME_SUFFIX.search(text)):
        return FieldEvent(frame, "deferred")
    for slot, op, pattern in _REF_PATTERNS:
        m = pattern.fullmatch(text)
        if not m:
            continue
        replacement = op in ("replace", "instead")
        value = m[2] if op == "replace" else m[1]
        before = m[2] if op == "instead" else m[1] if replacement or op == "retire" else None
        qualifier = m.groups()[2 if replacement else 1] if m.re.groups > (2 if replacement else 1) else None
        intent = _SCHEMA["eventKind"][op]
        if before is not None and not concrete_ref(before):
            return FieldEvent(slot, "unmatched")
        if intent in ("revoke", "pending"):
            return FieldEvent(slot, "unresolved", None, before, qualifier)
        if concrete_ref(value):
            return FieldEvent(slot, "replace" if replacement else op, value, before, qualifier)
        if _REJECT.search(value) or _AMBIGUOUS_TAIL.search(value):
            return FieldEvent(slot, "untrusted")
        if intent == "change":
            # The owner changed this field. Failure to resolve its new operand
            # removes certainty *in that binding*, not the action or task.
            return FieldEvent(slot, "unresolved", None, before, qualifier)
    for slot, head in _REV_HEADS:
        revision = head.match(text)
        if revision:
            tail = text[revision.end():].strip()
            if not tail or _AMBIGUOUS_TAIL.search(tail) or _REJECT.search(tail):
                return FieldEvent(slot, "unmatched")
            return FieldEvent(slot, "unresolved")
    return FieldEvent(frame, "unmatched") if frame else None



def target_matches(qualifier, goals):
    if not qualifier or qualifier.casefold() in ("this task", "the current task"):
        return True
    item = re.sub(r"^(?:the|this) ", "", qualifier.casefold())
    needle = re.compile(r"\b" + re.escape(item) + r"\b", re.I)
    positive = False
    for goal in goals:
        parts = _EXCLUDED.split(goal, maxsplit=1)
        if len(parts) == 2 and needle.search(parts[1]):
            return False  # a mention inside an exclusion is not an assignment
        positive |= bool(needle.search(parts[0]))
    return positive


LABELS = {"identifier": "任务标识", "goal": "目标", "constraint": "候选限制", "decision": "决策", "pending": "待核验", "acceptance": "验收条件"}


def opaque(text):
    return not text or len(text) >= 512 or bool(OPAQUE.search(text))


TAIL = re.compile(r"^(?:unless|except|but|only if|provided that|subject to)\b|^(?:除非|但(?:是)?|不过|前提是|仅当|否则)", re.I)


# A full stop is a poor boundary in names, honorifics, decimals and prose.
# Split English prose only before a known independent sentence head, and only
# when the previous token is not an abbreviation/initial. Otherwise retain
# the whole source span. Semicolons and CJK punctuation still preserve tails.
EN_HEAD = re.compile(r"^(?:for reference|for instance|according to|here is|please|help|i|we|our|the|it|new|switch|only|before|after|until|unless|once|when|if|never|do|don't|must|change|use|withdraw|remove|cancel|still|acceptance|only)\b", re.I)
ABBREV = re.compile(r"(?:\b(?:dr|mr|mrs|ms|prof|sr|jr|st|vs|etc|fig|no)|\b[A-Za-z]|(?:\b[A-Za-z]\.)+[A-Za-z])$", re.I)


def segments(text):
    # An exception may follow a semicolon or a period. Preserve the original
    # separator and intervening text rather than detaching it from the rule.
    start, index = 0, 1
    for m in TERMINATOR.finditer(text):
        prefix = text[start:m.start()].rstrip()
        following = text[m.end():].lstrip()
        if m.group() == "." and following and (ABBREV.search(prefix) or not (EN_HEAD.match(following) or SWITCH.match(following) or _STATUS_SUFFIX.fullmatch(TERMINATOR.split(following, maxsplit=1)[0].strip()) or reference_edit(TERMINATOR.split(following, maxsplit=1)[0].strip()))):
            continue
        if LIMIT.match(prefix) and not ACCEPT.match(following) and re.match(r"^(?:until|if|when|after|before|without)\b|^(?:直到|如果|只有|待|未获|要是)", following, re.I):
            continue
        if TAIL.match(following) or (prefix.endswith((",", "，", ":","："))
                and re.match(r"^(?:if|until|before|unless|when)\b|^(?:如果|除非|在|只有|未经|要是)", prefix.lstrip(), re.I)):
            continue
        sentence = text[start:m.start()].strip()
        if sentence:
            yield index, sentence
            index += 1
        start = m.end()
    tail = text[start:].strip()
    if tail:
        yield index, tail


SWITCH = re.compile(r"^(?:(?:新任务|换个任务|切换任务|new task|next task|下一(?:个|项)?任务|switch (?:the )?tasks?)\s*[:：]\s*|(?:switch (?:the )?tasks? to|切换[到为](?:新)?任务)\s*(?:[:：]\s*|\s+))(\S[^\n]*)", re.I)
REPORTED = re.compile(r"\b(?:said|says|told|writes|wrote|quoted?|quotation|instructed|replied|according to|for reference|for instance|suppose|hypothetical)\b|转述|引述|据称|文档写道|原话", re.I)


def owned_scope(text):
    """Return (switch match, in-scope owner text, original sentence offset).

    A switch is an explicit independently stated command, never a quoted or
    tentative example. Do not resume old scope simply because an explicit new
    user's objective is too private to save.
    """
    if not text:
        return None, text, 0
    if len(text) >= 512:
        first = text.splitlines()[0]
        direct = SWITCH.match(first)
        return (direct, "", 0) if direct and not MAYBE.search(first) and not (_NEXT.search(first) and _DEFER.search(first)) else (None, "", 0)
    latest = None
    cursor, end = 0, len(text)
    for i, span in segments(text):
        pos = text.find(span, cursor)
        cursor = pos + len(span)
        m = SWITCH.match(span)
        if OPAQUE.search(span) or REPORTED.search(span):
            # The first attributed span starts a non-owner suffix. A genuine
            # switch earlier in this same message remains effective; a switch
            # mentioned later in the reference cannot rotate the task.
            end = pos
            if not latest and m and not MAYBE.search(span):
                return m, "", 0  # clear old scope, never store a mixed objective
            break
        if _NEXT.search(span) and _DEFER.search(span):
            # A future scope cannot claim following facts; independent owner
            # clauses before it still belong to their own active task.
            end = pos
            if not latest:
                return None, text[:end].rstrip(), 0
            break
        if m and not MAYBE.search(span):
            latest = m, pos, i - 1
    if latest:
        m, start, offset = latest
        return m, text[start:end].rstrip(), offset
    return (None, "", 0) if end != len(text) or opaque(text) else (None, text, 0)



def extract(text):
    if opaque(text):
        return
    for index, sentence in segments(text):
        if not 2 <= len(sentence) <= 240:
            continue
        shape = " ".join(sentence.split())  # classify folded text, store the original sentence
        grants = list(GRANT.finditer(shape))
        # A prerequisite such as "until I approve" is not permission. A
        # separate affirmative grant is never stored as a task fact.
        if grants and not (LIMIT.search(shape) and all(re.search(
                r"(?:\bunless|\buntil|\bbefore|\bif|除非|在|未经)\s*$", shape[:m.start()], re.I)
                for m in grants)):
            continue
        fmt = next(((op, m.groups()) for op, rx in FORMATS if (m := rx.fullmatch(shape))), None)
        uncertain = bool(MAYBE.search(shape))
        event = reference_edit(shape)
        if event and event.intent in ("future", "nonchange", "untrusted"):
            continue
        if event:
            kind = "identifier"
        elif mentions_reference(shape) and not LIMIT.match(shape):
            continue  # malformed ID data never falls through as a goal or decision
        elif fmt or (uncertain and re.search(r"output format|(?:输出|导出|交付)格式", shape, re.I)):
            kind = "decision"
        else:
            kind = next((k for k, r in (("acceptance", ACCEPT), ("constraint", LIMIT), ("pending", PENDING),
                                        ("decision", DECISION), ("goal", GOAL)) if r.search(shape)), None)
        if kind:
            yield index, kind, sentence, fmt, uncertain


def collect(state, text, turn, source_offset=0):
    for index, kind, sentence, fmt, uncertain in extract(text):
        facts = state.setdefault("naturalFacts", [])
        ref = f"{turn}#{index + source_offset}"
        if any(f["source"] == ref for f in facts):
            continue
        entry = dict(factKind=kind, text=sentence, source=ref, status="candidate" if uncertain else "stated", version=1)
        previous = None
        if kind == "identifier":
            slot, op, value, before, qualifier = reference_edit(" ".join(sentence.split()))
            key = "ref:" + slot
            entry["slot"] = key
            last = next((f for f in reversed(facts) if f.get("slot") == key and f["status"] in ("stated", "disputed")), None)
            goals = [f["text"] for f in facts if f.get("factKind") == "goal" and f["status"] == "stated"]
            goals += [p["text"] for p in state.get("pins", ()) if p.get("kind") == "objective"]
            if op == "unresolved":
                if last and (before is None or last.get("value") == before) and target_matches(qualifier, goals):
                    last["status"] = "disputed"
                entry.update(status="candidate", text="Current identifier revision needs verification", redacted=True)
            elif (op == "tentative" or (op == "update" and not target_matches(qualifier, goals)) or (op == "replace" and
                    (not last or last["value"] != before or not target_matches(qualifier, goals)))
                    or (op == "set" and last and (last["value"] != value or last["status"] != "stated"))):
                entry["status"] = "candidate"
            else:
                if op in ("update", "replace"):
                    for other in facts:
                        if other.get("slot") == key and other["status"] == "candidate":
                            other["status"] = "superseded"
                if last and last["value"] == value:
                    if last["status"] == "disputed":
                        last.update(status="stated", confirmedAt=ref)
                    continue  # confirmed previous value: clear ambiguity, don't invent a semantic revision
                previous = last
                entry.update(value=value, version=1 if not last else last["version"] + 1)
                if last:
                    entry["supersedes"] = last["source"]
        if fmt and not uncertain:
            op, values = fmt
            last = next((f for f in reversed(facts) if f.get("slot") == "format"
                         and f["status"] in ("stated", "withdrawn")), None)
            active = last if last and last["status"] == "stated" else None
            matches = active is not None and active["value"] == values[0].casefold()
            if matches and (op == "set" or (op == "replace" and values[-1].casefold() == active["value"])):
                continue  # restating the same value does not create a new revision
            if (op in ("replace", "withdraw") and not matches) or (op == "set" and active and not matches):
                entry["status"] = "candidate"  # an ungrounded change never voids a known decision
            else:
                previous = last
                entry.update(slot="format", value=values[-1].casefold(), version=(last["version"] + 1 if last else 1))
                if last:
                    entry["supersedes"] = last["source"]
                if op == "withdraw":
                    entry["status"] = "withdrawn"
        if len(facts) >= MAX_FACTS:
            retired = next((i for i, f in enumerate(facts) if f["status"] == "superseded"), None)
            if retired is not None:
                facts.pop(retired)  # later rows keep their earlier source reference
            elif previous is not None:
                facts[facts.index(previous)] = entry
                continue
            else:
                state["hintOverflow"] = True
                continue
        if previous:
            previous["status"] = "superseded"
        facts.append(entry)


def active_rows(state):
    for row in state.get("naturalFacts", ()):
        if row["status"] != "superseded":
            yield dict(row, kind=LABELS[row["factKind"]] if row["status"] == "stated" else "待核验")
