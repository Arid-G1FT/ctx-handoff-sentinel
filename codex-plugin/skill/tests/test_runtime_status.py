"""Passive Hook diagnostics using a disposable Codex home."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import runtime_status


class RuntimeStatusTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.config = self.home / "config.toml"

    def install(self, version, name="ctx-guard"):
        manifest = (self.home / "plugins/cache/context-sentinel-local/ctx-guard"
                    / version / ".codex-plugin/plugin.json")
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"name": name, "version": version}), encoding="utf-8")

    def inspect(self, version=None, *, assessment=None, live=False, at=10, closed=False):
        event = {"event": "PostModelRequest", "source": "late", "at": at}
        if version is not None:
            event["version"] = version
        state = {"events": [event] if at is not None else [], "closed": closed}
        if assessment is not None:
            state["lastAssessment"] = {"at": assessment}
        return runtime_status.inspect_runtime(state, live=live, home=self.home)

    def test_installation_and_trust_records_are_separate_from_session_evidence(self):
        self.install("0.1.9")
        self.install("0.1.19")
        self.install("9.0.0", name="another-plugin")
        self.config.write_text(
            '[plugins."ctx-guard@context-sentinel-local"]\nenabled = true\n'
            '[hooks.state."ctx-guard@context-sentinel-local:hooks/hooks.json:session_start:0:0"]\n'
            'trusted_hash = "test1"\ntrusted_content_hash = "test2"\n'
            '[hooks.state."ctx-guard@context-sentinel-local:hooks/hooks.json:session_end:0:0"]\n'
            'trusted_content_hash = "test3"\n'
            '[hooks.state."ctx-guard@context-sentinel-local:hooks/hooks.json:post_tool_use:0:0"]\n'
            'trusted_hash = ""\n'
            '[hooks.state."ctx-guard@other-marketplace:hooks/hooks.json:session_start:0:0"]\n'
            'trusted_hash = "other"\n', encoding="utf-8")
        with patch.object(os, "environ", {**os.environ, "CODEX_HOME": str(self.home)}):
            info = runtime_status.inspect_runtime({"events": []})
        self.assertEqual(info["installedVersion"], "0.1.19")
        self.assertTrue(info["enabled"])
        self.assertEqual(info["trustRecords"], 2)
        self.assertEqual(info["status"], "unknown")
        self.assertIsNone(info["lastVersion"])
        self.assertIsNone(info["lastAt"])

    def test_old_ledger_gap_survives_a_live_show(self):
        self.install(runtime_status.VERSION)
        info = self.inspect(assessment=20, live=True)
        self.assertEqual(info["status"], "stale")
        self.assertTrue(info["live"])
        self.assertEqual(info["liveVersion"], runtime_status.VERSION)
        self.assertIsNone(info["lastVersion"])
        self.assertEqual(info["lastAt"], 10.0)
        display = runtime_status.describe_runtime(info)
        self.assertIn("自动采集", display)
        self.assertIn(runtime_status.VERSION, display)
        self.assertIn("已直接收到", display)
        self.assertIn("重新打开", display)
        self.assertEqual(self.inspect(assessment=20, at=None)["status"], "stale")
        self.assertEqual(self.inspect(assessment=5)["status"], "unknown")

    def test_tool_version_is_distinct_from_latest_model_event(self):
        self.install(runtime_status.VERSION)
        state = dict(events=[dict(event="PostModelRequest", at=20, version=runtime_status.VERSION)],
                     hookObservations={"PostToolUse": dict(at=10, version="0.1.8")})
        info = runtime_status.inspect_runtime(state, home=self.home)
        self.assertEqual(info.get("lastToolVersion"), "0.1.8")
        self.assertIn("最近工具 Hook 版本 0.1.8", runtime_status.describe_runtime(info))

    def test_matching_version_stays_observed_even_after_idle_or_manual_assessment(self):
        self.install(runtime_status.VERSION)
        info = self.inspect(runtime_status.VERSION, assessment=20)
        self.assertEqual(info["status"], "observed")
        self.assertEqual(info["lastVersion"], runtime_status.VERSION)
        self.assertIs(type(info["lastAt"]), float)
        self.assertFalse(info["live"])
        self.assertIsNone(info["liveVersion"])
        self.assertEqual(self.inspect(runtime_status.VERSION, assessment=20, live=True)["status"], "active")
        self.assertEqual(self.inspect("0.1.7")["status"], "stale")
        self.assertEqual(self.inspect("0.1.7", live=True)["status"], "stale")

    def test_disabled_closed_and_unreadable_configuration(self):
        self.install(runtime_status.VERSION)
        self.config.write_text('[plugins."ctx-guard@context-sentinel-local"]\nenabled = false\n',
                               encoding="utf-8")
        self.assertEqual(self.inspect()["status"], "disabled")
        self.assertEqual(self.inspect(closed=True)["status"], "closed")
        self.assertEqual(self.inspect()["trustRecords"], 0)
        with patch.object(runtime_status, "tomllib", None):
            self.assertIsNone(self.inspect()["enabled"])
        self.config.write_text("invalid TOML [", encoding="utf-8")
        info = self.inspect()
        self.assertEqual(info["status"], "unknown")
        self.assertIsNone(info["enabled"])
        self.assertIsNone(info["trustRecords"])


if __name__ == "__main__":
    unittest.main()
