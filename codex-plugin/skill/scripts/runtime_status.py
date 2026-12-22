"""Read local Codex installation records and the current session's Hook observations."""
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re

try:
    import tomllib
except ImportError:
    tomllib = None


VERSION = "0.2.0"
PLUGIN_ID = "ctx-guard@context-sentinel-local"
HOOKS = ("session_start", "pre_tool_use", "post_tool_use", "post_model_request", "user_prompt_submit", "session_end")


def _installed_version(home):
    cache = home / "plugins/cache/context-sentinel-local/ctx-guard"
    versions = []
    try:
        for path in cache.glob("*/.codex-plugin/plugin.json"):
            version = path.parent.parent.name
            if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
                continue
            try:
                manifest = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(manifest, dict) and manifest.get("name") == "ctx-guard" and manifest.get("version") == version:
                versions.append(version)
    except OSError:
        return None
    return max(versions, key=lambda version: tuple(map(int, version.split("."))), default=None)


def _configuration(home):
    if tomllib is None:
        return None, None
    try:
        with (home / "config.toml").open("rb") as stream:
            config = tomllib.load(stream)
    except (OSError, ValueError):
        return None, None
    plugins = config.get("plugins")
    plugin = plugins.get(PLUGIN_ID) if isinstance(plugins, dict) else None
    enabled = plugin.get("enabled") if isinstance(plugin, dict) else None
    if not isinstance(enabled, bool):
        enabled = None
    hooks = config.get("hooks", {})
    records = hooks.get("state", {}) if isinstance(hooks, dict) else None
    if not isinstance(records, dict):
        return enabled, None
    trust_records = 0
    for hook in HOOKS:
        record = records.get(f"{PLUGIN_ID}:hooks/hooks.json:{hook}:0:0")
        if isinstance(record, dict) and any(
            isinstance(record.get(key), str) and record[key].strip()
            for key in ("trusted_hash", "trusted_content_hash")
        ):
            trust_records += 1
    return enabled, trust_records


def _time(value):
    return float(value) if type(value) in (int, float) and math.isfinite(value) else None


def inspect_runtime(state, *, live=False, home=None):
    """A live status query proves its own invocation without updating the ledger."""
    if home is None:
        home = os.environ.get("CODEX_HOME") or Path.home() / ".codex"
    home = Path(home)
    installed = _installed_version(home)
    enabled, trust_records = _configuration(home)
    state = state or {}
    event = (state.get("events") or [{}])[-1]
    last_at = _time(event.get("at"))
    last_version = event.get("version")
    if last_at is None or not isinstance(last_version, str) or not last_version:
        last_version = None
    assessed_at = _time((state.get("lastAssessment") or {}).get("at"))
    live_version = VERSION if live else None
    mismatch = installed is not None and any(
        version is not None and version != installed for version in (last_version, live_version)
    )
    legacy_gap = last_version is None and assessed_at is not None and (last_at is None or assessed_at > last_at)
    if state.get("closed"):
        status = "closed"
    elif enabled is False:
        status = "disabled"
    elif mismatch or legacy_gap:
        status = "stale"
    elif live:
        status = "active"
    elif last_version is not None and last_version == installed:
        status = "observed"
    else:
        status = "unknown"
    observations = {r["event"]: r for r in state.get("events", []) if "event" in r}
    observations.update(state.get("hookObservations", {}))
    tool = observations.get("PostToolUse", {})
    tool_version = tool.get("version") if _time(tool.get("at")) is not None else None
    return {"status": status, "installedVersion": installed, "lastVersion": last_version, "lastAt": last_at,
            "lastToolAt": _time(tool.get("at")), "lastToolVersion": tool_version,
            "lastModelAt": _time(observations.get("PostModelRequest", {}).get("at")),
            "trustRecords": trust_records, "enabled": enabled, "live": bool(live), "liveVersion": live_version}


def describe_runtime(info):
    labels = {"active": "本次消息 Hook 已响应", "observed": "历史记录与安装版本一致", "stale": "采集记录有断点或版本不一致",
              "unknown": "运行状态未知", "closed": "会话已关闭", "disabled": "插件已禁用"}
    status = info["status"]
    installed = info["installedVersion"] or "未知"
    recent = "无记录"
    if info["lastAt"] is not None:
        try:
            recent = datetime.fromtimestamp(info["lastAt"]).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
        except (OSError, OverflowError, ValueError):
            recent = "时间未知"
        recent += f"（版本 {info['lastVersion'] or '未知'}）"
    count = info["trustRecords"]
    trust = f"{count}/{len(HOOKS)}" if count is not None else "未知"
    query = f"本次查询已直接收到 Hook（版本 {info['liveVersion']}）" if info["live"] else "本次查询无 Hook 直接响应"
    text = (f"Hook 运行 · {labels[status]} · 本机安装版本 {installed} · 最近自动采集 {recent}"
            f" · 本机信任记录 {trust} · {query}")
    text += f" · 最近工具 Hook 版本 {info.get('lastToolVersion') or '无记录'}"
    if status == "disabled":
        return text + "。可启用插件后重新打开或新建会话。"
    if status in ("stale", "unknown"):
        return text + "。可重新打开或新建会话后再次查询。"
    return text + "。"
