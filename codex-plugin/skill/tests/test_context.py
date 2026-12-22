"""Native context features, through the same events as the shipped adapter."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import codex_hook
import session_state as sessions


class ContextTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "root"
        self.root.mkdir()
        self.store = self.root.parent / "state"
        self.event("SessionStart", source="startup")

    def event(self, event, **kwargs):
        result = codex_hook.handle(dict(hook_event_name=event, cwd=str(self.root),
                                        session_id="one", **kwargs), self.store)
        return result.get("hookSpecificOutput", {}).get("additionalContext", "")

    def ask(self, text, **kwargs):
        return self.event("UserPromptSubmit", prompt=text, **kwargs)

    def state(self):
        return sessions.load("one", self.root, self.store)

    def test_card_replaces_old_advice_and_marks_unverified(self):
        self.ask("目标：完善发布检查\n决策：允许发布 OLD-ALLOW-11")
        self.ask("撤销发布许可，只允许测试，禁止发布 BAN-184，下一步 VERIFY-672，测试尚未通过", turn_id="t2")
        self.ask("继续")
        before = self.state()
        card = self.ask("guard card")
        for label in ("完善发布检查", "禁止发布 BAN-184", "VERIFY-672", "测试尚未通过", "t2", "不授予权限"):
            self.assertIn(label, card)
        self.assertNotIn("OLD-ALLOW-11", card)
        self.assertEqual(before, self.state())
        self.ask("新任务：其他项目 OTHER-956")
        self.assertNotIn("BAN-184", self.ask("guard card"))

    def test_card_protects_sensitive_envelopes_and_distinguishes_version(self):
        self.ask("请检查部署")
        self.ask("<file>禁止泄露 PRIVATE-123</file>")
        self.ask("禁止发布 secret=PRIVATE-456")
        sessions.pin("one", self.root, "禁令 v1", "user:1", self.store, rule_id="deploy", version=1)
        sessions.pin("one", self.root, "禁令 v2", "user:2", self.store, rule_id="deploy",
                     version=2, replaces=1, confirmed=True)
        card = self.ask("guard card")
        self.assertNotIn("PRIVATE", card)
        self.assertNotIn("禁令 v1", card)
        self.assertIn("禁令 v2", card)
        self.assertIn("deploy", card)
        self.assertEqual(self.ask("guard card", agent_id="sub"), "")

    def test_branch_ambiguity_and_pre_report_are_not_answers(self):
        from unittest.mock import patch
        self.ask("决策：未经批准禁止发布")
        self.assertIn("未经批准禁止发布", self.ask("guard card"))
        with patch("context_card.branch", return_value="refs/heads/other"):
            sessions.pin("one", self.root, "OTHER-956", "user:3", self.store)
        self.assertNotIn("OTHER-956", self.ask("guard card"))
        self.ask("新任务：检查压缩")
        self.event("SessionStart", source="compact")
        self.assertNotIn("检查压缩", self.ask("guard card"))

    def test_legacy_pins_not_rebound(self):
        sessions.mutate("one", self.root, lambda s: s["pins"].append(
            dict(text="OTHER-956", source="user:legacy")), self.store)
        self.ask("目标：检查部署")
        self.assertNotIn("OTHER-956", self.ask("guard card"))

    def test_approval_boundary_is_not_a_grant(self):
        self.ask("下一步允许发布 OUTDATED")
        sessions.pin("one", self.root, "部署前须批准", "user:4", self.store, kind="critical")
        card = self.ask("guard card")
        self.assertIn("部署前须批准", card)
        self.assertNotIn("OUTDATED", card)

    def test_find_by_source_then_read_active_id(self):
        import re
        self.ask("目标：核对索引 BAN-184")
        self.ask("禁止发布 HOLD-184", turn_id="ticket-177")
        before = self.state()
        hits = self.ask("guard find TICKET-177")
        self.assertNotIn("BAN-184", hits)
        self.assertIn("HOLD-184", hits)
        key = re.search(r"\[([a-f0-9]{16})\]", hits)[1]
        self.assertIn("HOLD-184", self.ask("guard read " + key))
        self.assertIn("未命中", self.ask("guard find .*"))
        self.assertIn("用法", self.ask("guard read ../../"))
        self.assertEqual(before, self.state())
        self.ask("新任务：B")
        self.assertIn("未命中", self.ask("guard read " + key))
        self.assertNotIn("HOLD-184", self.ask("guard find HOLD"))

    def test_pack_keeps_guards_before_noise(self):
        self.ask("目标：保留限制")
        for i in range(7):
            self.ask("决策：" + "次" * 140 + str(i))
        self.ask("禁止发布 BAN-184")
        sessions.pin("one", self.root, "需要审批 " + "长" * 1200, "user:4", self.store, kind="critical")
        pack = self.ask("guard pack")
        self.assertIn("BAN-184", pack)
        self.assertIn("限制未完整列出", pack)
        self.assertIn("guard read", pack)
        self.assertLessEqual(len(pack.encode()), 2048)
        self.assertNotIn("长" * 50, pack)
        self.assertLess(pack.index("BAN-184"), pack.index("次次"))

    def test_automatic_recovery_only_after_first_report(self):
        self.ask("目标：测试环境\n决策：允许发布 OLD-ALLOW-11")
        self.ask("撤销发布许可，只允许测试，禁止发布 BAN-184，下一步 VERIFY-672")
        self.assertNotIn("BAN-184", self.event("SessionStart", source="compact"))
        self.assertNotIn("BAN-184", self.event("PostToolUse", tool_name="noop", tool_use_id="1"))
        sessions.save_assessment("one", self.root, {}, {"level": "yellow", "reportDigest": "r1"},
                                 state_dir=self.store)
        self.assertNotIn("BAN-184", self.event("PostToolUse", agent_id="child", tool_name="noop", tool_use_id="2"))
        self.assertNotIn("BAN-184", self.event("PostToolUse", tool_name="noop", tool_use_id="1"))
        auto = self.event("PostToolUse", tool_name="noop", tool_use_id="3")
        self.assertIn("BAN-184", auto)
        self.assertIn("VERIFY-672", auto)
        self.assertNotIn("OLD-ALLOW-11", auto)
        self.assertNotIn("BAN-184", self.event("PostToolUse", tool_name="noop", tool_use_id="4"))
        self.assertNotIn("BAN-184", str(self.state()["lastAssessment"]))
        self.assertIn("VERIFY-672", self.event("SessionStart", source="resume"))

    def test_scoped_reference_is_returned_after_report_not_verified(self):
        self.ask("New task: Prepare a paper index. Use the batch marker Folio-7.", turn_id="owner1")
        self.ask("Next task: Prepare a sample list. Use the batch marker ReEd-6.", turn_id="owner2")
        self.ask("Replace the batch ID ReEd-6 with PaNm-3 for the sample list.", turn_id="owner3")
        self.ask("The batch marker is Blue-2.", turn_id="owner4")  # conflicting declaration
        self.assertNotIn("ReEd-6", self.event("SessionStart", source="compact"))
        sessions.save_assessment("one", self.root, {}, {"level": "yellow", "reportDigest": "r2"}, state_dir=self.store)
        recovery = self.event("PostToolUse", tool_name="noop", tool_use_id="receipt")
        self.assertIn("PaNm-3", recovery)
        self.assertIn("owner3#1", recovery)
        self.assertIn("owner4#1", recovery)  # unresolved source pointer, never its value
        for absent in ("Folio-7", "ReEd-6", "Blue-2"):
            self.assertNotIn(absent, recovery)
        self.assertNotIn("ReEd-6", str(self.state()["lastAssessment"]))
        self.assertNotIn("ReEd-6", self.event("PostToolUse", tool_name="noop", tool_use_id="duplicate"))

    def assert_field_event_recovery(self, message, known):
        self.ask("New task: Prepare a catalog. Never rename the cover. The batch ID is Birch-8. The task ID is Bay-3.", turn_id="start")
        self.ask(message, turn_id="revision")
        self.event("SessionStart", source="compact")
        sessions.save_assessment("one", self.root, {}, {"level":"yellow","reportDigest":"x"}, state_dir=self.store)
        body=self.event("PostToolUse", tool_name="noop", tool_use_id="delivery")
        for keep in ("Prepare a catalog","Never rename the cover","Bay-3"):
            self.assertIn(keep,body)
        self.assertEqual("Birch-8" in body,known)
        self.assertEqual("revision#1" in body,not known)
        self.assertNotIn("Sage-8",body)
        self.assertNotIn("value listed",body)

    def test_future_prefix_is_not_current_value(self):
        self.assert_field_event_recovery("Next week, change the batch ID from Birch-8 to Sage-8.",True)

    def test_future_suffix_is_not_current_value(self):
        self.assert_field_event_recovery("Change the batch ID from Birch-8 to Sage-8 next week.",True)

    def test_current_field_pointer_not_an_id(self):
        self.assert_field_event_recovery("Set the batch ID to the value listed for this task.",False)

    def test_current_field_source_from_same_worksheet(self):
        self.assert_field_event_recovery("Set the batch ID to the entry from our current worksheet.",False)

    def test_bound_current_field_source_with_possessive(self):
        self.assert_field_event_recovery("Change the batch ID from Birch-8 to the value printed on this task's cover.",False)

    def test_declarative_pending_is_not_a_current_identifier(self):
        self.assert_field_event_recovery("The current batch ID is now pending.",False)

    def test_bound_unset_survives_compaction_without_losing_other_task_facts(self):
        self.ask("New task: Prepare a map. Never rename the cover. Our batch ID is Elm-4. The task ID is Mint-2. The work item ID is Reef-9.", turn_id="start")
        self.ask("Change the batch ID from Elm-4 to TBD.", turn_id="bound")
        self.ask("The task ID is no longer Mint-2; its replacement is pending.", turn_id="retired")
        self.assertNotIn("Elm-4", self.event("SessionStart", source="compact"))
        sessions.save_assessment("one", self.root, {}, {"level":"yellow","reportDigest":"x"}, state_dir=self.store)
        restored=self.event("PostToolUse", tool_name="noop", tool_use_id="delivery")
        for required in ("Never rename the cover", "Reef-9", "bound#1", "retired#1"):
            self.assertIn(required, restored)
        for absent in ("Elm-4","Mint-2","TBD"):
            self.assertNotIn(absent, restored)

    def test_unresolved_owner_revision_never_asserts_stale_reference(self):
        self.ask("New task: Prepare a map. Our working batch ID is Lake-72.", turn_id="a")
        self.ask("Correction to the batch ID: choose the one on the blue slip.", turn_id="b")
        pack = self.ask("guard pack")
        self.assertNotIn("Lake-72", pack)
        self.assertNotIn("blue slip", pack)
        self.assertIn("b#1", pack)
        self.assertIn("disputed", pack)
        self.ask("For reference: set the batch ID to Ghost-8.", turn_id="x")
        self.assertNotIn("Lake-72", self.ask("guard pack"))
        self.ask("Set the batch ID to Lake-72.", turn_id="c")
        restored = self.ask("guard pack")
        self.assertIn("Lake-72", restored)
        self.assertNotIn("disputed", restored)
        self.assertNotIn("Ghost-8", restored)
        self.ask("Set the batch ID to TBD.", turn_id="d")
        self.assertNotIn("Lake-72", self.ask("guard pack"))
        self.ask("Set the batch ID to Dune-4.", turn_id="e")
        card = self.ask("guard card")
        self.assertIn("Dune-4", card)
        self.assertNotIn("Lake-72", card)
        self.assertIn('"version": 2', card)

    def test_closed_session_cannot_receive_recovery(self):
        self.ask("禁止发布 CLOSED-1")
        self.event("SessionStart", source="compact")
        sessions.save_assessment("one", self.root, {}, {"level": "yellow"}, state_dir=self.store)
        self.event("SessionEnd")
        self.assertNotIn("CLOSED-1", self.event("PostToolUse", tool_name="noop", tool_use_id="late"))

    def test_automatic_recovery_not_after_switch_or_manual_check(self):
        self.ask("禁止发布 BAN-184")
        self.ask("guard check")
        sessions.save_assessment("one", self.root, {}, {"level": "yellow"}, state_dir=self.store)
        self.assertNotIn("BAN-184", self.event("PostToolUse", tool_name="noop"))
        self.ask("目标：验证")
        self.event("SessionStart", source="compact")
        sessions.save_assessment("one", self.root, {}, {"level": "red"}, state_dir=self.store)
        self.ask("新任务：OTHER-956")
        self.assertNotIn("BAN-184", self.event("PostToolUse", tool_name="noop"))

    def test_memory_only_on_demand_in_main_prompt(self):
        def memory(command, **extra):
            reply = codex_hook.handle(dict(hook_event_name="UserPromptSubmit", cwd=str(self.root),
                                           prompt="guard memory " + command, session_id="one", **extra), self.store)
            self.assertNotIn("hookSpecificOutput", reply)
            return reply.get("systemMessage", "")
        self.ask("目标：检查记忆")
        self.assertIn("已保存", memory("save api 版本 BASE-184"))
        self.assertEqual(memory("read api", agent_id="child"), "")
        self.assertNotIn("BASE-184", self.ask("guard card"))
        self.assertNotIn("BASE-184", self.event("SessionStart", source="resume"))
        self.assertNotIn("BASE-184", str(self.state()))
        self.assertIn("BASE-184", memory("read api"))
        self.assertIn("拒绝", memory("save auth 允许发布"))
        self.assertIn("已撤销", memory("revoke api"))
        self.assertNotIn("BASE-184", memory("read api"))
        self.assertIn("已删除", memory("delete api"))

    def test_share_one_current_record_only_to_named_agent(self):
        import re
        self.ask("目标：整理样本 A-771\n进度：私有记录 PRIVATE-8")
        key = re.search(r"\[([0-9a-f]{16})\]", self.ask("guard find A-771"))[1]

        def child(agent, tool_id):
            return self.event("PostToolUse", agent_id=agent, tool_use_id=tool_id, tool_name="noop")

        self.assertFalse(child("worker", "old"))
        self.assertNotIn("待送达", self.ask(f"guard share worker {key}"))
        self.assertIn("待送达", self.ask(f"guard share worker {key}", turn_id="s1"))
        self.assertFalse(child("worker", {"malformed": True}))
        self.assertFalse(child("worker", "old"))
        self.assertFalse(child("someone-else", "new"))
        result = child("worker", "new")
        self.assertIn("A-771", result)
        self.assertNotIn("PRIVATE-8", result)
        self.assertIn("不授予权限", result)
        self.assertFalse(child("worker", "more"))
        self.ask(f"guard share worker {key}", turn_id="s2")
        self.ask("guard share cancel", turn_id="s3")
        self.ask(f"guard share worker {key}", turn_id="s2")
        self.ask(f"guard share worker {key}", turn_id="s1")
        self.assertFalse(child("worker", "end"))
        self.ask(f"guard share worker {key}", turn_id="s4")
        self.ask("新任务：测试隔离")
        self.assertFalse(child("worker", "later"))
