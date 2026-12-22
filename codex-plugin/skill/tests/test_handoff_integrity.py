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
                verdict.update(sessionId="test", epoch=0, evidenceRevision=3, recallRevision=2)
                live = {"sessionId": "test", "epoch": 0, "revision": 3, "recallRevision": 2, "pins": [pin]}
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
                    for changed in (dict(revision=4), dict(recallRevision=3), dict(epoch=1), dict(contextUncertain=True), dict(pins=[])):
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

    def test_meaningful_or_unrecognized_report_fields_still_veto_repair(self):
        case = CASES[0]
        report = {"sessionId": "synthetic", "epoch": 0, "nextStep": case["decision"], "objective": case["scope"]}
        pin = {"kind": "objective", "source": "user:s1", "text": case["source"]}
        verdict = {"sessionId": "synthetic", "epoch": 0, "evidenceRevision": 3, "recallRevision": 2, "taskFacts": [pin]}
        live = {"sessionId": "synthetic", "epoch": 0, "revision": 3, "recallRevision": 2, "pins": [pin]}
        for extra in ({"unknowns": ["等待负责人确认"]}, {"decisions": [{"reason": "需要额外许可"}]},
                      {"inProgress": [None]}, {"verify": [{}]}, {"unknowns": {}}, {"unknowns": ""},
                      {"unexpected": []}, {"authorization": "已获准执行"}):
            with self.subTest(extra=extra):
                full = {**report, **extra}
                projected, audit = inspect(full, verdict, live)
                self.assertEqual(0, audit["repairPasses"])
                self.assertEqual(full, projected)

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
            def run(path, *args, stdin=None):
                result = subprocess.run([sys.executable, "-B", str(path), *map(str, args)],
                                        input=stdin, encoding="utf-8", errors="replace", capture_output=True)
                self.assertEqual(0, result.returncode, result.stderr)
                return result.stdout
            market = root / "market"
            run(SCRIPTS.parents[2] / "scripts/build_codex_plugin.py", "--output", market)
            scripts = market / "ctx-guard/skill/scripts"
            host = ("--root", root, "--session", "synthetic", "--state-dir", root / "state")
            run(scripts / "session_state.py", "init", *host)
            run(scripts / "session_state.py", "pin", *host, "--kind", "objective",
                "--source", "user:s1", "--text", case["source"])
            # Use the complete SKILL.md schema and normal stdin -> saved
            # report+assessment path, not a hand-crafted historical sidecar.
            form = {"sessionId": "synthetic", "epoch": 0, "objective": case["scope"],
                    "inProgress": [], "decisions": [], "constraints": [], "files": [],
                    "nextStep": case["decision"], "verify": [], "unknowns": []}
            check = json.loads(run(scripts / "guard.py", *host, "--epoch", "0", "--report", "-",
                                   "--save-report", "--json", stdin=json.dumps(form)))
            self.assertEqual("saved", check["storage"]["mode"])
            report = Path(check["storage"]["reportPath"])
            assessment = Path(str(report) + ".assessment.json")
            original = report.read_bytes()
            self.assertEqual(form, json.loads(original))
            out = root / "hand.md"
            response = json.loads(run(scripts / "handoff.py", *host, "--report", report,
                                      "--assessment", assessment, "--out", out, "--confirmed", "--json"))
            self.assertEqual(original, report.read_bytes())
            receipt = response["handoffIntegrity"]
            self.assertEqual(1, receipt["repairPasses"])
            self.assertEqual(receipt["savedSha256"], hashlib.sha256(out.read_bytes()).hexdigest())
            self.assertIn(case["expectedDecision"], out.read_text(encoding="utf-8"))
            self.assertIn("语义未核验", out.read_text(encoding="utf-8"))
            # Matching session/epoch/digest alone cannot substitute for
            # the recall revision in the separately recorded ledger receipt.
            stale = root / "stale-assessment.json"
            receipt_copy = json.loads(assessment.read_bytes())
            receipt_copy["recallRevision"] += 1
            stale.write_text(json.dumps(receipt_copy), encoding="utf-8")
            oldout = root / "stale.md"
            held = json.loads(run(scripts / "handoff.py", *host, "--report", report,
                                  "--assessment", stale, "--out", oldout, "--confirmed", "--json"))
            self.assertEqual(0, held["handoffIntegrity"]["repairPasses"])
            self.assertIn(case["decision"], oldout.read_text(encoding="utf-8"))


    def test_old_bare_report_after_task_switch_same_session_and_epoch(self):
        case = CASES[0]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            def run(path, *args):
                return subprocess.run([sys.executable, "-B", str(SCRIPTS / path), *map(str, args)],
                                      capture_output=True, encoding="utf-8", errors="replace", check=True).stdout
            host = ("--root", root, "--session", "synthetic", "--state-dir", root / "state")
            run("session_state.py", "init", *host)
            run("session_state.py", "pin", *host, "--kind", "objective", "--source", "user:a",
                "--text", "处理第一份展板盘点。")
            path = root / "old-bare.json"
            # This never went through guard.py. Session ID and epoch survive
            # --new-task and are deliberately identical in the two tasks.
            path.write_text(json.dumps({"sessionId": "synthetic", "epoch": 0, "files": [], "constraints": [],
                                        "objective": case["scope"], "nextStep": case["decision"]}), encoding="utf-8")
            run("session_state.py", "pin", *host, "--kind", "objective", "--source", "user:b", "--new-task",
                "--text", case["source"])
            out = root / "old-handoff.md"
            result = json.loads(run("handoff.py", *host, "--report", path, "--out", out, "--confirmed", "--json"))
            self.assertEqual(0, result["handoffIntegrity"]["repairPasses"])
            self.assertIn(case["decision"], out.read_text(encoding="utf-8"))
            self.assertNotIn(case["source"], out.read_text(encoding="utf-8"))
            self.assertEqual(0, result["handoffIntegrity"]["sourceCount"])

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
