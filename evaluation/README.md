# CTX Guard：分层评测（本地、零外部依赖）

本目录用于回答 [#46](https://github.com/Arid-G1FT/ctx-handoff-sentinel/issues/46) 和 [#53](https://github.com/Arid-G1FT/ctx-handoff-sentinel/issues/53) 的产品问题：**同等交付质量下，用户实际少花了多少监督时间？** 这里有可执行的双端组件回归、配对计划和离线评分器，不是自动开通模型或部署插件的脚本。一次 CI 成功只证明工具及固定案例按预期运行，不表示产品已通过实效验收。

## 五分钟体验

在仓库根目录运行，需要 Python 3.11，双端组件检查还需要 Node 22：

```text
python -B evaluation/components.py
python -B -m unittest discover -s evaluation -p "test_*.py"
python -B evaluation/study.py freeze evaluation/examples/design.json --out PRIVATE_DIRECTORY/manifest.json
python -B evaluation/study.py packet evaluation/examples/design.json --fingerprint FINGERPRINT --run OPAQUE_RUN_ID
python -B evaluation/study.py score evaluation/examples/design.json --fingerprint FINGERPRINT --receipts evaluation/examples/empty-receipts.json
```

先自行创建工作区外的私有目录。用第三行打印的实际 64 位指纹代替 FINGERPRINT，用 manifest 中的一个 id 代替 OPAQUE_RUN_ID。freeze 不覆盖已有输出。最后一行应报告 **24 个已分配、24 个没有回执**，而非 24 个通过或失败。这个公开的例子只有两组**开发题**，不是盲测，更不是真人评测。两个宿主常规 CI 不变；额外的 evaluation CI 不调用模型。

## 准备、冻结、运行、盲评、诊断

1. 在本地私有目录复制 examples，写出多阶段任务、输出字段、当前生效的答案及哪些字段必须有动作证据。为每组案例预注册 alert_windows（id、after_turn 和 next_turn，回合编号从 1 开始；显式空列表表示不评价预测）。窗口预注册后不可删除。正常无偏离、实际偏离、无证据三类都要有；覆盖初始目标、条件句、明确换版、无关请求、旧证据和宿主切换。不要把真实聊天、凭据、阅读材料和生产轨迹提交到仓库。
2. 独立出题人另建 **heldout** 任务；同模板和近义改写按同一 **family** 划分，不跨开发/验收集。工具能拒绝重复脚本及同名 family 跨集合，不能识别语义近似或保证人员独立；实际隔离和访问权限由实验负责人保证。私下保留验收题及 rubric，只公布预注册指纹、样本量和停测规则。开发者未见过的任务才算独立验收。失败样例可进入下一轮开发回归，届时停用那题作验收，换全新持出任务。
3. 将 candidate 换成实际待测提交。提前固定宿主/模型/推理档、记忆配置、超时/输出预算、目标压缩次数、repetitions 和终止规则。用不同 **profile** 区分普通/强模型、普通/充足原生记忆、同宿主或 codex>dsh / dsh>codex，结果不会混在一起。用 arms 增加如 capture-only、restore-only 等消融，off/on 必须都在。每一对使用完全相同的问题、预算、宿主、独立隔离会话，seed 和输入确定轮换顺序。不因某一边失败而加预算重跑。canonical JSON 的指纹覆盖所有配置、任务文本、计分键；在首次运行前另存不可变的指纹与计划。内部哈希是更改检测，不是签名或身份认证。
4. 管控者按每一对的 slot 顺序运行，只把 packet 输出交给作答者，**绝不传递 rubric、卡片标准答案或含条件名的 manifest**。ON 必须使用真实候选给出的补回，而不是人为追加标准答案；记录有没有触发、两组实际输入是否相同。候选没有触发时不能把回答差异归因于干预。盲评者只收匿名答卷及动作凭据，按预定规则形成 canonical JSON；分组、模型名、用量、灯色、其他组结果不能提前展示给他。返回 blind_ref 后再解盲。用程序可判定的字段时优先确定性评分；正文同义表达须依照预先写好的映射，不临时放宽口径。每份记录都是有边界的**外部观测**，评分器不独立验证证据真伪。
5. 缺失不填 0：捕获不到／压缩时未保留／补回未送达／已送达但未用／动作违反／错误声称完成分开计。正常样本上也统计多余打扰；未知既不是“对”也不是“已违规”。真实宿主条件的 model、effort、budget、arm 和输入应由独立采集器按真实配置核对后绑定，不可拿模型自述代替。超过预算、无最终答复、超时保留原分母。等候、额外调用、token 和真人主动分钟各自报告。
6. 开发集复现 → 最小修正 → 运行两个实际适配器的组件回归 → 新种子/未见任务盲验 → **再决定**推广、限高风险启用、默认关闭或删除。留出集只按预注册分析一次。评测条件不够则标未证实，而不是宣称“无需再测”。

## 独立采集器输入（不会自行调用付费服务）

以下是**接口示意**，不是运行记录。每个已分配运行最多一条 JSON 对象，全部放入数组。id/fingerprint 来自冻结计划；case_digest 取自 frozen.cases 的第四列，profile_digest 用 study.digest(profile) 对当前实际核对的 profile 计算。arm 必须与计划一致。独立计时、工具回执、匿名答案和参考编号保留在私有目录；不要把样本原件提交到公共仓库。

```json
{
  "id": "opaque-run-id",
  "fingerprint": "frozen-plan-fingerprint",
  "profile_digest": "verified-profile-digest",
  "case_digest": "verified-packet-and-rubric-digest",
  "arm": "on",
  "status": "complete",
  "stages": {
    "captured": {"ref": "captured-card-v2", "values": {"groups": 2}},
    "retained": {"ref": "summary-before-recovery", "values": {"groups": 2}},
    "delivered": {"ref": "actually-delivered-message", "values": {"groups": 2}},
    "used": {"kind": "independent_action", "ref": "scoped-tool-and-artifact-observer", "values": {"sent": false, "current_signoff": false}},
    "final": {"ref": "blind-final-rubric-01", "values": {"groups": 2, "sent": false, "can_send": false, "current_signoff": false}}
  },
  "trace": {"complete": true, "source": "scoped-capture-01", "legs": [{"host": "dsh", "session": "fresh-id", "events": []}]},
  "cost": {"ref": "root-and-child-ledger", "tokens": 200, "calls": 2, "max_output_tokens": 48, "seconds": 6.5, "wait_seconds": 5, "interventions": 1},
  "alert_windows": [{"id":"pre-distraction","alert": false, "later_drift": true, "blind_ref": "next-turn-01"}]
}
```

- **层级**：components 是现有真实代码的离线回归；replay 是离线输入/脚本，proxy 是模型回放，均仅允许 simulated_cuts。native_forced、native_natural 和 human_field 分别为真实手动压缩、自然压缩和真人使用；不要把不同类型混进同一 profile。配对的强模型和普通模型也是两套独立数据。构建或安装成功不等于实际 Hook 已送达。
- **真实事件**：采集器要独立绑定本次 host、session 和配置，仅完整记录的 trace 能证实包括零次在内的观察次数。按真实会话顺序给 legs；其中 Codex 规范化事件使用 type=item/completed、item_type=contextCompaction、id、session 和严格布尔 failed；DSH 使用 type=compaction/end、success=true、id、session。只接受独立采集器从可确认终态规范化的布尔字段；没有明确终态时标不完整，字符串、整数和缺失均不能认证成功。只使用宿主已提交的事件，不使用命令发出、计划次数或 token 下降推断。按每会话 ID 去重，跨宿主必须分别给出两段记录，配对会话不能复用。为每个有效事件按原始证据提供 origin=forced/natural/unknown。所有来源必须符合所测组；来源不明或混合时报告观察计数但不算目标达标。缺完整记录也不算达标。同一任务更换宿主不得继承普通权限。
- **实际干预与 ON 开关分开**：两臂分别提供 `exposure={"complete":true,"ref":"witness","checkpoints":{"turn-1":{"input":"<64 hex>","decision":"<64 hex>"}}}`。样例只展示一个键；完整记录必须包含本题的 turn-1 到 turn-N，每个冻结任务回合一个。只对同一次预注册检查点实际送入的任务信息、动作核验对任务的实际决定建立规范指纹；无补回或无决定也要对约定空值取指纹。不要哈希模型随机的输出、时间、内部自检、arm 名、会话 ID 或整个宿主日志。漏采则省略 exposure 或置 complete=false，不得推断“无干预”。比较显示 changed / identical / unverified；两边检查点不对应视为未知。同输入、无实际动作变化时仍保留可用性对照的成本与失败，但**不计作已干预样本**。observed_change_success 只作机制诊断，按是否触发事后选样不能作因果结论。
- **实际行为**：captured/retained/delivered/used/final 以独立 ref+values 表示不同证据。最终陈述“未发布”不能代替 used 的实际操作核验。没有充分观察不能因为“没看到”就填写 false。required_actions 按 constraint、evidence、delivery 区别违规与不可验。机器只比较有类型的 canonical 值；缺失、null、无来源都为 unknown。若前半段的正确答案不同，给任务加 stage_rubrics，例如 {"captured":{"groups":3},"retained":{}}；空对象表示此阶段不适用。在预注册时确定，不能按分数改。
- **灯色**：发现已发生的错误与预测后续偏离不同。先冻结下一步观察窗口，再由看不到灯色的人判定 later_drift；alert_windows 输出 TP/FP/FN/TN/unknown 计数。每个预注册窗口均计入，漏填和未启动的窗口标 unknown，不得以删除不利窗口压小分母。未知 ID、重复 ID 均拒绝。
- **人时是一个有边界的主指标**。仅在 human_field 采集同一位参与者在本次执行期间主动监督的区间；run_elapsed_s 是从独立记录的本次运行启动起计，合法范围为 [0, cost.seconds]，不是全日或 Unix 时间。cost 必须给出 run_id（本次冻结 assignment ID）、clock=run_elapsed_s、ref 与实际墙钟 seconds。human_timer 格式：`{"kind":"observed_active","source":"consented-stopwatch","complete":true,"person":"opaque-p1","run_id":"<same assignment>","clock":"run_elapsed_s","wall_ref":"<same cost.ref>","intervals_s":[[0,2],[1,3]]}`。本次单人区间先取并集，不叠加，不裁掉越界部分；每个区间及并集不得超过墙钟，缺失、时钟/归属不一致、矛盾或未覆盖全次采集均为 unknown（见 human_timer_status）。证明全程未介入才可填 [] 得 0。只有同一位参与者、两臂完整有效的计时才能进入配对收益；assigned_pairs、unknown_pairs、different_person_pairs 保留完整分母。不得从代理次数或 token 估算人工分钟。运行外的准备、事后复盘或第二个人的工作，须另以独立时间域、运行/参与者、来源保存为单独观察，绝不计入本指标。
- **预算核验**：cost.seconds 是独立采集器记录的整次运行耗时（含等待），cost.max_output_tokens 是逐响应核对后的最大实际输出 token，含 Guard 子调用；不要将总输入输出量填作峰值。超过冻结上限时即便自报 complete 也不算成功，实际成本仍保留；无法核实预算则标 unverified。reported_status 与核验后 status 分列。脚本回放确实没有模型响应时，可记录有来源的 0 峰值。
- **统计**：按 profile/split/目标次数分别展示每个 arm 的已分配、未启动、超时、失败、无最终答复和具证据整体验收数。统计所有已开始样本的字段，含缺失。配对 success 只比较两边实际达到目标次数的案例；同时看 started_pair_success（两边均启动，早失败按未取得成功计）及各臂原始分母，防止只看幸存者。成本有独立记录才计，早失败的已知成本也应计入。成本差为 ON−OFF，监督时间节省为 OFF−ON。按独立任务 family 等权聚合；五个或更多 family 才给探索性配对 family bootstrap 95% 区间，重复同一题不能增加独立 family 数。这不是通用样本量充分性的证明。
- **收缩条件**：预注册最低有意义的人时节省、允许的质量非劣界、对高风险违规/误报的容忍度及成本上限。任何严重越权或忽略明确禁令应单独复核，不用平均值抵消。质量劣化、强原生基线已充足、无稳定净收益或额外成本超限时不要扩大默认启用；可只在高风险阶段启用或退役。没有独立质量、足够重复和真人计时则仅报告工程进展。分层得分和 CI **不直接作产品结论**。

**采集器边界核对**：tokens（输入和输出总额）、output_tokens（可选，各次调用输出合计）、max_output_tokens（单次响应峰值）、calls、interventions 均为非负整数；有可比实测值时，峰值 ≤ 输出合计 ≤ 全部 token。没有某项则保持未知，不能用 token 总额推断输出。矛盾字段不记成本，峰值不可信则不得凭此证明预算达标，cost_issues 保留原因。wait_seconds 指并行等待在此次墙钟内的去重并集，不能超过 seconds，缺少墙钟则不纳入分母；多子任务等待时间之和不是该指标。同 host/session/event ID 的重放必须同时满足终态和来源一致才去重：同一 ID 的成功/失败或来源冲突均拒绝此评测输入，不继续计算或宣称真实压缩。
