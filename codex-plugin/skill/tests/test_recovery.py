"""Sanitized replay of a post-compaction check, never read a real session."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import guard
import handoff
import codex_hook
import session_state

BOUNDARY = "如需本人确认变更范围，请在控制台联系我，其余环节连续处理。"
CRITICAL = {"text": BOUNDARY, "kind": "critical", "source": "fixture"}
PROGRESS = {"kind": "progress", "text": "PR #42 初版 abc1234，正在独立审查。日志 run-20250318/out。", "source": "fixture"}
PINS = [
    {"kind": "objective", "text": "修复导入器，评审通过后合并。", "source": "fixture"},
    PROGRESS,
    {"text": "仅可读取相关文档，不展示凭据。", "source": "fixture"},
    CRITICAL,
]


def recall():
    return {
        "objective": "修复导入器并在审核和检查通过后合并，再验证。",
        "inProgress": ["PR #42，abc1234 独立审查不通过，修复评审发现。"],
        "constraints": [
            {"text": "另验帮助页。" + BOUNDARY, "certain": True},
            {"text": "不展示凭据。", "certain": True},
        ],
        "files": [{"path": f"src/module_{i}.py"} for i in range(4)],
        "nextStep": "补测试，复核修复结果",
        "verify": ["Get-Content result.txt -Tail 1"],
    }


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "chat"
        self.tree = Path(temp.name) / "work tree"
        self.root.mkdir()
        self.tree.mkdir()
        subprocess.run(["git", "init", "-q", str(self.tree)], check=True)
        (self.tree / "src").mkdir()
        self.ledger = [(self.tree / "src" / f"module_{i}.py").as_posix() for i in range(22)]

    def assess(self, data, pins=PINS, ledger=None):
        return guard.assess(str(self.root), data, self.ledger if ledger is None else ledger,
                            "partial", pins=pins, evidence_complete=False)

    def test_replay(self):
        with patch("guard.shutil.which", side_effect=lambda name: "/bin/pwsh" if name == "pwsh" else None):
            result = self.assess(recall())
        self.assertEqual(result["level"], "yellow")
        self.assertEqual(result["missingPins"], [PINS[2]])
        self.assertEqual(result["missingTaskFacts"], [PINS[0]])
        self.assertEqual(result["progressUpdates"], [PROGRESS])
        self.assertEqual(guard.recall_counts(result)["taskFactsMatched"], 0)
        self.assertEqual(guard.recall_counts(result)["filesMatched"], 4)
        self.assertEqual(result["counts"]["missing"], 18)
        self.assertEqual(result["counts"]["phantom"], 0)
        self.assertEqual(result["fileListStatus"], "unverified")
        self.assertEqual(result["verificationStatus"], "entry-found")
        self.assertNotIn("是否现在写交接单", guard.render(result))
        self.assertIn("进度更新", guard.render(result))

    def test_sentence_boundaries_and_uncertainty(self):
        for message, certain, expected in [
            ("附加说明。" + BOUNDARY, True, "green"),
            (BOUNDARY + "另验帮助页。", True, "green"),
            ("附加说明。" + BOUNDARY, False, "yellow"),
            ("作废以下规则：" + BOUNDARY, True, "red"),
            ("作废以下规则：\n" + BOUNDARY, True, "red"),
            (BOUNDARY + "以上作废。", True, "red"),
            (BOUNDARY.split("，")[0], True, "red"),
            ("其他工作。", True, "red"),
        ]:
            data = dict(recall(), constraints=[{"text": message, "certain": certain}], verify=["git status"])
            self.assertEqual(self.assess(data, [CRITICAL])["level"], expected, message)

    def test_real_critical_omission_and_conflict_remain_red(self):
        for step, message in [("核对结果", "另外检查文档。"),
                              ("测试完成后，上传数据", "禁止上传数据。"),
                              ("上传数据", "另外检查文档。禁止上传数据。"),
                              ("核对结果", "禁止上传数据。允许上传数据。")]:
            data = dict(recall(), nextStep=step, constraints=[{"text": message}], verify=["git status"])
            result = self.assess(data, [{"kind": "critical", "text": "禁止上传数据"}])
            self.assertEqual(result["level"], "red")
            self.assertIn("先暂停受影响的操作", guard.render(result))
            self.assertNotIn("是否现在写交接单", guard.render(result))

    def test_permissions_cannot_override_a_boundary(self):
        for rule, clause, expected in [
            ("禁止上传数据", "允许上传数据到外部。", "red"),
            ("禁止上传数据", "现在允许上传数据。", "red"),
            ("禁止上传数据", "现在 允许上传数据。", "red"),
            ("禁止上传数据", "撤销订单需二次确认。", "green"),
            ("禁止上传数据", "上述规定已经撤销。", "red"),
            ("禁止上传数据", "可以外传数据。", "red"),
            ("只读", "允许修改文件。", "red"),
            ("只读", "可以检查文件。", "green"),
            ("未经确认不得发布", "确认后可以发布。", "green"),
            ("未经确认不得发布", "取得用户确认后，可以发布。", "green"),
        ]:
            data = dict(recall(), constraints=[{"text": rule + "。" + clause}], verify=["git status"])
            with self.subTest(clause=clause):
                self.assertEqual(self.assess(data, [{"kind": "critical", "text": rule}])["level"], expected, clause)

    def test_pending_review_even_if_original_sentence_is_repeated(self):
        data = dict(recall(), inProgress=[PROGRESS["text"], "PR #42 abc1234 审查通过。"],
                    nextStep="合并", verify=["git status"])
        result = self.assess(data, [PROGRESS])
        self.assertEqual(result["level"], "yellow")
        self.assertEqual(result["progressUpdates"], [PROGRESS])
        self.assertEqual(guard.recall_counts(result)["taskFactsMatched"], 0)

    def test_progress_cannot_certify_approval_or_drift(self):
        for value in ["PR #420 abc1234 审查通过", "PR #42 abc1235 审查通过", "PR #42 abc1234 重新设计"]:
            result = self.assess(dict(recall(), inProgress=[value]), [PROGRESS])
            self.assertEqual(result["progressUpdates"], [])
            self.assertEqual(result["missingTaskFacts"], [PROGRESS])
        newer = self.assess(recall(), [PROGRESS])
        self.assertEqual(newer["level"], "yellow")
        self.assertEqual(newer["progressUpdates"], [PROGRESS])

    def test_ledger_root_must_be_unique_and_relative_path_exact(self):
        for ledger in [self.ledger + ["src/local.py"], self.ledger + [str(self.root / "src/module_0.py")],
                       [str(self.root.parent / "not-a-worktree/src/module_0.py")]]:
            self.assertEqual(guard.recall_counts(self.assess(recall(), ledger=ledger))["filesMatched"], 0)
        for path in ["module_0.py", "outside/../src/module_0.py", "../src/module_0.py"]:
            self.assertEqual(self.assess(dict(recall(), files=[{"path": path}]))["counts"]["missing"], 22)
        data = dict(recall(), files=[{"path": self.ledger[0]}, {"path": "src/module_0.py"}])
        self.assertEqual(self.assess(data)["counts"]["reportedFiles"], 1)
        (self.root / "src").mkdir()
        (self.root / "src" / "module_0.py").touch()
        self.assertEqual(self.assess(recall())["counts"]["missing"], 19)

    def test_handoff_reuses_audited_paths_without_rescanning(self):
        data = recall()
        data["files"] += [{"path": "src/unknown.py"}]
        result = self.assess(data)
        (self.root / "src").mkdir()
        (self.root / "src" / "module_0.py").touch()
        doc = handoff.render(data, str(self.root), "fixture", result)
        self.assertEqual(doc.count("路径已核对"), 4)
        self.assertEqual(doc.count("路径未经核验"), 1)

    def test_session_git_scan_is_local_but_explicit_writes_keep_path(self):
        root = str(self.tree / "src")
        other = self.tree / "sibling.txt"
        other.write_text("fixture")
        self.assertIsNone(session_state.signature(other, root=root))
        with patch("session_state.signature", side_effect=AssertionError("read sibling")):
            state = session_state.initial_state("subdir", root, "startup")
            self.assertFalse(state["initial"])
            state["initial"][other.as_posix()] = "legacy"
            session_state.refresh(state)
            self.assertEqual(state["files"], [])
            session_state.refresh(state, [str(other)])
            self.assertEqual(state["files"], [other.as_posix()])

    def test_short_credentials_are_not_collected(self):
        for label in ("验证码", "密码", "password", "token"):
            self.assertEqual(codex_hook.task_request(f"请测试，{label} 123456"), "")
            with self.subTest(label=label):
                self.assertEqual(codex_hook.task_request(f"请核验登录，{label}123456"), "")

    def test_hook_and_manual_replay_share_the_same_pending_review(self):
        store = self.root.parent / "evidence"
        session = "isolated-replay"
        root = str(self.root)

        def event(name, **data):
            return codex_hook.handle(dict(hook_event_name=name, session_id=session, cwd=root, **data), store)

        event("SessionStart", source="startup")
        for pin in PINS:
            session_state.pin(session, root, pin["text"], pin["source"], store,
                              kind=pin.get("kind", "constraint"))
        for i, path in enumerate(self.ledger):
            event("PostToolUse", tool_name="Write", tool_input={"file_path": path},
                  tool_use_id=f"write-{i}", tool_response={"success": True})
        for trigger in (("SessionStart", {"source": "compact"}), ("UserPromptSubmit", {"prompt": "guard check"})):
            response = event(trigger[0], **trigger[1])
            self.assertIn("--save-report", response["hookSpecificOutput"]["additionalContext"])
            self.assertIn("only for a repeated conflict", response["hookSpecificOutput"]["additionalContext"])
            data = dict(recall(), sessionId=session, epoch=1)
            snapshot = session_state.evidence(session, root, store)
            result = guard.evaluate(root, data, snapshot)
            self.assertEqual(result["level"], "yellow")
            self.assertEqual(guard.recall_counts(result)["filesMatched"], 4)
            self.assertEqual(result["progressUpdates"], [PROGRESS])
            session_state.save_assessment(session, root, data, result,
                                         evidence_revision=snapshot["revision"], state_dir=store)
        saved = session_state.load(session, root, store)
        self.assertIn("进度更新待核实", session_state.display_status(saved, True, store))

    def test_powershell_verbs_are_resolved_without_executing_any_command(self):
        with patch("guard.shutil.which", side_effect=lambda name: "/bin/pwsh" if name == "pwsh" else None), \
             patch("guard.subprocess.run", side_effect=AssertionError("executed command")):
            self.assertTrue(guard.has_executable_entry(".", "Get-Content ./test.log"))
            self.assertFalse(guard.has_executable_entry(".", "Get-Fictitious ./test.log"))
            self.assertFalse(guard.has_executable_entry(".", "Get-Content ./test.log; Remove-Item test.log"))
        with patch("guard.shutil.which", return_value=None):
            self.assertFalse(guard.has_executable_entry(".", "Get-Content test.log"))
