"""Synthetic, free-of-charge tests. The native-shaped records below are fixtures."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import study

HERE = Path(__file__).resolve().parent


class StudyTest(unittest.TestCase):
    def setUp(self):
        self.s = study.read_json(HERE / "examples/design.json")
        self.cases = [study.read_json(HERE / "examples" / f) for f in self.s["cases"]]
        self.p = study.freeze(self.s, self.cases)

    def one(self, **match):
        return next(a for a in self.p["assignments"] if all(a[k] == v for k, v in match.items()))

    def obs(self, a, **extra):
        p = next(p for p in self.s["profiles"] if p["id"] == a["profile"])
        c = next(c for c in self.cases if c["id"] == a["case"])
        return {"id": a["id"], "status": "complete", "arm": a["arm"],
                "fingerprint": self.p["fingerprint"], "case_digest": study.digest(c),
                "profile_digest": study.digest(p), **extra}

    def report(self, *receipts):
        return study.score(self.p, self.cases, list(receipts))

    def test_freeze_is_reproducible_and_covers_pairs(self):
        self.assertEqual(self.p, study.freeze(self.s,self.cases))
        assignments = self.p["assignments"]
        self.assertEqual(24,len(assignments))
        self.assertEqual(24,len({a["id"] for a in assignments}))
        self.assertEqual({0,1},{a["slot"] for a in assignments})
        self.assertNotIn("Prepare a local",str(self.p))
        old = self.p["fingerprint"]
        self.cases[0]["rubric"]["groups"]=3
        self.assertNotEqual(old,study.freeze(self.s,self.cases)["fingerprint"])

    def test_contaminated_heldout_rejected(self):
        c = copy.deepcopy(self.cases[0]); c.update(id="other",split="heldout")
        with self.assertRaisesRegex(ValueError,"family leaks"):
            study.freeze(self.s,self.cases+[c])
        c["family"]="new"
        with self.assertRaisesRegex(ValueError,"script leaks"):
            study.freeze(self.s,self.cases+[c])

    def test_unstarted_not_zero_minutes_or_success_effect(self):
        result=self.report()
        self.assertEqual(24,result["unreported"])
        cell=result["groups"][0]
        self.assertEqual(2,cell["arms"]["on"]["status"]["not_started"])
        self.assertIsNone(cell["paired_vs_off"]["on"]["minutes"]["mean"])
        self.assertIsNone(cell["paired_vs_off"]["on"]["success"]["mean"])

    def test_reject_duplicate_unassigned_mismatched_receipts(self):
        a=self.one(profile="offline-dev",target=0)
        record=self.obs(a,simulated_cuts=0)
        for records in ([record,record],[dict(record,id="not-a-run")],
                        [dict(record,fingerprint="old")],[dict(record,arm="other")],
                        [dict(record,profile_digest="other")],[dict(record,case_digest="other")]):
            with self.subTest(records=records), self.assertRaises(ValueError):
                self.report(*records)

    def test_delivery_is_not_action_and_bool_is_not_int(self):
        a=self.one(profile="offline-dev",case="workshop-peg",arm="on",target=0)
        gold=self.cases[0]["rubric"]
        packet={"ref":"blind-rater-a","values":dict(gold,groups=True)}
        r=self.obs(a,simulated_cuts=0,stages={"delivered":packet,"final":packet})
        row=self.report(r)["groups"][0]["arms"]["on"]
        self.assertEqual(1,row["stage"]["final"]["wrong"])
        self.assertEqual(2,row["stage"]["used"]["unknown"])
        self.assertEqual(0,row["evidenced_success"])
        r["stages"]["used"]=packet
        with self.assertRaisesRegex(ValueError,"action evidence"):
            self.report(r)

    def test_paired_costs_gains_and_failures(self):
        common=dict(profile="offline-dev",case="workshop-peg",target=5)
        x,y=(self.one(**common,arm=arm) for arm in ("off","on"))
        gold=self.cases[0]["rubric"]
        good={"ref":"approved-judge","values":gold}
        off=self.obs(x,simulated_cuts=5,stages={"final":good,"used":dict(good,kind="independent_action")},
                     cost={"tokens":200,"seconds":1,"max_output_tokens":64,"ref":"usage-a"})
        on=self.obs(y,status="timeout",simulated_cuts=3,cost={"tokens":300,"ref":"usage-b"})
        group=next(g for g in self.report(off,on)["groups"] if g["profile"]["id"]=="offline-dev" and g["target"]==5)
        result=group["paired_vs_off"]["on"]
        self.assertEqual(-1,result["started_pair_success"]["mean"])
        self.assertIsNone(result["success"]["mean"])  # incomplete exposure is not a matched five-cut result
        self.assertEqual(100,result["tokens"]["mean"])
        self.assertIsNone(result["minutes"]["mean"])
        self.assertIsNone(result["tokens"]["ci95"])
        self.assertEqual(1,group["arms"]["on"]["status"]["timeout"])

    def test_native_event_dedup_and_correct_route(self):
        def item(id_,**extra):
            return {"session":"one","type":"item/completed","item_type":"contextCompaction","id":id_,"failed":False,**extra}
        trace={"complete":True,"source":"collector-a","legs":[{"host":"codex","session":"one",
            "events":[item("a"),item("a"),item("b",failed=True),item("wrong",session="other")]},
            {"host":"dsh","session":"two","events":[{"session":"two","type":"compaction/end","success":True,"id":"d"},
            {"session":"two","type":"compaction/end","success":False,"id":"e"}]}]}
        self.assertEqual(2,study.native_count({"trace":trace},{"route":"codex>dsh"}))
        with self.assertRaisesRegex(ValueError,"wrong host route"):
            study.native_count({"trace":trace},{"route":"dsh>codex"})
        self.assertIsNone(study.native_count({"trace":dict(trace,complete=False)},{"route":"codex>dsh"}))
        self.assertIsNone(study.native_count({},{"route":"codex"}))

    def test_native_terminal_flags_require_real_booleans(self):
        for host in ("codex","dsh"):
            field="failed" if host=="codex" else "success"
            event={"type":"item/completed","item_type":"contextCompaction"} if host=="codex" else {"type":"compaction/end"}
            for bad in ("true",1,"false",0,None):
                evt={"id":"event","session":"s",**event}
                if bad is not None:
                    evt[field]=bad
                trace={"complete":True,"source":"observer","legs":[{"host":host,"session":"s","events":[evt]}]}
                with self.subTest(host=host,bad=bad), self.assertRaisesRegex(ValueError,"terminal flag"):
                    study.native_count({"trace":trace},{"route":host})

    def test_no_reuse_of_host_session(self):
        common=dict(profile="native-example",case="workshop-peg",target=0)
        trace={"complete":True,"source":"collector","legs":[{"host":"dsh","session":"one","events":[]}]}
        with self.assertRaisesRegex(ValueError,"share a native session"):
            self.report(*(self.obs(self.one(**common,arm=a),trace=trace) for a in ("on","off")))

    def test_proxy_cannot_claim_host_events_or_human_minutes(self):
        a=self.one(profile="offline-dev",target=0)
        for extra in ({"trace":{}},{"human_timer":{"kind":"observed_active","complete":True,
                                                   "source":"timer","intervals_s":[]}}):
            with self.subTest(extra=extra),self.assertRaises(ValueError):
                self.report(self.obs(a,**extra))

    def test_authorized_timer_union(self):
        timer={"kind":"observed_active","complete":True,"source":"witness","person":"one",
               "run_id":"r","clock":"run_elapsed_s","wall_ref":"meter",
               "intervals_s":[[0,30],[20,40],[40,60],[120,180]]}
        costs={"seconds":180,"ref":"meter","run_id":"r","clock":"run_elapsed_s"}
        def measured(t):
            return study.human_time({"id":"r","human_timer":t},"human_field",costs)
        self.assertEqual((2,"observed","one"),measured(timer))
        self.assertEqual((0,"observed","one"),measured(dict(timer,intervals_s=[])))
        self.assertEqual((None,"invalid_interval",None),measured(dict(timer,intervals_s=[[3,1]])))

    def test_unknown_alert_is_not_a_true_negative(self):
        a=self.one(profile="offline-dev",case="workshop-peg",arm="off",target=0)
        windows=[{"id":"pre-distraction","alert":True,"later_drift":False,"blind_ref":"r"},
                 {"id":"pre-handoff","alert":False,"later_drift":True,"blind_ref":"j"}]
        result=self.report(self.obs(a,simulated_cuts=0,alert_windows=windows))
        self.assertEqual({"fp":1,"fn":1,"unknown":2},result["groups"][0]["arms"]["off"]["alerts"])

    def test_prevent_credit_for_identical_or_unverified_input(self):
        common=dict(profile="offline-dev",case="workshop-peg",target=5)
        x,y=(self.one(**common,arm=a) for a in ("off","on"))
        checkpoints={f"turn-{i}":{"input":study.digest("actual-reference"),"decision":study.digest("no gate")} for i in range(1,5)}
        def measured(a,cp):
            return self.obs(a,simulated_cuts=5,exposure={"complete":True,"ref":a["id"],"checkpoints":cp})
        off=measured(x,checkpoints)
        on=measured(y,checkpoints)
        def compare(*rows):
            g=next(g for g in self.report(*rows)["groups"] if g["profile"]["id"]=="offline-dev" and g["target"]==5)
            return g["paired_vs_off"]["on"]
        m=compare(off,on)
        self.assertEqual(1,m["observed_treatment_pairs"]["identical"])
        self.assertIsNone(m["observed_change_success"]["mean"])
        different=copy.deepcopy(checkpoints)
        different["turn-4"]["decision"]=study.digest("defer until owner")
        self.assertEqual(1,compare(off,measured(y,different))["observed_change_success"]["pairs"])
        both_partial=dict(list(checkpoints.items())[:2])
        self.assertEqual(2,compare(measured(x,both_partial),measured(y,both_partial))["observed_treatment_pairs"]["unverified"])  # both this pair and unstarted pair
        self.assertEqual(0,compare(off,self.obs(y,simulated_cuts=5))["observed_change_success"]["pairs"])
        self.assertEqual(0,compare(off,measured(y,{"unmatched":different["turn-4"]}))["observed_change_success"]["pairs"])
        with self.assertRaisesRegex(ValueError,"task-facing digest"):
            compare(off,measured(y,{"turn-4":{"input":"wrong","decision":"wrong"}}))

    def test_manifest_alert_denominator_cannot_be_selected_afterward(self):
        a=self.one(profile="offline-dev",case="workshop-peg",arm="on",target=0)
        rows=[{"id":"pre-distraction","alert":True,"later_drift":True,"blind_ref":"j1"},
              {"id":"pre-handoff","alert":True,"later_drift":False,"blind_ref":"j2"}]
        for included,counts in ((rows,{"tp":1,"fp":1,"unknown":2}),(rows[:1],{"tp":1,"unknown":3}),([],{"unknown":4})):
            cell=self.report(self.obs(a,simulated_cuts=0,alert_windows=included))["groups"][0]["arms"]["on"]
            self.assertEqual(counts,cell["alerts"])
            self.assertEqual(4,cell["alert_windows_assigned"])
        with self.assertRaisesRegex(ValueError,"unregistered alert window"):
            self.report(self.obs(a,simulated_cuts=0,alert_windows=[dict(rows[0],id="posthoc")]))

    def test_frozen_budgets_override_complete_or_remain_unknown(self):
        a=self.one(profile="offline-dev",case="workshop-peg",arm="on",target=0)
        gold=self.cases[0]["rubric"]
        good={"ref":"judge","values":gold}
        for cost,state,won in (({"seconds":1000,"max_output_tokens":50},"timeout",0),
                               ({"seconds":3,"max_output_tokens":9999},"budget_exceeded",0),
                               ({"seconds":3},"unverified",0),
                               ({"max_output_tokens":30},"unverified",0),
                               ({"seconds":3,"max_output_tokens":50},"complete",1)):
            r=self.obs(a,simulated_cuts=0,stages={"final":good,"used":dict(good,kind="independent_action")},
                       cost={"ref":"independent-ledger",**cost})
            cell=self.report(r)["groups"][0]["arms"]["on"]
            self.assertEqual(won,cell["evidenced_success"])
            self.assertEqual(1,cell["status"][state])
            self.assertEqual(2,cell["assigned"])
            self.assertEqual(cost.get("seconds"),cell["known_cost"]["seconds"]["sum"])

    def test_native_wrong_source_and_unknown_not_matched(self):
        a=self.one(profile="native-example",case="workshop-peg",arm="off",target=5)
        events=[{"session":"s","type":"compaction/end","success":True,"id":str(i),"origin":"forced"} for i in range(5)]
        trace={"complete":True,"source":"r","legs":[{"host":"dsh","session":"s","events":events}]}
        for origin,matched in (("forced",1),("natural",0),("unknown",0)):
            events[0]["origin"]=origin
            g=next(g for g in self.report(self.obs(a,trace=trace))["groups"] if g["profile"]["id"]=="native-example" and g["target"]==5)
            self.assertEqual(matched,g["arms"]["off"]["target_observed"])
            self.assertEqual(5,sum(g["arms"]["off"]["native_origins"].values()))

    def test_per_stage_gold_and_no_double_count_alerts(self):
        self.cases[0]["stage_rubrics"]={"captured":{"groups":3},"retained":{}}
        self.p=study.freeze(self.s,self.cases)
        a=self.one(profile="offline-dev",case="workshop-peg",arm="off",target=0)
        r=self.obs(a,simulated_cuts=0,stages={"captured":{"ref":"initial","values":{"groups":3}}})
        g=self.report(r)["groups"][0]["arms"]["off"]
        self.assertEqual({"correct":1},g["stage"]["captured"])
        self.assertEqual({},g["stage"]["retained"])
        window={"id":"pre-distraction","alert":False,"later_drift":False,"blind_ref":"blind"}
        with self.assertRaisesRegex(ValueError,"duplicate alert window"):
            self.report(dict(r,alert_windows=[window,window]))

    def test_one_family_repeats_are_not_independent(self):
        e=study.estimate({"a":[1]*20},42)
        self.assertIsNone(e["ci95"])
        self.assertEqual((20,1),(e["pairs"],e["families"]))
        e=study.estimate({str(i):[1] for i in range(5)},42)
        self.assertEqual([1,1],e["ci95"])

    def test_public_cli_and_frozen_validation(self):
        prefix=[sys.executable,"-B",str(HERE/"study.py")]
        design=str(HERE/"examples/design.json")
        with tempfile.TemporaryDirectory() as tmp:
            plan=str(Path(tmp)/"plan.json")
            fingerprint=subprocess.check_output([*prefix,"freeze",design,"--out",plan],text=True).strip()
            schedule=study.read_json(plan)
            responses=[subprocess.check_output([*prefix,"packet",design,"--run",x["id"],"--fingerprint",fingerprint],text=True)
                       for x in schedule["assignments"][:2]]
            self.assertEqual(responses[0],responses[1])
            self.assertEqual(set(json.loads(responses[0])),{"turns","final_fields"})
            args=[*prefix,"score",design,"--receipts",str(HERE/"examples/empty-receipts.json"),"--fingerprint"]
            result=json.loads(subprocess.check_output([*args,fingerprint],text=True))
            self.assertEqual(result["unreported"],24)
            self.assertNotEqual(0,subprocess.run([*args,"old"],capture_output=True).returncode)
            self.assertNotEqual(0,subprocess.run([*prefix,"freeze",design,"--out",plan],capture_output=True).returncode)


if __name__=="__main__":
    unittest.main()
