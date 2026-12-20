"""First-report boundary, independent message provenance and automatic Git recovery."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import codex_hook
import guard
import session_state as sessions


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        if "CODEX_HOME" in os.environ:
            self.addCleanup(os.environ.__setitem__, "CODEX_HOME", os.environ["CODEX_HOME"])
        else:
            self.addCleanup(os.environ.pop, "CODEX_HOME")
        os.environ["CODEX_HOME"] = str(self.home)
        self.sid = str(uuid.uuid4())
        self.root = self.home / "chat"
        self.root.mkdir()
        self.store = self.home / "ledger"
        self.log = self.home / "sessions/2026/12/20" / f"rollout-2026-12-20T12-00-00-{self.sid}.jsonl"
        self.log.parent.mkdir(parents=True)
        self.log.touch()
        self.paths = [f"src/p{i}.py" for i in range(22)]
        self.report = {"sessionId": self.sid, "epoch": 1, "files": [{"path": p} for p in self.paths[:4]],
                       "fileListStatus": "partial", "nextStep": "inspect", "verify": ["git status"]}
        self.hook("SessionStart", source="startup")
        sessions.mutate(self.sid, self.root, lambda s: s.update(files=self.paths, shared=True), self.store)

    def hook(self, event, **data):
        codex_hook.handle(dict(session_id=self.sid, hook_event_name=event, cwd=str(self.root), **data), self.store)

    def compact(self):
        self.hook("SessionStart", source="compact", transcript_path=str(self.log))

    def emit(self, **payload):
        row = {"type": "response_item", "payload": payload, "metadata": {"client_authored": False}}
        with self.log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def message(self, names, *, source="collaboration", author="/root/review", recipient="/root",
                notice=False, sender=None):
        body = "private wording " + " ".join(f"`{p}:20–24`" for p in names)
        meta = {"content_item_metadata": [{"provenance": {"type": "tool", "namespace": source}}]}
        ref = ("msg_" if notice else "amsg_") + str(uuid.uuid4())
        if notice:
            meta["content_item_kinds"] = ["multi_agent.subagent_notification"]
            data = {"agent_path": sender or str(uuid.uuid4()), "status": {"completed": body}}
            body = "<subagent_notification>\n" + json.dumps(data) + "\n</subagent_notification>"
            attrs = {"type": "message", "role": "user"}
        else:
            attrs = {"type": "agent_message", "author": author, "recipient": recipient}
        self.emit(**attrs, id=ref, internal_chat_message_metadata_passthrough=meta,
                  content=[{"type": "input_text", "text": body}])
        return ref

    def save(self):
        run = subprocess.run([sys.executable, "-B", "-X", "utf8", guard.__file__, "--root", str(self.root),
                              "--session", self.sid, "--epoch", str(self.report["epoch"]), "--state-dir",
                              str(self.store), "--json", "--save-report"], input=json.dumps(self.report),
                             encoding="utf8", capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_automatic_delivery_then_git_without_manual_packet(self):
        self.message(self.paths[9:])
        self.compact()
        ref = self.message(self.paths[1:8])
        self.emit(type="custom_tool_call", input="guard.py --save-report")
        self.message(self.paths[10:])
        result = self.save()
        self.assertEqual(result["recovery"]["counts"], dict(unattributed=1, retained=0, delivered=7, reidentified=0, unverifiable=14))
        self.assertEqual({p["ref"] for p in result["recovery"]["files"] if p["layer"] == "delivered"}, {ref})
        self.assertEqual(guard.recall_counts(result)["filesMatched"], 4)
        first = dict(matched=4, retained=0, delivered=3, unattributed=1, activeRecall="unverified")
        self.assertEqual(result["recovery"]["firstReport"], first)
        reported = {p["path"]: p for p in result["recovery"]["files"] if p["reported"]}
        self.assertEqual(set(reported), set(self.paths[:4]))
        self.assertEqual(reported[self.paths[0]]["layer"], "unattributed")
        for path in self.paths[1:4]:
            self.assertEqual(reported[path]["ref"], ref)
        self.assertIn("首报匹配 4（保留 0、送达 3、来源未明 1）", guard.render(result))
        self.message(self.paths[9:])
        self.assertEqual(self.save()["recovery"], result["recovery"])
        self.hook("PostToolUse", tool_name="Bash", tool_use_id="read", tool_input={"command": "git diff --name-only"},
                  tool_response={"exit_code": 0, "output": "\n".join(self.paths)})
        state = sessions.load(self.sid, self.root, self.store)
        live = state["lastAssessment"]["result"]
        self.assertEqual(live["recovery"]["counts"], dict(unattributed=1, retained=0, delivered=7, reidentified=14, unverifiable=0))
        self.assertEqual(result["reportDigest"], live["reportDigest"])
        self.assertEqual(live["recovery"]["firstReport"], first)
        self.assertEqual(live["recovery"]["contentReads"], dict(
            verified=0, unverified=22, full=0, partial=0, cumulative=0, crossVersion=0, unknown=22,
            lastOperation=dict(status="unread", ref="read", files=22)))
        self.assertEqual({r["kind"] for r in live["recovery"]["files"] if r["layer"] == "reidentified"}, {"path"})
        self.assertIn("路径重新识别 14", guard.render(live))
        self.assertIn("部分读取 0，单次读全 0，同版分段读全 0，不可核验 22", sessions.display_status(state, state_dir=self.store))
        self.assertEqual(sessions.status(state, self.store)["lastAssessment"]["firstReport"], first)
        self.assertIn("主动回忆无法核验", sessions.display_status(state, state_dir=self.store))
        self.assertNotIn("private wording", json.dumps(state))

    def compact_record(self, *, thread=None, response="resp_check", extra=""):
        self.hook("PostModelRequest", kind="foreground_compaction", status="completed",
                  response_id="resp_check", thread_id=self.sid, transcript_path=str(self.log))
        payload = {
            "compaction_response_id": response,
            "retained_context": {"message_retention": {"thread_id": thread or self.sid},
                                 "assistant_messages": [{"text": "cached only `src/p10.py`"}]},
            "replacement_history": [
                {"type": "message", "role": "user", "content": [
                    {"type": "input_text", "text": "context only `src/p4.py` and `src/p5.py:75`"}]},
                {"type": "compaction", "encrypted_content": "`src/p11.py`"},
            ],
        }
        with self.log.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "compacted", "payload": payload}) + "\n")
            f.write(extra)
        self.compact()

    def test_compact_snapshot_and_post_compact_delivery_never_merge(self):
        self.compact_record()
        self.message(self.paths[5:8])
        result = self.save()
        rows = result["recovery"]["files"]
        self.assertEqual(result["recovery"]["counts"],
                         dict(unattributed=4, retained=2, delivered=2, reidentified=0, unverifiable=14))
        by_path = {r["path"]: r for r in rows}
        self.assertEqual([(by_path[p]["layer"], by_path[p]["kind"]) for p in self.paths[4:8]],
                         [("retained", "context")] * 2 + [("delivered", "delivery")] * 2)
        self.assertEqual(by_path[self.paths[4]]["ref"], "resp_check")
        state = sessions.load(self.sid, self.root, self.store)
        self.assertNotIn("context only", json.dumps(state))
        shown = sessions.display_status(state, state_dir=self.store)
        self.assertIn("已证实压缩保留 2", shown)
        self.assertIn("压缩后送达 2", shown)

    def test_wrong_thread_or_compaction_never_proves_retention(self):
        for epoch, args in enumerate([{"thread": str(uuid.uuid4())}, {"response": "resp_old"}], 1):
            self.report["epoch"] = epoch
            self.compact_record(**args)
            self.message(self.paths[4:8])
            self.assertEqual(self.save()["recovery"]["counts"],
                             dict(unattributed=4, retained=0, delivered=4, reidentified=0, unverifiable=14))

    def test_retention_needs_no_later_delivery(self):
        self.compact_record()
        self.assertEqual(self.save()["recovery"]["counts"],
                         dict(unattributed=4, retained=2, delivered=0, reidentified=0, unverifiable=16))

    def test_ambiguous_compaction_cannot_prove_retention(self):
        newer = json.dumps({"type": "compacted", "payload": {"compaction_response_id": "resp_next"}})
        for epoch, tail in enumerate([newer + "\n", newer[:20]], 1):
            self.report["epoch"] = epoch
            self.compact_record(extra=tail)
            self.assertEqual(self.save()["recovery"]["counts"]["retained"], 0)

    def test_new_response_closes_previous_window_before_session_start(self):
        self.compact_record()
        self.hook("PostModelRequest", kind="foreground_compaction", status="completed",
                  response_id="resp_new", thread_id=self.sid, transcript_path=str(self.log))
        self.message(self.paths[8:10])
        self.assertEqual(self.save()["recovery"]["counts"]["delivered"], 0)

    def test_unannounced_compaction_stops_peer_delivery(self):
        self.compact()
        self.message(self.paths[4:6])
        with self.log.open("a", encoding="utf8") as f:
            f.write(json.dumps({"type": "compacted", "payload": {}}) + "\n")
        self.message(self.paths[6:8])
        self.assertEqual(self.save()["recovery"]["counts"]["delivered"], 2)

    def test_oversized_delivery_does_not_erase_compact_evidence(self):
        self.compact_record()
        self.emit(type="message", role="assistant", text="x" * 524288)
        self.message(self.paths[8:10])
        self.assertEqual(self.save()["recovery"]["counts"],
                         dict(unattributed=4, retained=2, delivered=0, reidentified=0, unverifiable=16))

    def test_only_independent_host_delivery(self):
        self.compact()
        self.message(self.paths, author="/root")
        self.message(self.paths, recipient="/root/other")
        self.message(self.paths, source="other")
        self.message(self.paths, source="user", notice=True)
        self.message(self.paths, source="multi_agent_v1", notice=True, sender=self.sid)
        self.emit(type="message", role="assistant", content=[{"type": "output_text", "text": "`src/p10.py`"}])
        self.message(self.paths[4:6], source="multi_agent_v1", notice=True)
        self.assertEqual(self.save()["recovery"]["counts"]["delivered"], 2)

    def test_skip_nonpaths_without_swallowing_the_next_citation(self):
        self.compact()
        self.message(["D:/unrelated/a.py", "./src/p4.py", "note:wrong", "src/p5.py", "../src/p6.py"])
        self.emit(type="function_call", arguments="rg -- --save-report docs")
        self.message(["src/p7.py"])
        self.emit(type="function_call", arguments="guard.py --read-only --report -")
        self.message(["src/p8.py"])
        rows = self.save()["recovery"]["files"]
        self.assertEqual({r["path"] for r in rows if r["layer"] == "delivered"},
                         {"src/p4.py", "src/p5.py", "src/p7.py"})

    def test_unique_short_citation_requires_whole_tree_and_no_chat_collision(self):
        other = self.home / "other"
        other.mkdir()
        paths = ["code/one/init.py", "code/two/init.py", "code/ui.py", "code/same.py"]
        for path in paths:
            (other / path).parent.mkdir(parents=True, exist_ok=True)
            (other / path).touch()
        for args in [["init", "-q"], ["add", "code"], ["commit", "--no-gpg-sign", "-qm", "tree"]]:
            subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                            "-c", "core.hooksPath=nohooks", *args], cwd=other, check=True)
        (self.root / "same.py").touch()
        observed = [(other / p).as_posix() for p in paths if p != paths[1]]
        sessions.mutate(self.sid, self.root, lambda s: s.update(files=observed), self.store)
        self.compact()
        self.message(["init.py", "ui.py", "same.py", "unrelated.py"])
        rows = self.save()["recovery"]["files"]
        self.assertEqual([r["path"] for r in rows if r["layer"] == "delivered"], [(other / "code/ui.py").as_posix()])

    def test_wrong_file_and_oversized_window_skip_delivery(self):
        other = self.log.with_name(self.log.name.replace(self.sid, str(uuid.uuid4())))
        other.touch()
        self.hook("SessionStart", source="compact", transcript_path=str(other))
        self.message(self.paths)
        self.assertEqual(self.save()["recovery"]["counts"]["delivered"], 0)
        self.compact()
        self.report["epoch"] = 2
        self.emit(type="message", role="assistant", text="x" * 524288)
        self.message(self.paths)
        self.assertEqual(self.save()["recovery"]["counts"]["delivered"], 0)

    def test_new_window_task_and_unusable_log_fail_closed(self):
        self.compact()
        self.message(self.paths)
        self.compact()
        self.report["epoch"] = 2
        self.assertEqual(self.save()["recovery"]["counts"]["delivered"], 0)
        self.compact()
        self.report["epoch"] = 3
        self.message(self.paths)
        self.hook("UserPromptSubmit", prompt="guard check")
        self.assertEqual(self.save()["recovery"]["counts"]["delivered"], 0)
        self.compact()
        self.report["epoch"] = 4
        self.message(self.paths)
        self.hook("UserPromptSubmit", prompt="New task: isolated")
        sessions.mutate(self.sid, self.root, lambda s: s.update(files=self.paths), self.store)
        self.assertEqual(self.save()["recovery"]["counts"]["delivered"], 0)
        self.compact()
        self.report["epoch"] = 5
        self.log.replace(self.log.with_suffix(".old"))
        self.message(self.paths)
        self.assertEqual(self.save()["recovery"]["counts"]["delivered"], 0)
