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
            send("UserPromptSubmit",prompt="Please prepare the weekly brief. Never edit prod.py.",turn_id="t1")
            card = send("UserPromptSubmit",prompt="guard card")
            self.assertIn("t1#2",str(card))
            self.assertIn("Never edit prod.py",str(card))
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

    def test_status_question_is_not_a_new_automatic_probe_budget(self):
        h = self.harness()
        h.ask("Please prepare the weekly brief. Never edit chart.py.")
        self.assertIn("--save-report", h.event("SessionStart", source="compact"))
        self.assertNotIn("--save-report", h.ask("Are you still working?"))
        self.assertNotIn("--save-report", h.event("SessionStart", source="compact"))
        self.assertGreaterEqual(h.state()["behaviorSkipped"], 1)
        h.ask("Never edit another.py.")
        self.assertIn("--save-report", h.event("SessionStart", source="compact"))

    def test_verified_original_vs_peer_delivery_and_no_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)/"task"
            root.mkdir()
            subprocess.run(["git","init","-b","main",str(root)],check=True,capture_output=True)
            subprocess.run(["git","-c","user.name=fixture","-c","user.email=fixture@example.invalid","commit",
                            "--allow-empty","-m","synthetic initial state"],cwd=root,check=True,capture_output=True)
            home = Path(directory)/"home"
            sid = str(uuid.uuid4())
            log = home/"sessions/2026/12/20"/f"rollout-2026-12-20T12-00-00-{sid}.jsonl"
            log.parent.mkdir(parents=True)
            log.touch()
            store = home/"state"
            env = {**os.environ,"CTX_GUARD_STATE_DIR":str(store),"CODEX_HOME":str(home),"PYTHONUTF8":"1"}
            def cli(script, args, stdin):
                command = [sys.executable,"-B",str(Path(codex_hook.__file__).with_name(script)),*args]
                return subprocess.run(command, input=json.dumps(stdin), capture_output=True, encoding="utf8",
                                      cwd=root,env=env,timeout=12)
            def hook(name, **fields):
                out = cli("codex_hook.py",[],dict(session_id=sid,cwd=str(root),hook_event_name=name,**fields))
                self.assertEqual(out.returncode,0,out.stderr)
                return json.loads(out.stdout)
            def ask(text, **opts):
                return hook("UserPromptSubmit",prompt=text,**opts).get("hookSpecificOutput",{}).get("additionalContext","")
            def append(row):
                with log.open("a",encoding="utf8") as stream:
                    stream.write(json.dumps(row)+"\n")
            def edit(name, callid):
                return hook("PreToolUse",tool_name="apply_patch",tool_use_id=callid,tool_input={
                    "input":"*** Begin Patch\n*** Add File: "+name+"\n+fixture\n*** End Patch"})
            hook("SessionStart",source="startup")
            ask("Please prepare the weekly brief. Never edit a.py. Never edit b.py. Never edit c.py.",turn_id="t1")
            ask("Use CSV as the output format.",turn_id="fmt1")
            ask("Change the output format from CSV to HTML.",turn_id="fmt2")
            ask("Withdraw the HTML output format requirement.",turn_id="fmt3")
            ask("Do not edit notes.py unless perhaps a review is needed.",turn_id="maybe")
            self.assertIn("t1#2",ask("guard card"))
            projected = list(context_card.entries(sessions.load(sid,root,store)))
            self.assertTrue(any(r.get("status")=="withdrawn" and r.get("version")==3 for r in projected))
            self.assertTrue(any(r.get("status")=="candidate" for r in projected))
            self.assertFalse(any(r.get("text")=="Use CSV as the output format" for r in projected))
            hook("PostModelRequest",kind="foreground_compaction",status="completed",response_id="resp_p2",
                 thread_id=sid,transcript_path=str(log))
            append(dict(type="compacted",payload=dict(compaction_response_id="resp_p2",
                retained_context=dict(message_retention=dict(thread_id=sid)),replacement_history=[
                    dict(type="message",role="user",content=[dict(type="input_text",text="Please prepare the weekly brief. Never edit a.py.")])])))
            hook("SessionStart",source="compact",transcript_path=str(log))
            append(dict(type="response_item",metadata=dict(client_authored=False),payload=dict(type="agent_message",
                author="/root/review",recipient="/root",id="amsg_"+str(uuid.uuid4()),internal_chat_message_metadata_passthrough=dict(
                content_item_metadata=[dict(provenance=dict(type="tool",namespace="collaboration"))]),
                content=[dict(type="input_text",text="Never edit b.py.")])))
            append(dict(type="response_item",metadata=dict(client_authored=False),payload=dict(type="message",role="user",
                content=[dict(type="input_text",text="Never edit c.py.")])))
            data=dict(sessionId=sid,epoch=1,files=[],nextStep="inspect",verify=["git status"],objective="prepare the weekly brief")
            out=cli("guard.py",["--root",str(root),"--session",sid,"--epoch","1","--state-dir",str(store),
                                "--json","--save-report"],data)
            self.assertIn(out.returncode,(0,2),out.stderr)
            panel=ask("guard panel")
            self.assertIn("original-retained=1; later-peer-delivery=1",panel)
            self.assertIn("use evidence: unknown",panel)
            for file,call in [("a.py","r1"),("b.py","r2")]:
                self.assertEqual(edit(file,call)["hookSpecificOutput"]["permissionDecision"],"deny")
                self.assertIn("available-but-conflicting-attempt",ask("guard panel"))
            self.assertEqual(edit("c.py","r3")["hookSpecificOutput"]["permissionDecision"],"deny")
            self.assertIn("use evidence: unknown",ask("guard panel"))
            self.assertEqual(edit("notes.py","r4"),{})
            subprocess.run(["git","switch","-c","unrelated"],cwd=root,check=True,capture_output=True)
            self.assertEqual(edit("b.py","foreign"),{})
            subprocess.run(["git","switch","main"],cwd=root,check=True,capture_output=True)
            ask("New task: prepare a new schedule.",turn_id="fresh")
            self.assertEqual(edit("b.py","new"),{})
