"""Run identical synthetic originals through the built Codex entry and DSH registered handler."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
CHANNELS = ("commit", "merge", "test", "acceptance", "release")
STAGES = dict(zip(CHANNELS, ("commit-created", "merge-complete", "tests-executed", "independent-acceptance", "deployment-verified")))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def raw(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True).encode()


@unittest.skipUnless(shutil.which("node"), "the optional final checker requires Node")
class FinalDeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        market = Path(cls.tmp.name) / "market"
        subprocess.run([sys.executable, "-B", str(ROOT / "scripts/build_codex_plugin.py"), "--output", str(market)],
                       check=True, capture_output=True)
        cls.cli = market / "ctx-guard/skill/scripts/guard.py"

    def setUp(self):
        self.seed(Path(self.tmp.name) / self._testMethodName)

    def seed(self, base, sid="session-A", shared_cards=None):
        self.sid = sid
        self.cwd = base / "workspace"
        self.cards = shared_cards or (base / "cards")
        self.d = self.cards / sid
        self.cwd.mkdir(parents=True)
        self.d.mkdir(parents=True)
        for f in [self.cards, self.d]:
            f.chmod(0o700)
        self.scope = dict(project="demo", task="A", branch="feature")
        self.target = dict(version="v2",snapshot="tree-2",config="profile-A",range="doc")
        self.issuers = {k: k+"-provider" for k in CHANNELS}
        self.current = dict(workspace=str(self.cwd), session=sid,scope=self.scope,target=self.target,
                            delivery=dict(schema=1,author="worker",issuers=self.issuers))
        self.goal = dict(id="goal",kind="goal",source="owner#1",value="deliver a pack")
        self.rule = dict(id="decision",kind="decision",revision="2",confirmed=True,
                         source="owner#3", value="use text",replaces=["1"])
        self.art = dict(id="document",kind="material",source="workspace",value="demo.txt",
                        artifact=dict(path="demo.txt",sha256=digest(b"example")))
        (self.cwd / "demo.txt").write_bytes(b"example")
        self.claims = {}
        self.receipts = {}
        for k in CHANNELS:
            row = dict(id=k,kind="evidence",source=k+"-record",channel=k,value="check-"+k)
            self.claims[k] = row
            self.receipts[k] = dict(id=row["value"],source=row["source"],channel=k,step="step-"+k,stage=STAGES[k],status="PASS",
                 issuer=self.issuers[k],scope=self.scope.copy(),target=self.target.copy(),
                 basis=[self.goal.copy(),self.rule.copy()],artifacts={"document":self.reviewed_artifact()})
            row["proof"] = dict(file="proof-"+k+".json",step="step-"+k,artifacts=["document"])
            self.refresh(k)
        self.items = [self.goal,self.rule,self.art,*self.claims.values()]
        self.steps = [dict(id="step-"+k,value=k,requires=["goal","decision","document",k]) for k in CHANNELS]
        self.steps += [dict(id="draft",value="draft unrelated notes",requires=["goal"])]
        self.observed = [dict(id=i["id"],value=i["value"],source=i["source"],
                              **({"revision":i["revision"]} if "revision" in i else {})) for i in self.items]

    def reviewed_artifact(self):
        return {k:self.art[k] for k in ("kind","source","value")} | self.art["artifact"].copy()

    def rebind(self, rename):
        if rename:
            (self.cwd/"demo.txt").rename(self.cwd/"copy.txt")
            self.art["artifact"]["path"]="copy.txt"
            self.art["value"]="copy.txt"
        self.art["source"]="workspace-copy"
        observed=next(row for row in self.observed if row["id"]=="document")
        observed.update(source=self.art["source"],value=self.art["value"])

    def refresh(self, k):
        content = raw(self.receipts[k])
        (self.d/self.claims[k]["proof"]["file"]).write_bytes(content)
        self.claims[k]["proof"]["sha256"] = digest(content)

    def shared_flow(self, name):
        release=self.steps[4]
        release["requires"].append("test")
        if name in ("flow-missing","flow-restored"):
            release["requires"].append("deployment-checklist")
            if name=="flow-restored":
                check=dict(id="deployment-checklist",kind="constraint",source="owner#4",value="check deployment health")
                self.items.append(check)
                self.observed.append({k:check[k] for k in ("id","value","source")})
                self.receipts["release"]["basis"].append(check.copy())
                self.refresh("release")
        elif name=="flow-upstream-fail":
            self.receipts["test"]["status"]="FAIL"
            self.refresh("test")

    def prepare(self):
        def write(k,v):
            (self.d/(k+".json")).write_bytes(raw(v))
        write("current", self.current)
        write("card", dict(scope=self.scope,version=self.target["version"],items=self.items,steps=self.steps))
        write("observed", dict(scope=self.scope,version=self.target["version"],snapshot=self.target["snapshot"],
                               groups=[self.observed]))
        # A model's ledger entries, however confident, are not independent originals.
        write("receipts", {r["id"]:r for r in self.receipts.values()})
    def run_both(self, *, other=False):
        self.prepare()
        snapshot={p:p.read_bytes() for p in self.d.iterdir()}
        session="session-B" if other else "session-A"
        def call(args):
            return subprocess.run(args, capture_output=True, check=True, text=True, encoding="utf-8").stdout.strip()
        opts=[sys.executable,"-B",str(self.cli),"--root",str(self.cwd),"--session",session,
              "--final-delivery",str(self.cards)]
        report=json.loads(call(opts+["--json"]))
        response=json.loads(call(["node",str(ROOT/"tests/compat/final-command.mjs"),str(self.cwd),str(self.cards),session]))
        self.assertEqual(response["text"],call(opts))
        self.assertEqual(response["kind"],"success" if report["status"]=="checked" else "error")
        self.assertEqual(snapshot,{p:p.read_bytes() for p in self.d.iterdir()})
        return report

    def test_exact_and_stage_progress(self):
        self.assertEqual(set(self.run_both()["evidence"].values()),{"PASS"})
        for k in ["merge","release"]:
            (self.d/self.claims[k]["proof"]["file"]).unlink()
        got=self.run_both()
        self.assertEqual(got["evidence"],dict(commit="PASS",merge="unverified",test="PASS",acceptance="PASS",release="unverified"))
        self.refresh("merge")
        self.receipts["release"]["stage"]="tag-created"
        self.refresh("release")
        got=self.run_both()["evidence"]
        self.assertEqual(got["merge"],"PASS")
        self.assertEqual(got["release"],"unverified")

    def test_changed_artifact_or_receipt(self):
        (self.d/"proof-test.json").write_bytes(b"{}")
        self.assertEqual(self.run_both()["evidence"]["test"],"conflict")
        (self.cwd/"demo.txt").write_bytes(b"changed")
        got=self.run_both()
        self.assertEqual(set(got["evidence"].values()),{"unverified"})
        self.assertEqual(next(i["state"] for i in got["items"] if i["id"]=="document"),"conflict")
        self.assertEqual(got["steps"][-1]["state"],"ready")

    def test_stale_and_failed_are_distinct(self):
        for k,field in zip(CHANNELS,["version","snapshot","config","range","task"]):
            self.receipts[k]["scope" if field=="task" else "target"][field]="earlier"
            self.refresh(k)
        self.assertEqual(set(self.run_both()["evidence"].values()),{"historical"})
        self.receipts["test"].update(target=self.target.copy(),status="FAIL")
        self.refresh("test")
        self.assertEqual(self.run_both()["evidence"]["test"],"FAIL")

    def test_new_goal_and_decision_and_incomplete_target(self):
        self.goal["value"]=self.observed[0]["value"]="deliver a different pack"
        self.rule["revision"]=self.observed[1]["revision"]="3"
        self.assertEqual(set(self.run_both()["evidence"].values()),{"historical"})
        del self.target["config"]
        got=self.run_both()
        self.assertEqual(set(got["evidence"].values()),{"unverified"})
        self.assertEqual(got["steps"][-1]["state"],"ready")

    def test_missing_foreign_or_self_report(self):
        self.receipts["acceptance"]["issuer"]="worker"
        self.issuers["acceptance"]="worker"
        self.refresh("acceptance")
        self.claims["release"].pop("proof")
        self.observed=[r for r in self.observed if r["id"]!="test"]
        got=self.run_both()
        self.assertEqual([got["evidence"][k] for k in ("test","acceptance","release")],["unverified"]*3)
        self.assertEqual(got["evidence"]["commit"],"PASS")
        self.assertEqual(self.run_both(other=True)["items"],[])
        self.current["scope"]=dict(self.scope,task="foreign")
        self.assertEqual(self.run_both()["items"],[])

    def test_path_and_unreadable_original(self):
        self.art["artifact"]["path"]="../elsewhere"
        self.assertEqual(set(self.run_both()["evidence"].values()),{"unverified"})
        self.art["artifact"]["path"]="demo.txt"
        (self.cwd/"demo.txt").unlink()
        self.assertEqual(set(self.run_both()["evidence"].values()),{"unverified"})

    def test_missing_artifact_not_a_pass(self):
        self.art.pop("artifact")
        got=self.run_both()
        self.assertEqual(next(i["state"] for i in got["items"] if i["id"]=="document"),"unverified")
        self.assertEqual(set(got["evidence"].values()),{"unverified"})
        self.assertEqual(got["steps"][-1]["state"],"ready")

    def test_scoped_rules_do_not_spill_across_steps(self):
        extra=dict(id="editor-rule",kind="constraint",source="owner#4",value="use short sentences")
        self.items.append(extra)
        self.steps[-1]["requires"].append(extra["id"])
        got=self.run_both()
        self.assertEqual(got["steps"][-1]["state"],"pending")
        self.assertEqual(set(got["evidence"].values()),{"PASS"})

    def test_step_must_cover_all_deliverables(self):
        extra=dict(id="appendix",kind="material",source="workspace",value="demo2.txt",
                   artifact=dict(path="demo2.txt",sha256=digest(b"appendix")))
        self.items.append(extra)
        self.observed.append(dict(id=extra["id"],value=extra["value"],source=extra["source"]))
        (self.cwd/"demo2.txt").write_bytes(b"appendix")
        self.steps[0]["requires"].append(extra["id"])
        got=self.run_both()
        self.assertEqual(got["evidence"]["commit"],"unverified")
        self.assertEqual(got["evidence"]["test"],"PASS")

    def test_identical_bytes_are_not_an_origin_or_authority(self):
        (self.cwd/"demo.txt").write_bytes(b"example")
        self.assertEqual(set(self.run_both()["evidence"].values()),{"PASS"})
        self.rebind(True)
        r=self.run_both()
        self.assertEqual(set(r["evidence"].values()),{"conflict"})
        self.assertEqual(set(r["receiptEvidence"].values()),{"historical"})
        self.assertEqual(r["steps"][-1]["state"],"ready")
        self.receipts["test"]["artifacts"]["document"]=self.reviewed_artifact()
        self.refresh("test")
        now=self.run_both()["evidence"]
        self.assertEqual(now["test"],"PASS")
        self.assertEqual(now["acceptance"],"conflict")

    def test_same_path_rebound_source_and_legacy_digest_do_not_pass(self):
        self.rebind(False)
        self.assertEqual(set(self.run_both()["evidence"].values()),{"conflict"})
        self.art["source"]="workspace"
        next(r for r in self.observed if r["id"]=="document")["source"]="workspace"
        self.assertEqual(set(self.run_both()["evidence"].values()),{"PASS"})
        self.receipts["release"]["artifacts"]["document"]=self.art["artifact"]["sha256"]
        self.refresh("release")
        self.assertEqual(self.run_both()["evidence"]["release"],"unverified")

    def test_current_release_waits_even_with_an_exact_release_receipt(self):
        gate="deployment-checklist"
        self.steps[4]["requires"].append(gate)
        r=self.run_both()
        self.assertEqual(r["steps"][4]["state"],"pending")
        self.assertEqual(r["evidence"]["release"],"unverified")
        self.assertEqual(r["receiptEvidence"]["release"],"PASS")
        self.assertEqual([r["evidence"][c] for c in CHANNELS[:-1]],["PASS"]*4)
        self.assertEqual(r["steps"][-1]["state"],"ready")
        self.assertIn(gate,r["next"])
        self.assertNotIn("已列核对项完成",r["next"])
        self.steps[4]["requires"].remove(gate)
        self.assertEqual(set(self.run_both()["evidence"].values()),{"PASS"})

    def test_blocked_current_claim_propagates_only_to_its_consumers(self):
        self.steps[4]["requires"].append("deployment-checklist")
        self.steps.append(dict(id="announce",value="announce delivery",requires=["release"]))
        r=self.run_both()
        self.assertEqual(r["steps"][-1]["state"],"pending")
        self.assertIn("release",r["steps"][-1]["issues"])
        self.assertEqual(r["evidence"]["merge"],"PASS")

    def test_shared_result_is_input_at_release_not_output(self):
        self.shared_flow("flow-missing")
        got=self.run_both()
        self.assertEqual({k:got["evidence"][k] for k in CHANNELS},
                         dict(commit="PASS",merge="PASS",test="PASS",acceptance="PASS",release="unverified"))
        self.assertEqual(got["steps"][2]["state"],"ready")
        self.assertEqual(got["steps"][4]["state"],"pending")
        self.assertEqual(got["steps"][4]["issues"],["deployment-checklist"])
        self.assertEqual(got["receiptEvidence"]["release"],"PASS")
        self.assertIn("deployment-checklist",got["next"])
        self.steps[4]["requires"].remove("deployment-checklist")
        self.assertEqual(set(self.run_both()["evidence"].values()),{"PASS"})

    def test_shared_failure_propagates_forward_only(self):
        self.shared_flow("flow-upstream-fail")
        got=self.run_both()
        self.assertEqual(got["evidence"],dict(commit="PASS",merge="PASS",test="FAIL",acceptance="PASS",release="unverified"))
        self.assertEqual(got["receiptEvidence"]["release"],"PASS")
        self.assertEqual(got["steps"][-1]["state"],"ready")

    def test_restored_release_checklist_does_not_change_test_receipt_basis(self):
        self.shared_flow("flow-restored")
        self.assertEqual(set(self.run_both()["evidence"].values()),{"PASS"})

    def test_producer_step_is_explicit_and_pinned_by_receipt(self):
        self.steps[4]["requires"].append("test")
        self.claims["test"]["proof"].pop("step")
        self.assertEqual(self.run_both()["evidence"]["test"],"unverified")
        self.claims["test"]["proof"]["step"]="step-release"
        self.assertEqual(self.run_both()["evidence"]["test"],"unverified")
        self.claims["test"]["proof"]["step"]="step-test"
        self.assertEqual(set(self.run_both()["evidence"].values()),{"PASS"})

    def test_non_owner_command_is_rejected(self):
        p=subprocess.run(["node",str(ROOT/"tests/compat/final-command.mjs"),str(self.cwd),str(self.cards),
                          "session-A","agent"],capture_output=True,text=True,encoding="utf-8",check=True)
        self.assertEqual(json.loads(p.stdout)["kind"],"error")
