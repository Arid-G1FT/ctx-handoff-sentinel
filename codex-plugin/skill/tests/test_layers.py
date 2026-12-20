"""Anonymized 22-path incident. Only the first four paths are in the recall."""
import copy
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import codex_hook
import guard
import handoff
import session_state as sessions


class LayerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = str(Path(tmp.name).resolve())
        self.store = Path(tmp.name) / "local"
        self.paths = [f"src/module_{n}.py" for n in range(22)]
        self.report = {"sessionId": "demo", "epoch": 1, "fileListStatus": "partial",
                       "files": [{"path": p} for p in self.paths[:4]],
                       "constraints": [{"text": "不得展示凭据。"}],
                       "nextStep": "复查", "verify": ["git status"]}
        self.evidence = {"sessionId": "demo", "epoch": 1, "revision": 7, "fileRevision": 3,
                         "recallRevision": 4, "pins": [{"text": "只读，不得展示凭据。"}],
                         "actualFiles": self.paths, "label": "partial", "complete": False}

    def evaluate(self):
        return guard.evaluate(self.root, self.report, self.evidence)

    def check(self, result, counts):
        self.assertEqual(result["recovery"]["counts"],
                         dict(zip(("unattributed", "retained", "delivered", "reidentified", "unverifiable"), counts)))
        self.assertEqual(len(result["recovery"]["files"]), 22)
        self.assertEqual(guard.recall_counts(result)["filesMatched"], 4)
        self.assertEqual(result["fileListStatus"], "unverified")

    def test_frozen_recall_context_then_reread(self):
        from recovery import reconcile
        first = self.evaluate()
        original = copy.deepcopy(first)
        self.check(first, [4, 0, 0, 0, 18])
        binding = {k: first[k] for k in ("sessionId", "epoch", "reportDigest", "evidenceRevision")}
        review = {"kind": "delivery", "ref": "review-17", "paths": self.paths[1:8]}
        context = {"kind": "context", "ref": "window-1", "paths": [],
                   "constraints": ["只读，不得展示凭据。"]}
        early = reconcile(first, dict(binding, events=[context, review]))
        self.check(early, [1, 0, 7, 0, 14])
        self.assertEqual(early["recovery"]["constraints"][0]["layer"], "retained")
        self.assertEqual(guard.recall_counts(early)["pinsMatched"], 0)
        self.assertEqual(early["level"], first["level"])
        git = {"kind": "read", "ref": "git-27", "paths": self.paths, "success": True}
        later = reconcile(early, dict(binding, events=[git, git]))
        self.check(later, [1, 0, 7, 14, 0])
        self.assertEqual(first, original)
        self.assertEqual(later["reportDigest"], original["reportDigest"])
        self.assertIn("主动回忆无法核验", guard.render(later))
        self.assertNotIn("主动回忆 4", guard.render(later))
        self.assertEqual(later["recovery"]["firstReport"], early["recovery"]["firstReport"])
        self.assertIn("路径重新识别 14", handoff.render(self.report, self.root, "now", later))
        self.assertEqual(later, reconcile(later, dict(binding, events=[git])))

    def test_retention_and_later_delivery_have_distinct_sources_in_either_order(self):
        import recovery
        first = self.evaluate()
        binding = {k: first[k] for k in recovery.BINDING}
        compact = {"kind": "context", "ref": "window-1", "paths": self.paths[3:6]}
        incoming = {"kind": "delivery", "ref": "peer-1", "paths": self.paths[4:8],
                    "constraints": [first["pins"][0]["text"]]}
        read = {"kind": "read", "ref": "git-1", "paths": self.paths[:10], "success": True}
        for order in ([read, incoming, compact], [compact, incoming, read]):
            result = first
            for event in order:
                result = recovery.reconcile(result, dict(binding, events=[event]))
            self.check(result, [3, 3, 2, 2, 12])
            self.assertEqual(result["recovery"]["firstReport"],
                             dict(matched=4, retained=1, delivered=0, unattributed=3, activeRecall="unverified"))
            self.assertEqual(result["recovery"]["files"][4]["ref"], "window-1")
            self.assertEqual(result["recovery"]["constraints"][0]["layer"], "delivered")
            self.assertIn("压缩后送达 2", guard.render(result))
            self.assertIn("已证实压缩保留 3", handoff.render(self.report, self.root, "now", result))
            self.assertEqual(result["level"], first["level"])

    def test_old_mixed_rows_are_split_on_read_without_rewriting_history(self):
        old = self.evaluate()
        for row in old["recovery"]["files"][:4]:
            row["layer"] = "recalled"
        rows = old["recovery"]["files"]
        rows[4].update(layer="retained", kind="delivery", ref="peer-1")
        rows[5].update(layer="retained", kind="context", ref="win-1")
        old["recovery"]["constraints"][0].update(layer="retained", kind="delivery", ref="peer-1")
        old["recovery"]["counts"] = dict(recalled=4, retained=2, reread=0, unverifiable=16)
        sidecar = Path(self.root) / "old.json"
        sidecar.write_text(json.dumps(old), encoding="utf8")
        raw = sidecar.read_bytes()
        result = guard.read_assessment(sidecar, self.root, self.report)
        self.check(result, [4, 0, 1, 0, 17])
        self.assertEqual(result["recovery"]["constraints"][0]["layer"], "delivered")
        self.assertIn("压缩后送达（delivery · peer-1）", handoff.render(self.report, self.root, "now", result))
        self.assertEqual(sidecar.read_bytes(), raw)

    def test_history_without_verifiable_source_or_compaction_is_not_promoted(self):
        import recovery
        old = self.evaluate()
        for row in old["recovery"]["files"][:4]:
            row["layer"] = "recalled"
        rows = old["recovery"]["files"]
        rows[4].update(layer="retained", kind="delivery")
        rows[5].update(layer="retained", ref="no-kind")
        rows[6].update(layer="retained", kind="context")
        old["recovery"]["counts"] = dict(recalled=4, retained=3, reread=0, unverifiable=15)
        self.assertNotIn("no-kind", handoff.render(self.report, self.root, "now", old))
        self.check(recovery.split_history(old), [4, 0, 0, 0, 18])
        old["epoch"] = 0
        rows[4]["ref"] = "peer-1"
        rows[6]["ref"] = "window-1"
        self.check(recovery.split_history(old), [4, 0, 0, 0, 18])

    def test_no_compaction_no_compact_layers(self):
        import recovery
        self.report["epoch"] = self.evidence["epoch"] = 0
        first = self.evaluate()
        binding = {k: first[k] for k in recovery.BINDING}
        events = [{"kind": kind, "ref": "ref", "paths": self.paths} for kind in ("context", "delivery")]
        self.check(recovery.reconcile(first, dict(binding, events=events)), [4, 0, 0, 0, 18])

    def test_013_first_report_without_source_is_not_proof_of_recall(self):
        import recovery
        old = self.evaluate()
        rows = old["recovery"]["files"]
        for row in rows:
            row["layer"] = "recalled" if row.pop("reported") else "unverifiable"
        rows[4].update(layer="retained", kind="context", ref="resp_verified")
        old["recovery"] = dict(files=rows, constraints=[],
                               counts=dict(recalled=4, retained=1, delivered=0, reread=0, unverifiable=17))
        frozen = copy.deepcopy(old)
        result = recovery.split_history(old)
        self.check(result, [4, 1, 0, 0, 17])
        self.assertEqual(result["recovery"]["firstReport"]["activeRecall"], "unverified")
        self.assertEqual(sum(row["reported"] for row in result["recovery"]["files"]), 4)
        self.assertEqual(old, frozen)
        self.assertEqual(result, recovery.split_history(result))

    def test_first_report_cannot_claim_independent_recall(self):
        import recovery
        self.report.update(activeRecall="verified", firstReport={"activeRecall": 4})
        self.report["constraints"] = [{"text": self.evidence["pins"][0]["text"]}]
        first = self.evaluate()
        self.assertEqual(first["recovery"]["firstReport"]["activeRecall"], "unverified")
        self.assertEqual(first["recovery"]["firstReport"]["unattributed"], 4)
        rule = first["recovery"]["constraints"][0]
        self.assertTrue(rule["reported"])
        self.assertEqual(rule["layer"], "unattributed")
        binding = {k: first[k] for k in recovery.BINDING}
        event = dict(kind="delivery", ref="peer", constraints=[first["pins"][0]["text"]])
        result = recovery.reconcile(first, dict(binding, events=[event]))
        self.assertTrue(result["recovery"]["constraints"][0]["reported"])
        self.assertEqual(result["recovery"]["constraints"][0]["layer"], "delivered")
        with self.assertRaises(ValueError):
            recovery.reconcile(first, dict(binding, events=[dict(event, kind="activeRecall")]))

    def test_wrong_scope_and_fabricated_layers_do_not_count(self):
        from recovery import reconcile
        self.report.update(retained=self.paths, reread=self.paths, recovery={"files": self.paths})
        result = self.evaluate()
        binding = {k: result[k] for k in ("sessionId", "epoch", "reportDigest", "evidenceRevision")}
        event = {"kind": "read", "ref": "test", "paths": self.paths, "success": True}
        for key, value in (("sessionId", "other"), ("epoch", 2), ("epoch", True),
                           ("reportDigest", "wrong"), ("evidenceRevision", 6)):
            with self.assertRaises(ValueError):
                reconcile(result, {**binding, key: value, "events": [event]})
        for bad in (dict(event, success=False), dict(event, success=1),
                    dict(event, paths=["module_5.py", "a/../src/module_5.py", "other/src/module_6.py"])):
            self.check(reconcile(result, dict(binding, events=[bad])), [4, 0, 0, 0, 18])
        for bad in (dict(event, ref=""), dict(event, kind="recalled")):
            with self.assertRaises(ValueError):
                reconcile(result, dict(binding, events=[bad]))

    def event(self, name, **args):
        return codex_hook.handle(dict(session_id="demo", cwd=self.root, hook_event_name=name, **args), self.store)

    def test_cli_receipts_are_separate_and_do_not_cross_task_or_epoch(self):
        self.event("SessionStart", source="startup")
        sessions.mutate("demo", self.root, lambda s: s.update(files=self.paths, shared=True), self.store)
        self.event("SessionStart", source="compact")

        def cli(data, *options, expected=0):
            p = subprocess.run([sys.executable, "-B", "-X", "utf8", guard.__file__, "--root", self.root,
                                "--session", "demo", "--epoch", "1", "--state-dir", self.store, "--json", *options],
                               input=json.dumps(data), capture_output=True, encoding="utf8")
            self.assertEqual(p.returncode, expected, p.stderr)
            return json.loads(p.stdout) if expected == 0 else p.stderr

        first = cli(self.report, "--save-report")
        path = first["storage"]["reportPath"]
        sidecar = Path(path + ".assessment.json")
        before = sidecar.read_bytes()
        packet = {k: first[k] for k in ("sessionId", "epoch", "reportDigest", "evidenceRevision")}
        packet["events"] = [{"kind": "delivery", "paths": self.paths[:8], "ref": "review-1"}]
        self.check(cli(packet, "--reconcile", "-", "--report", path), [0, 0, 8, 0, 14])
        self.check(sessions.load("demo", self.root, self.store)["lastAssessment"]["result"], [4, 0, 0, 0, 18])
        self.check(cli(packet, "--reconcile", "-"), [0, 0, 8, 0, 14])
        self.check(cli(self.report, "--save-report"), [0, 0, 8, 0, 14])
        backfill = dict(self.report, files=[{"path": p} for p in self.paths])
        self.assertIn("already", cli(backfill, "--save-report", expected=1))
        dest = Path(self.root) / "note.md"
        run = subprocess.run([sys.executable, "-B", handoff.__file__, "--report", path, "--root", self.root,
                              "--session", "demo", "--state-dir", self.store, "--out", dest, "--confirmed"],
                             capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        text = dest.read_text(encoding="utf-8")
        self.assertIn("压缩后送达 8", text)
        self.assertIn("主动回忆无法核验", text)
        line = next(line for line in text.splitlines() if self.paths[0] in line)
        self.assertIn("压缩后送达（delivery · review-1）", line)
        self.check(sessions.load("demo", self.root, self.store)["lastAssessment"]["result"], [0, 0, 8, 0, 14])
        self.assertEqual(sidecar.read_bytes(), before)
        self.event("UserPromptSubmit", prompt="新任务：检查界面", turn_id="next")
        cli(packet, "--reconcile", "-", expected=1)

    def test_filling_a_red_recall_cannot_replace_the_original(self):
        self.event("SessionStart", source="startup")
        sessions.pin("demo", self.root, "禁止上传", "user:1", self.store, kind="critical")
        self.event("SessionStart", source="compact")
        def save(data):
            ev = sessions.evidence("demo", self.root, self.store)
            verdict = guard.evaluate(self.root, data, ev)
            sessions.save_assessment("demo", self.root, data, verdict, ev["revision"], self.store)
            return verdict["level"]
        self.assertEqual(save(self.report), "red")
        filled = dict(self.report, constraints=[{"text": "禁止上传"}])
        with self.assertRaises(ValueError):
            save(filled)
        self.assertEqual(sessions.load("demo", self.root, self.store)["lastAssessment"]["result"]["level"], "red")
        self.event("UserPromptSubmit", prompt="guard check")
        self.assertEqual(save(filled), "green")

    def test_injected_previous_version_cannot_satisfy_active_prohibition(self):
        v1 = dict(text="Never publish", kind="critical", ruleId="approval", version=1)
        v2 = dict(v1, text="Never upload", version=2)
        report = dict(self.report, constraints=[v1])
        self.assertEqual(guard.evaluate(self.root, report, dict(self.evidence, pins=[v2]))["level"], "red")
        for old in (v1, dict(v1, version=2), dict(v2, kind="constraint")):
            with self.assertRaisesRegex(ValueError, "conflict"):
                guard.evaluate(self.root, report, dict(self.evidence, pins=[v2, old]))
        result = guard.evaluate(self.root, report, dict(self.evidence, pins=[v2, v2]))
        self.assertEqual(result["missingPins"], result["pins"])

    def test_phases_do_not_revoke_privacy_or_promote_an_old_version(self):
        state = sessions.initial_state("demo", self.root, "startup")
        sessions.add_pin(state, "只读访问相关文件和状态。", "user:1", rule_id="scope", version=1, phase="调研")
        sessions.add_pin(state, "不输出密钥或账号凭据。", "user:1", kind="critical", rule_id="privacy", version=1)
        sessions.add_pin(state, "需要本人批准时先确认。", "user:2", kind="critical")
        sessions.set_phase(state, "调研", "user:1", confirmed=True)
        report = dict(self.report, nextStep="修改文件", constraints=[
            {"text": "不输出密钥或账号凭据。"}, {"text": "另验界面。需要本人批准时先确认。"}])

        def evaluate(**diff):
            pins, scope = sessions.effective_pins(state)
            return guard.evaluate(self.root, {**report, **diff}, dict(self.evidence, pins=pins, constraintState=scope))
        self.assertEqual(evaluate(phase="实施")["level"], "red")
        sessions.set_phase(state, "实施", "user:2", confirmed=True)
        current = evaluate()
        self.assertEqual(current["level"], "green")
        self.assertEqual(guard.recall_counts(current)["pinsMatched"], 2)
        self.assertEqual(current["constraintState"]["inactive"][0]["ruleId"], "scope")
        self.assertEqual(evaluate(nextStep="输出密钥")["level"], "red")
        self.assertEqual(evaluate(phase="调研")["level"], "yellow")
        sessions.add_pin(state, "不输出密钥或账号凭据。", "user:3", kind="critical",
                         rule_id="privacy", version=2, replaces=1, confirmed=True)
        stale = dict(report["constraints"][0], ruleId="privacy", version=1)
        bad = evaluate(constraints=[stale, report["constraints"][1]])
        self.assertNotEqual(bad["level"], "green")
        self.assertEqual(guard.recall_counts(bad)["pinsMatched"], 1)
        self.assertEqual(evaluate(constraints=[dict(stale, version=2), report["constraints"][1]])["level"], "green")
        self.assertNotEqual(evaluate(constraints=[*report["constraints"], stale])["level"], "green")

    def git(self, root, *args):
        return subprocess.run(["git", "-c", "user.name=fixture", "-c", "user.email=test@example.invalid",
                               "-c", "core.hooksPath=disabled-hooks", *args],
                              cwd=root, check=True, capture_output=True, text=True).stdout

    def prepare_listing(self, outside=False):
        repo = Path(self.root)
        if outside:
            linked = tempfile.TemporaryDirectory()
            self.addCleanup(linked.cleanup)
            repo = Path(linked.name).resolve()
        (repo / "src").mkdir(parents=True)
        self.git(repo, "init", "-q")
        for path in self.paths:
            (repo / path).write_text("before\n")
        self.git(repo, "add", "src")
        self.git(repo, "commit", "--no-gpg-sign", "-qm", "baseline")
        for path in self.paths:
            (repo / path).write_text("after\n")
        if outside:
            self.git(repo, "commit", "--no-gpg-sign", "-qam", "change")
        files = [(repo / path).as_posix() for path in self.paths] if outside else self.paths
        self.event("SessionStart", source="startup")
        sessions.mutate("demo", self.root, lambda s: s.update(files=files, shared=True, complete=False), self.store)
        self.event("SessionStart", source="compact")
        first = guard.evaluate(self.root, self.report, sessions.evidence("demo", self.root, self.store))
        sessions.save_assessment("demo", self.root, self.report, first, first["evidenceRevision"], self.store)
        from recovery import BINDING, update
        packet = {k: first[k] for k in BINDING}
        packet["events"] = [{"kind": "delivery", "paths": files[1:8], "ref": "review"}]
        self.check(sessions.mutate("demo", self.root, lambda s: update(s, packet), self.store), [1, 0, 7, 0, 14])
        return repo

    def post_listing(self, cwd, command, output, ref="call_1", **extra):
        codex_hook.handle(dict(session_id="demo", cwd=str(cwd), hook_event_name="PostToolUse",
                               tool_name="Bash", tool_input={"command": command}, tool_response=output,
                               tool_use_id=ref, **extra), self.store)
        return sessions.load("demo", self.root, self.store)["lastAssessment"]["result"]

    def live_progress(self):
        state = sessions.load("demo", self.root, self.store)
        return sessions.status(state, self.store).get("liveContentReads", {})

    def live_segment(self, i, ref, **extra):
        selectors = [" -First 2", " | Select-Object -Skip 2 -First 2", " | Select-Object -Skip 4"]
        command = "Get-Content -LiteralPath 'probe.txt'" + selectors[i]
        output = "".join(f"private-{n}\r\n" for n in (range(2), range(2, 4), range(4, 13))[i])
        self.event("PostToolUse", tool_name="exec_command", tool_input={"cmd": command, "workdir": self.root},
                   tool_response=dict(exit_code=0, output=output), tool_use_id=ref, **extra)
        return self.live_progress()

    def live_file(self):
        self.event("SessionStart", source="startup")
        (Path(self.root) / "probe.txt").write_text("".join(f"private-{i}\n" for i in range(13)))
        self.event("PostToolUse", tool_name="Write", tool_input={"file_path": "probe.txt"},
                   tool_response="ok", tool_use_id="written")
        self.assertIn("probe.txt", sessions.load("demo", self.root, self.store)["files"])

    def test_live_three_reads_without_assessment_then_unrelated_revision(self):
        self.live_file()
        first = self.live_segment(0, "first")
        self.assertEqual(first.get("partial"), 1)
        self.assertEqual(first["lastOperation"]["coveredLines"], 2)
        self.live_segment(2, "first")  # Duplicate tool id cannot fill the gap.
        self.live_segment(2, "child", agent_id="worker")
        self.assertEqual(self.live_progress(), first)
        sessions.pin("demo", self.root, "advance", "user:1", self.store, kind="progress")
        middle = self.live_segment(1, "middle")
        self.assertEqual(middle["lastOperation"]["coveredLines"], 4)
        tail = self.live_segment(2, "tail")
        self.assertEqual((tail["full"], tail["cumulative"], tail["partial"], tail["unknown"]), (0, 1, 0, 0))
        self.assertEqual(tail["lastOperation"]["status"], "partial")
        self.assertEqual(tail["lastOperation"]["coveredLines"], 13)
        state = sessions.load("demo", self.root, self.store)
        self.assertIsNone(state["lastAssessment"])
        self.assertNotIn("private-", json.dumps(state))
        self.assertIn("同版分段读全 1", sessions.display_status(state, state_dir=self.store))

    def test_live_stale_legacy_assessment_no_recovery_or_backfill(self):
        self.live_file()
        def legacy(state):
            state.update(epoch=2, revision=70, lastAssessment=dict(epoch=2, revision=54, at=1, policyVersion=4,
                         result=dict(level="green", epoch=2, evidenceRevision=54, sessionId="demo")))
        sessions.mutate("demo", self.root, legacy, self.store)
        original = sessions.load("demo", self.root, self.store)["lastAssessment"]
        for i in (2, 0, 1):
            counts = self.live_segment(i, f"segment{i}")
        self.assertEqual(counts.get("cumulative"), 1)
        state = sessions.load("demo", self.root, self.store)
        self.assertEqual(state["lastAssessment"], original)
        self.assertEqual(state["revision"], 70)

    def test_live_progress_stops_at_write_compaction_resume_and_task_switch(self):
        self.live_file()
        self.live_segment(0, "before")
        self.live_segment(1, "middle")
        self.event("PostToolUse", tool_name="Write", tool_input={"file_path": "probe.txt"},
                   tool_response="ok", tool_use_id="rewrite")
        self.assertEqual(self.live_progress().get("pending"), 1)
        self.assertEqual(self.live_segment(2, "end")["lastOperation"]["coveredLines"], 9)
        self.event("SessionStart", source="compact")
        self.assertFalse(self.live_progress())
        self.assertEqual(self.live_segment(0, "post")["lastOperation"]["coveredLines"], 2)
        self.event("SessionEnd")
        self.event("SessionStart", source="resume")
        self.assertFalse(self.live_progress())
        self.assertEqual(self.live_segment(2, "resumed")["lastOperation"]["coveredLines"], 9)
        self.event("UserPromptSubmit", prompt="新任务：另一个任务", turn_id="next")
        self.assertFalse(self.live_progress())
        from unittest.mock import patch
        with patch("recovery.os.open", side_effect=AssertionError("cross-task read")):
            self.assertFalse(self.live_segment(0, "unlisted"))

    def test_live_compatible_assessment_can_expire_between_reads(self):
        repo = self.prepare_listing()
        path = self.paths[9]
        (repo / path).write_bytes(b"one\ntwo\n")
        initial = self.post_listing(repo, f"Get-Content {path} -First 1", "one\n", "first")
        self.assertEqual(initial["recovery"]["contentReads"]["partial"], 1)
        sessions.pin("demo", self.root, "advance", "user:1", self.store, kind="progress")
        after = self.post_listing(repo, f"Get-Content {path} -Tail 1", "two\n", "last")
        self.assertEqual(after, initial)
        self.assertEqual(self.live_progress().get("cumulative"), 1)
        self.assertEqual(self.live_progress()["unknown"], 21)

    def test_live_unassessed_scope_and_shared_shrink(self):
        from unittest.mock import patch
        self.live_file()
        self.live_segment(0, "first")
        with tempfile.TemporaryDirectory() as other:
            target = Path(other) / "outside.txt"
            target.write_text("private")
            sessions.mutate("demo", self.root, lambda s: s["files"].append(target.as_posix()), self.store)
            with patch("recovery.os.open", side_effect=AssertionError("external or candidate read")):
                for name in (target.as_posix(), "unlisted.txt"):
                    self.event("PostToolUse", tool_name="Bash", tool_input={"command": f"Get-Content '{name}'"},
                               tool_response="private\n", tool_use_id=Path(name).stem)
            self.assertEqual(self.live_progress()["lastOperation"]["ref"], "first")
        sessions.mutate("demo", self.root, lambda s: s.update(nativeFiles=[]), self.store)
        sessions.mutate("peer", self.root, lambda s: None, self.store)
        self.assertFalse(self.live_progress())

    def test_live_before_first_report_keeps_report_accounting_separate(self):
        self.live_file()
        self.event("SessionStart", source="compact")
        self.live_segment(0, "before")
        self.live_segment(1, "before2")
        data = sessions.evidence("demo", self.root, self.store)
        verdict = guard.evaluate(self.root, self.report, data)
        sessions.save_assessment("demo", self.root, self.report, verdict, data["revision"], self.store)
        self.assertEqual(self.live_segment(2, "later")["cumulative"], 1)
        last = sessions.load("demo", self.root, self.store)["lastAssessment"]["result"]
        self.assertEqual(last["recovery"]["contentReads"]["partial"], 1)
        self.assertEqual(last["recovery"]["contentReads"]["cumulative"], 0)

    def test_versioned_union_survives_repeats_gaps_and_many_receipts(self):
        repo = self.prepare_listing()
        path = self.paths[2]
        lines = [f"secret text {i}" for i in range(12)]
        (repo / path).write_bytes(("\r\n".join(lines)).encode("utf-8-sig"))
        src = f"Get-Content -LiteralPath {path}"

        def read(start, count, ref):
            cmd = f"{src} | Select-Object -Skip {start} -First {count}"
            return self.post_listing(repo, cmd, "\n".join(lines[start:start+count]) + "\n", ref)

        first = read(10, 2, "tail")
        for i in range(10):
            if i != 5:
                read(i, 1, f"slice{i}")
        gap = read(3, 2, "overlap")
        row = next(r for r in gap["recovery"]["files"] if r["path"] == path)
        self.assertEqual(row["readCoverage"]["coveredLines"], 11)
        self.assertEqual(row["contentStatus"], "partial")
        done = read(5, 1, "fill")
        self.assertEqual(done, read(5, 1, "fill"))
        row = next(r for r in done["recovery"]["files"] if r["path"] == path)
        self.assertEqual(row["contentStatus"], "cumulative")
        self.assertNotIn("contentRef", row)
        self.assertEqual(row["readCoverage"]["totalLines"], 12)
        counts = done["recovery"]["contentReads"]
        self.assertEqual((counts["full"], counts["cumulative"], counts["partial"], counts["unknown"]), (0, 1, 0, 21))
        self.assertEqual(counts["lastOperation"]["status"], "partial")
        self.assertEqual(done["recovery"]["firstReport"], first["recovery"]["firstReport"])
        self.assertEqual(done["reportDigest"], first["reportDigest"])
        self.assertEqual(row["layer"], "delivered")
        self.assertIn("同版分段读全 1", guard.render(done))
        self.assertIn("12/12", handoff.render(self.report, self.root, "now", done))
        state = sessions.load("demo", self.root, self.store)
        self.assertNotIn("secret text", json.dumps(state))
        self.assertIn("同版分段读全 1", sessions.display_status(state, state_dir=self.store))

    def test_versioned_cannot_bridge_an_unbound_version_or_silent_rewrite(self):
        from unittest.mock import patch
        repo = self.prepare_listing()
        path = self.paths[9]
        target = repo / path
        src = f"Get-Content {path}"
        original = b"first\nlast\n"
        target.write_bytes(original)
        self.post_listing(repo, src + " -First 1", "first\n", "one")
        target.write_bytes(b"x\n" + b"y" * 65535)
        with patch("recovery.os.open", side_effect=AssertionError("opened oversized file")):
            self.post_listing(repo, src + " -First 1", "x\n", "large")
        target.write_bytes(original)
        back = self.post_listing(repo, src + " -Tail 1", "last\n", "back")
        with self.subTest(boundary="unbound"):
            self.assertEqual(back["recovery"]["contentReads"]["partial"], 1)
            self.assertEqual(back["recovery"]["contentReads"]["cumulative"], 0)
        self.post_listing(repo, src + " -Raw", original.decode(), "full")
        target.write_bytes(b"replaced\n")
        with patch("recovery.os.open", side_effect=AssertionError("opened on write")):
            pending = self.post_listing(repo, f"Set-Content -LiteralPath '{path}' -Value 'replaced'", "", "write")
        self.assertEqual(pending["recovery"]["contentReads"]["full"], 0)
        self.assertEqual(pending["recovery"]["contentReads"]["pending"], 1)
        target.write_bytes(original)
        again = self.post_listing(repo, src + " -Tail 1", "last\n", "again")
        self.assertEqual(again["recovery"]["contentReads"]["partial"], 1)

    def test_versioned_unusable_success_retires_without_reopening(self):
        from unittest.mock import patch
        repo = self.prepare_listing()
        path = self.paths[9]
        target = repo / path
        src = f"Get-Content {path}"
        for i, bad in enumerate([dict(stdout="\ufffd\n"), dict(output="\0\n"), dict(stdout="Get-Content: x"),
                                 dict(output="partial", truncated=True), {}, dict(output="Set-Content: x")]):
            with self.subTest(case=i):
                target.write_bytes(b"one\ntwo\n")
                self.post_listing(repo, src, "one\ntwo\n", f"ok{i}")
                target.write_bytes(bad.get("stdout", bad.get("output", "changed")).encode())
                with patch("recovery.os.open", side_effect=AssertionError("unexpected file read")):
                    failed = self.post_listing(repo, src, dict(exit_code=1, **bad), f"fail{i}")
                    self.assertEqual(failed["recovery"]["contentReads"]["full"], 1)
                    seen = self.post_listing(repo, src, dict(exit_code=0, **bad), f"seen{i}")
                counts = seen["recovery"]["contentReads"]
                self.assertEqual((counts["full"], counts.get("pending")), (0, 1))
                target.write_bytes(b"one\ntwo\n")
                back = self.post_listing(repo, src + " -Tail 1", "two\n", f"tail{i}")
                self.assertEqual(back["recovery"]["contentReads"]["partial"], 1)

    def test_versioned_empty_read_and_bom_tail_boundary(self):
        import recovery
        from shell_writes import ReadRequest
        repo = self.prepare_listing()
        path = self.paths[9]
        target = repo / path
        target.write_bytes(b"\xef\xbb\xbfa\nb\n")
        with self.subTest(boundary="bom"):
            observed = recovery.verified_body(ReadRequest(target, "posix", -5), "\ufeffa\nb\n")
            self.assertEqual(observed[0], {})
        src = f"Get-Content {path}"
        self.post_listing(repo, src + " -Raw", "a\nb\n", "before")
        no_lines = self.post_listing(repo, src + " | Select-Object -Skip 5 -First 1", dict(exit_code=0, stdout=""), "past")
        self.assertEqual(no_lines["recovery"]["contentReads"]["lastOperation"]["status"], "unknown")
        self.assertEqual(no_lines["recovery"]["contentReads"]["full"], 1)
        target.write_bytes(b"")
        empty = self.post_listing(repo, src + " -Raw", dict(exit_code=0, stdout=""), "emptied")
        self.assertEqual(empty["recovery"]["contentReads"]["full"], 0)
        self.assertEqual(empty["recovery"]["contentReads"]["pending"], 1)

    def test_versioned_uncheckable_snapshot_and_plain_status(self):
        from unittest.mock import patch
        repo = self.prepare_listing()
        path = self.paths[9]
        target = repo / path
        target.write_bytes(b"a\nb\nc\n")
        src = f"Get-Content {path}"
        self.post_listing(repo, src + " -Tail 1", "c\n", "tail")
        state = sessions.load("demo", self.root, self.store)
        self.assertIn("本版已核 1/3 行", sessions.display_status(state, state_dir=self.store))
        self.post_listing(repo, src + " -Raw", "a\nb\nc\n", "old")
        target.write_bytes(b"z" * 65537)
        with patch("recovery.os.open", side_effect=AssertionError("opened oversized file")):
            result = self.post_listing(repo, src + " -Tail 1", "z\n", "oversized")
        counts = result["recovery"]["contentReads"]
        self.assertEqual((counts["full"], counts["pending"], counts["unknown"]), (0, 1, 22))

    def test_versioned_mixed_line_coordinates_cannot_fill_a_gap(self):
        import recovery
        row = {}
        recovery.record_snapshot(row, (dict(firstLine=1, lastLine=1), "version", 2), "lf")
        recovery.record_snapshot(row, (dict(firstLine=2, lastLine=3), "version", 3), "cr")
        self.assertEqual(row["readCoverage"]["coveredLines"], 2)
        self.assertEqual(recovery.read_status(row), "partial")
        self.assertFalse(row.get("crossVersion"))

    def test_versioned_restart_same_size_and_reverted_content(self):
        repo = self.prepare_listing()
        path = self.paths[9]
        target = repo / path
        first = b"alpha\nfixed\nomega\n"
        other = b"ALPHA\nfixed\nomega\n"
        target.write_bytes(first)
        stamp = target.stat().st_mtime_ns
        src = f"Get-Content {path}"
        self.post_listing(repo, src + " -First 1", "alpha\n", "a")
        target.write_bytes(other)
        os.utime(target, ns=(stamp, stamp))
        changed = self.post_listing(repo, src + " -Tail 2", "fixed\nomega\n", "b")
        self.assertEqual(changed["recovery"]["contentReads"]["crossVersion"], 1)
        self.assertEqual(changed["recovery"]["contentReads"]["cumulative"], 0)
        target.write_bytes(first)
        reverted = self.post_listing(repo, src + " -Tail 2", "fixed\nomega\n", "c")
        self.assertEqual(reverted["recovery"]["contentReads"]["partial"], 1)
        self.assertIn("跨版本读取 1", guard.render(reverted))
        done = self.post_listing(repo, src + " -First 1", "alpha\n", "d")
        self.assertEqual(done["recovery"]["contentReads"]["cumulative"], 1)
        full = self.post_listing(repo, src + " -Raw", first.decode(), "whole")
        self.assertEqual(full["recovery"]["contentReads"]["full"], 1)
        self.assertEqual(full["recovery"]["contentReads"]["cumulative"], 0)
        target.write_bytes(other)
        new = self.post_listing(repo, src + " -Tail 1", "omega\n", "new")
        stats = new["recovery"]["contentReads"]
        self.assertEqual((stats["full"], stats["cumulative"], stats["partial"], stats["crossVersion"]), (0, 0, 1, 1))
        row = next(r for r in new["recovery"]["files"] if r["path"] == path)
        self.assertNotIn("contentRef", row)
        self.assertEqual(row["previousRead"]["status"], "full")
        self.assertEqual(row["readCoverage"]["coveredLines"], 1)
        self.assertIn("跨版本", handoff.render(self.report, self.root, "now", new))

    def test_versioned_known_write_suspends_only_affected_file(self):
        repo = self.prepare_listing()
        for i in (2, 9):
            self.post_listing(repo, f"Get-Content {self.paths[i]} -Raw", "after\n", f"full{i}")
        path = self.paths[9]
        (repo / path).write_bytes(b"changed\nagain\n")
        self.event("PostToolUse", tool_name="Edit", tool_input=dict(file_path=path),
                   tool_response=dict(exit_code=0), tool_use_id="edit")
        state = sessions.load("demo", self.root, self.store)
        counts = sessions.status(state, self.store)["lastAssessment"]["contentReads"]
        self.assertEqual(counts["full"], 1)
        self.assertEqual(counts["unknown"], 21)
        read = self.post_listing(repo, f"Get-Content {path} -Tail 1", "again\n", "after")
        stats = read["recovery"]["contentReads"]
        self.assertEqual((stats["full"], stats["partial"], stats["crossVersion"]), (1, 1, 1))

    def test_versioned_unbound_legacy_ranges_never_complete_a_new_read(self):
        repo = self.prepare_listing()
        path = self.paths[9]
        (repo / path).write_bytes(b"alpha\nbeta\n")
        def legacy(state):
            old = state["lastAssessment"]["result"]["recovery"]
            row = next(r for r in old["files"] if r["path"] == path)
            row.update(partialRead=dict(ref="unbound", firstLine=1, lastLine=1), contentStatus="partial")
            old["contentReads"] = dict(verified=0, unverified=22, full=0, partial=1, unknown=21)
        sessions.mutate("demo", self.root, legacy, self.store)
        seen = self.post_listing(repo, f"Get-Content {path} -Tail 1", "beta\n", "live")
        stats = seen["recovery"]["contentReads"]
        self.assertEqual((stats["cumulative"], stats["partial"], stats["crossVersion"]), (0, 1, 0))
        row = next(r for r in seen["recovery"]["files"] if r["path"] == path)
        self.assertEqual(row["readCoverage"]["coveredLines"], 1)

    def test_ranges_observe_middle_tail_and_repeated_lines(self):
        repo = self.prepare_listing()
        path = self.paths[9]
        (repo / path).write_bytes(b"\xef\xbb\xbfstart\r\nsame\r\nmid\r\nsame\r\nlast")
        source = f"Get-Content -LiteralPath '{path}'"
        cases = [
            (source + " | Select-Object -Skip 1 -First 2", "same\r\nmid\r\n", 2, 3),
            (source + " -Tail 2", "same\nlast\n", 4, 5),
            (f"({source})[2..3]", "mid\nsame\n", 3, 4),
            (source + " | Select-Object -Last 1", "last\n", 5, 5),
            (f"({source})[-2..-1]", "same\nlast\n", 4, 5),
            (source + " | Select-Object -Index (1..2)", "same\nmid\n", 2, 3),
            (f"Get-Content -Tail 2 -LiteralPath {path} -Encoding utf8", "same\nlast\n", 4, 5),
            (f"Get-Content {path} | Select-Object -First 2 -Skip 1", "same\nmid\n", 2, 3),
            (source + " | Select-Object -Skip 3 -First 10", "same\nlast\n", 4, 5),
            (source + " | Select-Object -Skip 3", "same\nlast\n", 4, 5),
            (source + " | Select-Object -Skip 1 | Select-Object -First 1", "same\n", 2, 2),
            (source + " | Select-Object -Index 3", "same\n", 4, 4),
            (f"({source})[0]", "start\n", 1, 1),
            (f"({source})[1]", "same\n", 2, 2),
        ]
        observed = set()
        for i, (command, output, first, last) in enumerate(cases):
            with self.subTest(command=command):
                result = self.post_listing(repo, command, output, f"range{i}")
                op = result["recovery"]["contentReads"].get("lastOperation")
                observed.update(range(first, last + 1))
                self.assertEqual(op, dict(status="partial", ref=f"range{i}", files=1, firstLine=first,
                                          lastLine=last, totalLines=5, coveredLines=len(observed)))
                counts = result["recovery"]["contentReads"]
                self.assertEqual(counts["partial"], int(len(observed) < 5))
                self.assertEqual(counts["cumulative"], int(len(observed) == 5))
                self.assertIn(f"第 {first}–{last} 行", guard.render(result))
        state = sessions.load("demo", self.root, self.store)
        self.assertNotIn("same", json.dumps(state))
        self.assertIn("第 2–2 行", sessions.display_status(state, state_dir=self.store))
        self.assertIn("第 4–5 行", handoff.render(self.report, self.root, "now", result))
        self.assertIn("第 2–3 行", handoff.render(self.report, self.root, "now", result))
        self.check(result, [1, 0, 7, 1, 13])

    def test_ranges_exact_scope_and_no_forged_full(self):
        from unittest.mock import patch
        repo = self.prepare_listing()
        path = self.paths[2]
        (repo / path).write_bytes(b"one\r\ntwo\r\nthree\r\nfour\r\n")
        src = f"Get-Content -LiteralPath '{path}'"
        tail = src + " -Tail 2"
        with patch.object(sessions, "refresh", side_effect=AssertionError("scan")):
            for i, (cmd, out) in enumerate([
                (tail, "one\ntwo\n"), (tail, "four\n"), (tail, "three\nfour\n\n"),
                (tail, dict(stdout="three\nfour\n", exit_code=0, truncated=True)),
                (src + " | Select-Object -Skip 2 -First 1", "two\n"),
                (src + " | Select-Object -Skip 5 -First 1", "one\n"),
            ]):
                bad = self.post_listing(repo, cmd, out, f"bad{i}")
                self.assertEqual(bad["recovery"]["contentReads"]["unknown"], 22)
            self.post_listing(repo, src + " -First 2", "one\ntwo\n", "front")
            result = self.post_listing(repo, tail, "three\nfour\n", "back")
            self.assertEqual(result["recovery"]["contentReads"]["cumulative"], 1)
            self.assertEqual(result["recovery"]["contentReads"]["full"], 0)
            for i, suffix in enumerate([" -Tail 9", " -First 4", " | Select-Object -First 5", ""]):
                result = self.post_listing(repo, src + suffix, "one\ntwo\nthree\nfour\n", f"all{i}")
                reads = result["recovery"]["contentReads"]
                self.assertEqual(reads["lastOperation"]["status"], "full")
                self.assertEqual((reads["partial"], reads["full"]), (0, 1))
            after = self.post_listing(repo, tail, "three\nfour\n", "late")
            self.assertEqual(after["recovery"]["contentReads"]["full"], 1)
            self.assertEqual(after["recovery"]["contentReads"]["lastOperation"]["firstLine"], 3)
        self.check(after, [1, 0, 7, 0, 14])

    def test_ranges_reject_variable_sed_addresses(self):
        import shell_writes
        for expression in ('"2,$p"', '2,$p'):
            with self.subTest(expression=expression):
                self.assertIsNone(shell_writes._posix_read(f"sed -n {expression} test.txt"))
        self.assertEqual(shell_writes._posix_read("sed -n '2,$p' test.txt"), ("test.txt", "posix", 1, None))
        self.assertEqual(shell_writes._posix_read('sed -n "2,4p" test.txt'), ("test.txt", "posix", 1, 4))

    @unittest.skipIf(os.name == "nt", "POSIX line selectors")
    def test_ranges_posix_sed_and_tail(self):
        repo = self.prepare_listing()
        path = self.paths[2]
        (repo / path).write_bytes(b"a\nb\nc\nd")
        for i, (cmd, text, first, last) in enumerate([
            ("tail -n 2 --", "c\nd", 3, 4), ("tail -n +2", "b\nc\nd", 2, 4),
            ("sed -n '2,3p'", "b\nc\n", 2, 3), ("sed -n '2p'", "b\n", 2, 2),
        ]):
            result = self.post_listing(repo, f"{cmd} {path}", text, f"posix{i}")
            self.assertEqual(result["recovery"]["contentReads"]["lastOperation"],
                             dict(status="partial", ref=f"posix{i}", files=1, firstLine=first,
                                  lastLine=last, totalLines=4, coveredLines=2 if not i else 3))

    def test_ranges_scalar_and_encoding_and_denied_commands(self):
        from unittest.mock import patch
        import shell_writes
        repo = self.prepare_listing()
        path = self.paths[9]
        (repo / path).write_bytes(b"abc\r\n")
        src = f"Get-Content -LiteralPath '{path}'"
        single = self.post_listing(repo, f"({src})[0]", "a\n", "char")
        self.assertEqual(single["recovery"]["contentReads"]["unknown"], 22)
        indexed = self.post_listing(repo, f"@({src})[0]", "abc\n", "array")
        self.assertEqual(indexed["recovery"]["contentReads"]["full"], 1)
        for cmd in [src + " -Tail 0", src + " -Tail -2", src + " -Tail 1; echo ok",
                    src + " -Tail 1 -TotalCount 2", src + " -Raw | Select-Object -Last 1",
                    src + " | Select-Object -Skip $n -First 1", src + " | Select-Object -Index (2..0)",
                    f"({src})[3..1]", f"({src})[-1..1]", f"({src} -Raw)[1..2]",
                    src + " | Select-Object -First 1 > other", src + " -Tail 1 -Wait",
                    "Get-Content -Path '*.txt' -Tail 2", "Get-Content -Tail 2 -LiteralPath ../other"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(shell_writes.read_request(dict(cmd=cmd), str(repo)))
        with patch("recovery.os.open", side_effect=AssertionError("unexpected read")):
            self.post_listing(repo, "Get-Content -LiteralPath outside -Tail 2", "abc\n", "outside")
            self.post_listing(repo, src + " -Tail 1", "abc\n", "child", agent_id="other")
            self.post_listing(repo, src + " -Tail 1", dict(exit_code=1, stdout="abc\n"), "failed")
        for i, cmd in enumerate([src + " -Encoding utf8 -Tail 2",
                                 f"Get-Content -Encoding utf8 -LiteralPath {path} -Tail 2"]):
            latest = self.post_listing(repo, cmd, "abc\n", f"enc{i}")
            self.assertEqual(latest["recovery"]["contentReads"]["lastOperation"]["ref"], f"enc{i}")

    def test_ranges_history_bounded_and_no_join_across_edits(self):
        import recovery
        row = {}
        for i in range(1, 15):
            recovery.record_part(row, dict(ref=f"r{i}", firstLine=i, lastLine=5 if i == 1 else i))
        self.assertEqual(row["partialRead"], dict(ref="r1", firstLine=1, lastLine=5))
        self.assertEqual(len(row["otherReads"]), 7)
        self.assertEqual(row["otherReads"][-1]["lastLine"], 14)
        repo = self.prepare_listing()
        path = self.paths[9]
        src = f"Get-Content {path}"
        (repo / path).write_bytes(b"a\nb\n")
        self.post_listing(repo, src + " -Tail 1", "b\n", "old")
        (repo / path).write_bytes(b"c\nd\n")
        new = self.post_listing(repo, src + " -First 1", "c\n", "new")
        self.assertEqual(new["recovery"]["contentReads"]["partial"], 1)
        self.assertEqual(new["recovery"]["contentReads"]["full"], 0)
        stale = self.post_listing(repo, src + " -Tail 1", "b\n", "stale")
        self.assertEqual(stale["recovery"]["contentReads"]["lastOperation"]["status"], "unknown")

    def test_read_scope_git_then_first_line_then_full(self):
        repo = self.prepare_listing()
        path = self.paths[9]
        (repo / path).write_bytes(b"first private line\r\nsecond private line\n")
        names = self.git(repo, "diff", "--name-only")
        git = self.post_listing(repo, "git diff --name-only", names, "names")
        self.check(git, [1, 0, 7, 14, 0])
        cmd = f"Get-Content -LiteralPath '{path}' -TotalCount 1"

        def check(result, status, ref, partial, full, count=1):
            layer = result["recovery"]
            reads = layer["contentReads"]
            span = dict(firstLine=1, lastLine=1, coveredLines=2 if full else 1, totalLines=2) if status == "partial" else {}
            self.assertEqual(reads["lastOperation"], dict(status=status, ref=ref, files=count, **span))
            self.assertEqual((reads["partial"], reads["full"], reads["unknown"]),
                             (partial, full, 22 - partial - full))
            self.assertEqual(layer["firstReport"], git["recovery"]["firstReport"])
            self.assertEqual(result["reportDigest"], git["reportDigest"])
            self.assertEqual(layer["counts"], git["recovery"]["counts"])
            return next(r for r in layer["files"] if r["path"] == path)

        self.assertEqual(check(git, "unread", "git-check:names", 0, 0, 22)["contentStatus"], "unknown")
        self.assertIn("仅列名，未读正文 22", guard.render(git))
        first = self.post_listing(repo, cmd, "first private line\r\n", "one")
        row = check(first, "partial", "one", 1, 0)
        self.assertEqual(row["contentStatus"], "partial")
        self.assertEqual(row["partialRead"], dict(ref="one", firstLine=1, lastLine=1))
        self.assertNotIn("contentRef", row)
        self.assertIn("部分读取 1，单次读全 0，同版分段读全 0，不可核验 21", guard.render(first))
        self.assertIn("部分读取 第 1–1 行 · one", handoff.render(self.report, self.root, "now", first))
        check(self.post_listing(repo, cmd, "first private line\n", "again"), "partial", "again", 1, 0)
        raw = f"Get-Content -Raw -LiteralPath '{path}'"
        check(self.post_listing(repo, raw, "first private line\n", "short"), "unknown", "short", 1, 0)
        full = self.post_listing(repo, raw, "first private line\nsecond private line\n", "all")
        row = check(full, "full", "all", 0, 1)
        self.assertEqual(row["contentRef"], "all")
        self.assertNotIn("partialRead", row)
        check(self.post_listing(repo, cmd, "first private line\n", "later"), "partial", "later", 0, 1)
        last = self.post_listing(repo, "git diff --name-only", names, "more")
        self.assertEqual(check(last, "unread", "git-check:more", 0, 1, 22)["contentStatus"], "full")
        self.assertNotIn("private line", json.dumps(sessions.load("demo", self.root, self.store)))

    def test_read_scope_one_bounded_snapshot_without_refresh_or_credit_for_unreturned_lines(self):
        from unittest.mock import patch
        repo = self.prepare_listing()
        path = self.paths[2]
        prefix = b"\xef\xbb\xbfalpha\r\nbeta\n"
        (repo / path).write_bytes(prefix + b"untouched\n")
        cmd = f"Get-Content -TotalCount 2 -LiteralPath '{path}' -Encoding utf8"
        original = os.fdopen
        offsets = []

        def track(*args, **kwargs):
            stream = original(*args, **kwargs)
            self.assertFalse(hasattr(stream, "peek"))
            old_close = stream.close

            def close():
                if not stream.closed:
                    offsets.append(stream.tell())
                old_close()
            stream.close = close
            return stream

        with patch.object(sessions, "refresh", side_effect=AssertionError("unrelated scan")), \
                patch("recovery.os.fdopen", side_effect=track):
            result = self.post_listing(repo, cmd, dict(exit_code=0, stdout="alpha\nbeta\n"), "two")
            self.post_listing(repo, cmd, dict(exit_code=0, stdout="alpha\n", truncated=True), "bad")
            for prefix_mode, ref in (("", "index"), ("@", "array")):
                index = f"{prefix_mode}(Get-Content -LiteralPath '{path}')[0..1]"
                selected = self.post_listing(repo, index, "alpha\nbeta\n", ref)
                self.assertEqual(selected["recovery"]["contentReads"]["lastOperation"]["ref"], ref)
        # The same permitted snapshot supplies the fingerprint, but only the returned lines count.
        self.assertEqual(offsets, [len(prefix + b"untouched\n")] * 3)
        row = next(r for r in result["recovery"]["files"] if r["path"] == path)
        self.assertEqual(row["partialRead"]["lastLine"], 2)
        self.assertEqual(row["readCoverage"]["coveredLines"], 2)
        self.assertEqual(row["readCoverage"]["totalLines"], 3)
        self.assertEqual(row["layer"], "delivered")

    def test_read_scope_rejects_ambiguous_and_incomplete_output(self):
        repo = self.prepare_listing()
        path = self.paths[9]
        cmd = f"Get-Content -LiteralPath {path} -TotalCount 1"
        (repo / path).write_bytes(b"alpha\nbeta\n")
        for i, response in enumerate(["alpha\nbeta\n", "alp", "alpha\n\n", " alpha\n", "",
                                      dict(exit_code=1, output="alpha\n"),
                                      dict(exit_code=0, truncated=True, output="alpha\n"),
                                      dict(exit_code=0, partial=True, output="alpha\n")]):
            result = self.post_listing(repo, cmd, response, f"invalid{i}")
            self.assertEqual(result["recovery"]["contentReads"]["unknown"], 22)
        child = self.post_listing(repo, cmd, "alpha\n", "child", agent_id="child")
        self.assertEqual(child["recovery"]["contentReads"]["unknown"], 22)
        (repo / path).write_bytes(b"alpha")
        result = self.post_listing(repo, cmd, "alpha\n", "eof")
        self.assertEqual(result["recovery"]["contentReads"]["full"], 1)

    def test_content_requires_whole_file_output_and_preserves_first_report(self):
        repo = self.prepare_listing()
        out = self.git(repo, "diff", "--name-only")
        first = self.post_listing(repo, "git diff --name-only", out)
        for i in (0, 2, 9):
            path = self.paths[i]
            (repo / path).write_bytes(b"private body\nsecond line\n")
            cmd = f"Get-Content -Raw -LiteralPath '{path}'"
            result = self.post_listing(repo, cmd, "private body\r\nsecond line\r\n\r\n", f"read{i}")
            row = next(r for r in result["recovery"]["files"] if r["path"] == path)
            self.assertEqual(row["contentRef"], f"read{i}")
        self.check(result, [1, 0, 7, 14, 0])
        self.assertEqual(result["recovery"]["firstReport"], first["recovery"]["firstReport"])
        self.assertEqual(result["recovery"]["contentReads"], dict(
            verified=3, unverified=19, full=3, partial=0, cumulative=0, crossVersion=0, unknown=19,
            lastOperation=dict(status="full", ref="read9", files=1)))
        self.assertEqual(result["reportDigest"], first["reportDigest"])
        self.assertEqual(result["level"], first["level"])
        self.assertIn("部分读取 0，单次读全 3，同版分段读全 0，不可核验 19", guard.render(result))
        self.assertIn("正文回执 read2", handoff.render(self.report, self.root, "now", result))
        self.assertNotIn("private body", json.dumps(sessions.load("demo", self.root, self.store)))

    def test_partial_output_and_candidate_reads_cannot_attest_content(self):
        repo = self.prepare_listing()
        cmd = f"Get-Content -LiteralPath '{self.paths[9]}' -Raw"
        (repo / self.paths[9]).write_bytes(b"private body\nsecond line\n")
        full = "private body\nsecond line\n"
        for i, response in enumerate(["", "private body\n", full + "warning", self.paths[9],
                                      dict(exit_code=0, output=full, truncated=True),
                                      dict(exit_code=0, output=full, session_id=41),
                                      dict(exit_code=0, output=full, timed_out=True), dict(exit_code=1, output=full),
                                      dict(exit_code=0, output=full, stderr="oops")]):
            result = self.post_listing(repo, cmd, response, f"partial{i}")
            self.assertEqual(result["recovery"]["contentReads"]["verified"], 0)
        for i, invalid in enumerate([cmd + " | Select-Object -First 1", cmd + "; echo ok", "echo private",
                                     cmd.replace("-Raw", "-TotalCount 1"), cmd.replace("src/", "../src/")]):
            result = self.post_listing(repo, invalid, full, f"invalid{i}")
            self.assertEqual(result["recovery"]["contentReads"]["verified"], 0)
        child = self.post_listing(repo, cmd, full, "child", agent_id="worker")
        self.assertEqual(child["recovery"]["contentReads"]["verified"], 0)
        verified = self.post_listing(repo, cmd, dict(exit_code=0, output=full), "complete")
        self.assertEqual(verified["recovery"]["contentReads"]["verified"], 1)
        self.check(verified, [1, 0, 7, 1, 13])
        self.event("SessionStart", source="compact")
        late = self.post_listing(repo, cmd.replace(self.paths[9], self.paths[10]), "after\n", "late")
        self.assertEqual(late["recovery"], verified["recovery"])

    @unittest.skipIf(os.name == "nt", "POSIX cat")
    def test_posix_text_and_symlink_boundary(self):
        repo = self.prepare_listing()
        path = repo / self.paths[9]
        other = repo / "other.txt"
        other.write_bytes(b"not authorized\n")
        path.unlink()
        path.symlink_to(other)
        denied = self.post_listing(repo, f"cat -- {self.paths[9]}", "not authorized\n", "link")
        self.assertEqual(denied["recovery"]["contentReads"]["verified"], 0)
        path.unlink()
        path.write_bytes(b"local\nmore\n")
        first = self.post_listing(repo, f"head -n 1 -- {self.paths[9]}", "local\n", "head")
        self.assertEqual(first["recovery"]["contentReads"]["partial"], 1)
        path.write_bytes(b"\xef\xbb\xbflocal\n")
        ok = self.post_listing(repo, f"cat -- {self.paths[9]}", "\ufefflocal\n", "literal")
        self.assertEqual(ok["recovery"]["contentReads"]["verified"], 1)

    def test_do_not_open_unlisted_linked_or_oversized_files(self):
        from unittest.mock import patch
        repo = self.prepare_listing()
        linked = repo / self.paths[10]
        linked.unlink()
        os.link(repo / self.paths[9], linked)
        (repo / self.paths[11]).write_bytes(b"x" * 65537)
        (repo / "other.txt").write_text("after\n")
        for i, path in enumerate(("other.txt", self.paths[10], self.paths[11])):
            with patch("recovery.os.open", side_effect=AssertionError("unexpected file read")):
                result = self.post_listing(repo, f"Get-Content -Raw -LiteralPath {path}", "after\n", f"bad{i}")
            self.assertEqual(result["recovery"]["contentReads"]["verified"], 0)

    def test_imported_report_cannot_expand_live_read_scope(self):
        from unittest.mock import patch
        self.event("SessionStart", source="startup")
        sessions.mutate("demo", self.root, lambda s: s.update(shared=True, files=[]), self.store)
        self.event("SessionStart", source="compact")
        (Path(self.root) / "outside.txt").write_bytes(b"private\n")
        manifest = Path(self.root) / "paths.txt"
        manifest.write_text("outside.txt\n")
        result = subprocess.run([sys.executable, "-B", guard.__file__, "--session", "demo", "--epoch", "1",
                                 "--root", self.root, "--state-dir", self.store, "--report", "-", "--save-report",
                                 "--session-files", manifest, "--json"], input=json.dumps(self.report),
                                text=True, capture_output=True)
        self.assertIn(result.returncode, (0, 2), result.stderr)
        self.assertEqual(json.loads(result.stdout)["actualFiles"], ["outside.txt"])
        self.assertEqual(sessions.load("demo", self.root, self.store)["files"], [])
        with patch("recovery.os.open", side_effect=AssertionError("opened an imported path")):
            current = self.post_listing(self.root, "Get-Content -Raw -LiteralPath outside.txt", "private\n")
        self.assertEqual(current["recovery"]["contentReads"]["verified"], 0)

    def test_content_boundaries_including_closed_session(self):
        from unittest.mock import patch
        repo = self.prepare_listing()
        cmd = f"Get-Content -Raw -LiteralPath {self.paths[9]}"
        incomplete = [dict(output="after\n", exit_code=0, partial=True),
                      dict(output="after\n", exit_code=0, completed=False),
                      dict(output="after\n", exit_code=0, status="running"),
                      "Process exited with code 0\nWarning: truncated output\nOutput:\nafter\n"]
        for i, receipt in enumerate(incomplete):
            with patch("recovery.os.open", side_effect=AssertionError("unexpected partial read")):
                self.post_listing(repo, cmd, receipt, f"partial{i}")
        (repo / self.paths[9]).write_bytes(b"\xef\xbb\xbfafter\n")
        result = self.post_listing(repo, cmd, "\ufeffafter\n", "bom")
        self.assertEqual(result["recovery"]["contentReads"]["verified"], 1)
        self.event("SessionEnd")
        with patch("recovery.os.open", side_effect=AssertionError("read after session ended")):
            self.post_listing(repo, cmd, "after\n", "closed")

    def test_projected_legacy_report_keeps_unknown_overlap(self):
        import recovery
        old = self.evaluate()
        layers = old["recovery"]
        del layers["contentReads"]
        layers["counts"]["reread"] = layers["counts"].pop("reidentified")
        layers["firstReport"] = dict(matched=4, activeRecall="unverified", legacy=True)
        result = recovery.split_history(old)
        self.assertEqual(result["recovery"]["firstReport"], layers["firstReport"])

    def test_full_read_before_listing_and_legacy_path_only_receipts(self):
        import recovery
        repo = self.prepare_listing()
        cmd = f"Get-Content -Raw -LiteralPath {self.paths[9]}"
        read = self.post_listing(repo, cmd, "after\n", "before")
        self.check(read, [1, 0, 7, 1, 13])
        out = self.git(repo, "diff", "--name-only")
        live = self.post_listing(repo, "git diff --name-only", out)
        self.check(live, [1, 0, 7, 14, 0])
        self.assertEqual(live["recovery"]["contentReads"]["verified"], 1)
        old = copy.deepcopy(live)
        layers = old["recovery"]
        layers["contentReads"] = dict(verified=1, unverified=21)
        for row in layers["files"]:
            row.pop("contentStatus", None)
            row.pop("readCoverage", None)
        frozen = copy.deepcopy(old)
        self.assertEqual(recovery.split_history(old)["recovery"]["contentReads"],
                         dict(verified=0, unverified=22, full=0, partial=0, cumulative=0, crossVersion=0,
                              unknown=22, legacyFull=1))
        self.assertIn("无版本历史回执", recovery.summary(old))
        self.assertEqual(old, frozen)
        del layers["contentReads"]
        layers["counts"]["reread"] = layers["counts"].pop("reidentified")
        for row in layers["files"]:
            row.pop("contentRef", None)
            if row["layer"] == "reidentified":
                row.update(layer="reread", kind="read")
        frozen = copy.deepcopy(old)
        projected = recovery.split_history(old)
        self.check(projected, [1, 0, 7, 14, 0])
        self.assertEqual(projected["recovery"]["contentReads"], dict(
            verified=0, unverified=22, full=0, partial=0, cumulative=0, crossVersion=0, unknown=22))
        self.assertEqual(old, frozen)
        packet = {k: old[k] for k in recovery.BINDING}
        packet["events"] = [dict(kind="read", ref="fake", paths=self.paths, success=True, contentRef="fake")]
        self.assertEqual(recovery.reconcile(old, packet)["recovery"]["contentReads"]["verified"], 0)
        packet["events"][0]["kind"] = "content"
        with self.assertRaises(ValueError):
            recovery.reconcile(live, packet)

    def test_incomplete_listing_cannot_attest_path_or_operation(self):
        repo = self.prepare_listing()
        # A truncated .bak path can be indistinguishable from a shorter ledger name.
        prefix = self.paths[9]
        receipts = [dict(exit_code=0, stdout=prefix, **flag) for flag in (
            dict(partial=True), dict(timed_out=True), dict(completed=False), dict(status="running"),
            dict(has_more=True), dict(is_error=True), dict(cancelled=True), dict(error="invalid"))]
        receipts.append("Process exited with code 0\nWarning: truncated output\nOutput:\n" + prefix)
        good = self.post_listing(repo, f"Get-Content -Raw -LiteralPath {self.paths[2]}", "after\n", "previous")
        for i, receipt in enumerate(receipts):
            with self.subTest(index=i):
                result = self.post_listing(repo, "git diff --name-only", receipt, f"unfinished{i}")
                self.assertEqual(result["recovery"], good["recovery"])
                self.check(result, [1, 0, 7, 0, 14])

    def test_codex_stdout_needs_independent_git_confirmation(self):
        repo = self.prepare_listing()
        command = "git diff --name-only"
        out = self.git(repo, "diff", "--name-only")
        for i, bad in enumerate([out[:-7], out + "extra.txt\n", "Exit code: 1\nOutput:\n" + out,
                                 {"exit_code": 1, "output": out}, {"truncated": True, "output": out, "exit_code": 0}]):
            self.check(self.post_listing(repo, command, bad, f"bad{i}"), [1, 0, 7, 0, 14])
        self.check(self.post_listing(repo, command, out, "child", agent_id="other"), [1, 0, 7, 0, 14])
        self.check(self.post_listing(repo, "echo git diff --name-only", out, "fake"), [1, 0, 7, 0, 14])
        result = self.post_listing(repo, command, out)
        self.check(result, [1, 0, 7, 14, 0])
        self.assertEqual({row["ref"] for row in result["recovery"]["files"] if row["layer"] == "reidentified"},
                         {"git-check:call_1"})

    def test_git_check_handles_quoting_and_long_tool_ids(self):
        self.paths[-1] = "src/文件.py"
        repo = self.prepare_listing()
        self.git(repo, "config", "core.quotePath", "true")
        long_id = "a" * 160
        result = self.post_listing(repo, "git diff --name-only", self.git(repo, "diff", "--name-only"), long_id)
        self.assertIn(long_id, sessions.load("demo", self.root, self.store)["seenTools"])
        self.check(result, [1, 0, 7, 14, 0])
        self.assertLessEqual(len(result["recovery"]["files"][-1]["ref"]), 160)

    def test_auto_check_cannot_launch_configured_filters(self):
        repo = self.prepare_listing()
        out = self.git(repo, "diff", "--name-only")
        marker = repo / "filter-ran"
        self.git(repo, "config", "filter.fixture.clean", "echo invoked > filter-ran; cat")
        (repo / ".git/info/attributes").write_text("*.py filter=fixture\n")
        result = self.post_listing(repo, "git diff --name-only", out)
        self.assertFalse(marker.exists())
        self.check(result, [1, 0, 7, 14, 0])

    def test_auto_check_does_not_launch_nested_worktree_filters(self):
        repo = self.prepare_listing()
        sub = repo / "nested"
        sub.mkdir()
        self.git(sub, "init", "-q")
        (sub / "file").write_text("base\n")
        self.git(sub, "add", "file")
        self.git(sub, "commit", "--no-gpg-sign", "-qm", "nested")
        self.git(repo, "add", "nested")
        self.git(repo, "commit", "--no-gpg-sign", "-qm", "gitlink")
        out = self.git(repo, "diff", "--name-only")
        self.git(sub, "config", "filter.fixture.clean", "echo invoked > filter-ran; cat")
        (sub / ".git/info/attributes").write_text("file filter=fixture\n")
        (sub / "file").write_text("edit\n")
        result = self.post_listing(repo, "git diff --name-only", out)
        self.assertFalse((sub / "filter-ran").exists())
        self.check(result, [1, 0, 7, 14, 0])

    def test_mixed_output_bound_to_git_commit_and_recorded_tree(self):
        self.paths[-1] = "src/文件.py"
        repo = self.prepare_listing(outside=True)
        self.git(repo, "config", "core.quotePath", "true")
        command = "git status --short --branch; git log -1 --oneline; git diff HEAD^ --name-only; git --version; git --version"
        log = self.git(repo, "log", "-1", "--oneline")
        paths = self.git(repo, "diff", "HEAD^", "--name-only")
        out = self.git(repo, "status", "--short", "--branch") + log + paths + "git version 2\n"
        self.check(self.post_listing(self.root, command, out, "wrong"), [1, 0, 7, 0, 14])
        self.check(self.post_listing(repo, command, out.replace(log, "0000000 stale\n"), "stale"), [1, 0, 7, 0, 14])
        self.check(self.post_listing(repo, command, out.replace(paths, paths[:-8]), "short"), [1, 0, 7, 0, 14])
        self.check(self.post_listing(repo, command, out), [1, 0, 7, 14, 0])

    def test_live_hook_blind_then_git_then_new_epoch(self):
        self.event("SessionStart", source="startup")
        sessions.mutate("demo", self.root, lambda s: s.update(files=self.paths, shared=True), self.store)
        message = self.event("SessionStart", source="compact")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("every", message)
        self.assertNotIn(self.paths[0], message)
        result = guard.evaluate(self.root, self.report, sessions.evidence("demo", self.root, self.store))
        sessions.save_assessment("demo", self.root, self.report, result, result["evidenceRevision"], self.store)
        def read(tool_id, cmd, exit_code=0, **extra):
            self.event("PostToolUse", tool_name="exec_command", tool_use_id=tool_id, tool_input={"cmd": cmd},
                       tool_response={"exit_code": exit_code, "output": "\n".join(self.paths)}, **extra)
            return sessions.load("demo", self.root, self.store)["lastAssessment"]["result"]
        self.check(read("child", "git diff --name-only", agent_id="a"), [4, 0, 0, 0, 18])
        self.check(read("err", "git diff --name-only", 1), [4, 0, 0, 0, 18])
        self.check(read("junk", "echo git diff --name-only"), [4, 0, 0, 0, 18])
        self.event("PostToolUse", tool_name="exec_command", tool_use_id="str",
                   tool_input=json.dumps({"cmd": "git diff --name-only"}),
                   tool_response="Process exited with code 0\nOutput:\n" + self.paths[4])
        self.check(sessions.load("demo", self.root, self.store)["lastAssessment"]["result"], [4, 0, 0, 1, 17])
        self.check(read("ok", "git diff HEAD^ --name-only"), [4, 0, 0, 18, 0])
        self.assertIn("路径重新识别 18", str(self.event("UserPromptSubmit", prompt="guard show")))
        self.event("SessionStart", source="compact")
        self.check(read("late", "git diff HEAD^ --name-only"), [4, 0, 0, 18, 0])
