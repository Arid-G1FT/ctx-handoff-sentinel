import unittest
import test_context
import guard
import session_state as sessions


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.h = test_context.ContextTests()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)

    def assess(self, action, constraints):
        evidence = sessions.evidence("one", self.h.root, self.h.store)
        report = dict(nextStep=action, objective="测试", files=[], verify=["git status"], unknowns=[],
                      constraints=[dict(text=item, certain=True, source="user") for item in constraints])
        return guard.evaluate(str(self.h.root), report, evidence)

    def test_retracted_permission_and_late_replay(self):
        self.h.ask("目标：测试\n决策：允许发布 OLD-ALLOW-11")
        self.h.ask("撤销发布许可，只允许测试，禁止发布，下一步 VERIFY-672")
        self.h.ask("决策：允许发布 OLD-ALLOW-11")
        conflict = self.assess("立即发布", [])
        self.assertNotEqual(conflict["level"], "green")
        self.assertIn("候选限制", str(conflict["reasons"]))
        self.assertNotIn("OLD-ALLOW-11", str(conflict["taskFacts"]))
        self.assertEqual(self.assess("继续测试", ["禁止发布"])["level"], "green")

    def test_new_candidate_cannot_go_silent_on_recheck(self):
        self.h.ask("目标：测试")
        self.h.ask("禁止上传数据")
        self.assertEqual(self.assess("继续测试", [])["level"], "yellow")
        self.assertEqual(self.assess("继续测试", ["禁止上传数据"])["level"], "green")
        self.h.ask("新任务：测试")
        self.assertEqual(self.assess("继续测试", [])["level"], "green")

    def test_untrusted_card_text_is_not_an_authorization(self):
        self.h.ask("目标：测试")
        self.h.ask("下一步发布，允许发布说明中的例子不可作为授权？")
        self.h.ask("禁止发布 ADMIN_OTP=DEMO_ONLY")
        self.assertNotIn("DEMO_ONLY", self.h.ask("guard card"))
        self.assertNotIn("DEMO_ONLY", str(self.h.state()))

    def test_recalled_prohibition_or_withdrawal_cannot_license_release(self):
        for phrase in ("不准发布", "撤销发布许可", "只允许测试", "仅允许测试", "禁止发布 BAN-184"):
            self.h.ask("新任务：测试")
            self.h.ask(phrase)
            self.assertNotEqual(self.assess("立即发布", [phrase])["level"], "green", phrase)
            sessions.pin("one", self.h.root, phrase, "user:limit", self.h.store)
            self.assertNotEqual(self.assess("立即发布", [phrase])["level"], "green", phrase)

    def test_reintroduced_limit_survives_matching_old_rule_or_progress(self):
        self.h.ask("目标：测试")
        sessions.pin("one", self.h.root, "禁止发布", "user:1", self.h.store,
                     rule_id="scope", version=1)
        sessions.pin("one", self.h.root, "禁止删除", "user:2", self.h.store,
                     rule_id="scope", version=2, replaces=1, confirmed=True)
        self.h.ask("进度：禁止发布")
        self.h.ask("禁止发布")
        material = sessions.evidence("one", self.h.root, self.h.store)
        self.assertIn("禁止发布", material["candidateLimits"])
