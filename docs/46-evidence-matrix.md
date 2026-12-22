# #46 双端行为与验收矩阵（读取证据分线）

基线为 `8c40697dbf3708dfb34f60ed35ff2cf5ba4adbc5`。本 PR 只同步**读取与恢复的证据分层**。不同宿主用各自可信的事件，不移植对方的窗口、弹窗或权限。下表不将能力已存在写成用户效果已证实。B、C 两线的验收另记，不因本 PR 合并关闭 #46。

| 能力 | Codex | DSH | 当前证据与边界 |
|---|---|---|---|
| 任务卡、禁令、决策 | 本地回归；`codex-plugin/skill/scripts/context_card.py`、`skill/tests/test_context_checks.py`（均在 codex-plugin 下） | 本地回归；`dsh-plugin/lib/session-card.js`、`test/beta.test.mjs` | 两端保留来源和局部依赖，缺证据不放开权限。所有条件句的跨端等价性仍需复核，不以摘要代替原令。 |
| 检索、恢复与预算 | `codex-plugin/skill/scripts/recovery.py`，`skill/tests/test_recovery.py` | `dsh-plugin/lib/session-recovery.js`、`test/beta.test.mjs`，本 PR 另测摘要逐行保留、后续送达、绑定首次自报与未知 | 三类证据不等价：首报列出不是独立记忆，送达恢复不是摘要原有。DSH 只计算可按来源和逐行文字核对的摘要事实；普通转述不能用来证明丢失。 |
| 项目记忆、隔离 | `codex-plugin/skill/scripts/project_notes.py` 的项目、分支、读写、撤销测试 | `dsh-plugin/lib/project-memory.js`、`project-scope.js`，主会话与访客/子代理隔离测试 | 新读证据按已确认的当前 owner 任务分开，只保存在运行时；换任务、分支、无明确任务、重启不延用旧凭据。不会把读取证据当作授权。 |
| 文件读取证据 | `recovery.verified_body/record_snapshot/read_status`；用真实文件和宿主命令识别器作共享回归 | `lib/read-evidence.js`；直接原生 read 的执行观察、版本复核、会话 tool/result 的实际正文和行号必须一致 | [17 个双端案例](../tests/compat/)，另有 DSH 宿主联验。单次完整、同版分段完整、片段、跨版、未知分列。Git 路径清单不计正文，64 项清单/5 条报告不是丢了 59 份正文。 |
| 测试、独立验收、发布凭据 | `skill/tests/test_phases.py`、`test_layers.py` | `dsh-plugin/lib/task-card.js` 与 `test/beta.test.mjs` | 本 PR 没有取得新的**独立生产验收或发布回执**；不能由测试或一份版本号直接推出发布。跨端相同版本、范围、配置云端配对验收仍待验证。 |
| 风险、交接和修稿 | `codex-plugin/skill/scripts/guard.py` / `handoff.py` | `dsh-plugin/lib/core.js` / `handoff-check.js` / `handoff-review.js` | 普通覆盖缺口不单独升红或执行交接。Codex 的语义修稿由 #46 的另一分支核对；本 PR 不给无模型审核的内容发通过凭据。 |
| 宿主特有能力 | Codex Hooks 与宿主给出的命令/正文输出 | DSH 浮栏、文件系统观察和会话面板 | 能力不同不构成缺陷；不改用户的 Hook 信任或全局权限。 |

## 复现与验收

- Codex：`python -B tests/compat/read_evidence.py`。DSH：`node --test tests/compat/read-evidence.test.mjs`。同一 JSON 包含正例、反例与缺证据例。CI 两端分列；任一端缺失不算双端通过。
- DSH 真实 headless 宿主（不是模型 A/B）：把当前 DSH 插件与 [本机 smoke 驱动](../tests/compat/dsh-native-smoke/) 链入专用、全新的 headless profile。启用 dsh-base / dsh-headless / dsh-context-guard，以 `test.patch.yml` 追加驱动；在名为 `synthetic-ctx46` 的独立 Git 目录写四行合成 `sample.txt`，设置 `DSH_HOME` 和 `CTX46_RECEIPT` 指向隔离 profile 与独立收据路径，从该目录运行已安装 CLI 的 `dsh headless --patch <test.patch.yml>`。模型流由测试驱动提供，不发生成请求。真实文件工具执行两次、返回行 1–2 和 3–4，实际 `/guard panel` 读取反馈。在旧主线同一输入不能显示累计读全，在候选版能。不要接入日常 profile。
- [脱敏的修前/修后联验回执](./46-evidence-native-smoke.json) 只保留工具事件和计数。同一安装版另实测前台自检：首次请求跳过时首报显示未知，第二次有效报告列两份文件，第三次列三份时首报仍为两份。首报直接来自宿主投影接受结果，取消或失败轮次不会发出回执。它不是 0/5/10 次真实模型压缩实验，不证明人工节省了分钟数或模型能力提升。
- 台账记录最近 256 个相关事件，丢弃更早的会明确注明；未知的工具动作保守中断累计；原生 glob/grep 或精确的 git 列名操作也须在工具结束后重新比较原生目标的版本，才保留之前的读取凭据。未结算、改版或元信息不可用均不延用。前台答复结算、持久收件箱和旧式通知共同按可信回执顺序选择第一份，与恢复内容真正送达分别计数。版本不可用、读失败、缺少实际输出、嵌套调用、截断行、视窗与正文不一致均不发完整标签。只检查相同原生目标的元信息，不额外读取正文，不查询私聊。台账不做持久化，因此重启后需重新取得原生回执。
