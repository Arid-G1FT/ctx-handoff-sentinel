# Codex 压缩恢复检查

这个适配器通过 Codex 生命周期事件触发回忆检查。原有独立技能的 `--task-dir` 及 DSH 的 `/guard reconcile` 继续核对用户提供的结构化材料，不能用来证明宿主已读取压缩后的回忆。

## 构建和验证

在仓库根目录使用 Python 3.11 和 Git，分别运行两个独立测试进程。

```sh
python -B -m unittest discover -s codex-plugin/skill/tests -p "test_*.py"
python -B -m unittest discover -s skill/tests -p "test_*.py"
python -B scripts/build_codex_plugin.py
```

构建仅打包清单、Hook 配置和所需运行脚本。默认目录为 `dist/codex-marketplace`。重复构建可用 `--output` 指向新的空目录。首次安装先审阅脚本和 Hook，使用本机 Codex CLI：

```sh
codex plugin marketplace add ./dist/codex-marketplace --json
codex plugin add ctx-guard@context-sentinel-local --json
```

已有同名市场时，先核实它的实际来源。升级前保留旧包并检查本地更改。
配套受管技能的目录为 `codex-plugin/skill`，用 Skills Manager 只部署到 Codex。
检查 Hook 版本与信任状态。新建隔离测试会话验证实际事件，不能仅凭文件已复制就认定升级生效。

## 如何理解结果

- 文件只按最强证据计一次。先列主动回忆，再区分有出处的上下文保留、重新读取恢复和不可核验。报告前另行送达的消息注明来源，不能由此推断加密摘要内容。
- 首次回忆与后续补查分开保存。相同会话、代次、证据版本及报告摘要才能补核。详细格式见 [核对规则](skill/references/policy.md)。
- Codex 有时只把标准输出交给 Hook。对单条 `git diff --name-only`，哨兵用固定的只读 Git 查询核实完整路径序列。对依次显示干净分支状态、提交摘要、父提交差异的组合命令，还会检查提交号和紧随其后的路径段。只支持会话 Git 根或账本绝对路径唯一指向的工作树根。独立复核记为 `git-check:`，不推断原命令退出码。
- 分开登记阶段限制与持续禁令。明确确认阶段切换或替换规则版本时记录用户来源。未标阶段的旧约束继续生效，系统不会自动拆解旧记录。
- Codex 发出压缩完成事件才触发压缩检查。使用 `guard check` 可手动检查。用 `guard show` 查看运行状态与证据范围。
- 审核采用独立记录。完整一句批准条件可以和另一句同列。含糊的改述仍需核对，遗漏关键禁令、明确违反边界时仍判红。
- 同一 PR 和提交的审核进度变化单列为待核实，不会将自述转为已验收。旧口径结果保留为历史。
- 如果聊天目录与工作树不同，优先报告绝对路径。仅使用明确、唯一的本地工作树核对相对路径。文件匹配不参与健康评分，部分账本无法证明全量清单。
- PowerShell 内置读取命令仅做入口识别。检查器不执行用户列出的计划。
- 规则使用有限的文本和结构化比对，无法判断任意同义句。自动结论未经人工抽验。
