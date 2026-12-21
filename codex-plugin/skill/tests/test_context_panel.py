import unittest
import test_context
import guard
import session_state as sessions


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.h = test_context.ContextTests()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.h.ask("目标：检查交付")

    def record(self, step, files=None):
        self.h.ask("guard check")
        evidence = sessions.evidence("one", self.h.root, self.h.store)
        report = dict(sessionId="one", epoch=evidence["epoch"], objective="检查交付", files=files or [],
                      nextStep=step, constraints=[dict(text="禁止发布", source="user:2", certain=True)],
                      verify=["git status"], unknowns=[])
        result = guard.evaluate(str(self.h.root), report, evidence)
        return sessions.save_assessment("one", self.h.root, report, result,
                                        state_dir=self.h.store)

    def test_only_repeated_conflicts_after_correction_suggest_switching(self):
        sessions.pin("one", self.h.root, "禁止上传", "user:1", self.h.store,
                     rule_id="ship", version=1)
        sessions.pin("one", self.h.root, "禁止发布", "user:2", self.h.store,
                     rule_id="ship", version=2, replaces=1, confirmed=True)
        self.assertNotIn("建议交接", guard.render(self.record("立即发布")))
        first = self.h.ask("guard panel")
        self.assertIn("影响", first)
        self.assertIn("冲突", first)
        self.assertNotIn("建议交接", first)
        self.assertNotIn("建议交接", self.h.ask("guard panel"))
        self.record("立即发布")
        self.assertNotIn("建议交接", self.h.ask("guard panel"))
        self.record("立即发布", [dict(path="one.md", change="one", reason="audit")])
        self.assertNotIn("建议交接", self.h.ask("guard panel"))
        self.record("现在发布")
        self.assertIn("建议交接", self.h.ask("guard panel"))
        self.record("继续测试")
        self.assertNotIn("建议交接", self.h.ask("guard panel"))
        self.h.ask("新任务：重置")
        self.assertIn("待核验", self.h.ask("guard panel"))

    def test_step_local_gaps_and_low_noise(self):
        self.h.ask("需要[发布]：独立验收回执")
        panel = self.h.ask("guard panel")
        self.assertIn("发布", panel)
        self.assertIn("独立验收回执", panel)
        self.assertNotIn("建议交接", panel)
        self.assertNotIn("检查交付", panel)
        self.assertIn("guard", panel)
        self.assertEqual(self.h.ask("guard panel", agent_id="child"), "")

    def test_new_limit_or_closed_session_invalidates_old_green(self):
        self.record("继续测试")
        self.assertIn("本次核对一致", self.h.ask("guard panel"))
        self.h.ask("禁止测试")
        self.assertNotIn("本次核对一致", self.h.ask("guard panel"))
        self.h.event("SessionEnd")
        self.assertNotIn("本次核对一致", self.h.ask("guard panel"))
