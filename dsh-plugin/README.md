# DSH Context Guard（上下文交接哨兵）

[0.4.5 公测候选使用说明](../docs/ctx-guard-beta.md) · 只安装本插件即可。用 `/guard panel` 查看当前任务和待核验步骤。

| 结果 | 判定 | 动作 |
| --- | --- | --- |
| 本次核对一致 | 🟢 | 在原授权范围内继续 |
| 有待补核项 | 🟡 | 先核对受影响步骤 |
| 约束冲突或缺少关键依据 | 🔴 | 暂停相关动作，核对后再决定是否交接 |

## 为什么不是「压缩了几次」

压缩次数只是元数据，不能证明模型当前还记得什么。一个模型可以只压缩一次就把约束记错，也可以在多次压缩后仍然准确。这个插件因此把压缩当作**触发器**，把三项行为测试当作**判定门**：

1. 让它逐条列出当前不可动的约束（不是「你还记得吗」，而是「列出来」）；
2. 让它列出本会话实际改过的文件和每处原因，并指出一处可抽检的位置；
3. 让它说出下一步和可直接执行的验证命令。

自检题不附答案。DSH 0.2.2 的后台 fork 继承到上一次回合结束。若压缩晚于这一边界，先做本地差异核对，再在同任务继续时按需补回，等回合结束后才启动后台复核。此时结果衡量补回后的状态，无法证明模型在压缩时原样保留了材料。

## 工作方式

```
成功的 compaction/end（当前 fork 尚未包含该事件时等待回合结束）
        │
        ▼
┌──────────────────────────────────────┐
│ 在 fork 子代理里跑三项自检            │  ← 子代理继承本对话，A/B/C 不进你的对话
└──────────────────────────────────────┘
        │
        ▼
子代理回答 A 约束 / B 文件+原因 / C 下一步+验证命令
并在末尾输出：DSH_GUARD_JSON: {...}
        │
        ▼
插件把回答与会话日志核对：
  · 实际写入过哪些文件（原生 write/edit/str_replace_editor）
  · 用户用 /guard pin 固定过哪些约束
  · 报告有没有漏文件、编造文件、缺原因、缺验证命令
        │
        ▼
只把判定写回对话：🟢 / 🟡 / 🔴 + 理由 + 证据计数
（A/B/C 正文留在子代理会话里，不落主对话）
```

**结构信号只负责「什么时候测」**：一次成功压缩、以及手动 `/guard check`。是否交接始终由三项行为测试决定，而不是由 token 数或压缩次数决定。这样也天然适配任何模型：测的是此刻这个模型的真实状态。

## 安装

**已上架 DSH 插件市场**（[市场页面](https://awesome-dsh-plugin.com/p/Arid-G1FT/ctx-handoff-sentinel--dsh-plugin/)），可以直接从市场条目安装：

```sh
# 把 desktop 换成你自己的 profile 名
dsh plugin --profile desktop add github:Arid-G1FT/ctx-handoff-sentinel#path:/dsh-plugin
```

也可以打开 DSH → **插件 → 发现**，搜索 `ctx-handoff-sentinel` / 「交接哨兵」一键安装。

本地开发/调试时，也可以把仓库里的插件目录作为本地 bundle 链入 profile：

```sh
dsh plugin --profile desktop add link:/path/to/ctx-handoff-sentinel/dsh-plugin
```

然后确认 profile `package.json` 的 `dsh.profile.bundles` 里有 `@local/dsh-context-guard`。

**改 Host 侧（`index.js`、`lib/core.js`）要完全重启 DSH 应用才生效**；只改客户端（`lib/client.js`）刷新一次页面即可。

装到其他 profile 同理，把 `desktop` 换成目标 profile 名。

## 命令

在任意对话里输入：

| 命令 | 作用 |
| --- | --- |
| `/guard check` | 立即做一次三项行为自检，**完成后直接返回完整状态**（判定 + 建议 + 报告 + 理由 + 证据），不需要再跑 `/guard status` |
| `/guard reconcile` | 在已配置 `taskCardDir` 的本机会话中核对[任务卡与交接差异](../skill/references/task-card.md)。只回报统计，逐项结果留在本地。 |
| `/guard` 或 `/guard status` | 只读当前状态：判定、压缩记录、自检状态、文件/约束证据（不发起自检） |
| `/guard prompt` | 只打印自检提示词，不发送 |
| `/guard green` / `yellow` / `red` `[原因]` | 人工记录判定；会覆盖模型的自动核对结果，并给模型注入一条简短的行为约束 |
| `/guard pin <约束正文>` | 固定一条不可动约束；之后每次自检和交接单都会拿它核对 |
| `/guard unpin <序号|all>` | 删除固定约束 |
| `/guard handoff` | 请求模型写交接单。用 `/guard status` 核对最近一次回执 |
| `/guard show` | 恢复被 `×` 隐藏的哨兵条（后台自检从未停止） |
| `/guard reset` | 清空当前自检/判定/压缩记录；保留固定约束和文件记录 |

### 典型流程

1. 手动 `/guard check`，或在压缩后由插件自动跑到后台（fork 子代理）；对话里不会出现 A/B/C。
2. `check` 的结果本身就是完整状态：判定 🟢/🟡/🔴 + 建议 + 报告 + 理由 + 证据计数；自动触发时只写回精简判定。
3. 黄灯时核对受影响的步骤，用 `/guard pin` 固定关键约束。
4. 红灯时先核对约束，只有用户决定交接后才运行 `/guard handoff`。

## 底部 Dock

客户端在输入框上方增加一条很窄的「交接哨兵」栏，只在有压缩/自检/判定时出现：

- 状态点 + 标题 + 当前判定/自检状态；
- `自检` = 复制 `/guard check`
- `交接单` = 复制 `/guard handoff`
- `状态` = 复制 `/guard status`
- `详情` 展开：固定约束、证据核对（漏报/未记录/约束命中）、报告内容、下一步/验证命令、原生写入文件。
- `×` 关闭哨兵条：**完全隐藏状态条，不留小圆条、不占位**；后台自检照常运行，`/guard check` 仍可用。**红色交接弹窗不受影响**，仍会出现在输入框上方。输入 `/guard show` 随时恢复状态条（浏览器按会话保存隐藏状态，刷新后保持）。

按钮只复制命令，不会自动发消息；你可以先改一下再发。

## 配置

`desktop` profile 的 `cordis.patch.yml` 已经写入默认配置，可直接改：

```yaml
- id: dsh-context-guard
  name: '@local/dsh-context-guard'
  config:
    enabled: true
    autoProbe: true       # 压缩后自动做一次自检；false = 只提醒，手动 /guard check
    backgroundProbe: true # 自检在 fork 子代理里跑，A/B/C 不进对话，只回判定
    probeProvider: fork   # 'fork' 继承本对话已完成轮次（记忆测试）；'spawn' 是新对话，不测记忆
    probeTimeoutMs: 120000 # 单次后台自检的硬超时
    probeDelayMs: 1200    # 压缩结束后稍等再排入，避免和压缩收尾抢同一时刻
    cooldownMs: 600000    # 10 分钟内不重复自动运行，避免自检自身再触发压缩时循环
    pressureProbe: true   # 上下文占用超过阈值也自动测一次（不等压缩）
    pressureThreshold: 0.7 # 默认达到 70% 时自检，保留 profile 显式设置
    stepProbeInterval: 0  # 每 N 步自动测一次；0 = 关闭
    rootsOnly: true       # 只测主对话，不测每个子代理
    injectAdvice: true    # /guard green|yellow|red 后给模型注入一条简短行为约束
    handoffDir: '.dsh-handoff'  # 交接单写在会话 cwd 下
```

### 什么时候测（四个结构触发）

判定永远只看行为测试；**结构信号只决定「什么时候测」**：

1. **压缩后**（`autoProbe`）：成功压缩会让模型的工作记忆被重写。
2. **上下文压力**（`pressureProbe`）：`tokenMeter` 的下一请求预估占窗口比例 ≥ `pressureThreshold` 时触发。默认值为 70%，原有 profile 明确设置的值继续生效。
3. **步数间隔**（`stepProbeInterval`）：每 N 步测一次，默认关闭。
4. **外部压缩后的请求骤降**：代理层压缩器（billion-context 等）折叠历史时不会发 DSH 的 `compaction/end`。哨兵在每轮结束时记录请求 token，发现骤降 ≥40% 且 ≥10k token 就当作一次压缩，自动补做一次自检。这条不依赖任何插件，纯靠 `tokenMeter` 观测。

### 与 billion-context 对齐

billion-context 的压缩阈值是 `compress.maxContextLimit`，**默认 `"75%"`**：历史超过窗口 75% 时立即触发压缩。推荐“先测再压”，让哨兵提前一点拿到判定：

```yaml
# 哨兵 profile patch
- id: dsh-context-guard
  config:
    pressureProbe: true
    pressureThreshold: 0.70   # 比 compress.maxContextLimit（0.75）提前 5%
```

- **先测再压**：0.70 触发一次行为自检，75% 才由 billion-context 压缩；判红时有 5% 余量决定是否交接。
- **压完自动再测**：native 压缩会触发 `compaction/end` → `autoProbe`；代理层压缩没有这个事件，就由上面的“请求骤降”触发器补测。**压缩触发的自检不受 `cooldownMs` 限制**——压缩重写了工作记忆，即使几分钟前刚因压力测过也要重测；压力/步数触发仍受冷却限制，避免烧钱。
- 如果压缩阈值改成 0.80，哨兵相应改成 0.75，保持 5% 提前量；想同一时刻测就设成相同数值（压完再测）。
- 压力/步数触发共用 `cooldownMs`（600s）；压缩触发不受冷却限制，但同一时刻不会重复排队（`queued` 状态直接跳过）。

### 判红后弹出交接确认（输入框上方）

判定为 🔴 时，**输入框上方会弹出一个小窗口**：

> 🔴 先暂停受影响的步骤，核对当前约束。
> 用 `/guard panel` 查看影响。单次告警无法判断是否需要换对话。
> **[写交接单] [稍后]**

- 点「写交接单」→ 客户端调用插件注册的 `POST /api/dsh-context-guard/handoff`，宿主给模型发一条**框架提示**，由模型用 write 工具写完整文档；**用户不需要执行任何命令**。
- 点「稍后」后，浏览器按会话、判定来源、事件序号和时间记下本次选择。同一判定不再弹出，新红灯会重新询问。升级后旧版的全局隐藏设置和无法区分判定的旧记录不再沿用，已有浮栏或红灯提示可能重新出现一次。
- 只有收到对应回执才显示请求已交给模型。文件是否写成请核对会话返回的路径。遇到回执异常，先查看会话记录，避免重复请求。
- **判定何时显示**　支持持久收件箱的桌面端在回执入箱时更新浮栏，绿灯和黄灯无需额外唤醒主模型。运行 `/guard check` 后可对照命令结果与浮栏。后台报告稍后送达模型时沿用同一判定。红灯仍可能额外唤醒一次空闲主模型。没有持久收件箱的旧宿主要等下一次模型步骤。
- 同一会话收到请求后，哨兵只核对本次在工作区内新建的交接单（原生 `write`，最多 64 KiB）。读取宿主的版本与落盘正文，核对用途、核心事实、十个顺序编号的章节和固定约束原文。核对结果仅说明写入时的结构和原文匹配，不证明事实正确或文件以后没有变化。
- 每次生成会指定一个独立的 Markdown 结束标记。仅清理唯一匹配标记后最多三行、512 字节以内的普通短尾，不依赖特定纠错词。标记缺失、重复、尾部有代码、引用、疑似限制或指令时保留并提示待核验。标记内只筛查部分明显改稿提示，无法判断任意一句话是否切题。
- 固定约束要在开头或第 9 节逐条写明。仅在本次会话能核实所有者固定命令、项目与会话仍一致且没有后续改口迹象时，才可在第 9 节补回简单的单行禁令原文。其他约束只核对。仅见于历史、示例、疑似撤销或存在冲突时保留原文并提示待核验。无法保证识别所有改述和未固定的要求。
- 清理和补回共用同一次原生 edit，受当前工具权限与版本检查限制。修改后逐字节读回核对。权限不足或版本变化时不重试。人工判灯与交接单核验分别显示。
- 弹窗显示本次请求的结果，`/guard status` 可查最近一次。没有原生工具回执、缺少接口或会话中断时不能按核验成功处理。宿主原有工具历史仍可能保留初次生成稿，核验回执不附正文。
- 交接单由**模型写**，因为只有模型知道：哪些方案被否决、为什么、哪些做法试过失败、验证到了什么程度。插件只提供确定性素材（文件写入记录、约束、验证命令）和十段框架（授权边界 / 目标与验收 / 进度盘点 / 决策与被否决 / 文件清单 / 坑与失败 / 卡点 / 下一步 / 约束 / 复跑命令），不替模型编内容。
- `/guard handoff` 等价于点「写交接单」；`/guard handoff draft` 才会写插件生成的确定性草稿（无模型参与，适合脚本/无客户端场景）。
- **`×` 只隐藏状态条**，红色弹窗照样出现；`/guard show` 恢复状态条。

所以交接文档不会再出现「未提供/待补充」的空壳：提示里明确要求 **不允许用占位符**，记不清的必须写「无法确认」。

### 后台自检（`backgroundProbe`）

默认 `true`：`/guard check` 或压缩后的自动自检都会在 **fork 子代理**里完成——子代理继承本对话的已完成轮次，所以测的还是同一份工作记忆，但它在自己的会话里回答，A/B/C 不进入你的对话。完成后插件只把判定（🟢/🟡/🔴 + 理由 + 证据计数）写回对话和哨兵条。

- 后端不可用、子代理超时、或回答里没有可解析的 `DSH_GUARD_JSON` 时，本次自检直接失败、**不会**退化成在对话里刷 A/B/C；把 `backgroundProbe` 设为 `false` 可以回到旧的可见问答模式。
- 子代理的回答只用于解析判定，正文不外泄、不写入交接单。
- 每次后台自检会多花一次子代理的模型调用，且不再占用主对话的上下文。

## 判定逻辑（证据核对）

**判定与上下文占用率、压缩次数无关**——那些只决定「什么时候测」，从不参与打分。打分规则是「模型自评打底，证据只在硬矛盾时覆盖」：

模型自评的 `green/yellow/red` 是基线。证据核对只在下面这些**硬矛盾**上升级判定：

- **约束**：用 `/guard pin` 固定过约束，但一条都没复述 → 🔴；只复述一部分 → 至少 🟡。
- **记不清**：`unknowns` 里承认记不清约束/规则 → 🔴。
- **文件差异** · 摘要省略不证明原件丢失。即使 64 项写入只报告 5 项，也不能单凭数量要求交接。
- **大面积漏报** · 至少 3 项写入而报告未列出任何路径，或漏报超过一半且至少 2 项时提示局部补核。
- **疑似编造**：报告里 ≥3 个文件不在原生写入记录里、并且占报告文件数一半以上 → 🟡。
- **下一步缺失**：没有下一步、没有验证命令、或验证命令明显不可执行 → 🟡。

> 为什么要分两档：真实案例里一个 1M 窗口的 kimi 会话写了 64 个文件，自检只列出 5 个（92% 漏报）却自评 green；只封顶到 🟡 会让「已经明显降智」的对话继续跑下去。97% 之外的少量漏报仍是提示，不降级。

以下情况**只作为提示，不降级**（旧版本会把它们全部算成 🟡，导致健康对话被误判）：

- 少量文件漏报（辅助脚本、临时文件没列全）；
- shell 写入的文件（会话日志、备份、生成物）不在原生 `write/edit` 记录里；
- 模型诚实列出的不确定项；
- 文件修改原因写得短；
- 没有固定约束时报告写「无」。

真正确认编造后，用 `/guard red` 人工覆盖；人工判定优先于自动核对。新的一次压缩会让旧判定过期。

> 这套规则的取向是：**证据用来抓硬伤，不用来挑刺**。一次 29% 占用、从未压缩、模型自评 🟢 的健康对话，不应该因为「漏列了几个修复脚本」被判黄。

## 与 dsh-context 的关系

**它是独立插件，不是 `dsh-context` 的扩展或依赖。**

- 不 import、不修改、不调用 dsh-context 的内部实现；卸载 dsh-context 后本插件仍然工作。
- 两者可以同时安装：dsh-context 的 Context / Fleet / `/context` 继续用来看结构、压缩事件、文件活动、命令执行。
- 本插件只在自己的 `contextGuard` projection 里记录：压缩、自检、判定、固定约束、原生写入文件、模型/窗口。它不复制 dsh-context 的仪表盘。
- 结构信号（占用率、压缩回收量、文件活动）适合用来决定「要不要提前测一次」，不适合直接决定「是否交接」。交接必须过行为测试。
- 如果你要的是技术上和 dsh-context 联动的版本（读它的 projection 显示结构、按占用率触发自检），那是另一种“软伴生”设计；当前版本刻意保持独立，避免跟它的版本升级耦合。

## 成本与隐私

- 不发起网络请求，不读取模型凭据。
- 每次自检会额外消耗**一次子代理**的模型调用（`backgroundProbe`），但不再占用主对话上下文；把它设为 `false` 则退回旧的「在对话里回答 A/B/C」模式，或把 `autoProbe` 设为 `false` 只用 `/guard check` 手动触发。
- 交接单写在本地 `<session cwd>/.dsh-handoff/`，不会上传。
- 插件只读取本会话的 session log projection、token meter、agent 接口；不读其他会话内容。

## 已知限制

- **shell 写入不在原生文件工具记录里**：用 `pwsh` / `bash` 的 `Set-Content`、重定向等方式写的文件不会被记入「实际写入」清单。报告里出现这类文件时插件只在理由里提示「不在原生写入记录、多为 shell 写入」，不降级；交接单会标「磁盘上不存在」帮助抽检。
- **模型可能不按格式回答**：没有 `DSH_GUARD_JSON` 时后台自检会明确失败，不会退回在对话里刷 A/B/C；可以重试或人工 `/guard green|yellow|red`。
- **后台自检的提示词只进子代理**：fork 子代理持有自己的会话，主对话只收到判定。`backgroundProbe: false` 的旧模式才会把自检题排进主对话。
- **自动自检只针对主对话**：`rootsOnly: true` 时子代理的压缩不会触发；需要时对子代理单独 `/guard check`。

## 验证

1. 任意会话运行 `/guard status`，应看到「上下文交接哨兵」。
2. 运行 `/guard pin 不要修改 dsh-context 包`，再 `/guard status`，应看到固定约束 1 条。
3. 运行 `/guard check`，应直接返回完整状态（判定 + 建议 + 报告 + 证据），对话里不出现 A/B/C。
4. 运行 `/guard handoff`，应在会话 cwd 下生成 `.dsh-handoff/<sessionId>-<timestamp>.md`。
5. 点哨兵条的 `×`，整条消失且不占位；输入 `/guard show` 恢复。

Host 侧的 projection 会以 `contextGuard` 键写入 `session_projcache`；可以用它确认插件已经加载并折叠了当前会话。

## 测试

```sh
node test/beta.test.mjs      # 当前任务、项目记忆、补回、分支及用户隔离
node test/core.test.mjs      # 触发、报告解析、证据核对、后台判定折叠、交接提示词、dock epoch
node test/host.test.mjs      # host 接线、后台 fork 自检、check=status、压力/步数触发、判红询问交接、inject 守卫回归
node test/client.test.mjs    # 1 项：client bundle 加载并注册输入框上方 Dock
node test/scenario-report.mjs # 可读的效果回放
```

> 本机 `node` 不在 PATH；用 DSH 自带运行时执行：
> `C:\Users\21243\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\node\bin\node.exe test/core.test.mjs`

## 版本兼容与维护

插件只依赖公开的 harness 接口（commands / sessionProjections / agents /
subagents / session events / client slots）。**DSH 升级后的核对清单、每个接口的
断裂症状、以及什么时候该升 `STATE_VERSION`，都在仓库的
[`docs/upgrading-dsh.md`](../docs/upgrading-dsh.md)。**

一句话版：升级后先跑上面三条测试 → 完全重启 → `/guard check` 冒烟 → 把
`engines.dsh` 和兼容表更新到实测过的版本。

## 排障

- **`/guard` 找不到**：Host 侧代码在应用启动时加载，**必须完全重启 DSH**；只刷新页面不够。
- **Dock 没出现**：Dock 只在会话里发生过压缩、自检或判定后出现；新会话空白时故意不占位置。先 `/guard status` 或 `/guard check`。如果之前点过 `×`，状态条会一直隐藏，`/guard show` 恢复；**红色交接弹窗不依赖状态条**，隐藏时也会出现。
- **判红但没看到弹窗**：确认已完全重启 DSH（客户端模块在启动时加载）；判红且助手空闲时，插件会唤醒一个步骤让判定立刻落盘——如果对话里没有出现这次唤醒，说明宿主还是旧版本。仍没有就 `/guard show` 或直接 `/guard handoff`。弹窗本身不依赖 dock 可见性。
- **自动自检太吵**：把 `autoProbe` 改成 `false`，只保留 `/guard` 手动触发。
- **模型没按要求输出 JSON**：Dock 会显示「已回答，待人工判定」，直接用 `/guard green|yellow|red` 记录你的判断即可；插件不会替你猜。
- **想撤销判定**：`/guard reset` 清空自检/判定，再用 `/guard check` 重测。

## 卸载

在插件页移除 `@local/dsh-context-guard`，或：

```sh
dsh plugin --profile desktop remove @local/dsh-context-guard
```

再从 profile `package.json` 的 `dsh.profile.bundles` 里删掉 `@local/dsh-context-guard`，并从 profile `cordis.patch.yml` 里删掉 `id: dsh-context-guard` 的配置覆盖。插件目录（仓库里的 `dsh-plugin/`）可一并删除；已生成的 `.dsh-handoff/` 文件不会自动删除。
