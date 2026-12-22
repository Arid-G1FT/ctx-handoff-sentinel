"""Public CLI and receipt checks; every record is synthetic, including human-shaped timers."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import study

HERE = Path(__file__).resolve().parent


class MeasurementChecks(unittest.TestCase):
    def setUp(self):
        self.design = study.read_json(HERE / "examples/design.json")
        self.cases = [study.read_json(HERE/"examples"/f) for f in self.design["cases"]]
        self.profile = self.design["profiles"][1]
        self.profile["mode"] = "human_field"
        self.plan = study.freeze(self.design, self.cases)
        self.arms = {r["arm"]: r for r in self.plan["assignments"] if
                     r["profile"] == self.profile["id"] and r["case"] == self.cases[0]["id"] and r["target"] == 0}

    def receipt(self, arm, intervals):
        a = self.arms[arm]
        c, pid = self.cases[0], a["id"]
        judge = {"ref": "synthetic-judge", "values": c["rubric"]}
        return {"id": pid, "fingerprint": self.plan["fingerprint"], "arm": arm,
                "profile_digest": study.digest(self.profile), "case_digest": study.digest(c), "status":"complete",
                "trace": {"complete": True, "source": "collector", "legs":[{"host":"dsh","session":pid,"events":[]}]},
                "exposure":{"complete":True,"ref":"collector","checkpoints":{
                    f"turn-{i+1}":{"input":study.digest(t),"decision":study.digest("unchanged")}
                    for i,t in enumerate(c["turns"])}},
                "stages":{"final":judge,"used":dict(judge,kind="independent_action")},
                "cost":{"ref":"wall-"+pid,"run_id":pid,"clock":"run_elapsed_s","seconds":5,
                        "output_tokens":20,"max_output_tokens":15,"tokens":100,"wait_seconds":2},
                "human_timer":{"kind":"observed_active","complete":True,"source":"stopwatch-"+pid,
                               "person":"participant-a","clock":"run_elapsed_s","run_id":pid,
                               "wall_ref":"wall-"+pid,"intervals_s":intervals}}

    def cell(self, result):
        return next(g for g in result["groups"] if g["profile"]["mode"]=="human_field" and g["target"]==0)

    def pair(self, off, on):
        return self.cell(study.score(self.plan, self.cases, [off,on]))

    def test_public_cli_impossible_hour_does_not_become_saved_minutes(self):
        prefix=[sys.executable,"-B",str(HERE/"study.py")]
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)
            def write(name,data):
                (d/name).write_text(json.dumps(data),encoding="utf-8")
            write("design.json",self.design)
            for fn,c in zip(self.design["cases"],self.cases):
                write(fn,c)
            fp=subprocess.check_output([*prefix,"freeze",str(d/"design.json"),"--out",str(d/"plan")],text=True).strip()
            off,on=self.receipt("off",[[0,3600]]),self.receipt("on",[])
            for records,valid,delta in (([off,on],0,None),([self.receipt("off",[[0,3],[2,5]]),on],1,5/60)):
                write("observed.json",records)
                result=json.loads(subprocess.check_output([*prefix,"score",str(d/"design.json"),
                    "--fingerprint",fp,"--receipts",str(d/"observed.json")],text=True))
                cell=self.cell(result)
                effect=cell["paired_vs_off"]["on"]
                self.assertEqual(delta,effect["minutes"]["mean"])
                self.assertEqual(valid,effect["minutes"]["pairs"])
                self.assertEqual((2,2-valid),(effect["minutes"]["assigned_pairs"],effect["minutes"]["unknown_pairs"]))
                self.assertEqual(24,result["assigned"])
                self.assertEqual((1,1),tuple(cell["arms"][a]["evidenced_success"] for a in ("off","on")))
                self.assertEqual(1,effect["observed_treatment_pairs"]["identical"])
                if not valid:
                    self.assertEqual(1,cell["arms"]["off"]["human_timer_status"]["outside_wall"])
                    self.assertEqual(5,cell["arms"]["off"]["known_cost"]["seconds"]["sum"])

    def test_missing_or_inconsistent_time_scope_only_loses_timing(self):
        off,on=self.receipt("off",[[0,4]]),self.receipt("on",[])
        for key,value in (("source",""),("complete",False),("kind","estimate"),("intervals_s",[[0,1],[-1,0]]),
                          ("intervals_s",[[4,3]]),("intervals_s",[[6,7]]),("intervals_s",None),
                          ("intervals_s",[[False,True]]),("clock","utc_epoch_s"),
                          ("run_id",on["id"]),("wall_ref",on["cost"]["ref"]),("person","")):
            with self.subTest(key=key,value=value):
                bad=copy.deepcopy(off); bad["human_timer"][key]=value
                cell=self.pair(bad,on)
                self.assertIsNone(cell["paired_vs_off"]["on"]["minutes"]["mean"])
                self.assertEqual(0,cell["arms"]["off"]["known_cost"]["minutes"]["observations"])
                self.assertEqual(1,cell["arms"]["off"]["evidenced_success"])
        for key,value in (("seconds",None),("run_id",on["id"]),("clock","device_ticks")):
            with self.subTest(cost=key):
                bad=copy.deepcopy(off); bad["cost"][key]=value
                self.assertIsNone(self.pair(bad,on)["paired_vs_off"]["on"]["minutes"]["mean"])
        del off["human_timer"]
        self.assertIsNone(self.pair(off,on)["paired_vs_off"]["on"]["minutes"]["mean"])

    def test_valid_zero_and_overlap_and_different_people(self):
        off,on=self.receipt("off",[[3,5],[1,4],[1,1],[1,4]]),self.receipt("on",[])
        self.assertAlmostEqual(4/60,self.pair(off,on)["paired_vs_off"]["on"]["minutes"]["mean"])
        on["human_timer"]["person"]="participant-b"
        cell=self.pair(off,on)
        self.assertIsNone(cell["paired_vs_off"]["on"]["minutes"]["mean"])
        self.assertEqual(1,cell["paired_vs_off"]["on"]["minutes"]["different_person_pairs"])
        self.assertEqual(1,cell["arms"]["on"]["known_cost"]["minutes"]["observations"])

    def test_cost_counters_and_wait_consistency(self):
        issues=(("tokens",100.25,"tokens"),("calls",True,"calls"),("interventions",-1,"interventions"),
                ("wait_seconds",5.5,"wait_seconds"),("tokens",12,"max_output_tokens"),
                ("output_tokens",10,"max_output_tokens"),("max_output_tokens",2.25,"max_output_tokens"))
        for key,value,metric in issues:
            with self.subTest(key=key,value=value):
                off,on=self.receipt("off",[]),self.receipt("on",[])
                off["cost"][key]=value
                cell=self.pair(off,on)["arms"]["off"]
                self.assertEqual(0,cell["known_cost"][metric]["observations"])
                self.assertTrue(cell["cost_issues"])
                self.assertEqual(2,cell["assigned"])
                if metric=="max_output_tokens":
                    self.assertEqual(0,cell["evidenced_success"])
        off,on=self.receipt("off",[]),self.receipt("on",[])
        off["cost"].pop("seconds")
        self.assertIsNone(self.pair(off,on)["arms"]["off"]["known_cost"]["wait_seconds"]["sum"])

    def test_conflicting_native_terminals_both_orders_and_origins(self):
        for host in ("dsh","codex"):
            field="success" if host=="dsh" else "failed"
            base={"session":"one","id":"e","origin":"forced",field:host=="dsh",
                  **({"type":"compaction/end"} if host=="dsh" else {"type":"item/completed","item_type":"contextCompaction"})}
            def run(events):
                return study.native_count({"trace":{"complete":True,"source":"capture","legs":[
                    {"host":host,"session":"one","events":events}]}},{"route":host})
            self.assertEqual(1,run([base,base]))
            for changed in (dict(base,**{field:not base[field]}),dict(base,origin="natural")):
                for pair in ([base,changed],[changed,base]):
                    with self.subTest(host=host,pair=pair), self.assertRaisesRegex(ValueError,"conflicting"):
                        run(pair)


if __name__=="__main__":
    unittest.main()
