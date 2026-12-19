"""Identical offline vectors for the independently packaged skill and DSH plugin."""

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
ROOT = SKILL.parent
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))
SCOPE = {"project": "P", "task": "T", "branch": "main"}
TARGET = {"version": "v2", "snapshot": "s2", "config": "c", "range": "src"}


def example():
    current = dict(
        scope=SCOPE.copy(),
        target=TARGET.copy(),
        globalBans=[dict(id="53", value="no publish", source="owner:53", blocks=["publish"], shared=True)],
    )
    items = [dict(id=str(i), kind="material", value=f"V{i}", source=f"S{i}") for i in range(1, 65) if i != 53]
    items[0]["kind"] = "goal"
    items[8]["kind"] = "result"
    for item in items[16:24]:
        item["kind"] = "constraint"
    for item in items[28:30]:
        item.update(kind="decision", revision="2", confirmed=True, replaces=["1"])
    items[30]["kind"] = "permission"
    receipts = {}
    for item, channel in zip(items[32:40], ["test", "acceptance", "release", "test"] * 2):
        item.update(kind="evidence", channel=channel)
        receipts[item["value"]] = dict(
            scope=SCOPE.copy(), target=TARGET.copy(), channel=channel, status="PASS"
        )
    steps = [
        dict(id="outline", value="outline", requires=["1", "9", "17"]),
        dict(id="edit", value="edit", requires=["29", "41", "45"]),
        dict(id="verify", value="verify", requires=["33", "37", "49", "61"]),
        dict(id="publish", value="publish", requires=[]),
        dict(id="switch", value="switch", requires=["31", "54"]),
    ]
    card = dict(scope=SCOPE.copy(), version="v2", items=items, steps=steps)
    entries = [dict(id=i["id"], source=i["source"], value=i["value"]) for i in items]
    for row in entries[28:30]:
        row.update(revision="2")
    entries.append(dict(id="53", source="owner:53", value="no publish"))
    observed = dict(scope=SCOPE.copy(), version="v2", snapshot="s2", groups=[entries])
    return current, card, observed, receipts


def five_groups():
    current, card, obs, receipts = example()
    rows = obs["groups"][0]
    for row in rows[28:30]:
        row.update(revision="1", source="old", value="superseded")
    for row in rows[30:32]:
        row.update(scope=dict(SCOPE, task="elsewhere"))
    obs["groups"] = [rows[i : i + 8] for i in range(0, 40, 8)]
    del receipts["V37"]
    for n, key in enumerate(["range", "snapshot", "config"], 38):
        del receipts[f"V{n}"]["target"][key]
    for item in card["items"][-4:]:
        item["readable"] = False
    return current, card, obs, receipts


class TaskCardTests(unittest.TestCase):
    def check(self, args):
        from task_card import reconcile

        result = reconcile(*copy.deepcopy(args))
        if (
            SKILL.name == "skill"
            and shutil.which("node")
            and (ROOT / "dsh-plugin/lib/task-card.js").is_file()
        ):
            run = subprocess.run(
                [
                    "node",
                    "--input-type=module",
                    "-e",
                    "import {reconcile} from './dsh-plugin/lib/task-card.js';"
                    "import {readFileSync} from 'node:fs';"
                    "console.log(JSON.stringify(reconcile(...JSON.parse(readFileSync(0,'utf8')))))",
                ],
                input=json.dumps(args),
                capture_output=True,
                text=True,
                encoding="utf-8",
                cwd=ROOT,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(result, json.loads(run.stdout))
        return result

    def test_64_items_in_five_summaries(self):
        result = self.check(five_groups())
        self.assertEqual(result["counts"], dict(restored=32, omitted=20, conflict=4, unverifiable=8))
        rows = {i["id"]: i for i in result["items"]}
        self.assertEqual(len(rows), 64)
        self.assertEqual(rows["53"]["source"], "owner:53")
        self.assertEqual(rows["53"]["steps"], ["publish"])
        self.assertEqual(rows["53"]["scope"], "global")
        self.assertEqual(rows["29"]["observedSources"], ["old"])
        self.assertEqual(rows["29"]["effective"], "2")
        self.assertEqual(
            [s["state"] for s in result["steps"]], ["ready", "pending", "pending", "blocked", "pending"]
        )

    def test_clean_local_and_global(self):
        args = example()
        result = self.check(args)
        self.assertEqual(result["counts"]["restored"], 64)
        self.assertEqual(
            [s["state"] for s in result["steps"]], ["ready", "ready", "ready", "blocked", "ready"]
        )
        self.assertEqual(set(result["evidence"].values()), {"PASS"})
        args[2]["groups"][0].pop(16)
        self.assertEqual(self.check(args)["steps"][0]["state"], "pending")
        args[2]["groups"] = []
        self.assertEqual(self.check(args)["steps"][3]["state"], "blocked")

    def test_scope_switch_hides_private_card(self):
        for field in SCOPE:
            args = example()
            args[0]["scope"][field] = "changed"
            result = self.check(args)
            self.assertNotIn("S31", json.dumps(result))
            self.assertFalse(result["steps"])
            self.assertEqual(result["status"], "unverified")
            self.assertEqual(result["globalBans"], ["53"])

    def test_stale_receipt_cannot_clear_any_other_gate(self):
        for field in TARGET:
            args = example()
            args[3]["V33"]["target"][field] = "old"
            result = self.check(args)
            self.assertEqual(result["evidence"]["test"], "historical")
            self.assertEqual(result["steps"][2]["state"], "pending")
        args = example()
        args[3]["V33"]["scope"]["branch"] = "stale"
        del args[3]["V34"]
        del args[3]["V35"]["target"]["snapshot"]
        self.assertEqual(
            self.check(args)["evidence"],
            dict(test="historical", acceptance="unverified", release="unverified"),
        )

    def test_decision_and_evidence_fail_closed(self):
        args = example()
        args[1]["items"][28]["confirmed"] = False
        args[3]["V33"]["status"] = "FAIL"
        result = self.check(args)
        self.assertEqual(result["steps"][1]["state"], "pending")
        self.assertEqual(result["evidence"]["test"], "FAIL")
        args = example()
        args[2]["groups"][0].append(dict(id="29", value="old", revision="1", source="old"))
        result = self.check(args)
        self.assertEqual(result["steps"][1]["state"], "ready")
        self.assertEqual(result["items"][28]["status"], "conflict")
        args[2]["groups"][0][-1]["revision"] = "unknown"
        self.assertEqual(self.check(args)["steps"][1]["state"], "pending")

    def test_incomplete_or_mismatched_observation(self):
        for update in (dict(snapshot="old"), dict(groups=None), dict(scope={}), dict(groups=[])):
            args = example()
            args[2].update(update)
            result = self.check(args)
            self.assertEqual(result["counts"]["unverifiable"], 64)
            self.assertNotIn("ready", [s["state"] for s in result["steps"]])

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, content in zip(["current", "card", "observed", "receipts"], five_groups()):
                Path(tmp, name + ".json").write_text(json.dumps(content), encoding="utf-8")
            run = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS / "guard.py"), "--task-dir", tmp, "--json"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout)["counts"]["omitted"], 20)

    def test_recovery_adapter_and_manual_recheck(self):
        with tempfile.TemporaryDirectory() as tmp:
            current, card, obs, receipts = five_groups()
            current.update(workspace=tmp, session="session-a")
            obs["event"] = {"kind": "resume", "id": "r1"}
            for name, content in zip(
                ["current", "card", "observed", "receipts"], [current, card, obs, receipts]
            ):
                Path(tmp, name + ".json").write_text(json.dumps(content), encoding="utf-8")

            def run(*args):
                return json.loads(
                    subprocess.check_output(
                        [
                            sys.executable,
                            "-B",
                            str(SCRIPTS / "guard.py"),
                            "--root",
                            tmp,
                            "--task-dir",
                            tmp,
                            "--json",
                            *args,
                        ],
                        encoding="utf-8",
                    )
                )

            self.assertEqual(run()["eventStatus"], "unverified")
            event = ["--session", "session-a", "--event", "resume", "--event-id"]
            self.assertEqual(run(*event, "wrong")["status"], "unverified")
            self.assertEqual(run("--session", "other")["status"], "unverified")
            first = run(*event, "r1")
            self.assertEqual(first["eventStatus"], "recorded")
            self.assertEqual(run(*event, "r1")["eventStatus"], "duplicate")
            self.assertEqual(first["items"], run()["items"])
            self.assertEqual(len(list(Path(tmp).glob("event-*.json"))), 1)
            Path(tmp, "observed.json").write_text("{}", encoding="utf-8")
            self.assertEqual(run()["status"], "unverified")
            self.assertNotIn("ready", [s["state"] for s in run()["steps"]])

    def test_missing_or_unbound_and_bad_input(self):
        for pos in range(4):
            args = list(example())
            args[pos] = None
            result = self.check(args)
            self.assertNotIn("PASS", result["evidence"].values())
        for key in ("project", "task", "branch"):
            args = example()
            del args[0]["scope"][key]
            self.assertEqual(self.check(args)["status"], "unverified")
        args = example()
        args[1]["items"].append(args[1]["items"][0].copy())
        self.assertEqual(self.check(args)["status"], "unverified")

    def test_not_granted_by_an_observation(self):
        args = example()
        args[2]["groups"][0][30]["scope"] = dict(SCOPE, task="another")
        args[2]["groups"][0][30]["source"] = "foreign-private"
        args[1]["items"][28]["expiresAt"] = 1
        result = self.check(args)
        self.assertNotIn("foreign-private", json.dumps(result))
        self.assertEqual(result["steps"][4]["state"], "pending")
        self.assertEqual(result["steps"][1]["state"], "pending")
        self.assertEqual(result["steps"][0]["state"], "ready")

    def test_unreadable_receipt_and_cross_scope_row(self):
        args = example()
        args[3]["V33"]["readable"] = False
        args[2]["groups"][0][30]["scope"] = {"task": "T"}
        result = self.check(args)
        self.assertEqual(result["evidence"]["test"], "unverified")
        self.assertEqual(result["items"][30]["status"], "unverifiable")
        self.assertEqual(result["steps"][2]["state"], "pending")
        self.assertEqual(result["steps"][4]["state"], "pending")

    def test_changed_config_or_missing_target_affects_only_dependent_steps(self):
        for key in ("config", "range"):
            args = example()
            del args[0]["target"][key]
            result = self.check(args)
            self.assertEqual(set(result["evidence"].values()), {"unverified"})
            self.assertEqual(result["steps"][0]["state"], "ready")
            self.assertEqual(result["steps"][2]["state"], "pending")

    def test_documented_sample(self):
        import re

        doc = (SKILL / "references/task-card.md").read_text(encoding="utf-8")
        data = [json.loads(s) for s in re.findall(r"```json\n(.*?)\n```", doc, re.S)]
        result = self.check(data)
        self.assertEqual(result["counts"], dict(restored=3, omitted=1, conflict=1, unverifiable=0))
        self.assertEqual([s["state"] for s in result["steps"]], ["ready", "blocked"])
        self.assertEqual(result["evidence"], dict(test="PASS", acceptance="unverified", release="unverified"))
