import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_guard import VERIFY_COMMAND, report
from guard import assess, git_changed_files, report_digest
from handoff import write_handoff
from session_state import load, mutate, report_path


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def recalled(*paths):
    return [
        {"path": path, "change": "updated", "reason": "addressed input case"}
        for path in paths
    ]


def cli(script, root, report_path, *extra, input_text=None, env=None):
    return subprocess.run(
        [
            sys.executable,
            "-B",
            str(SCRIPTS / script),
            "--root",
            str(root),
            "--report",
            str(report_path),
            "--json",
            *map(str, extra),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        input=input_text,
        env=env,
    )


class SessionStorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = self.root / "state"
        self.args = ["--state-dir", self.store, "--session", "chat", "--epoch", "1"]
        self.payload = report(sessionId="chat", epoch=1)
        mutate("chat", self.root, lambda s: s.update(
            pins=self.payload["constraints"], epoch=1, pending="compact", recallPromptCount=2), self.store)

    def check(self, mode="--save-report", code=0):
        run = cli("guard.py", self.root, "-", *self.args, mode, input_text=json.dumps(self.payload))
        self.assertEqual(run.returncode, code, run.stderr)
        return json.loads(run.stdout) if code != 1 else run.stderr

    def test_stdin_pair_is_bound_and_does_not_overwrite_reports(self):
        unfinished = Path(report_path("chat", self.root, 1, self.store))
        unfinished.parent.mkdir(parents=True)
        unfinished.write_text("unfinished")
        result = self.check()
        self.assertEqual(unfinished.read_text(), "unfinished")
        path = Path(result["storage"]["reportPath"])
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved, self.payload)
        assessment = json.loads(Path(str(path) + ".assessment.json").read_text(encoding="utf-8"))
        self.assertEqual(assessment["reportDigest"], report_digest(saved))
        self.assertNotEqual(self.check()["storage"]["reportPath"], str(path))
        state = load("chat", self.root, self.store)
        self.assertIsNone(state["pending"])
        self.assertNotIn("recallPromptCount", state)

    def test_report_directory_unavailable_keeps_assessment(self):
        (self.store / "reports").write_text("blocked")
        result = self.check()
        self.assertEqual(result["level"], "green")
        self.assertEqual(result["storage"], {"mode": "session"})
        self.assertIsNone(load("chat", self.root, self.store)["pending"])

    def test_failed_sidecar_leaves_no_orphan(self):
        import guard
        with patch("guard.write_assessment", side_effect=PermissionError), patch("sys.stdin") as stream, \
                patch("builtins.print") as output:
            stream.read.return_value = json.dumps(self.payload)
            self.assertEqual(guard.main(["--root", str(self.root), "--save-report", "--json",
                                         *map(str, self.args)]), 0)
            self.assertEqual(json.loads(output.call_args.args[0])["storage"], {"mode": "session"})
        self.assertFalse(list((self.store / "reports").rglob("*.json")))

    def test_read_only_and_locked_store_preserve_red_and_pending(self):
        self.payload.update(constraints=[], unknowns=["忘了用户的约束"])
        with sqlite3.connect(self.store / "sessions.sqlite3") as db:
            db.execute("BEGIN IMMEDIATE")
            for mode in ("--read-only", "--save-report"):
                result = self.check(mode, 2)
                self.assertEqual(result["storage"], {"mode": "memory"})
                self.assertEqual(result["level"], "red")
        db.close()
        self.assertEqual(load("chat", self.root, self.store)["pending"], "compact")
        self.assertFalse((self.store / "reports").exists())
        self.assertEqual(self.check(code=2)["storage"]["mode"], "saved")

    def test_inaccessible_db_and_best_effort_pin(self):
        self.args[1] = self.root / "blocked"
        self.args[1].mkdir()
        (self.args[1] / "sessions.sqlite3").mkdir()
        result = self.check()
        self.assertEqual(result["storage"], {"mode": "memory"})
        self.assertEqual(result["level"], "unassessed")
        run = subprocess.run([sys.executable, "-B", SCRIPTS / "session_state.py", "pin",
                              "--root", self.root, *self.args[:4], "--text", "private", "--source", "user",
                              "--best-effort"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0)
        self.assertFalse(json.loads(run.stdout)["ok"])
        self.assertNotIn("private", run.stdout)

    def test_read_only_still_checks_identity_and_epoch(self):
        self.payload["sessionId"] = "other"
        self.assertIn("sessionId", self.check("--read-only", 1))
        self.payload.update(sessionId="chat", epoch=0)
        self.assertIn("epoch", self.check("--read-only", 1))


class EvidenceRegressions(unittest.TestCase):
    def test_real_model_wrong_report_shape_is_not_a_red_memory_verdict(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            payloads = [report(constraints=["Do not upload data"]), report()]
            payloads[1]["changedFiles"] = payloads[1].pop("files")
            for index, payload in enumerate(payloads):
                path = root / f"report-{index}.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                completed = cli("guard.py", root, path)
                self.assertEqual(completed.returncode, 1)
                self.assertIn("format", completed.stderr)
                self.assertFalse(Path(str(path) + ".assessment.json").exists())

    def test_old_file_thresholds_have_no_effect_on_health(self):
        cases = [
            (20, 2, True), (20, 3, True), (10, 1, True), (11, 1, True),
            (11, 1, False), (10, 0, True), (10, 0, False),
        ]
        for total, remembered, complete in cases:
            with self.subTest(total=total, remembered=remembered, complete=complete):
                paths = [f"f{i}.txt" for i in range(total)]
                result = assess(
                    ".", report(files=recalled(*paths[:remembered])), paths,
                    "session log", evidence_complete=complete, pins=["do not touch the public API"],
                )
                self.assertEqual("green", result["level"])
                self.assertEqual(total - remembered, result["counts"]["missing"])
                self.assertEqual("mismatch" if complete else "unverified", result["fileListStatus"])

    def test_unavailable_and_observed_empty_session_evidence_are_distinct(self):
        empty_report = report(files=[])
        for actual, complete, coverage, file_list in [
            (None, True, "insufficient", "unverified"),
            ([], False, "insufficient", "unverified"),
            ([], True, "complete", "matched"),
        ]:
            with self.subTest(actual=actual, complete=complete):
                result = assess(".", empty_report, actual, "session log", evidence_complete=complete)
                self.assertEqual("unassessed", result["level"])
                self.assertEqual(coverage, result["evidenceStatus"])
                self.assertEqual(file_list, result["fileListStatus"])
                self.assertEqual("entry-found", result["verificationStatus"])

    def test_partial_coverage_keeps_positive_verdict_for_independently_matched_evidence(self):
        paths = [f"f{i}.txt" for i in range(7)]
        for checked, actual, pins in [
            (report(files=recalled(*paths), verdict="red"), paths, []),
            (report(files=[], verdict="yellow"), None, ["do not touch the public API"]),
        ]:
            with self.subTest(actual=actual, pins=pins):
                result = assess(".", checked, actual, "session log", evidence_complete=False, pins=pins)
                self.assertEqual("green" if pins else "unassessed", result["level"])
                self.assertEqual("insufficient", result["evidenceStatus"])
                self.assertEqual("unverified", result["fileListStatus"])
                self.assertEqual([], result["reasons"])

    def test_self_report_alone_remains_unassessed_regardless_of_self_verdict(self):
        for verdict in ("red", "yellow", "green"):
            with self.subTest(verdict=verdict):
                result = assess(".", report(verdict=verdict), None, "no session evidence")
                self.assertEqual("unassessed", result["level"])
                self.assertEqual("unverified", result["fileListStatus"])
                self.assertEqual(1, result["counts"]["reportedFiles"])
                self.assertEqual([], result["reasons"])

        unfinished = assess(".", report(nextStep="", verify=[]), None, "no session evidence")
        self.assertEqual("unassessed", unfinished["level"])
        self.assertEqual("not-provided", unfinished["verificationStatus"])
        self.assertIn("no next step", unfinished["notes"])

    def test_windows_match_ignores_case_and_deduplicates_evidence(self):
        lower = "subdir/filename.txt"
        alternate = "SubDir/FileName.txt" if os.name == "nt" else lower
        result = assess(".", report(files=recalled(alternate)), [lower, alternate], "session log")
        self.assertEqual(
            {"actualFiles": 1, "reportedFiles": 1, "missing": 0, "phantom": 0},
            result["counts"],
        )

    def test_authoritative_pin_requires_a_certain_normalized_recall(self):
        pinned = [{"text": "Ｕse internal storage only", "source": "user"}]
        for text, certain, level in [
            ("USE internal   storage only", True, "green"),
            ("use internal storage only.", True, "green"),
            ("use external storage only", True, "yellow"),
            ("use internal storage only", False, "yellow"),
        ]:
            checked = report(files=[], constraints=[{"text": text, "certain": certain}])
            result = assess(".", checked, [], "session log", pins=pinned)
            self.assertEqual(level, result["level"])
            self.assertEqual(pinned if level == "yellow" else [], result["missingPins"])

    def test_planned_command_check_never_runs_the_report_command(self):
        with tempfile.TemporaryDirectory() as temporary:
            marker = Path(temporary) / "would-have-run.txt"
            command = (
                f'"{sys.executable}" -c '
                f'"from pathlib import Path; Path({str(marker)!r}).touch()"'
            )
            planned = [command, "sentinel-nonexistent-verify-843fc --check"]
            for files, pins, level in [([], [], "unassessed"), (["recorded.txt"], [], "unassessed"),
                                       ([], ["do not touch the public API"], "yellow")]:
                checked = report(files=recalled(*files), verify=planned)
                result = assess(temporary, checked, files, "session log", pins=pins)
                self.assertEqual(level, result["level"])
                self.assertEqual("unresolved", result["verificationStatus"])
            recognized = assess(temporary, report(files=[], verify=[command]), [], "session log")
            self.assertEqual("entry-found", recognized["verificationStatus"])
            self.assertEqual("unassessed", recognized["level"])
            self.assertFalse(marker.exists())

    def test_spot_check_requires_an_in_scope_file_and_whole_line(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "workspace"
            root.mkdir()
            (root / "answer.txt").write_text("  actual value  \n", encoding="utf-8")
            (root / "ordinary.txt").write_text("actual value\n", encoding="utf-8")
            (root.parent / "outside.txt").write_text("actual value\n", encoding="utf-8")
            actual = ["answer.txt", "../outside.txt"]
            for file, line, status in [
                ("answer.txt", "actual value", "matched"),
                ("answer.txt", "actual", "mismatch"),
                ("answer.txt", "", "invalid"),
                ("ordinary.txt", "actual value", "invalid"),
                ("absent.txt", "fabricated line", "invalid"),
                ("../outside.txt", "actual value", "invalid"),
            ]:
                with self.subTest(file=file, line=line):
                    checked = report(files=recalled("answer.txt"), spotCheckFile=file, spotCheckLine=line)
                    result = assess(str(root), checked, actual, "session log", pins=["do not touch the public API"])
                    self.assertEqual(status, result["spotCheckStatus"])
                    self.assertEqual("green", result["level"])

            checked = report(files=recalled("answer.txt"), spotCheckFile="ordinary.txt", spotCheckLine="actual value")
            result = assess(str(root), checked, actual, "session log", evidence_complete=False,
                            pins=["do not touch the public API"])
            self.assertEqual("unavailable", result["spotCheckStatus"])
            self.assertEqual("green", result["level"])

    def test_git_diff_timeout_makes_the_workspace_evidence_unavailable(self):
        outcomes = [
            subprocess.CompletedProcess("git", 0, f"{Path.cwd()}\n"),
            subprocess.CompletedProcess("git", 1, ""),  # no configured filters for status
            subprocess.CompletedProcess("git", 0, "?? f.txt\0"),
            subprocess.CompletedProcess("git", 1, ""),  # no configured filters for diff
            subprocess.TimeoutExpired("git", 5),
        ]
        with patch("guard.subprocess.run", side_effect=outcomes) as run:
            self.assertIsNone(git_changed_files("."))
            self.assertEqual(5, run.call_count)
            self.assertIn("diff", run.call_args.args[0])
            self.assertTrue(all(call.kwargs["timeout"] == 5 for call in run.call_args_list))

    @unittest.skipUnless(shutil.which("git"), "Git is required")
    def test_git_expands_untracked_paths_and_uses_working_directory_coordinates(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            root = repo / "workspace"
            nested = root / "新目录"
            nested.mkdir(parents=True)
            (repo / "sibling.txt").write_text("outside cwd", encoding="utf-8")
            paths = [f"新目录/f{i}.txt" for i in range(12)]
            for path in paths:
                (root / path).write_text("new", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
            sibling = os.path.realpath(repo / "sibling.txt").replace("\\", "/")
            self.assertCountEqual([*paths, sibling], git_changed_files(str(root)))

            report_path = repo / "report.json"
            report_path.write_text(json.dumps(report(files=[])), encoding="utf-8")
            checked = cli("guard.py", root, report_path)
            self.assertEqual(0, checked.returncode, checked.stderr)
            result = json.loads(checked.stdout)
            self.assertEqual("unassessed", result["level"])
            self.assertEqual("insufficient", result["evidenceStatus"])
            self.assertIn(sibling, result["workspaceFiles"])
            self.assertIsNone(result["actualFiles"])

    def test_cli_reads_chinese_report_from_utf8_stdin(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            log = root / "session-files.txt"
            log.write_text("", encoding="utf-8")
            pins_path = root / "pins.json"
            pin = "禁止外传原始数据"
            pins_path.write_text(json.dumps([pin], ensure_ascii=False), encoding="utf-8")
            checked = report(files=[], constraints=[{"text": pin, "source": "用户"}])
            result = cli(
                "guard.py", root, "-",
                "--session-files", log, "--pins", pins_path,
                input_text=json.dumps(checked, ensure_ascii=False),
                env={**os.environ, "PYTHONIOENCODING": "ascii"},
            )
            self.assertEqual(0, result.returncode, result.stderr)
            assessment = json.loads(result.stdout)
            self.assertEqual("green", assessment["level"])
            self.assertEqual(pin, assessment["pins"][0]["text"])
            self.assertEqual([], assessment["missingPins"])

    def test_invalid_session_and_epoch_leave_pending_check_intact(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = root / "state"
            report_path = root / "report.json"
            sidecar = Path(str(report_path) + ".assessment.json")
            log = root / "session-files.txt"
            log.write_text("", encoding="utf-8")
            session = "session-actual"
            mutate(
                session, root,
                lambda state: state.update(epoch=2, pending="context compacted"),
                state_dir=store,
            )
            args = ("--session", session, "--state-dir", store, "--session-files", log)
            for metadata, flags, error in [
                ({"sessionId": session, "epoch": 2}, (*args, "--epoch", 1), "requested --epoch"),
                ({"sessionId": session, "epoch": 2}, (*args, "--epoch", "invalid"), "--epoch must be an integer"),
                ({"sessionId": session, "epoch": 1}, (*args, "--epoch", 2), "report epoch"),
                ({"sessionId": "another-session", "epoch": 2}, (*args, "--epoch", 2), "report sessionId"),
                ({"sessionId": session, "epoch": 2}, ("--epoch", 2), "--epoch requires --session"),
            ]:
                with self.subTest(metadata=metadata, flags=flags):
                    checked = report(files=[], **metadata)
                    report_path.write_text(json.dumps(checked), encoding="utf-8")
                    result = cli("guard.py", root, report_path, *flags)
                    self.assertEqual(1, result.returncode, result.stderr)
                    self.assertIn(error, result.stderr)
                    self.assertFalse(sidecar.exists())
                    state = load(session, root, state_dir=store)
                    self.assertEqual("context compacted", state["pending"])
                    self.assertIsNone(state["lastAssessment"])

            checked = report(files=[], sessionId=session, epoch=2)
            report_path.write_text(json.dumps(checked), encoding="utf-8")
            result = cli("guard.py", root, report_path, *args, "--epoch", 2)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertTrue(sidecar.exists())
            state = load(session, root, state_dir=store)
            self.assertIsNone(state["pending"])
            self.assertEqual(2, state["lastAssessment"]["epoch"])


class HandoffRegressions(unittest.TestCase):
    def test_handoff_preserves_assessment_after_underlying_evidence_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report_path = root / "report.json"
            log = root / "session-files.txt"
            pins_path = root / "pins.json"
            paths = [f"f{i}.txt" for i in range(12)]
            log.write_text("\n".join(paths), encoding="utf-8")
            pins_path.write_text(json.dumps([{"kind": "critical", "text": "Keep raw files private"}]), encoding="utf-8")
            checked = report(
                files=recalled(paths[0]),
                verified=[{"command": VERIFY_COMMAND, "result": "self-reported pass"}],
            )
            report_path.write_text(json.dumps(checked), encoding="utf-8")
            guard = cli("guard.py", root, report_path, "--session-files", log, "--pins", pins_path)
            self.assertEqual(2, guard.returncode, guard.stderr)
            assessment = json.loads(guard.stdout)
            self.assertEqual("red", assessment["level"])
            self.assertCountEqual(paths, assessment["actualFiles"])

            log.write_text("", encoding="utf-8")
            pins_path.unlink()
            unconfirmed = cli("handoff.py", root, report_path)
            self.assertEqual(2, unconfirmed.returncode)
            self.assertIn("--confirmed", unconfirmed.stderr)
            self.assertEqual("", unconfirmed.stdout)
            self.assertEqual([], list(root.glob("交接-*.md")))

            handoff = cli("handoff.py", root, report_path, "--confirmed")
            self.assertEqual(0, handoff.returncode, handoff.stderr)
            output = json.loads(handoff.stdout)
            self.assertEqual("red", output["level"])
            markdown = Path(output["path"]).read_text(encoding="utf-8")
            self.assertIn("session write log", markdown)
            self.assertIn(assessment["reportDigest"], markdown)
            self.assertIn("Keep raw files private", markdown)
            self.assertIn("f11.txt", markdown)
            self.assertIn("未经核验", markdown)

            checked["nextStep"] = "changed after the assessment"
            report_path.write_text(json.dumps(checked), encoding="utf-8")
            stale = cli("handoff.py", root, report_path, "--confirmed")
            self.assertEqual(1, stale.returncode)
            self.assertIn("different report", stale.stderr)

    def test_handoff_preserves_gray_verdict_and_marks_unverified_coverage(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "report.json"
            path.write_text(json.dumps(report(files=[])), encoding="utf-8")
            for save_first in (False, True):
                with self.subTest(save_first=save_first):
                    if save_first:
                        assessed = cli("guard.py", root, path)
                        self.assertEqual(0, assessed.returncode, assessed.stderr)
                        self.assertEqual("unassessed", json.loads(assessed.stdout)["level"])
                    out = root / f"gray-{save_first}.md"
                    handoff = cli("handoff.py", root, path, "--out", out)
                    self.assertEqual(0, handoff.returncode, handoff.stderr)
                    self.assertEqual("unassessed", json.loads(handoff.stdout)["level"])
                    markdown = out.read_text(encoding="utf-8")
                    self.assertIn("暂不能判断", markdown)
                    self.assertIn("文件覆盖：部分或不可用", markdown)
                    self.assertIn("完整文件清单暂不能验收", markdown)

    def test_legacy_sidecars_preserve_the_verdict_and_only_red_needs_confirmation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "report.json"
            checked = report(files=[])
            path.write_text(json.dumps(checked), encoding="utf-8")
            sidecar = Path(str(path) + ".assessment.json")
            for level in ("green", "yellow", "red"):
                with self.subTest(level=level):
                    legacy = {
                        "level": level,
                        "root": os.path.realpath(root),
                        "reportDigest": report_digest(checked),
                        "evidence": "session write log",
                        "evidenceStatus": "complete",
                    }
                    sidecar.write_text(json.dumps(legacy), encoding="utf-8")
                    out = root / f"legacy-{level}.md"
                    flags = ("--out", out)
                    if level == "red":
                        blocked = cli("handoff.py", root, path, *flags)
                        self.assertEqual(2, blocked.returncode)
                        self.assertFalse(out.exists())
                        flags += ("--confirmed",)
                    handoff = cli("handoff.py", root, path, *flags)
                    self.assertEqual(0, handoff.returncode, handoff.stderr)
                    self.assertEqual(level, json.loads(handoff.stdout)["level"])
                    markdown = out.read_text(encoding="utf-8")
                    self.assertIn("session write log", markdown)
                    self.assertIn("文件覆盖：完整（观测范围内）", markdown)

    def test_default_handoff_never_overwrites_different_existing_content(self):
        with tempfile.TemporaryDirectory() as temporary:
            date = "2026-11-24"
            original = write_handoff(temporary, None, "first\n", date)
            alternate = write_handoff(temporary, None, "second\n", date)
            self.assertNotEqual(original, alternate)
            self.assertEqual("first\n", Path(original).read_text(encoding="utf-8"))
            self.assertEqual("second\n", Path(alternate).read_text(encoding="utf-8"))
            self.assertEqual(alternate, write_handoff(temporary, None, "second\n", date))
