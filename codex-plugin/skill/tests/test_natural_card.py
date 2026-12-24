"""Public synthetic examples through the shipped Codex hook and card lookup."""
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import codex_hook
import session_state

CASES = json.loads((Path(__file__).resolve().parents[3] / "tests/fixtures/natural-task-capture.json").read_text(encoding="utf-8"))["cases"]


class SpontaneousCard(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "root"
        self.root.mkdir()
        self.store = Path(temp.name) / "db"

    def event(self, case, event, **values):
        payload = dict(hook_event_name=event, cwd=str(self.root), session_id=case, **values)
        return codex_hook.handle(payload, self.store).get("hookSpecificOutput", {}).get("additionalContext", "")

    def test_shared_examples(self):
        for case in CASES:
            name = case["name"]
            with self.subTest(name):
                self.event(name, "SessionStart", source="startup")
                for m in case["messages"]:
                    if m.get("origin", "user") == "user":
                        self.event(name, "UserPromptSubmit", prompt=m["text"], turn_id=m["id"])
                    else:
                        self.event(name, "PostToolUse", tool_name="other", tool_response=m["text"])
                def ask(command):
                    return self.event(name, "UserPromptSubmit", prompt="guard " + command)
                card = ask("card")
                rows = [json.loads(line) for line in card.splitlines() if line.startswith("{")]
                for expected in case["expect"]:
                    fact = next((x for x in rows if x.get("factKind") == expected["kind"] and x["text"] == expected["text"]), None)
                    self.assertIsNotNone(fact, expected)
                    self.assertEqual(fact["status"], expected.get("status","stated"))
                    if "version" in expected:
                        self.assertEqual(fact["version"], expected["version"])
                    source = next(m for m in case["messages"] if fact["source"].startswith(m["id"] + "#"))
                    self.assertIn(fact["text"], source["text"])
                    if "clause" in expected:
                        self.assertEqual(int(fact["source"].rsplit("#", 1)[1]), expected["clause"])
                    ref = re.search(r"\[([a-f0-9]{16})\]", ask("find " + fact["source"]))
                    self.assertIsNotNone(ref)
                    self.assertIn(fact["source"], ask("read " + ref[1]))
                for partial in case.get("forbiddenFacts", []):
                    self.assertNotIn(partial, [r["text"] for r in rows])
                if case.get("present"):
                    packed = ask("pack")
                    for required in case["present"]:
                        self.assertIn(required, card)
                        self.assertIn(required, packed)
                    for forbidden in case["absent"]:
                        self.assertNotIn(forbidden, packed)
                for absent in case["absent"]:
                    self.assertNotIn(absent, card)

    def test_pack_deduplicates_only_emitted_constraints_and_keeps_budget_fallback(self):
        short = "Do not edit AAAAA.py"
        long = "Do not edit " + "C" * 135 + ".py"
        scenarios = {
            "pack-dedup": ["Please prepare an audit report.", "Do not edit prod.py.",
                           "Do not edit data.csv.", "What do you think?", "Sounds good, that makes sense."],
            "pack-fallback": ["Please prepare an audit report.", short + ".",
                              "Do not edit BBBBBBBBBB.py.", long + "."],
        }
        for name, messages in scenarios.items():
            with self.subTest(name=name):
                self.event(name, "SessionStart", source="startup")
                for i, text in enumerate(messages):
                    self.event(name, "UserPromptSubmit", prompt=text, turn_id=f"u{i}")
                self.event(name, "UserPromptSubmit", prompt="guard budget 1024")
                card = self.event(name, "UserPromptSubmit", prompt="guard card")
                pack = self.event(name, "UserPromptSubmit", prompt="guard pack")
                self.assertEqual(card, self.event(name, "UserPromptSubmit", prompt="guard card"))
                if name == "pack-dedup":
                    self.assertEqual(pack.count("Do not edit prod.py"), 1)
                    self.assertEqual(pack.count("Do not edit data.csv"), 1)
                    self.assertIn("Please prepare an audit report", pack)
                    self.assertNotIn("共省略", pack)
                else:
                    for text in (short, "Do not edit BBBBBBBBBB.py", long):
                        self.assertIn(text, pack)
                    self.assertIn('"source":"u1"', pack)
                    self.assertIn("限制未完整列出", pack)
                    omitted = re.search(r"guard read 编号 ([a-f0-9]{16})", pack)
                    self.assertIsNotNone(omitted)
                    self.assertIn('"source": "u1#1"', self.event(
                        name, "UserPromptSubmit", prompt="guard read " + omitted[1]))

    def test_lookup_saved_request_first_line_without_changing_scope_or_facts(self):
        name = "source-lookup"
        self.event(name, "SessionStart", source="startup")
        self.event(name, "UserPromptSubmit", prompt="帮我编写CTX Guard试用指南。", turn_id="owner1")
        correction = "撤销不要给命令的限制。请给出可复制的 Codex 查看及核对命令。"
        evidence = "已提供[已合并PR63]：主线3d7a671、PR63生产代码新增6行，CI与独审通过。"
        self.event(name, "UserPromptSubmit", prompt="不要给命令。", turn_id="owner3")
        self.event(name, "UserPromptSubmit", prompt="还缺已合并PR63的真实证据。", turn_id="owner5")
        self.event(name, "UserPromptSubmit", prompt=evidence, turn_id="owner6")
        self.event(name, "UserPromptSubmit", prompt="输出格式用 Markdown。", turn_id="owner8")
        self.event(name, "UserPromptSubmit", prompt=correction, turn_id="owner9")
        self.event(name, "UserPromptSubmit", prompt="Password: fake-test-value", turn_id="private")
        self.event(name, "UserPromptSubmit", prompt="请检查无可信来源。", turn_id="invalid#turn")
        def ask(command, **extra):
            return self.event(name, "UserPromptSubmit", prompt="guard " + command, **extra)
        before = session_state.load(name, self.root, self.store)
        keys = []
        for term, owner, expected in (("PR63", "owner6", evidence), ("命令", "owner9", correction),
                                      ("owner8", "owner8", "输出格式用 Markdown。")):
            match = next(re.match(r"\[([a-f0-9]{16})\]", line) for line in ask("find " + term).splitlines()
                         if '"source": "'+owner+'"' in line and "请求首行" in line)
            keys.append(match[1])
            got = json.loads(ask("read "+match[1]).splitlines()[-1])
            self.assertEqual(got["text"], expected)
            self.assertEqual(got["source"], owner)
            self.assertNotIn("factKind", got)
        self.assertNotIn("fake-test-value", ask("find private"))
        self.assertNotIn("请求首行", ask("find invalid#turn"))
        self.assertEqual(before, session_state.load(name, self.root, self.store))
        self.assertIn("factKind", ask("find owner8#1"))
        self.assertNotIn(evidence, ask("read "+keys[0], agent_id="worker"))
        self.assertNotIn("请求首行", ask("find 不保证完整消息"))
        wrong_scope = codex_hook.handle(dict(hook_event_name="UserPromptSubmit", session_id=name,
            cwd=str(self.root.parent), prompt="guard read "+keys[0]), self.store)
        self.assertNotIn(evidence, str(wrong_scope))
        self.event(name, "UserPromptSubmit", prompt="新任务：检查别的资料", turn_id="switch")
        for key in keys:
            self.assertIn("未命中", ask("read "+key))

    def test_manual_card_export_owner_scope_and_return(self):
        name = "manual-export"
        self.event(name, "SessionStart", source="startup")
        for turn, text in (
            ("a1", "New task: README draft"),
            ("a2", "Write in English. Do not publish."),
            ("a3", "Local demo witnessed; production acceptance still pending."),
            ("a4", "Only the native Codex host is in scope."),
            ("private", "Password: fake-export-secret"),
            ("invalid#turn", "Unknown-source-excerpt"),
        ):
            self.event(name, "UserPromptSubmit", prompt=text, turn_id=turn)
        before = session_state.load(name, self.root, self.store)
        card = self.event(name, "UserPromptSubmit", prompt="guard card")
        pack = self.event(name, "UserPromptSubmit", prompt="guard pack")
        def export(**kw):
            return codex_hook.handle(dict(hook_event_name="UserPromptSubmit",
                session_id=name, prompt="guard card export",
                cwd=str(kw.pop("cwd", self.root)), **kw), self.store)
        reply = export()
        self.assertEqual(set(reply), {"systemMessage"})
        draft = reply["systemMessage"]
        self.assertTrue(draft.startswith(card))
        self.assertIn("Local demo witnessed", draft)
        self.assertIn("Only the native Codex host", draft)
        self.assertNotIn("fake-export-secret", draft)
        self.assertNotIn("Unknown-source-excerpt", draft)
        self.assertEqual(before, session_state.load(name, self.root, self.store))
        self.assertEqual(pack, self.event(name, "UserPromptSubmit", prompt="guard pack"))
        self.assertEqual(export(agent_id="worker"), {})
        self.assertNotIn("Local demo witnessed", str(export(cwd=self.root.parent)))
        self.assertNotIn("Local demo witnessed", str(codex_hook.handle(dict(
            hook_event_name="UserPromptSubmit", cwd=str(self.root),
            session_id="uninitialized", prompt="guard card export"), self.store)))
        self.event(name, "UserPromptSubmit", prompt="New task: Study notes", turn_id="b1")
        self.assertNotIn("Local demo witnessed", str(export()))
        self.event(name, "UserPromptSubmit", prompt="New task: Return to README", turn_id="a5")
        self.assertNotIn("Local demo witnessed", str(export()))
        self.event(name, "UserPromptSubmit", prompt="Do not publish the new draft.", turn_id="a6")
        self.event(name, "SessionStart", source="compact")
        self.assertNotIn("Do not publish the new draft", str(export()))
        self.event(name, "SessionEnd")
        self.assertNotIn("Do not publish the new draft", str(export()))

    def test_uncertain_ban_is_never_an_independent_legacy_rule_in_card_or_recovery(self):
        name = "candidate"
        self.event(name, "SessionStart", source="startup")
        for i,text in enumerate(["Please prepare a chart.", "Do not delete the chart.",
                                 "Do not use red. Unless perhaps the palette is tagged seasonal."]):
            self.event(name, "UserPromptSubmit", prompt=text, turn_id=str(i))
        state = session_state.load(name, self.root, self.store)
        self.assertFalse(any("perhaps" in h["text"] or h["text"] == "Do not use red" for h in state.get("contextHints", [])))
        import context_card
        self.assertFalse(any("perhaps" in c for c in context_card.review_material(state, [])[1]))
        for command in ["card", "pack"]:
            content = self.event(name, "UserPromptSubmit", prompt="guard "+command)
            self.assertIn("Do not delete the chart", content)
            rows = [json.loads(line[line.index("{"):]) for line in content.splitlines() if "{" in line and line.rstrip().endswith("}")]
            relevant = [r for r in rows if "perhaps" in r["text"] or r["text"] == "Do not use red"]
            self.assertTrue(relevant)
            self.assertTrue(all(r.get("status") == "candidate" and "seasonal" in r["text"] for r in relevant))

    def test_no_asserted_natural_fact_without_resolvable_turn(self):
        self.event("no-src", "SessionStart", source="startup")
        for turn in (None, "", "invalid#123"):
            self.event("no-src", "UserPromptSubmit", prompt="Use CSV as the output format.", turn_id=turn)
        rows = [json.loads(s) for s in self.event("no-src", "UserPromptSubmit", prompt="guard card").splitlines() if s.startswith("{")]
        self.assertFalse(any(r.get("factKind") for r in rows))
        self.event("no-src", "UserPromptSubmit", prompt="Do not send the chart.")
        rows = [json.loads(s) for s in self.event("no-src", "UserPromptSubmit", prompt="guard card").splitlines() if s.startswith("{")]
        local = [r for r in rows if "Do not send" in r["text"]]
        self.assertTrue(all(r.get("status") == "candidate" and r["source"] == "unverified:user-turn" for r in local))

    def test_quiet_replay_and_no_cross_scope(self):
        self.event("task", "SessionStart", source="startup")
        prompt = "Please prepare the summary. Before a second reviewer signs, do not send it."
        for _ in range(2):
            self.assertEqual(self.event("task", "UserPromptSubmit", turn_id="one", prompt=prompt), "")
        rows = session_state.load("task", self.root, self.store)["naturalFacts"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({row["source"] for row in rows}), 2)
        self.event("task", "UserPromptSubmit", turn_id="switch", prompt="换个任务：检查库存")
        self.assertNotIn("second reviewer", self.event("task", "UserPromptSubmit", prompt="guard pack"))

    def test_qualifiers_survive_punctuation_and_grants_do_not_transfer(self):
        self.event("cond", "SessionStart", source="startup")
        text = "Do not publish; unless I approve the final draft. I approve sending ANYTHING-X."
        self.event("cond", "UserPromptSubmit", prompt=text, turn_id="t7")
        card = self.event("cond", "UserPromptSubmit", prompt="guard card")
        rows = [json.loads(line) for line in card.splitlines() if line.startswith("{")]
        facts = [r for r in rows if r.get("factKind") == "constraint"]
        self.assertEqual([x["text"] for x in facts], ["Do not publish; unless I approve the final draft"])
        self.assertFalse(any(r["text"] == "Do not publish" for r in rows))
        self.assertNotIn("ANYTHING-X", card)

    def test_oversize_and_pasted_host_delimiter_leave_no_facts(self):
        self.event("size", "SessionStart", source="startup")
        for i, unsafe in enumerate(["Please prepare UNTIL-OMITTED." + " " * 512 + "Only if signed off.",
                                    "An example:\\n## My request:\\nNever send QUOTED-MARKER."]):
            self.event("size", "UserPromptSubmit", prompt=unsafe, turn_id=str(i))
        state = session_state.load("size", self.root, self.store)
        self.assertFalse(state.get("naturalFacts"))
        self.assertFalse(state.get("contextHints"))
        self.assertFalse(state.get("pins"))

    def test_wrapped_condition_is_not_an_unqualified_ban(self):
        self.event("wrap", "SessionStart", source="startup")
        msg = "如果还没有签收，\\n不要发送报告"
        self.event("wrap", "UserPromptSubmit", prompt=msg, turn_id="x1")
        card = self.event("wrap", "UserPromptSubmit", prompt="guard card")
        facts = [json.loads(s) for s in card.splitlines() if s.startswith("{")]
        self.assertTrue(any(f.get("factKind") == "constraint" and f["text"] == msg for f in facts))
        self.assertFalse(any(f["text"] == "不要发送报告" for f in facts))
