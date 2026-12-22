"""Codex adapter regressions using disposable workspaces and the real Git CLI."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import codex_hook
import guard
import session_state as sessions


class CodexEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "中文 project with spaces"
        self.root.mkdir()
        self.store = Path(self.temp.name) / "state"
        self.git("init", "-q")
        self.git("config", "user.name", "Sentinel regression")
        self.git("config", "user.email", "sentinel@example.invalid")
        for i in range(12):
            (self.root / f"f{i}.txt").write_text("baseline\n", encoding="utf-8")
        (self.root / ".gitignore").write_text("ignored/\n", encoding="utf-8")
        self.commit()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True,
                              capture_output=True, text=True, encoding="utf-8").stdout

    def commit(self):
        self.git("add", ".")
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", "fixture")

    def event(self, name, **fields):
        payload = {"hook_event_name": name, "session_id": "session-a", "cwd": str(self.root), **fields}
        return codex_hook.handle(payload, self.store)

    def state(self):
        return sessions.load("session-a", str(self.root), self.store)

    def test_scope_dirty_reedit_new_files_commit_and_resume(self):
        for i in range(10):
            (self.root / f"f{i}.txt").write_text("preexisting\n")
        self.event("SessionStart", source="startup")
        (self.root / "f0.txt").write_text("edited again in this session\n")
        (self.root / "f11.txt").write_text("current session\n")
        (self.root / "new").mkdir()
        (self.root / "new" / "a.txt").write_text("new\n")
        self.event("PostToolUse", tool_name="Bash", tool_input={"command": "fixture"}, tool_response="ok")
        self.commit()
        self.event("SessionStart", source="compact")
        self.event("SessionStart", source="resume")
        actual = sessions.evidence("session-a", str(self.root), self.store)
        self.assertEqual(set(actual["actualFiles"]), {"f0.txt", "f11.txt", "new/a.txt"})
        self.assertTrue(actual["complete"])
        self.assertEqual(actual["epoch"], 1)

    def test_old_dirty_committed_without_edits_is_not_ours(self):
        (self.root / "f0.txt").write_text("older work\n")
        self.git("add", ".")
        self.event("SessionStart", source="startup")
        self.commit()
        self.event("PostToolUse", tool_name="Bash", tool_input={"command": "git commit"})
        self.assertEqual(self.state()["files"], [])

    def test_edit_and_commit_between_hooks_is_retained(self):
        self.event("SessionStart", source="startup")
        for i in range(12):
            (self.root / f"f{i}.txt").write_text("changed\n")
        self.commit()
        self.event("PostToolUse", tool_name="Bash", tool_input={"command": "fixture"})
        self.assertEqual(len(self.state()["files"]), 12)

    def test_late_install_does_not_claim_complete_session(self):
        self.event("SessionStart", source="compact")
        self.assertFalse(self.state()["complete"])
        self.assertIsNotNone(self.state()["pending"])

    def test_first_prompt_does_not_preempt_startup_baseline(self):
        self.assertEqual(self.event("UserPromptSubmit"), {})
        self.event("SessionStart", source="startup")
        self.assertTrue(self.state()["complete"])

    def test_assessment_cannot_clear_a_new_compaction(self):
        self.event("SessionStart", source="startup")
        old = sessions.evidence("session-a", str(self.root), self.store)
        self.event("SessionStart", source="compact")
        result = {"level": "green", **{key: old[key] for key in ("epoch", "recallRevision", "fileRevision")}}
        with self.assertRaisesRegex(ValueError, "evidence changed"):
            sessions.save_assessment("session-a", str(self.root), {}, result, old["revision"], self.store)
        self.assertIsNotNone(self.state()["pending"])

    def test_assessment_cannot_clear_pending_check_after_a_task_switch(self):
        self.event("SessionStart", source="startup")
        self.event("SessionStart", source="compact")
        old = sessions.evidence("session-a", self.root, self.store)
        (self.root / "f0.txt").write_text("changed during the check", encoding="utf-8")
        self.event("PostToolUse", tool_name="Bash")
        sessions.pin("session-a", self.root, "New task", "user", self.store, kind="objective", new_task=True)
        result = {"level": "green", **{key: old[key] for key in ("epoch", "recallRevision", "fileRevision")}}
        with self.assertRaisesRegex(ValueError, "evidence changed"):
            sessions.save_assessment("session-a", self.root, {}, result, old["revision"], self.store)
        self.assertIsNotNone(self.state()["pending"])

    def test_task_pins_are_current_and_old_task_is_archived(self):
        self.event("SessionStart", source="startup")

        def pin(text, kind="constraint"):
            sessions.pin("session-a", self.root, text, "user", self.store, kind=kind)

        sessions.pin("session-a", self.root, "Old task limit", "user", self.store)
        pin("Deployment requires approval", "critical")
        pin("Old task goal", "objective")
        pin("Refined old task goal", "objective")
        pin("Design", "progress")
        pin("Implement", "progress")
        pin("Use built-in Git", "decision")
        pin("Keep the public API", "decision")
        self.assertEqual([p["text"] for p in self.state()["pins"]],
                         ["Old task limit", "Deployment requires approval", "Refined old task goal", "Implement",
                          "Use built-in Git", "Keep the public API"])

        command = [sys.executable, "-B", sessions.__file__, "pin", "--session", "session-a",
                   "--root", str(self.root), "--state-dir", str(self.store), "--kind", "objective",
                   "--new-task", "--text", "New task", "--source", "user"]
        process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(process.returncode, 0, process.stderr)
        evidence = sessions.evidence("session-a", self.root, self.store)
        self.assertEqual([(p["kind"], p["text"]) for p in evidence["pins"]],
                         [("critical", "Deployment requires approval"), ("objective", "New task")])
        self.assertCountEqual([p["text"] for p in self.state()["archivedPins"]],
                              ["Old task limit", "Old task goal", "Refined old task goal", "Design", "Implement",
                               "Use built-in Git", "Keep the public API"])
        with self.assertRaisesRegex(ValueError, "objective"):
            sessions.pin("session-a", self.root, "Invalid switch", "user", self.store, new_task=True)

    def test_health_and_file_audit_expire_independently(self):
        self.event("SessionStart", source="startup")
        sessions.pin("session-a", self.root, "SECRET_TASK_OBJECTIVE", "user", self.store, kind="objective")
        result = {"level": "green", "counts": {"actualFiles": 0, "reportedFiles": 0, "missing": 0, "phantom": 0},
                  "pins": [], "missingPins": [],
                  "taskFacts": [{"kind": "objective", "text": "SECRET_TASK_OBJECTIVE", "source": "user"}],
                  "missingTaskFacts": [], "evidenceStatus": "complete", "fileListStatus": "matched"}

        def save():
            evidence = sessions.evidence("session-a", self.root, self.store)
            sessions.save_assessment("session-a", self.root, {}, result, evidence["revision"], self.store)

        def last():
            return sessions.status(self.state(), self.store)["lastAssessment"]

        save()
        self.assertTrue(last()["current"])
        self.assertTrue(last()["fileAuditCurrent"])
        sessions.pin("session-a", self.root, "Implementation", "tool result", self.store, kind="progress")
        self.assertFalse(last()["current"])
        self.assertTrue(last()["fileAuditCurrent"])
        save()
        (self.root / "f0.txt").write_text("changed after the check", encoding="utf-8")
        self.event("PostToolUse", tool_name="Bash")
        self.assertTrue(last()["current"])
        self.assertFalse(last()["fileAuditCurrent"])
        output = self.event("UserPromptSubmit", prompt="guard show")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("历史文件核对", output)
        self.assertIn("任务事实 1/1", output)
        self.assertNotIn("SECRET_TASK_OBJECTIVE", output)

    def test_assessment_survives_file_only_changes_during_the_check(self):
        self.event("SessionStart", source="startup")
        self.event("SessionStart", source="compact")
        sessions.pin("session-a", self.root, "Run the fixture check", "user", self.store, kind="objective")
        old = sessions.evidence("session-a", self.root, self.store)
        report = {"sessionId": "session-a", "epoch": old["epoch"], "verdict": "green",
                  "objective": "Run the fixture check", "nextStep": "Check Git status",
                  "verify": ["git status"], "files": []}
        result = guard.evaluate(str(self.root), report, old)
        self.assertEqual(result["level"], "green")
        self.assertEqual(result["fileListStatus"], "matched")

        (self.root / "f0.txt").write_text("changed during the check", encoding="utf-8")
        self.event("PostToolUse", tool_name="Bash")
        with self.assertRaisesRegex(ValueError, "evidence changed"):
            sessions.save_assessment("session-a", self.root, {}, {"level": "green"}, old["revision"], self.store)

        sessions.save_assessment("session-a", self.root, report, result, old["revision"], self.store)
        state = self.state()
        self.assertIsNone(state["pending"])
        last = sessions.status(state, self.store)["lastAssessment"]
        self.assertTrue(last["current"])
        self.assertFalse(last["fileAuditCurrent"])
        self.assertEqual(last["revision"], old["revision"])
        self.assertEqual(state["lastAssessment"]["fileRevision"], old["fileRevision"])
        self.assertEqual(state["lastAssessment"]["recallRevision"], old["recallRevision"])

    def test_repeated_compaction_defers_a_second_check_and_marks_old_verdict_stale(self):
        self.event("SessionStart", source="startup")
        self.event("UserPromptSubmit")
        self.event("SessionStart", source="compact")
        evidence = sessions.evidence("session-a", str(self.root), self.store)
        sessions.save_assessment("session-a", str(self.root), {}, {"level": "green"}, evidence["revision"], self.store)
        output = self.event("SessionStart", source="compact")
        self.assertNotIn("--report", output["hookSpecificOutput"]["additionalContext"])
        self.assertIn("stale", output["hookSpecificOutput"]["additionalContext"])
        self.assertTrue(self.state()["deferUntilPrompt"])
        self.assertNotEqual(self.state()["epoch"], self.state()["lastAssessment"]["epoch"])
        self.assertEqual(self.event("PostToolUse", tool_name="Bash"), {})
        output = self.event("UserPromptSubmit")
        self.assertIn("additionalContext", output["hookSpecificOutput"])
        self.assertFalse(self.state()["deferUntilPrompt"])

    def test_interrupted_check_is_reminded_on_the_next_user_message(self):
        self.event("SessionStart", source="startup")
        self.assertIn("--report", str(self.event("SessionStart", source="compact")))
        # The user interrupted before an assessment was saved.
        self.assertIsNotNone(self.state()["pending"])
        output = self.event("UserPromptSubmit")
        self.assertIn("--report", output["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.event("UserPromptSubmit"), {})
        self.assertEqual(self.event("PostToolUse", tool_name="Bash"), {})

    def test_compaction_before_a_check_finishes_does_not_request_two_checks_in_one_turn(self):
        self.event("SessionStart", source="startup")
        self.event("UserPromptSubmit")
        self.assertIn("--epoch 1", str(self.event("SessionStart", source="compact")))
        self.assertNotIn("--report", str(self.event("SessionStart", source="compact")))
        self.assertEqual(self.event("SessionStart", source="compact"), {})
        self.assertIn("--epoch 3", str(self.event("UserPromptSubmit")))
        self.assertIn("--epoch 3", str(self.event("UserPromptSubmit")))
        self.assertEqual(self.event("UserPromptSubmit"), {})

    def test_sessions_are_isolated_and_wrong_root_is_rejected(self):
        self.event("SessionStart", source="startup")
        sessions.pin("session-a", str(self.root), "禁止上传数据", "user fixture", self.store)
        self.event("SessionStart", source="startup", session_id="session-b")
        self.assertEqual(sessions.load("session-b", str(self.root), self.store)["pins"], [])
        with self.assertRaises(ValueError):
            sessions.evidence("session-a", str(self.root.parent), self.store)

    def test_child_context_cannot_change_root_epoch_or_token_usage(self):
        self.event("SessionStart", source="startup")
        self.assertEqual(self.event("SessionStart", source="compact", agent_id="child"), {})
        self.event("PostModelRequest", token_usage={"input_tokens": 999999}, agent_id="child")
        self.assertEqual(self.state()["epoch"], 0)
        self.assertIsNone(self.state()["tokenUsage"])

    def test_concurrent_workspaces_do_not_attribute_other_chat_git_writes(self):
        self.event("SessionStart", source="startup")
        self.event("SessionStart", source="startup", session_id="session-b")
        (self.root / "f0.txt").write_text("written by the other chat")
        self.event("PostToolUse", tool_name="Bash", session_id="session-b")
        self.event("PostToolUse", tool_name="Bash")
        self.assertFalse(self.state()["complete"])
        self.assertEqual(self.state()["files"], [])
        self.event("PostToolUse", tool_name="apply_patch", session_id="session-b",
                   tool_input={"command": "*** Update File: f0.txt"},
                   tool_response="Exit code: 0\nSuccess. Updated the following files:\nM f0.txt")
        self.assertEqual(sessions.load("session-b", str(self.root), self.store)["files"], ["f0.txt"])
        self.assertEqual(self.state()["files"], [])

    def test_completed_other_session_does_not_make_a_new_session_shared(self):
        self.event("SessionStart", source="startup")
        self.event("SessionEnd")
        self.event("SessionStart", source="startup", session_id="session-b")
        self.assertTrue(sessions.load("session-b", str(self.root), self.store)["complete"])

    def test_resume_excludes_writes_made_while_session_was_closed(self):
        self.event("SessionStart", source="startup")
        self.event("SessionEnd")
        self.event("SessionStart", source="startup", session_id="session-b")
        (self.root / "f0.txt").write_text("only session b changed this")
        self.commit()
        self.event("SessionEnd", session_id="session-b")
        self.event("SessionStart", source="resume")
        self.assertEqual(sessions.evidence("session-a", str(self.root), self.store)["actualFiles"], [])

    def test_shared_downgrade_discards_git_only_attribution(self):
        self.event("SessionStart", source="startup")
        (self.root / "f0.txt").write_text("observed through git only")
        self.event("PostToolUse", tool_name="Bash")
        self.assertEqual(self.state()["files"], ["f0.txt"])
        self.event("SessionStart", source="startup", session_id="session-b")
        self.assertEqual(self.state()["files"], [])
        self.assertFalse(self.state()["complete"])

    def test_different_subdirectories_of_one_worktree_are_shared(self):
        self.event("SessionStart", source="startup")
        child = self.root / "subdirectory"
        child.mkdir()
        self.event("SessionStart", source="startup", session_id="session-b", cwd=str(child))
        self.assertTrue(self.state()["shared"])
        self.assertTrue(sessions.load("session-b", str(child), self.store)["shared"])

    def test_recall_paths_are_separate_for_sessions_and_epochs(self):
        paths = {sessions.report_path(s, str(self.root), e) for s in ("session-a", "session-b") for e in (0, 1)}
        self.assertEqual(len(paths), 4)
        self.assertTrue(all(Path(p).is_absolute() for p in paths))

    def test_notification_does_not_supply_recall_answers(self):
        startup = self.event("SessionStart", source="startup")["hookSpecificOutput"]["additionalContext"]
        self.assertIn(f'--state-dir "{self.store.resolve()}" --best-effort', startup)
        self.assertIn("--kind", startup)
        self.assertIn("--new-task", startup)
        sessions.pin("session-a", str(self.root), "SECRET_RECALL_CONSTRAINT", "user fixture", self.store)
        sessions.pin("session-a", str(self.root), "SECRET_RECALL_OBJECTIVE", "user fixture", self.store, kind="objective")
        (self.root / "f0.txt").write_text("secret recalled line")
        self.event("PostToolUse", tool_name="Bash")
        output = self.event("SessionStart", source="compact")["hookSpecificOutput"]["additionalContext"]
        for answer in ("SECRET_RECALL_CONSTRAINT", "SECRET_RECALL_OBJECTIVE", "f0.txt", "secret recalled line"):
            self.assertNotIn(answer, output)
        self.assertIn("--session", output)
        self.assertIn(f'--state-dir "{self.store.resolve()}" --report - --save-report', output)
        self.assertIn("stdin", output)
        for field in ("objective", "inProgress", "decisions", "nextStep"):
            self.assertIn(f'"{field}"', output)
        self.assertIn("explicit confirmation", output)
        self.assertNotIn("create its parent", output)

    def test_failed_compaction_write_does_not_offer_a_check_for_the_previous_epoch(self):
        self.event("SessionStart", source="startup")
        self.event("SessionStart", source="compact")
        with patch.object(sessions, "mutate", side_effect=PermissionError("PRIVATE_STORE_PATH")):
            output = str(self.event("SessionStart", source="compact"))
            self.assertIn("unavailable", output)
            self.assertNotIn("--epoch", output)
            self.assertNotIn("PRIVATE_STORE_PATH", output)
            self.assertEqual(self.event("PostToolUse"), {})

    def test_native_patch_uses_real_shape_and_tool_cwd(self):
        self.event("SessionStart", source="startup")
        folder = self.root / "ignored"
        folder.mkdir()
        payload = {"tool_name": "apply_patch", "cwd": str(folder),
                   "tool_input": {"command": "*** Begin Patch\n*** Add File: native.txt\n+x\n*** End Patch"},
                   "tool_response": "Exit code: 0\nSuccess. Updated the following files:\nA native.txt", "tool_use_id": "patch-1"}
        self.event("PostToolUse", **payload)
        self.event("PostToolUse", **payload)
        self.assertEqual(self.state()["files"], ["ignored/native.txt"])
        self.assertEqual(self.state()["seenTools"], ["patch-1"])

    def test_failed_native_patch_is_not_evidence(self):
        self.event("SessionStart", source="startup")
        self.event("PostToolUse", tool_name="apply_patch",
                   tool_input={"command": "*** Add File: absent.txt"}, tool_response="Exit code: 1\nfailed")
        self.assertEqual(self.state()["files"], [])

    def test_ordinary_turns_and_token_drops_do_not_schedule_checks(self):
        self.event("SessionStart", source="startup")
        self.event("PostModelRequest", token_usage={"input_tokens": 40000})
        self.event("PostModelRequest", token_usage=None)
        self.assertIsNone(self.state()["pending"])
        self.event("PostModelRequest", token_usage={"input_tokens": 10000})
        for _ in range(5):
            self.assertEqual(self.event("UserPromptSubmit", prompt="继续"), {})
        self.assertEqual(self.event("PostToolUse", tool_name="Bash"), {})
        self.assertEqual(self.state()["tokenUsage"], {"input_tokens": 10000})
        self.assertIsNone(self.state()["pending"])
        self.assertEqual(self.state()["epoch"], 0)

    def test_token_drop_does_not_invalidate_an_assessment(self):
        self.event("SessionStart", source="startup")
        old = sessions.evidence("session-a", str(self.root), self.store)
        self.event("PostModelRequest", token_usage={"input_tokens": 40000})
        self.event("PostModelRequest", token_usage={"input_tokens": 10000})
        sessions.save_assessment("session-a", str(self.root), {}, {"level": "green"}, old["revision"], self.store)

    def test_upgrade_dismisses_only_the_legacy_token_alarm(self):
        self.event("SessionStart", source="startup")
        sessions.mutate("session-a", self.root, lambda state: state.update(
            pending="large observed input-token drop; check context continuity", deferUntilPrompt=True), self.store)
        summary = self.event("UserPromptSubmit", prompt="guard 状态")
        self.assertNotIn("--report", str(summary))
        self.assertIn("无待检", str(summary))
        self.assertEqual(self.event("UserPromptSubmit", prompt="继续"), {})
        self.assertIsNone(self.state()["pending"])
        self.assertFalse(self.state()["deferUntilPrompt"])

    def test_status_and_show_are_read_only_and_preserve_pending_compaction(self):
        self.event("SessionStart", source="startup")
        sessions.pin("session-a", str(self.root), "SECRET_RECALL_CONSTRAINT", "user fixture", self.store)
        self.event("SessionStart", source="compact")
        before = self.state()
        for command in ("guard", "/guard status", "guard 状态", "guard show", "$ctx-guard show"):
            with self.subTest(command=command):
                output = self.event("UserPromptSubmit", prompt=command)["hookSpecificOutput"]["additionalContext"]
                self.assertIn("压缩 1 次", output)
                self.assertIn("待自检", output)
                self.assertEqual("证据覆盖" in output, command.endswith("show"))
                self.assertNotIn("SECRET_RECALL_CONSTRAINT", output)
                self.assertNotIn("--report", output)
                self.assertEqual(before, self.state())
        # A pending first sample stays pending; do not spend another model
        # request or show reference material before the first report.
        self.assertEqual(self.event("UserPromptSubmit", prompt="继续开发"), {})
        self.assertEqual(self.state()["pending"], "context compacted")

    def test_manual_check_before_compaction_and_no_command_in_prose(self):
        self.event("SessionStart", source="startup")
        self.assertEqual(self.event("UserPromptSubmit", prompt="请修复 guard show 的显示"), {})
        self.assertIn("--report", str(self.event("UserPromptSubmit", prompt="guard check")))
        self.assertEqual(0, self.state()["epoch"])

    def test_first_status_never_creates_store(self):
        output = self.event("UserPromptSubmit", prompt="guard status")
        self.assertIn("尚未初始化", str(output))
        self.assertFalse(self.store.exists())

    def test_older_policy_verdict_is_historical(self):
        self.event("SessionStart", source="startup")
        sessions.mutate("session-a", self.root, lambda state: state.update(lastAssessment={
            "result": {"level": "yellow"}, "policyVersion": 3, "epoch": 0, "revision": 0, "at": 123,
        }), self.store)
        self.assertIn("历史", str(self.event("UserPromptSubmit", prompt="guard status")))
        sessions.save_assessment("session-a", self.root, {}, {"level": "green"}, state_dir=self.store)
        self.assertIn("当前", str(self.event("UserPromptSubmit", prompt="guard status")))

    def test_manual_recheck_preserves_assessed_report_at_same_revision(self):
        self.event("SessionStart", source="startup")
        state = self.state()
        original = Path(sessions.status(state, self.store)["reportPath"])
        original.parent.mkdir(parents=True)
        original.write_text("old recall", encoding="utf-8")
        self.assertEqual(original, Path(sessions.status(state, self.store)["reportPath"]))
        Path(str(original) + ".assessment.json").write_text("old verdict", encoding="utf-8")
        replacement = Path(sessions.status(state, self.store)["reportPath"])
        self.assertNotEqual(original, replacement)
        self.assertFalse(replacement.exists())
        self.assertEqual(original.read_text(encoding="utf-8"), "old recall")

    def test_show_separates_assessed_recall_from_file_coverage_without_disclosing_answers(self):
        self.event("SessionStart", source="startup")
        sessions.mutate("session-a", self.root, lambda state: state.update(complete=False), self.store)
        result = {"level": "green", "counts": {"actualFiles": 7, "reportedFiles": 28, "missing": 0, "phantom": 21},
                  "pins": [{"text": "SECRET_PIN"}], "missingPins": [], "actualFiles": ["SECRET_FILE"] * 7,
                  "evidenceStatus": "insufficient", "fileListStatus": "unverified"}
        sessions.save_assessment("session-a", self.root, {}, result, state_dir=self.store)
        for command in ("guard status", "guard show"):
            output = self.event("UserPromptSubmit", prompt=command)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("已核验项一致", output)
            self.assertIn("文件覆盖部分", output)
            self.assertNotIn("SECRET", output)
        self.assertIn("固定约束 1/1", output)
        self.assertIn("已记录文件 7/7", output)
        self.assertIn("完整文件清单暂不能验收", output)

    def test_saved_gray_is_distinct_from_never_checked(self):
        self.event("SessionStart", source="startup")
        self.assertIn("尚未评估", str(self.event("UserPromptSubmit", prompt="guard")))
        sessions.save_assessment("session-a", self.root, {}, {"level": "unassessed"}, state_dir=self.store)
        self.assertIn("⚪", str(self.event("UserPromptSubmit", prompt="guard show")))
        self.assertTrue(sessions.status(self.state())["lastAssessment"]["current"])

    def test_stdio_launcher_uses_local_state_without_model(self):
        env = dict(os.environ, CTX_GUARD_STATE_DIR=str(self.store), PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="cp936")
        payload = {"hook_event_name": "SessionStart", "session_id": "stdio", "cwd": str(self.root), "source": "startup"}
        process = subprocess.run([sys.executable, "-B", str(Path(codex_hook.__file__))],
                                 input=json.dumps(payload, ensure_ascii=False), capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout)["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertTrue(sessions.load("stdio", str(self.root), self.store)["complete"])

    def test_stdio_launcher_fails_open_with_invalid_state_store(self):
        bad_dir = self.store / "bad-dir"
        bad_dir.mkdir(parents=True)
        (bad_dir / "sessions.sqlite3").mkdir()
        bad_db = self.store / "bad-db"
        bad_db.mkdir()
        (bad_db / "sessions.sqlite3").write_text("PRIVATE_DATABASE_CONTENT", encoding="utf-8")
        for store in (bad_dir, bad_db):
            env = dict(os.environ, CTX_GUARD_STATE_DIR=str(store))
            for event, field in (("SessionStart", {"source": "startup"}),
                                 ("SessionStart", {"source": "compact"}),
                                 ("UserPromptSubmit", {"prompt": "guard show"}),
                                 ("UserPromptSubmit", {"prompt": "guard check"}),
                                 ("PostToolUse", {}),
                                 ("UserPromptSubmit", {"prompt": "继续"})):
                with self.subTest(store=store.name, event=event, field=field):
                    payload = {"hook_event_name": event, "session_id": "stdio", "cwd": str(self.root), **field}
                    result = subprocess.run([sys.executable, "-B", str(Path(codex_hook.__file__))],
                                            input=json.dumps(payload), capture_output=True, text=True,
                                            encoding="utf-8", env=env)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, "")
                    response = json.loads(result.stdout)
                    if event == "PostToolUse" or field.get("prompt") == "继续":
                        self.assertEqual(response, {})
                    else:
                        additional = response["hookSpecificOutput"]["additionalContext"]
                        self.assertIn("unavailable", additional)
                        self.assertNotIn("--epoch", additional)
                        self.assertNotIn(store.name, additional)

    def test_stdio_launcher_fails_open_with_locked_database(self):
        self.event("SessionStart", source="startup")
        with closing(sqlite3.connect(self.store / "sessions.sqlite3")) as db:
            db.execute("BEGIN EXCLUSIVE")
            env = dict(os.environ, CTX_GUARD_STATE_DIR=str(self.store))
            payload = {"hook_event_name": "SessionStart", "source": "compact", "session_id": "session-a",
                       "cwd": str(self.root)}
            result = subprocess.run([sys.executable, "-B", str(Path(codex_hook.__file__))],
                                    input=json.dumps(payload), capture_output=True, text=True,
                                    encoding="utf-8", env=env, timeout=4)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            additional = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("unavailable", additional)
            self.assertNotIn("--epoch", additional)


if __name__ == "__main__":
    unittest.main()
