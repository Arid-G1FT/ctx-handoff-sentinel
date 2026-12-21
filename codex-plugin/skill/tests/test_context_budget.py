"""UTF-8 budget and usage checks. No tokenizer or price assumptions."""
import unittest
import test_context


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.hook = test_context.ContextTests()
        self.hook.setUp()
        self.addCleanup(self.hook.doCleanups)

    def test_limit_matches_real_output_and_unknown_usage(self):
        ask = self.hook.ask
        ask("目标：恢复验证")
        for i in range(4):
            ask("禁止发布 " + "演示" * 34 + str(i))
        self.assertIn("未知", ask("guard budget"))
        for invalid in ("-1", "1023", "8193", "一千", "1.2", "0" * 6000):
            self.assertIn("用法", ask("guard budget " + invalid))
        self.assertIn("1024", ask("guard budget 1024"))
        output = ask("guard pack")
        used = len(output.encode())
        self.assertLessEqual(used, 1024)
        self.assertIn("限制未完整列出", output)
        self.hook.event("PostModelRequest", token_usage={"input_tokens": 350, "output_tokens": 5})
        view = ask("guard budget")
        self.assertIn(f"{used}/1024", view)
        self.assertIn("350", view)
        self.assertIn("5", view)
        self.assertNotIn("禁止发布", view)
        self.assertEqual(ask("guard budget 4096", agent_id="sub"), "")
        self.assertIn("/1024", ask("guard budget"))
