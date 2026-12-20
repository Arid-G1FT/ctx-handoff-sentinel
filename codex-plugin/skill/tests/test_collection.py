"""Exercise the collector via the actual hook adapter, without invoking a model."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import codex_hook
import guard
import session_state as sessions


class CollectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "root"
        self.root.mkdir()
        self.store = self.root.parent / "state"

    def event(self, name, **args):
        return codex_hook.handle({"session_id": "a", "cwd": str(self.root),
                                  "hook_event_name": name, **args}, self.store)

    def state(self):
        return sessions.load("a", self.root, self.store)

    def test_first_task_before_startup_and_labeled_milestones(self):
        request = "请修复订单导出，测试后交付。"
        self.event("UserPromptSubmit", prompt=request, turn_id="first")
        self.event("SessionStart", source="startup")
        self.event("UserPromptSubmit", prompt=request, turn_id="first")
        self.event("UserPromptSubmit", prompt="进度：已完成修复\n决策：保留原接口", turn_id="second")
        state = self.state()
        self.assertEqual(state["source"], "startup")
        self.assertEqual([r["text"] for r in state["taskRequests"]].count(request), 1)
        self.assertEqual({p["kind"]: p["text"] for p in state["pins"]},
                         {"objective": "修复订单导出", "progress": "已完成修复", "decision": "保留原接口"})
        evidence = sessions.evidence("a", self.root, self.store)
        result = guard.evaluate(str(self.root), {"objective": "修复订单导出", "inProgress": ["已完成修复"],
                                "decisions": ["保留原接口"], "nextStep": "验证", "verify": ["git status"]}, evidence)
        self.assertEqual(result["level"], "green")
        self.assertEqual(guard.recall_counts(result)["taskFactsMatched"], 3)

    def test_followups_commands_and_sensitive_prompts_do_not_replace_goal(self):
        self.event("SessionStart", source="startup")
        self.event("UserPromptSubmit", prompt="任务目标：修复搜索")
        for text in ("继续", "好的", "guard show", "guard 状态", "guard check", "/guard",
                     "请使用 API_KEY=PRIVATE_TOKEN 修复问题", "<send_user_message_question_reply>PRIVATE_TOKEN",
                     "请查一下 PRIVATE_TOKEN", "目标：子任务"):
            extra = {"agent_id": "child"} if text in ("目标：子任务", "请查一下 PRIVATE_TOKEN") else {}
            self.event("UserPromptSubmit", prompt=text, **extra)
        self.assertNotIn("PRIVATE_TOKEN", str(self.state()))
        self.assertEqual(len(self.state()["taskRequests"]), 1)
        self.assertEqual([p["text"] for p in self.state()["pins"]], ["修复搜索"])
        self.event("UserPromptSubmit", prompt="请补充测试。")
        self.assertEqual([p["text"] for p in self.state()["pins"]], ["修复搜索"])

    def test_show_is_read_only_and_separates_runtime_from_health(self):
        self.event("SessionStart", source="startup")
        self.event("UserPromptSubmit", prompt="目标：PRIVATE_GOAL")
        self.event("PostModelRequest", token_usage={"input_tokens": 120})
        prior = self.state()
        shown = str(self.event("UserPromptSubmit", prompt="guard show"))
        for label in ("任务健康度", "哨兵运行状态", "证据完整度", "0.1.11", "最近自动采集"):
            self.assertIn(label, shown)
        self.assertNotIn("PRIVATE_GOAL", shown)
        self.assertEqual(self.state(), prior)
        self.assertEqual(prior["events"][-1]["version"], "0.1.11")
        info = sessions.status(prior, self.store)
        self.assertEqual(info["evidenceIntegrity"]["taskFacts"], 1)
        self.assertFalse(info["runtime"]["live"])
        self.assertIsNone(info["lastAssessment"])

    def test_show_does_not_misrepresent_an_unavailable_ledger(self):
        for blocked in (False, True):
            if blocked:
                self.store.write_text("not a database")
            shown = str(self.event("UserPromptSubmit", prompt="guard show"))
            for label in ("任务健康度", "哨兵运行状态", "证据完整度", "已直接收到"):
                self.assertIn(label, shown)
            self.assertNotIn("绿色", shown)
            self.assertFalse((self.store / "sessions.sqlite3").exists())

    def test_explicit_new_task_and_literal_goal_variants(self):
        self.event("SessionStart", source="startup")
        self.event("UserPromptSubmit", prompt="本次任务目标是在临时工作区生成结果文件。")
        self.assertEqual(self.state()["pins"][0]["text"], "在临时工作区生成结果文件")
        self.event("UserPromptSubmit", prompt="新任务：审核结果", turn_id="next")
        self.event("UserPromptSubmit", prompt="新任务：审核结果", turn_id="next")
        self.assertEqual(self.state()["pins"][0]["text"], "审核结果")
        self.assertEqual([p["text"] for p in self.state()["taskRequests"]], ["新任务：审核结果"])
        self.assertEqual(len(self.state()["archivedAudits"]), 1)

    def test_private_new_task_rotates_once_without_retaining_prompt(self):
        self.event("SessionStart", source="startup")
        sessions.pin("a", self.root, "禁止上传数据", "user", self.store, kind="critical")
        for i, prompt in enumerate(("新任务：修复token计数", "新任务：修改密码输入框", "New task: PIN 123456",
                                    "新任务：检查片段\n```\n密码123456\n```")):
            self.event("UserPromptSubmit", prompt="目标：修复旧项目")
            sessions.pin("a", self.root, "允许发布旧项目", "user", self.store)
            self.event("PostToolUse", tool_name="Write", tool_input={"path": "oldfile.py"},
                       tool_response={"success": True})
            for _ in range(2):
                self.event("UserPromptSubmit", prompt=prompt, turn_id=f"switch-{i}")
            state = self.state()
            self.assertEqual([p["text"] for p in state["pins"]], ["禁止上传数据"])
            self.assertEqual(len(state["archivedAudits"]), i + 1)
            self.assertEqual(state["archivedAudits"][-1]["files"], ["oldfile.py"])
            self.assertFalse(state["files"])
            self.assertFalse(state["taskRequests"])
            self.assertNotIn(prompt.split()[-1], str(state))

    def test_failed_child_output_and_secret_wrappers_never_become_evidence(self):
        self.event("SessionStart", source="startup")
        self.event("PostToolUse", agent_id="child", tool_name="Write",
                   tool_input={"path": "failed"}, tool_response="Exit code: 1\nfailed")
        self.assertFalse(self.state()["files"])
        for secret in ("请修复配置，密码是 PRIVATE_SECRET", "请处理 api_key: PRIVATE_SECRET",
                       '请分析 {"password": "PRIVATE_SECRET"}', "请查看 Authorization: Bearer PRIVATE_SECRET"):
            self.event("UserPromptSubmit", prompt=secret)
        self.assertNotIn("PRIVATE_SECRET", str(self.state()))

    def test_reference_material_and_private_details_are_not_new_goals(self):
        self.event("SessionStart", source="startup")
        self.event("UserPromptSubmit", prompt="目标：审计采集")
        for text in ("Please audit the export. PIN 123456. Email someone@example.invalid.",
                     "For reference, here is the old note:\nObjective: Restore legacy routing",
                     "请核对示例\n目标：恢复旧逻辑"):
            self.event("UserPromptSubmit", prompt=text)
        self.assertEqual(self.state()["pins"][0]["text"], "审计采集")
        self.assertNotIn("123456", str(self.state()))
        self.assertNotIn("someone@", str(self.state()))
        self.event("UserPromptSubmit", prompt="新任务：导出文档")
        self.assertNotIn("taskRequests", self.state()["archivedAudits"][-1])

    def test_query_alone_cannot_claim_tool_or_model_events(self):
        self.event("SessionStart", source="startup")
        self.event("UserPromptSubmit", prompt="请测试导出")
        info = sessions.status(self.state(), self.store, live=True)
        self.assertIsNone(info["runtime"]["lastToolAt"])
        self.assertIsNone(info["runtime"]["lastModelAt"])
        self.event("PostToolUse", tool_name="Bash", tool_input={"command": "git status"})
        self.event("PostModelRequest", token_usage={"input_tokens": 1000})
        for _ in range(42):
            self.event("UserPromptSubmit", prompt="继续")
        runtime = sessions.status(self.state(), self.store)["runtime"]
        self.assertIsNotNone(runtime["lastToolAt"])
        self.assertIsNotNone(runtime["lastModelAt"])

    def test_child_writes_only_and_shell_paths_without_git(self):
        self.event("SessionStart", source="startup")
        self.event("SessionStart", session_id="b", source="startup")
        child_dir = self.root / "sub"
        child_dir.mkdir()
        args = {"agent_id": "child", "cwd": str(child_dir), "tool_use_id": "same",
                "tool_name": "apply_patch", "tool_input": {"command": "*** Add File: a.txt"},
                "tool_response": {"success": True}}
        before = self.state()
        self.event("PostToolUse", **args)
        self.event("PostToolUse", **args)
        self.event("SessionStart", agent_id="child", source="compact")
        self.event("PostModelRequest", agent_id="child", token_usage={"input_tokens": 999})
        self.event("SessionEnd", agent_id="child")
        after = self.state()
        for key in ("events", "tokenUsage", "epoch", "closed", "promptSeq", "pins", "recallRevision"):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(after["files"], ["sub/a.txt"])
        self.assertEqual(len(after["seenTools"]), 1)
        self.assertEqual(sessions.load("b", self.root, self.store)["files"], [])
        (self.root / "b.txt").write_text("ok")
        self.event("PostToolUse", tool_name="Bash", tool_use_id="same",
                   tool_input={"command": "Set-Content -LiteralPath 'b.txt' -Value 'PRIVATE_BODY'"},
                   tool_response="Process exited with code 0\nOutput:\n")
        (child_dir / "c.txt").write_text("ok")
        self.event("PostToolUse", tool_name="exec_command", agent_id="child", tool_use_id="other",
                   tool_input={"cmd": "echo ok > c.txt", "workdir": str(child_dir)}, tool_response={"exit_code": 0})
        state = self.state()
        self.assertEqual(set(state["files"]), {"sub/a.txt", "b.txt", "sub/c.txt"})
        self.assertNotIn("PRIVATE_BODY", json.dumps(state))
        coverage = sessions.status(state, self.store)["evidenceIntegrity"]
        self.assertEqual((coverage["childFiles"], coverage["shellFiles"]), (2, 2))
        self.assertFalse(state["complete"])

    def test_silent_shell_needs_a_recent_observed_write(self):
        self.event("SessionStart", source="startup")
        self.event("SessionStart", session_id="b", source="startup")
        self.event("UserPromptSubmit", prompt="目标：核对文件")
        for name, response, agent in (("old", "", None), ("failed", "Set-Content: Access denied", None),
                                      ("new", "", None), ("child", "", "child")):
            path = self.root / (name + ".txt")
            path.write_text("fixture")
            if name == "old":
                os.utime(path, (1, 1))
            self.event("PostToolUse", tool_name="Bash", agent_id=agent,
                       tool_input={"command": f"Set-Content -LiteralPath '{path.name}' -Value fixture"},
                       tool_response=response)
        state = self.state()
        self.assertEqual(state["files"], [])
        self.assertEqual(state["nativeFiles"], [])
        self.assertTrue(state["fileSources"]["new.txt"][0]["inferred"])
        details = sessions.status(state, self.store)["evidenceIntegrity"]
        self.assertEqual((details["inferredShellFiles"], details["childFiles"], details["uncertainWrites"]), (2, 0, 2))
        self.assertIn("时间佐证 2 个", sessions.display_status(state, detailed=True))
        evidence = sessions.evidence("a", self.root, self.store)
        report = {"objective": "核对文件", "files": [{"path": "child.txt", "change": "create", "reason": "test"}],
                  "nextStep": "verify", "verify": ["git status"]}
        result = guard.evaluate(str(self.root), report, evidence)
        self.assertEqual(result["level"], "green")
        self.assertEqual(result["actualFiles"], [])
        self.assertEqual(result["candidateFiles"], ["child.txt", "new.txt"])
        self.assertIn("候选路径 2 个", guard.render(result))
        self.event("PostToolUse", tool_name="Bash", tool_input={"command": "echo ok > new.txt"},
                   tool_response={"exit_code": 0})
        evidence = sessions.evidence("a", self.root, self.store)
        self.assertEqual(evidence["actualFiles"], ["new.txt"])
        self.assertEqual(evidence["candidateFiles"], ["child.txt"])

    def test_late_startup_does_not_undo_limited_coverage(self):
        self.event("UserPromptSubmit", prompt="目标：核对文件")
        sessions.mutate("a", self.root, lambda s: s.update(head="head", promptBaselineComplete=True), self.store)
        self.event("PostToolUse", tool_name="Bash", tool_input={"command": "echo ok > $OUTPUT"}, tool_response="")
        self.event("SessionStart", source="startup")
        self.assertFalse(self.state()["complete"])

    def test_unknown_child_failed_write_and_ambiguous_shell(self):
        self.event("PostToolUse", agent_id="orphan", tool_name="Write", tool_input={"path": "x.txt"})
        self.assertFalse(self.store.exists())
        self.event("SessionStart", source="startup")
        self.event("PostToolUse", agent_id="child", tool_name="Write",
                   tool_input={"path": "discarded"}, tool_response={"success": False})
        self.event("PostToolUse", tool_name="Bash", tool_input={"command": "echo ok > $OUTPUT"},
                   tool_response={"exit_code": 0})
        self.assertEqual(self.state()["files"], [])
        self.assertTrue(sessions.status(self.state(), self.store)["evidenceIntegrity"]["uncertainWrites"])

    def test_new_task_rotates_audit_and_retains_previous_ledger(self):
        self.event("SessionStart", source="startup")
        self.event("UserPromptSubmit", prompt="目标：旧任务")
        self.event("PostToolUse", tool_name="apply_patch", tool_input={"command": "*** Add File: old.txt"},
                   tool_response={"success": True})
        sessions.pin("a", self.root, "新任务", "user", self.store, kind="objective", new_task=True)
        state = self.state()
        self.assertEqual(state["files"], [])
        self.assertEqual(state["nativeFiles"], [])
        self.assertEqual(state["archivedAudits"][-1]["files"], ["old.txt"])
        self.assertEqual(state["fileSources"], {})
        self.assertEqual([p["text"] for p in state["pins"]], ["新任务"])


if __name__ == "__main__":
    unittest.main()
