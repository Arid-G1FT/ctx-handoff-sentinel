import copy
import hashlib
import json
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import handoff
from handoff_integrity import inspect

CASES = json.loads((SCRIPTS.parents[2] / "tests/compat-handoff/cases.json").read_text(encoding="utf-8"))


class IntegrityCases(unittest.TestCase):
    def test_shared_oracle(self):
        for case in CASES:
            with self.subTest(case=case["id"]):
                ident = case["id"]
                report = {"objective": case["scope"], "nextStep": case["decision"], "sessionId": "test", "epoch": 0}
                original = copy.deepcopy(report)
                pin = {"kind": "objective", "source": "user:s1", "text": case["source"]}
                verdict = {"taskFacts": [pin]}
                if ident == "missing-simple-ban":
                    pin["kind"] = "critical"
                    verdict = {"pins": [pin], "missingPins": [pin]}
                verdict.update(sessionId="test", epoch=0, evidenceRevision=3)
                live = {"sessionId": "test", "epoch": 0, "revision": 3, "pins": [pin]}
                draft, result = inspect(report, verdict, live)
                self.assertEqual(original, report)
                self.assertFalse(result["authorityGranted"])
                self.assertEqual("unverified-no-model", result["semanticReview"])
                self.assertEqual(case.get("expectedDecision", case["decision"]), draft["nextStep"])
                self.assertEqual(case.get("expectedScope", case["scope"]), draft["objective"])
                codes = {finding["code"] for finding in result["findings"]}
                if ident == "same-task-two-deviations":
                    self.assertEqual({"narrowed_scope", "reversed_order"}, codes)
                    self.assertEqual(1, result["repairPasses"])
                    self.assertEqual([], inspect(draft, verdict, live)[1]["findings"])
                    self.assertEqual(0, inspect(report, verdict)[1]["repairPasses"])
                    for changed in (dict(revision=4), dict(epoch=1), dict(contextUncertain=True), dict(pins=[])):
                        self.assertEqual(0, inspect(report, verdict, {**live, **changed})[1]["repairPasses"])
                elif ident == "already-faithful":
                    self.assertEqual(set(), codes)
                elif ident == "missing-simple-ban":
                    self.assertIn("ban_missing_from_report", codes)
                    self.assertIn(case["source"], handoff.render(draft, ".", "now", verdict))
                else:
                    self.assertIn("qualified_reference_needs_review", codes)
                    self.assertIn(case["source"], handoff.render(draft, ".", "now", verdict))
                    if ident == "model-route-missing":
                        self.assertIn("authority_not_established", codes)
                    self.assertEqual(0, result["repairPasses"])

    def test_correct_quote_elsewhere_and_added_condition_do_not_clear_conflicts(self):
        case = CASES[0]
        original = {"objective": case["scope"], "nextStep": case["decision"],
                    "decisions": [{"decision": case["source"], "reason": "由负责人确认后才能执行。"}]}
        draft, receipt = inspect(original, {"taskFacts": [{"text": case["source"], "source": "user:s1", "kind": "decision"}]})
        self.assertEqual(original, draft)
        self.assertEqual(0, receipt["repairPasses"])
        self.assertEqual({"narrowed_scope", "reversed_order"}, {row["code"] for row in receipt["findings"]})

    def test_quoted_permission_condition_does_not_hide_dropped_actor_elsewhere(self):
        source = "仅当教练确认后，由负责人核对展板编号，并保留现场原始记录。"
        report = {"objective": source, "nextStep": "核对展板编号。", "remaining": ["保留现场原始记录。"]}
        projected, receipt = inspect(report, {"taskFacts": [{"text": source, "kind": "objective", "source": "user:x"}]})
        self.assertEqual(report, projected)
        self.assertEqual({"nextStep", "remaining.0"}, {f["field"] for f in receipt["findings"]})

    def test_self_report_and_stale_or_missing_source_cannot_supply_repair(self):
        case = CASES[0]
        report = {"nextStep": case["decision"], "objective": case["scope"]}
        for verdict in ({}, {"taskFacts": [{"text": case["source"], "source": "snapshot:1", "kind": "objective"}]},
                        {"pins": [{"text": case["source"], "source": "user:1"}],
                         "taskFacts": [{"text": "先确认。", "source": "user:2"}]}):
            self.assertEqual(0, inspect(report, verdict)[1]["repairPasses"])
            self.assertEqual(report, inspect(report, verdict)[0])
        self.assertEqual(0, inspect(report, {})[1]["sourceCount"])

    def test_packaged_cli_binds_actual_session_and_final_file(self):
        case = CASES[0]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            def run(path, *args):
                result = subprocess.run([sys.executable, "-B", str(path), *map(str, args)],
                                        encoding="utf-8", errors="replace", capture_output=True)
                self.assertEqual(0, result.returncode, result.stderr)
                return result.stdout
            market = root / "market"
            run(SCRIPTS.parents[2] / "scripts/build_codex_plugin.py", "--output", market)
            scripts = market / "ctx-guard/skill/scripts"
            host = ("--root", root, "--session", "synthetic", "--state-dir", root / "state")
            run(scripts / "session_state.py", "init", *host)
            run(scripts / "session_state.py", "pin", *host, "--kind", "objective",
                "--source", "user:s1", "--text", case["source"])
            report = root / "report.json"
            report.write_text(json.dumps({"sessionId": "synthetic", "epoch": 0, "constraints": [],
                                          "files": [], "objective": case["scope"], "nextStep": case["decision"]}),
                              encoding="utf-8")
            out = root / "hand.md"
            response = json.loads(run(scripts / "handoff.py", *host, "--report", report,
                                      "--out", out, "--confirmed", "--json"))
            receipt = response["handoffIntegrity"]
            self.assertEqual(1, receipt["repairPasses"])
            self.assertEqual(receipt["savedSha256"], hashlib.sha256(out.read_bytes()).hexdigest())
            self.assertIn(case["expectedDecision"], out.read_text(encoding="utf-8"))
            self.assertIn("语义未核验", out.read_text(encoding="utf-8"))

    def test_no_receipt_on_changed_final_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            report = root / "report.json"
            report.write_text(json.dumps({"constraints": [], "files": []}), encoding="utf-8")
            out = root / "handoff.md"
            def change(*args):
                out.write_text("different", encoding="utf-8")
                return str(out)
            with patch.object(handoff, "write_handoff", side_effect=change) as writer:
                self.assertEqual(1, handoff.main(["--root", d, "--report", str(report), "--out", str(out), "--confirmed"]))
                self.assertEqual(1, writer.call_count)
                self.assertEqual("different", out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
