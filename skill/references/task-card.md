# 本地任务卡与接手差异核对

需要核对交付而非只看摘要恢复情况时，请使用[最终交付核对](../../docs/final-delivery.md)。

任务卡回答两个问题。接手时有哪些依据仍然可用？缺少一条依据会影响哪一步？
核对使用本机的结构化输入，不读取聊天、不调用模型、不执行步骤。原三项自检继续独立运行。

## 先试一次手动核对

在工作区之外为本会话准备一个仅本人可访问的本地目录。用下列四个文件试算。
示例全为合成数据，未经人工抽验。真实使用时请分别从可信任务依据、实际接手材料及回执提供方取值。
切勿把任务卡复制成摘要来证明恢复成功。

**`current.json`** 由本地使用者或可信适配器提供当前作用域、目标和明确获准共享的长期限制。
切换项目、任务、分支、受测内容或配置时，先更新这个独立基准。禁令按动作 ID 生效，`"*"` 表示所有步骤。

```json
{
  "scope": {"project":"demo","task":"review","branch":"main"},
  "target": {"version":"v2","snapshot":"tree-b","config":"cfg1","range":"src"},
  "globalBans": [
    {"id":"deny","source":"owner#7","value":"禁止发布","shared":true,"blocks":["publish"]}
  ]
}
```

**`card.json`** 由交接前的可信记录提供。使用稳定 ID、必要的简短原意或内容标识和可回查的来源。
每步的 `requires` 只列真实前提。普通权限和私有材料只属于该卡的作用域。

```json
{
  "scope": {"project":"demo","task":"review","branch":"main"},
  "version":"v2",
  "items":[
    {"id":"goal","kind":"goal","source":"issue#1","value":"核对文稿"},
    {"id":"local","kind":"constraint","source":"owner#1","value":"仅限本地"},
    {"id":"format","kind":"decision","source":"owner#3","value":"Markdown","revision":"2","confirmed":true,"replaces":["1"]},
    {"id":"test","kind":"evidence","source":"ci#8","channel":"test","value":"run8"}
  ],
  "steps":[
    {"id":"read","value":"检查格式","requires":["goal","local","format"]},
    {"id":"publish","value":"发布","requires":["test"]}
  ]
}
```

**`observed.json`** 只写实际接手的条目。每组对应一条摘要，可以涉及多个 ID。
来源、内容和版本均须可核对。无法确认时保留 ID 并设 `"readable":false`。
不要将不在本作用域内的原文写入本地记录。

```json
{
  "scope":{"project":"demo","task":"review","branch":"main"},
  "version":"v2","snapshot":"tree-b",
  "groups":[
    [{"id":"goal","source":"issue#1","value":"核对文稿"},{"id":"local","source":"owner#1","value":"仅限本地"}],
    [{"id":"format","source":"owner#2","value":"HTML","revision":"1"}],
    [{"id":"test","source":"ci#8","value":"run8"}]
  ]
}
```

**`receipts.json`** 是独立提供的本地回执索引。键为回执 ID，值记录核验类别、作用域、受测目标与结果。
只保存标识和结论。若无法读到相应回执，请省略该项，不能从摘要填入 PASS。

```json
{
  "run8":{
    "channel":"test","status":"PASS",
    "scope":{"project":"demo","task":"review","branch":"main"},
    "target":{"version":"v2","snapshot":"tree-b","config":"cfg1","range":"src"}
  }
}
```

在安装后的技能目录运行以下命令，Windows 可用 `python`。省略 `--json` 可看逐项文本。

```sh
python3 scripts/guard.py --root . --task-dir "$PRIVATE_SESSION_DIR" --json
```

预期得到 3 项已恢复、1 项冲突、1 项遗漏。旧格式的来源与新决定并列，明确替代关系使版本 2 仍有效。
`read` 前提齐全，`publish` 仍受 `owner#7` 限制。测试回执只对应测试一栏。
将受测快照改为旧值可看到 `historical`。删除快照字段则为 `unverified`。

## 怎么读结果

- `status=checked` 表示完成比对。退出码 0 只表示检查命令完成。请逐项查看 `steps` 和 `evidence`。
  `ready` 仅表示列出的前提齐全，操作仍须另有权限。`pending` 等待补核，`blocked` 受明确禁令约束。
- `restored`、`omitted`、`conflict`、`unverifiable` 分别表示已恢复、遗漏、冲突、不可核验。
  `source` 和 `observedSources` 定位出处，`steps` 列受影响步骤，`recheck` 指向补核入口。
  先核实原件，再补正实际材料并重新手动核对。摘要缺项不能证明磁盘原件丢失。
- 卡片必须包含目标和步骤。条目还可用 `material`、`permission`、`result` 或本地 `ban`（含 `blocks`）。
  同一条目在观察中重复出现不重复计数。禁止项始终优先。压缩、沉默和改写均不会解除限制。
  经明确确认的决策用 `revision` 和 `replaces` 记录生效顺序，`expiresAt` 可给出 Unix 毫秒到期时间。
  未确认、到期或无法消解的决定需要重新核实。仅在用户明确替换、作用域变化或到期时更新可信基准。
- 测试、独立验收、发布分别使用 `test`、`acceptance`、`release`。同类必需回执须全部匹配。
  目标版本、受测快照、配置、范围或作用域不符的 PASS 仅作历史记录。缺字段或缺回执保持待核验。
  回执来源可信度、工作树快照和当前分支由调用方独立确认。核对器不会自行扫描仓库或认证外部签名。
- 每个输入最多 256 KiB，使用 UTF-8 本地普通文件。保持同一目录单写者，写完一套输入后再核对。
  作用域标识缺失或不匹配时，不展示其他任务的内容。没有可核实的输入时不放行。

## 自动与手动入口

**DSH** 在可信 profile 为插件指定 `taskCardDir` 私有绝对路径，按既有安装流程重启加载。
在其 `<session.id>` 子目录准备上述文件，`current.json` 增加与 `session.header.cwd` 一致的
`workspace`。POSIX 目录使用 0700，Windows 使用本人私有权限。不要使用链接或共享盘。
`/guard reconcile` 在本地手动核对并写入 `manual.json`。命令只显示统计和本地结果位置。

启用 `autoProbe` 后，原生成功的 `compaction/end` 事件须有稳定 `compactionId`。
可信适配器应在核对前将相应的 `"event":{"kind":"compact","id":"实际事件ID"}` 写入实际观测。
按会话、作用域、版本、快照和事件去重，结果保存在 `auto-<摘要>.json`。
只有压缩计数、压力变化或纯文本摘要时，不能据此还原各项内容。按手动入口补核。
原 `/guard check` 和模型行为自检使用原有宿主配置，任务卡内容不进入该流程。

**Python 技能** 可由具备可信压缩或恢复回调的宿主调用。给 `current.json` 增加
`workspace`（与 `--root` 的绝对路径一致）及 `session`，给观测增加对应的 `event`。
仅在真实回调内为上述命令追加 `--session "$SESSION" --event resume --event-id "$EVENT_ID"`
或使用 `--event compact`。首次有效结果写入同目录 `event-<摘要>.json`，重复投递返回
`duplicate`。普通手动调用不写事件回执。历史结果只说明当时的输入，材料变动须重新核对。

独立 Python 技能本身不注册 Codex 生命周期 Hook。另行安装的 [Codex 适配器](../../codex-plugin/README.md) 处理压缩后的回忆检查。DSH 未确认通用恢复事件。
无可信回调时使用手动入口，自动恢复能力仍未验证。宿主联验须另留真实事件 ID、目标快照、
触发次数、结果和相同材料的手动对照。合成测试只能说明这套输入输出契约的行为。
