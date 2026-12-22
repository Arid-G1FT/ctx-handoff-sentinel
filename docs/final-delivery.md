# 最终交付核对（只读）

“已提交、已合并、已测、独立验收、已部署”是五个不同结论。这个入口只核对已有任务卡和原件；它不派工、不发起测试、不写状态、不替机主批准或结案。普通 `/guard reconcile` 的 `checked` 只表示完成上下文比对，不是这个交付判断。

- DSH：在**受控**的当前主会话，用已有 `taskCardDir`，由用户输入 `/guard reconcile final`。
- Codex：在构建/安装的插件内执行 `python skill/scripts/guard.py --root <工作区> --session <会话ID> --final-delivery <私有卡根目录> --json`。去掉 `--json` 看简报。这个可选入口使用 Node.js 20+，其他 Python/Hook 路径不需要 Node。退出 0 仅表示报告已产生，不等于通过。
- 双端打包的是同一份报告逻辑，使用已有 reconcile 来比对当前观察、约束及步骤，只给依赖相关事实的步骤加待核项。不会读取其他会话或索引整个工作区。历史结果不是本次通过。

## 准备现有证据，而不是让模型改写收据

输入沿用[任务卡格式](../skill/references/task-card.md)：私有卡根下 `<会话ID>/current.json`、`card.json`、`observed.json`。根及会话目录须在工作区以外且不能嵌套工作区，POSIX 权限 0700，Windows 由操作者设置私有 ACL。数据由用户或可信采集端提供；不能让受审模型自填可信登记。模型自述、路径清单及旧式 `receipts.json` 中手工写的 PASS **都不能为最终交付放行**。

1. `current` 加入与实况匹配的 `workspace`、`session`；`scope` 含 project/task/branch，`target` 含 version/snapshot/config/range。加入：
   ```json
   {"delivery":{"schema":1,"author":"worker-A","issuers":{"commit":"trusted-vcs","merge":"trusted-vcs","test":"ci","acceptance":"reviewer-B","release":"deployment"}}}
   ```
   这是可信操作者配置的采集者身份，不是让作者给自己贴“独立评审”的标签。验收来源不能与作者相同。它不联网认证声明者、查询现场或验证签名，不能防御同一权限主体同时篡改登记和原件。如果来源没有独立取得，不应登记为可信。
2. 在已有任务卡内保留最初目标、有出处的有效规则/决定及其版本，未完成步骤使用已有 `steps.requires`。在需要核验实物的 material/result 项添加 `"artifact":{"path":"reports/demo.txt","sha256":"<原件64位小写摘要>"}`。不把当前临时计算的哈希冒充既有评审所对应的哈希。工作区相对路径只读，拒绝目录跳转、链接、硬链接、设备、超限或不可读原件。单件限 8 MiB、本次原件及凭据总量 48 MiB；更大原件不猜测结果。
3. 每类交付结论是已有 `kind:evidence` 项，分别使用 `commit/merge/test/acceptance/release`。它的 `value` 是唯一回执 ID，`source` 是来源索引。增加 `"proof":{"step":"verify-tests","file":"proof-test.json","sha256":"<已独立固定的原始回执摘要>","artifacts":["doc"]}`。凭据只能是该私有会话内的 `proof-*.json` 原始文件。每个结论至少绑定一件实际产物，且要覆盖相应步骤依赖的所有标作 artifact 的条目。
4. 每个原始回执要有 `id/source/issuer/channel/status/scope/target/basis/artifacts/stage/step`，例：
   ```json
   {
     "id":"run-9","source":"ci#9","issuer":"ci","channel":"test","step":"verify-tests","stage":"tests-executed","status":"PASS",
     "scope":{"project":"demo","task":"A","branch":"main"},
     "target":{"version":"v2","snapshot":"tree-2","config":"profile-A","range":"doc"},
     "basis":[{"id":"goal","kind":"goal","source":"owner#1","value":"deliver the pack"}],
     "artifacts":{"doc":{"kind":"material","source":"workspace","value":"reports/demo.txt","path":"reports/demo.txt","sha256":"<已测原件的64位小写摘要>"}}
   }
   ```
   `proof.step` 与原件的 `step` 必须指向同一个、明确产出此项结论的步骤，该步骤的 `requires` 包含本回执。其他步骤可把它列为输入，但不会重定其核对基准：例如部署依赖已通过测试，缺部署清单不影响测试；测试真的失败才影响依赖它的部署。没有明确产出步骤就不放行。`basis` 按可信卡顺序列入最初目标，以及**相应步骤**依赖的决定/规则/权限和适用禁令；保留其 ID、出处、值和已登记的 revision/confirmed/expiresAt/replaces/blocks/shared。不能遗漏例外条件。每个材料以 ID 为键，记录 kind、来源 source、值 value、工作区相对 path、sha256，以及任务卡中注明的 revision（如有）；scope/target 仍须一致。相同字节不能替不同来源或路径的新产物通过，单留摘要的旧收据不可用于当前交付。五种 stage 分别为 `commit-created/merge-complete/tests-executed/independent-acceptance/deployment-verified`。创建了标签或排入部署队列并非验证了部署。
5. `observed` 记录当下实际恢复的事实和来源，不用经过修饰的模型摘要代替。原件有了但当前观察不支持相应结论，也不报通过。打开证据记录后如果工作区还在写，先固定快照再重跑；报告不是跨文件的原子事务。

局部结果包括 `PASS/FAIL/conflict/historical/unverified`，每个问题列关联步骤、来源及下一核查动作。`receiptEvidence` 是原始回执事实；`evidence` 是当前结论。即使部署回执有效，当前步骤新增待核前提时，不能报告本次部署通过；应补该前提，其他不依赖此项的通道不变。即使独验 PASS，发布仍可能是 unverified；即使所有通道均 PASS，也没有自动用户签收/生产授权。对话中尽量只报阶段结论，不回显原始凭据或文件正文。

## 验证

- 本地契约及交付反例：`python -B -m unittest discover -s skill/tests -p test_final_delivery.py`。同时测试**构建出的** Codex 入口和 DSH 注册的命令 handler；后者的宿主事件是合成的。
- 本机有 DSH 时：`python -B tests/compat/final_delivery_native.py --dsh "<已有 dsh 可执行文件>"`。不安装服务，不复制日常 profile，临时 DSH profile 与打包 Codex 检查器使用相同正/负/未知/跨任务/旧版/源文件与回执变更/提交未合并/合并未部署样例。额外的跨阶段样例从打包 Codex Hook 捕获原始目标和禁令，核实压缩后阻止冲突操作；再在已安装 DSH 用真实主会话捕获、回读其原话。改变来源后原测试回执只能是历史；独立对合成产物重验并绑定新回执，仅恢复测试 PASS，独立验收和部署仍未核实。该样例由隔离测试采集器准备任务卡，不代表生产自动采集。真实 DSH 命令调度，零远程模型调用（一个本地脚本流）；并不是 Codex 聊天 UI、真实用户项目或模型效果的验收。
