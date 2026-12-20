"""Synthetic phase, pin and recovery history in a disposable session."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import session_state as sessions


class PhaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = self.root / "store"
        # Clearing/restoring os.environ can drop empty Git variables on Windows.
        home = patch("os.environ", {**os.environ, "CODEX_HOME": temp.name})
        home.start()
        self.addCleanup(home.stop)

    def cli(self, *args, expected=0):
        result = subprocess.run([sys.executable, "-B", sessions.__file__, *args, "--session", "test",
                                 "--root", str(self.root), "--state-dir", str(self.store)],
                                capture_output=True, text=True, encoding="utf-8", env=os.environ)
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        return result.stdout

    def evidence(self):
        return sessions.evidence("test", self.root, self.store, read_only=True)

    def pin(self, text, source, **options):
        sessions.pin("test", self.root, text, source, self.store, **options)

    def test_only_a_confirmed_phase_filters_only_scoped_rules(self):
        self.cli("pin", "--text", "只读", "--source", "user:1", "--phase", "调研")
        self.pin("不得展示凭据", "user:1", kind="critical")
        self.pin("发布须批准", "user:2", kind="critical", phase="调研")
        self.pin("保留已有改动", "user:3")
        before = self.evidence()
        self.assertIsNone(before["constraintState"]["phase"])
        self.assertEqual(len(before["pins"]), 4)
        self.cli("phase", "--phase", "实施", "--source", "user:4", expected=1)
        self.cli("phase", "--phase", "实施", "--confirmed", expected=1)
        self.assertEqual(self.evidence(), before)
        first = ("phase", "--phase", "调研", "--source", "user:1", "--confirmed")
        self.cli(*first)
        self.assertEqual(self.evidence()["pins"], before["pins"])
        second = ("phase", "--phase", "实施", "--source", "user:4", "--confirmed")
        self.cli(*second)
        now = self.evidence()
        self.assertGreater(now["recallRevision"], before["recallRevision"])
        self.assertEqual(now["fileRevision"], before["fileRevision"])
        self.assertEqual(now["pins"], before["pins"][1:])
        scope = now["constraintState"]
        self.assertEqual((scope["phase"], scope["source"]), ("实施", "user:4"))
        self.assertEqual(scope["inactive"], [dict(before["pins"][0], reason="phase")])
        self.cli(*second)
        self.cli(*first, expected=1)
        self.cli("phase", "--phase", "调研", "--source", "用户:1", "--confirmed", expected=1)
        self.assertEqual(self.evidence(), now)
        status = json.loads(self.cli("status"))
        self.assertEqual(status["constraintState"], {"phase": "实施", "active": 3, "inactive": 1})
        self.assertEqual(status["evidenceIntegrity"]["constraints"], 3)
        shown = self.cli("show")
        self.assertIn("实施", shown)
        for hidden in ("只读", "凭据", "user:", "调研"):
            self.assertNotIn(hidden, shown + str(status))

    def test_changes_require_user_references_and_never_scope_out_critical_pins(self):
        self.pin("旧式记录", "fixture")
        for source in ("model", "report:3", "user:", "Sentinel_"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.pin("只读", source, phase="调研")
            with self.assertRaises(ValueError):
                sessions.set_phase({"revision": 0}, "实施", source, confirmed=True)
        for fields in (dict(rule_id="a"), dict(version=1), dict(rule_id="a", version=0),
                       dict(phase="  "), dict(rule_id="a", version=1, replaces=0)):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.pin("只读", "user:2", **fields)
        self.pin("保留审批", "Sentinel_abc", kind="critical", phase="调研", rule_id="approval", version=1)
        self.cli("phase", "--phase", "实施", "--source", "用户:2", "--confirmed")
        change = dict(kind="critical", phase="调研", rule_id="approval", version=2, replaces=1, confirmed=True)
        for source in ("report:3", "user:Sentinel_abc"):
            with self.assertRaises(ValueError):
                self.pin("发布须批准", source, **change)
        self.pin("发布须批准", "user:3", **change)
        now = self.evidence()
        self.assertEqual([p["text"] for p in now["pins"]], ["旧式记录", "发布须批准"])
        self.assertEqual([p["text"] for p in now["constraintState"]["inactive"]], ["保留审批"])

    def test_version_must_advance_from_the_confirmed_predecessor(self):
        self.pin("旧规则", "user:1", rule_id="mode", version=1, phase="调研")
        before = self.evidence()
        replacement = dict(rule_id="mode", version=2, replaces=1, confirmed=True)
        for params in (dict(confirmed=False), dict(replaces=None), dict(replaces=0),
                       dict(version=1), dict(version=True), dict(version=2.5)):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.pin("冲突", "user:2", **{**replacement, **params})
        for source in (" ", "user:1"):
            with self.assertRaises(ValueError):
                self.pin("冲突", source, **replacement)
        self.assertEqual(self.evidence(), before)
        command = ("pin", "--text", "新规则", "--source", "user:2", "--rule-id", "mode",
                   "--version", "2", "--replaces", "1", "--confirmed")
        self.cli(*command)
        now = self.evidence()
        self.assertEqual([(p["ruleId"], p["version"], p["source"], p["text"]) for p in now["pins"]],
                         [("mode", 2, "user:2", "新规则")])
        old, = now["constraintState"]["inactive"]
        self.assertEqual((old["reason"], old["source"], old["text"]), ("replaced", "user:1", "旧规则"))
        self.cli(*command)
        for version, replaces in ((1, 2), (2, 2), (3, 1)):
            with self.assertRaises(ValueError):
                self.pin("过期", "user:3", rule_id="mode", version=version, replaces=replaces, confirmed=True)
        self.assertEqual(self.evidence(), now)

    def test_task_change_forgets_phase_and_cannot_replay_ordinary_grants(self):
        phase = ("phase", "--phase", "实施", "--source", "user:1", "--confirmed")
        self.cli(*phase)
        self.pin("发布须批准", "user:1", kind="critical", rule_id="approval", version=1)
        with self.assertRaises(ValueError):
            self.pin("可发布", "user:2", rule_id="approval", version=2, replaces=1, confirmed=True)
        ordinary = dict(rule_id="access", version=1, phase="实施")
        self.pin("允许写报告", "user:2", **ordinary)
        self.pin("允许写文稿", "user:3", rule_id="access", version=2, replaces=1, confirmed=True)
        self.pin("任务二", "user:4", kind="objective", new_task=True)
        self.cli(*phase, expected=1)
        with self.assertRaises(ValueError):
            self.pin("允许写报告", "user:2", **ordinary)
        now = self.evidence()
        self.assertEqual([p["text"] for p in now["pins"]], ["发布须批准", "任务二"])
        self.assertEqual(now["constraintState"], {"phase": None, "source": None, "inactive": []})

    def test_recovery_counts_are_independent_and_private(self):
        self.pin("局部规则", "user:1")
        counts = {"recalled": 1, "retained": 2, "reread": 3, "unverifiable": 4}
        result = {"level": "yellow", "recovery": {"counts": counts, "items": ["PRIVATE"]}}
        sessions.save_assessment("test", self.root, {"phase": "实施", "version": 42}, result, state_dir=self.store)
        state = sessions.load("test", self.root, self.store)
        last = sessions.status(state, self.store)["lastAssessment"]
        self.assertEqual(last["policyVersion"], 6)
        self.assertEqual(last["recoveryCounts"]["legacyMixed"], 2)
        self.assertNotIn("retained", last["recoveryCounts"])
        self.assertEqual(last["contentReads"], dict(verified=0, unverified=10, full=0, partial=0, cumulative=0, crossVersion=0, unknown=10))
        self.assertIsNone(self.evidence()["constraintState"]["phase"])
        shown = sessions.display_status(state, state_dir=self.store)
        for label in ("首报匹配 1", "主动回忆无法核验", "旧版来源未区分 2", "路径重新识别 3", "不可核验 4"):
            self.assertIn(label, shown)
        self.assertNotIn("PRIVATE", shown + str(last))
        state["lastAssessment"]["policyVersion"] = 5
        del state["lastAssessment"]["result"]["recovery"]
        old = sessions.status(state, self.store)["lastAssessment"]
        self.assertFalse(old["current"])
        self.assertNotIn("recoveryCounts", old)
