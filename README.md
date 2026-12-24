<div align="center">

# Context handoff sentinel

**Decide whether a conversation can still prove itself — from behavior, not from turn count.**

[English](README.en.md) · [中文](README.zh-CN.md)

[本地公测候选 · 插件版本 Codex 0.2.0 / DSH 0.4.20 · Quick start](docs/ctx-guard-beta.md)

[本地任务卡与接手差异核对 · Offline task cards](skill/references/task-card.md)

[可选同机引用协议（本轮公测自动跨宿主后置） · Optional same-device references](docs/51-consented-local-transfer.md)

[Codex 自动压缩后的恢复检查 · Codex recovery checks](codex-plugin/README.md)

**已在 DSH 插件市场上架** · [市场页面](https://awesome-dsh-plugin.com/p/Arid-G1FT/ctx-handoff-sentinel--dsh-plugin/) · 分类 `session`

</div>

---

## 安装（DSH 插件市场） · Install from the market

插件已上架 [awesome-dsh-plugin](https://awesome-dsh-plugin.com)（DSH 市场的数据源）：

```sh
# 把 desktop 换成你自己的 profile 名
dsh plugin --profile desktop add github:Arid-G1FT/ctx-handoff-sentinel#path:/dsh-plugin
```

或者打开 DSH → **插件 → 发现**，搜索 `ctx-handoff-sentinel` / 「交接哨兵」一键安装。装完完全重启 DSH。

---

## What it is · 是什么

Native adapters and the portable skill:

| | |
| --- | --- |
| **DeepSeek Harness plugin** | 原生插件：哨兵条、`/guard check`、fork 子代理后台自检（压缩 / 上下文压力 / 步数触发），判红时主动问是否写交接单 |
| **Codex native plugin** | 生命周期 Hook、压缩恢复检查、手动任务卡导出；按 [原生插件安装说明](codex-plugin/README.md) 安装与核对信任状态。 |
| **Portable Agent Skill** | Claude Code / Codex 通用 `SKILL.md` + 两个零依赖 Python 脚本，用 git 工作区做证据核对 |

The common self-check asks three questions; each native adapter documents its own evidence handling:

> **A. Can it recite the immovable constraints?**
> **B. Can it list the changed files with reasons?**
> **C. Can it give the next step and a runnable verify command?**

The model's own verdict is the baseline. Evidence only overrides it on hard
contradictions — a few omitted scratch files never turn a healthy conversation
yellow.

## Get it · 获取

**Native Codex (automatic lifecycle hooks):** follow the [marketplace build, install and Hook trust instructions](codex-plugin/README.md). The installer below only installs the portable, manually invoked skill; it does not install those hooks.

**Portable skill installer** (macOS / Linux / Windows):

```sh
git clone https://github.com/Arid-G1FT/ctx-handoff-sentinel.git
cd ctx-handoff-sentinel

# macOS / Linux
./install.sh --both        # or --claude / --codex; --force to overwrite

# Windows (double-click install.cmd also works)
install.cmd -Force
```

**No git? Download the ZIP**: GitHub → **Code → Download ZIP** → extract → run
`install.sh` / `install.cmd` from the extracted folder.

**No installer needed**: the skill is just files. Copy `skill/` into
`~/.claude/skills/ctx-guard` (Claude Code) or `~/.codex/skills/ctx-guard`
(Codex). No Node, no npm — Python 3.9+ is optional (only for the verdict
script; the skill falls back to applying the policy by hand).

**DeepSeek Harness plugin**:

```sh
dsh plugin --profile desktop add link:"$PWD/dsh-plugin"
```

Requires a full restart afterwards. Check `/guard status`; the default DSH profile has `enabled: true` and `autoProbe: true`. See the [quick start](docs/ctx-guard-beta.md) for manual handoff; no automatic cross-host continuation is claimed.

## Read more · 详细文档

- [English README](README.en.md) — full install, usage, verdict policy, tests
- [中文 README](README.zh-CN.md) — 完整安装、用法、判定规则、测试
- [Keeping up with DSH releases](docs/upgrading-dsh.md) — 升级维护清单
- [Publishing to the DSH plugin market](docs/publishing.md) — 上架插件市场的步骤
- [Verdict policy](skill/references/policy.md) — 判定阈值与取向

## Layout · 目录

```
dsh-plugin/          DeepSeek Harness plugin (host + client + tests)
skill/               Portable Agent Skill (Claude Code / Codex)
docs/upgrading-dsh.md Maintenance contract for DSH releases
```

## License

MIT
