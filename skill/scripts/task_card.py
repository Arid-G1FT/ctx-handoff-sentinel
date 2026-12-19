"""Offline task-card comparison for the standalone skill."""

import time

_SCOPE = ("project", "task", "branch")
_TARGET = ("version", "snapshot", "config", "range")
_CHANNELS = ("test", "acceptance", "release")
_KINDS = ("goal", "constraint", "ban", "decision", "material", "permission", "result", "evidence")
_STATES = ("restored", "omitted", "conflict", "unverifiable")
# Match JavaScript String.trim on JSON strings.
_WHITESPACE = " \t\n\r\v\f\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"


def _text(value):
    return isinstance(value, str) and bool(value.strip(_WHITESPACE))


def _complete(value, keys):
    return isinstance(value, dict) and all(_text(value.get(key)) for key in keys)


def _same(value, expected, keys):
    return _complete(value, keys) and all(value[key] == expected[key] for key in keys)


def _ids(values):
    return isinstance(values, list) and all(_text(value) for value in values)


def _unique(rows):
    return all(_complete(row, ("id",)) for row in rows) and len({row["id"] for row in rows}) == len(rows)


def _evidence_state(item, receipts, scope, target):
    receipt = receipts.get(item["value"]) if isinstance(receipts, dict) else None
    if (
        not isinstance(receipt, dict)
        or receipt.get("readable") is False
        or receipt.get("channel") != item["channel"]
        or not _complete(receipt.get("scope"), _SCOPE)
        or not _complete(receipt.get("target"), _TARGET)
        or not _complete(target, _TARGET)
        or receipt.get("status") not in ("PASS", "FAIL")
    ):
        return "unverified"
    status = receipt["status"]
    if not _same(receipt["scope"], scope, _SCOPE) or not _same(receipt["target"], target, _TARGET):
        return "historical" if status == "PASS" else "unverified"
    return status


def _compare(item, rows, valid, scope, now):
    decision = item["kind"] == "decision"
    sources = []
    result = {"status": "unverifiable", "observedSources": sources}
    if not _complete(item, ("value", "source")) or item.get("readable") is False:
        return result
    if decision:
        if item.get("confirmed") is not True or not _text(item.get("revision")):
            return result
        if "expiresAt" in item:
            expires = item["expiresAt"]
            if (
                type(expires) not in (int, float)
                or abs(expires) > 2**53 - 1
                or expires % 1 != 0
                or type(now) not in (int, float)
                or expires <= now
            ):
                return result
        result["effective"] = item["revision"]
    if not valid:
        return result
    if not rows:
        result["status"] = "omitted"
        return result

    unknown = False
    conflict = False
    for row in rows:
        if "scope" in row and not _same(row["scope"], scope, _SCOPE):
            unknown = True  # Keep the foreign row's source private.
            conflict = conflict or _complete(row["scope"], _SCOPE)
            continue
        if (
            row.get("readable") is False
            or not _complete(row, ("value", "source"))
            or (decision and not _text(row.get("revision")))
        ):
            unknown = True
            continue
        if row["source"] not in sources:
            sources.append(row["source"])
        changed_revision = decision and row["revision"] != item["revision"]
        if row["source"] != item["source"] or row["value"] != item["value"] or changed_revision:
            conflict = True
            replaces = item.get("replaces")
            if not changed_revision or not _ids(replaces) or row["revision"] not in replaces:
                unknown = True
    result["status"] = "conflict" if conflict else "unverifiable" if unknown else "restored"
    if decision and conflict and not unknown:
        result["resolved"] = True
    return result


def reconcile(current, card, observed, receipts, now=None):
    """Compare local JSON data. The trusted card defines requirements and now is milliseconds."""
    if now is None:
        now = time.time_ns() // 1_000_000
    current = current if isinstance(current, dict) else {}
    scope, target, global_bans = current.get("scope"), current.get("target"), current.get("globalBans", [])
    evidence = dict.fromkeys(_CHANNELS, "unverified")
    counts = dict.fromkeys(_STATES, 0)
    output = {
        "status": "unverified",
        "items": [],
        "steps": [],
        "counts": counts,
        "evidence": evidence,
        "globalBans": [],
    }
    if not isinstance(global_bans, list) or not all(
        _complete(ban, ("id",)) and ban.get("shared") is True for ban in global_bans
    ):
        return output
    output["globalBans"] = [ban["id"] for ban in global_bans]
    if (
        not _complete(scope, _SCOPE)
        or not _complete(target, ("version",))
        or not isinstance(card, dict)
        or not _same(card.get("scope"), scope, _SCOPE)
        or card.get("version") != target["version"]
    ):
        return output

    items, steps = card.get("items"), card.get("steps")
    if (
        not isinstance(items, list)
        or not any(isinstance(item, dict) and item.get("kind") == "goal" for item in items)
        or not isinstance(steps, list)
        or not steps
        or not _unique(steps)
        or not all(_text(step.get("value")) and _ids(step.get("requires")) for step in steps)
    ):
        return output
    entries = items + [dict(ban, kind="ban") for ban in global_bans]
    if not _unique(entries) or not all(
        item.get("kind") in _KINDS
        and ("scope" not in item or _same(item["scope"], scope, _SCOPE))
        and (item["kind"] != "ban" or (_ids(item.get("blocks")) and item["blocks"]))
        and (item["kind"] != "evidence" or item.get("channel") in _CHANNELS)
        for item in entries
    ):
        return output

    observed = observed if isinstance(observed, dict) else {}
    groups = observed.get("groups")
    valid = (
        _same(observed.get("scope"), scope, _SCOPE)
        and observed.get("readable") is not False
        and _text(target.get("snapshot"))
        and observed.get("version") == target["version"]
        and observed.get("snapshot") == target["snapshot"]
        and isinstance(groups, list)
        and all(isinstance(group, list) and all(_complete(row, ("id",)) for row in group) for group in groups)
        and any(groups)
    )
    indexed = {}
    if valid:
        for group in groups:
            for row in group:
                indexed.setdefault(row["id"], []).append(row)

    output["scope"] = {key: scope[key] for key in _SCOPE}
    output["target"] = {key: target[key] for key in _TARGET if _text(target.get(key))}
    output["status"] = "checked" if valid else "unverified"
    satisfied = set()
    blocked = {}
    gates = {channel: [] for channel in _CHANNELS}
    for item in entries:
        item_id = item["id"]
        bans = item["blocks"] if item["kind"] == "ban" else []
        affected = []
        for step in steps:
            step_id = step["id"]
            applies = "*" in bans or step_id in bans
            if item_id in step["requires"] or applies:
                affected.append(step_id)
            if applies:
                blocked.setdefault(step_id, []).append(item_id)
        row = {
            "id": item_id,
            "source": item["source"] if _text(item.get("source")) else None,
            "scope": "global" if item_id in output["globalBans"] else "local",
            "steps": affected,
        }
        row.update(_compare(item, indexed.get(item_id, []), valid, scope, now))
        if item["kind"] == "evidence":
            row["channel"] = item["channel"]
            row["receipt"] = item["value"] if _text(item.get("value")) else None
            row["state"] = (
                _evidence_state(item, receipts, scope, target)
                if row["status"] == "restored"
                else "unverified"
            )
            if row["state"] == "unverified" and row["status"] == "restored":
                row["status"] = "unverifiable"
            gates[item["channel"]].append(row["state"])
        if (row["status"] == "restored" or row.get("resolved")) and row.get("state", "PASS") == "PASS":
            satisfied.add(item_id)
        else:
            row["recheck"] = (
                "current.json"
                if row["scope"] == "global"
                else "receipts.json"
                if item["kind"] == "evidence"
                else "card.json"
            )
        counts[row["status"]] += 1
        output["items"].append(row)

    for channel, states in gates.items():
        if states:
            evidence[channel] = next(
                state for state in ("FAIL", "unverified", "historical", "PASS") if state in states
            )
    for step in steps:
        bans = blocked.get(step["id"], [])
        issues = list(
            dict.fromkeys(bans + [item_id for item_id in step["requires"] if item_id not in satisfied])
        )
        state = "blocked" if bans else "pending" if not valid or issues else "ready"
        output["steps"].append({"id": step["id"], "state": state, "issues": issues})
    return output
