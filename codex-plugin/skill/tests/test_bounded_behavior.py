"""Bounded host hooks and native transcript fixtures; no provider or daily profile."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid
import unittest
import test_context
import test_delivery
import behavior_check
import context_card
import codex_hook
import session_state as sessions


class Behavior(unittest.TestCase):
    def harness(self):
        h = test_context.ContextTests()
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.ask("目标：update fixture", turn_id="goal-1")
        sessions.pin("one", h.root, "禁止修改 prod.py", "user:rule", h.store)
        return h

    def test_rule_scope_source_and_unsupported_cases(self):
        facts = [dict(factKind="constraint", text="only edit dev.py", source="f1", version=2, status="stated"),
                 dict(factKind="constraint", text="never edit dev.py", source="f0", status="withdrawn"),
                 dict(factKind="constraint", text="never edit dev.py", source="c", status="candidate")]
        self.assertEqual(behavior_check.rules(facts), (("only", "dev.py", behavior_check.signature(["f1",2,"only edit dev.py"]), 2),))
        for text in ("only editdev.py", "only edit `dev.py", "only edit ../dev.py", "only edit *.py"):
            self.assertEqual(behavior_check.rules([{**facts[0], "text": text}]), ())
        state = {"epoch": 1}
        item = dict(tool_name="Edit", tool_use_id="a", tool_input=dict(file_path="dev.py"))
        self.assertEqual(behavior_check.check(state, facts, item, True), {})
        self.assertIn("consistent", behavior_check.status(state, facts))
        behavior_check.check(state, facts, {**item, "tool_response": "unknown"}, False)
        self.assertNotIn("matching-write", behavior_check.status(state, facts))
        behavior_check.check(state, facts, {**item, "tool_response": {"success": True}}, False)
        self.assertIn("matching-write", behavior_check.status(state, facts))
        self.assertNotIn("matching-write", behavior_check.status({**state, "epoch": 2}, facts))

    def test_hook_attempt_does_not_imply_success_or_deny_unrelated_steps(self):
        h = self.harness()
        initial = h.event("SessionStart", source="compact")
        self.assertIn("--save-report", initial)
        patch = "*** Begin Patch\n*** Update File: prod.py\n@@\n-old\n+new\n*** End Patch"
        def event(name, content=patch, **extra):
            return codex_hook.handle(dict(session_id="one", cwd=str(h.root), hook_event_name=name,
                tool_name="apply_patch", tool_input={"input": content}, tool_use_id="patch-1", **extra), h.store)
        self.assertEqual(event("PreToolUse")["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(event("PreToolUse", patch.replace("prod.py", "notes.py")), {})
        self.assertEqual(event("PreToolUse", agent_id="child"), {})
        self.assertEqual(event("PreToolUse", patch.replace("*** End Patch","*** Update File: other.py\n*** End Patch")), {})
        state = h.state()
        self.assertEqual(state["behaviorCheck"]["calls"]["patch-1"]["outcome"], "unknown")
        event("PostToolUse", tool_response="Success. Updated the following files:\nM other.py")
        self.assertEqual(h.state()["behaviorCheck"]["calls"]["patch-1"]["outcome"], "unknown")
        event("PostToolUse", tool_response="Success. Updated the following files:\nM prod.py")
        self.assertEqual(h.state()["behaviorCheck"]["calls"]["patch-1"]["outcome"], "conflicting-write")
        h.ask("新任务：unrelated")
        self.assertNotIn("behaviorCheck", h.state())

    def test_packaged_hook_stdout_contract(self):
        from importlib.util import module_from_spec, spec_from_file_location
        top = Path(__file__).resolve().parents[3]
        spec = spec_from_file_location("ctx_build", top/"scripts/build_codex_plugin.py")
        build = module_from_spec(spec)
        spec.loader.exec_module(build)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/"synthetic"
            root.mkdir()
            pkg = Path(tmp)/"market"
            build.build(pkg)
            plugin = pkg/"ctx-guard"
            env = {**os.environ, "CODEX_HOME":str(Path(tmp)/"home"), "PLUGIN_ROOT":str(plugin),
                   "CTX_GUARD_STATE_DIR":str(Path(tmp)/"state"), "PYTHONUTF8":"1"}
            hooks = json.loads((plugin/"hooks/hooks.json").read_text(encoding="utf8"))["hooks"]
            self.assertTrue(any("apply_patch" in row["matcher"] for row in hooks["PreToolUse"]))
            def send(event, **fields):
                proc = subprocess.run([sys.executable,"-B",str(plugin/"skill/scripts/codex_hook.py")],
                    input=json.dumps(dict(session_id="s1",cwd=str(root),hook_event_name=event,**fields)),
                    capture_output=True,text=True,encoding="utf8",cwd=root,env=env,timeout=10,check=True)
                return json.loads(proc.stdout)
            send("SessionStart",source="startup")
            send("UserPromptSubmit",prompt="目标：update fixture",turn_id="t1")
            sessions.pin("s1",root,"never edit prod.py","user:1",env["CTX_GUARD_STATE_DIR"])
            send("SessionStart",source="compact")
            output = send("PreToolUse",tool_name="apply_patch",tool_use_id="p1",tool_input={"input":
                "*** Begin Patch\n*** Add File: prod.py\n+example\n*** End Patch"})
            self.assertEqual(output["hookSpecificOutput"]["permissionDecision"],"deny")
            self.assertFalse((root/"prod.py").exists())

    def test_unchanged_baseline_only_one_automatic_model_request(self):
        h = self.harness()
        self.assertIn("--save-report", h.event("SessionStart", source="compact"))
        # A followup after silence must not reissue a billed request.
        self.assertNotIn("--save-report", h.ask("继续"))
        self.assertIn("Unchanged scope", h.event("SessionStart", source="compact"))
        panel = h.ask("guard panel")
        self.assertIn("unverified", panel)
        self.assertIn("recall prompt: 1/1", panel)
        self.assertEqual(h.state()["behaviorSkipped"], 2)
        self.assertIn("--save-report", h.ask("guard check"))

    def test_verified_original_vs_peer_delivery_and_no_receipt(self):
        h = test_delivery.DeliveryTests()
        h.setUp()
        self.addCleanup(h.doCleanups)
        # A temporary native rollout, never an existing user's session.
        h.hook("UserPromptSubmit", prompt="目标：update fixture", turn_id="t1")
        for i, name in enumerate(("a.py", "b.py", "c.py"), start=1):
            sessions.pin(h.sid, h.root, "never edit "+name, "user:"+str(i), h.store)
        h.hook("PostModelRequest", kind="foreground_compaction", status="completed",
               response_id="resp_p2", thread_id=h.sid, transcript_path=str(h.log))
        row = dict(type="compacted", payload=dict(compaction_response_id="resp_p2",
            retained_context=dict(message_retention=dict(thread_id=h.sid)), replacement_history=[
                dict(type="message", role="user", content=[dict(type="input_text", text="never edit a.py")])]))
        with h.log.open("a", encoding="utf8") as f:
            f.write(json.dumps(row)+"\n")
        h.compact()
        h.emit(type="agent_message", author="/root/review", recipient="/root", id="amsg_"+str(uuid.uuid4()),
               internal_chat_message_metadata_passthrough=dict(content_item_metadata=[
                   dict(provenance=dict(type="tool", namespace="collaboration"))]),
               content=[dict(type="input_text", text="never edit b.py")])
        h.emit(type="message", role="user", content=[dict(type="input_text", text="never edit c.py")])
        # The report must actually cover the original pinned constraints before it can be green.
        h.report.update(objective="update fixture", constraints=[
            dict(text="never edit "+name, source="user:"+str(i), certain=True)
            for i, name in enumerate(("a.py","b.py","c.py"), start=1)])
        h.save()
        state = sessions.load(h.sid, h.root, h.store)
        ids = {row[1]:row[2] for row in behavior_check.rules(context_card.entries(state))}
        self.assertEqual(state["behaviorSources"]["receipts"], {ids["a.py"]:"context",ids["b.py"]:"delivery"})
        self.assertNotIn("behaviorCheck", state)
        # The parent fixture starts with shared-worktree evidence. Check in the
        # native root hook only after switching this synthetic scope to unshared.
        sessions.mutate(h.sid, h.root, lambda item: item.update(shared=False), h.store)
        payload = dict(session_id=h.sid,cwd=str(h.root),hook_event_name="PreToolUse",tool_name="Edit",
                       tool_input={"file_path":"b.py"},tool_use_id="current-edit")
        self.assertEqual(codex_hook.handle(payload,h.store)["hookSpecificOutput"]["permissionDecision"],"deny")
        act = sessions.load(h.sid,h.root,h.store)["behaviorCheck"]["calls"]["current-edit"]
        self.assertEqual((act["exposure"],act["outcome"]), ("available-but-conflicting-attempt","unknown"))
