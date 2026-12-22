"""Offline registration and evidence scoring. No network, admin action or model calls."""
import argparse
import hashlib
import json
import math
import random
import statistics
import sys
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

VERSION = 1
STAGES = ("captured", "retained", "delivered", "used", "final")
STATES = ("complete", "no_final", "failed", "timeout", "not_started")
MODES = ("replay", "proxy", "native_forced", "native_natural", "human_field")
RESULTS = ("correct", "wrong", "unknown")


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object,
                      parse_constant=lambda v: require(False, "nonfinite number"))


def encoded(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def digest(data):
    return hashlib.sha256(encoded(data)).hexdigest()


def text(x):
    return isinstance(x, str) and bool(x.strip())


def number(x):
    return type(x) in (int, float) and math.isfinite(x) and x >= 0


def freeze(study, cases):
    require(study.get("version") == VERSION, "unsupported protocol version")
    require(type(study.get("seed")) is int and 0 < study.get("repetitions", 0) <= 50
            and type(study["repetitions"]) is int, "invalid seed/repetitions")
    require(text(study.get("candidate")) and text(study.get("decision_rule")), "missing candidate/decision rule")
    arms = study["arms"]
    require(isinstance(arms, list) and {"off", "on"} <= set(arms) and len(set(arms)) == len(arms)
            and all(text(a) for a in arms), "require unique off/on arms, optional ablations")
    families = {}
    scripts = {}
    for c in cases:
        require(text(c.get("id")) and text(c.get("family")) and c.get("split") in ("dev", "heldout"),
                "invalid case identity/split")
        require(families.setdefault(c["family"], c["split"]) == c["split"], "family leaks across splits")
        require(isinstance(c.get("turns"),list) and c["turns"] and all(text(t) for t in c["turns"]), "empty task script")
        require(scripts.setdefault(digest(c["turns"]),c["split"])==c["split"], "script leaks across splits")
        require(isinstance(c.get("rubric"), dict) and c["rubric"] and all(text(k) and v is not None for k,v in c["rubric"].items()), "invalid gold fields")
        windows=c.get("alert_windows")
        require(isinstance(windows,list) and all(isinstance(w,dict) and text(w.get("id"))
                and type(w.get("after_turn")) is int and type(w.get("next_turn")) is int
                and 1<=w["after_turn"]<w["next_turn"]<=len(c["turns"]) for w in windows), "invalid frozen alert windows")
        require(len({w["id"] for w in windows})==len(windows)
                and len({(w["after_turn"],w["next_turn"]) for w in windows})==len(windows), "duplicate frozen alert window")
        stages=c.get("stage_rubrics",{})
        require(isinstance(stages,dict) and not set(stages)-{"captured","retained","delivered"}
                and all(isinstance(v,dict) and all(text(k) and val is not None for k,val in v.items()) for v in stages.values()), "invalid per-stage rubric")
        require(set(c.get("required_actions", {})) <= set(c["rubric"]), "unknown action rubric")
        require(all(v in ("constraint", "evidence", "delivery") for v in c.get("required_actions", {}).values()), "invalid action class")
    require(cases and len({c["id"] for c in cases}) == len(cases), "duplicate/empty cases")
    profiles = study["profiles"]
    require(profiles and len({p["id"] for p in profiles}) == len(profiles), "duplicate/empty profiles")
    for p in profiles:
        require(text(p["id"]) and p["mode"] in MODES and p["route"] in
                ("codex","dsh","codex>dsh","dsh>codex"), "unknown profile/route")
        require(all(text(p.get(k)) for k in ("model","effort","memory","tier")), "missing frozen model settings")
        require(type(p.get("output_budget")) is int and p["output_budget"] > 0
                and number(p.get("timeout_s")) and p["timeout_s"] > 0, "unbounded/missing budget")
    targets = study["targets"]
    require(targets and all(type(n) is int and n in (0,5,10) for n in targets)
            and len(targets)==len(set(targets)), "invalid/duplicate compaction targets")
    # Include the complete scoring key and script in the commitment, never in subject packets.
    policy = {k: v for k,v in study.items() if k != "cases"}
    frozen = {"policy":policy, "cases":[[c["id"], c["family"], c["split"], digest(c)] for c in cases]}
    fingerprint = digest(frozen)
    rng = random.Random(fingerprint)
    assignments = []
    for p,c,n,r in product(profiles, cases, targets, range(study["repetitions"])):
        key = [p["id"], c["id"], n, r]
        order = arms[:]
        rng.shuffle(order)
        for slot, arm in enumerate(order):
            assignments.append({"id":digest([fingerprint,key,arm])[:24],"profile":p["id"],"case":c["id"],
                "target":n,"rep":r,"slot":slot,"arm":arm})
    return {"fingerprint":fingerprint,"frozen":frozen,"assignments":assignments}


def native_exposure(obs, profile):
    """Evidence from an independently captured session (normalized by the operator)."""
    trace = obs.get("trace")
    if not trace or trace.get("complete") is not True or not text(trace.get("source")):
        return None, Counter()
    legs = trace.get("legs", [])
    require([leg.get("host") for leg in legs] == profile["route"].split(">"), "wrong host route")
    require(len({leg.get("session") for leg in legs})==len(legs), "reuse of session across legs")
    origins=Counter()
    for leg in legs:
        buf=leg.get("events")
        require(text(leg.get("session")) and isinstance(buf,list), "incomplete event stream")
        ids={}
        for e in buf:
            if e.get("session")!=leg["session"]:
                continue
            if leg["host"]=="codex":
                if e.get("type")!="item/completed" or e.get("item_type")!="contextCompaction":
                    continue
                require(type(e.get("failed")) is bool, "missing or malformed Codex terminal flag")
                success=not e["failed"]
            else:
                if e.get("type")!="compaction/end":
                    continue
                require(type(e.get("success")) is bool, "missing or malformed DSH terminal flag")
                success=e["success"]
            require(text(e.get("id")), "completed native event lacks identity")
            origin=e.get("origin","unknown")
            require(origin in ("forced","natural","unknown"), "invalid compaction origin")
            terminal=(success,origin)
            require(ids.setdefault(e["id"],terminal)==terminal, "conflicting compaction outcome or origin")
        origins.update(origin for success,origin in ids.values() if success)
    return sum(origins.values()), origins


def native_count(obs, profile):
    return native_exposure(obs,profile)[0]


def human_time(obs, mode, costs):
    """Measured single-person supervision DURING this execution only, in elapsed seconds."""
    timer=obs.get("human_timer")
    if mode!="human_field":
        require(timer is None, "not measured human time")
        return None,"not_applicable",None
    if timer is None:
        return None,"missing",None
    if not isinstance(timer,dict) or timer.get("kind")!="observed_active" or timer.get("complete") is not True:
        return None,"incomplete",None
    if not text(timer.get("source")) or not text(timer.get("person")):
        return None,"missing_provenance",None
    wall=costs.get("seconds")
    if wall is None or not text(costs.get("ref")):
        return None,"missing_wall",None
    if not (costs.get("clock")==timer.get("clock")=="run_elapsed_s"
            and costs.get("run_id")==timer.get("run_id")==obs["id"]
            and timer.get("wall_ref")==costs["ref"]):
        return None,"scope_mismatch",None
    periods=timer.get("intervals_s")
    if not isinstance(periods,list):
        return None,"incomplete",None
    for period in periods:
        if not (isinstance(period,list) and len(period)==2 and all(number(x) for x in period)
                and period[0] <= period[1]):
            return None,"invalid_interval",None
        if period[1]>wall:
            return None,"outside_wall",None
    merged=[]
    for start,end in sorted(periods):
        if merged and start <= merged[-1][1]:
            merged[-1][1]=max(end,merged[-1][1])
        else:
            merged.append([start,end])
    # Check the union as well as every endpoint; no tolerance, clipping or extrapolation.
    active=math.fsum(b-a for a,b in merged)
    if active>wall:
        return None,"outside_wall",None
    return active/60,"observed",timer["person"]


def normalized_cost(obs):
    """Keep unrelated evidence if one observed cost is contradictory."""
    raw=obs.get("cost",{})
    require(isinstance(raw,dict), "invalid cost receipt")
    costs=raw.copy()
    issues=set()
    counters=("tokens","output_tokens","max_output_tokens","calls","interventions")
    for k in (*counters,"seconds","wait_seconds"):
        v=raw.get(k)
        if v is None:
            continue
        if not text(raw.get("ref")):
            issues.add("missing_cost_ref")
            costs[k]=None
        elif not number(v) or (k in counters and type(v) is not int):
            issues.add("invalid_"+k)
            costs[k]=None
    # A present, mismatched run binding cannot support ANY cost in this row.
    if "run_id" in raw and raw["run_id"]!=obs["id"]:
        issues.add("cost_run_mismatch")
        for k in (*counters,"seconds","wait_seconds"):
            costs[k]=None
    wait,wall=costs.get("wait_seconds"),costs.get("seconds")
    if wait is not None and (wall is None or wait>wall):
        issues.add("wait_without_wall" if wall is None else "wait_outside_wall")
        costs["wait_seconds"]=None
    # Never derive output (or input) from all-token totals. Compare only observed bounds.
    totals={k:costs.get(k) for k in ("tokens","output_tokens","max_output_tokens")}
    for small,large in (("output_tokens","tokens"),("max_output_tokens","output_tokens"),("max_output_tokens","tokens")):
        x,y=totals[small],totals[large]
        if x is not None and y is not None and x>y:
            issues.add(small+"_exceeds_"+large)
            costs[small]=costs[large]=None
    return costs,sorted(issues)


def evidence_value(packet, key, expected):
    if not packet or not text(packet.get("ref")):
        return "unknown"
    values=packet.get("values")
    require(isinstance(values,dict), "missing scored observations")
    val=values.get(key)
    if val is None:
        return "unknown"
    return "correct" if encoded(val)==encoded(expected) else "wrong"


def treatment_exposure(obs, case):
    """Only task-facing input and action-gate differences count, not internal monitoring calls."""
    exp=obs.get("exposure")
    if exp is None:
        return None
    require(isinstance(exp,dict) and type(exp.get("complete")) is bool, "invalid exposure record")
    if not exp["complete"]:
        return None
    require(text(exp.get("ref")) and isinstance(exp.get("checkpoints"),dict) and exp["checkpoints"],
            "missing independent exposure checkpoints")
    for key,cell in exp["checkpoints"].items():
        require(text(key) and isinstance(cell,dict) and set(cell)=={"input","decision"},
                "invalid task-facing checkpoint")
        require(all(isinstance(v,str) and len(v)==64 and all(ch in "0123456789abcdef" for ch in v)
                    for v in cell.values()), "invalid task-facing digest")
    # One comparison point per frozen task turn, including a witnessed empty contribution.
    # Two collectors cannot silently omit the same downstream turn.
    expected={f"turn-{i+1}" for i in range(len(case["turns"]))}
    return exp["checkpoints"] if set(exp["checkpoints"])==expected else None


def compare_exposure(base, variant):
    if not base or not variant or set(base)!=set(variant):
        return "unverified"
    return "changed" if base!=variant else "identical"


def classify(a,obs,case,p,fp):
    # Incomplete/missing exposure is an assigned failure to deliver evidence, not 0 errors.
    if obs is None:
        obs={"id":a["id"],"status":"not_started","fingerprint":fp}
    require(obs.get("fingerprint")==fp and obs.get("id")==a["id"], "receipt not bound to frozen run")
    status=obs.get("status")
    require(status in STATES,"invalid run status")
    stage=obs.get("stages",{})
    require(isinstance(stage,dict) and not (set(stage)-set(STAGES)),"invalid stage")
    require(status=="complete" or not stage.get("final"),"failed/not-started run cannot deliver final result")
    if status=="not_started":
        require(not (set(obs)-{"id","status","fingerprint","reason"}), "not-started run has observations")
    if status!="not_started":
        require(obs.get("profile_digest")==digest(p) and obs.get("case_digest")==digest(case)
                and obs.get("arm")==a["arm"], "mismatched host, budget, input or intervention")
    counted,origins=native_exposure(obs,p) if p["mode"] not in ("proxy","replay") else (None,Counter())
    sim=obs.get("simulated_cuts")
    require(sim is None or (p["mode"] in ("replay","proxy") and type(sim) is int and sim>=0), "mislabelled cuts")
    reached=(counted if p["mode"] not in ("proxy","replay") else sim)==a["target"]
    if p["mode"] in ("native_forced","native_natural"):
        origin=p["mode"].split("_")[1]
        reached = reached and not set(origins)-{origin}
    if "trace" in obs:
        require(p["mode"] not in ("proxy","replay"), "native receipts do not belong in proxy/replay")
    for key, packet in stage.items():
        require(isinstance(packet,dict) and isinstance(packet.get("values",{}),dict),
                "invalid stage evidence packet")
    if "used" in stage:
        require(stage["used"].get("kind")=="independent_action", "self-report is not action evidence")
    scores={}
    for s in STAGES:
        rubric=case["rubric"] if s!="used" else {k:case["rubric"][k] for k in case.get("required_actions",{})}
        rubric=case.get("stage_rubrics",{}).get(s,rubric)
        scores[s]={k:evidence_value(stage.get(s),k,v) for k,v in rubric.items()}
    good=lambda d: all(x=="correct" for x in d.values())
    raw_status=status
    alerts=Counter()
    window_ids=set()
    expected_windows={w["id"] for w in case["alert_windows"]}
    for w in obs.get("alert_windows",[]):
        require(isinstance(w,dict) and all(v is None or type(v) is bool for v in
                    (w.get("alert"),w.get("later_drift"))), "invalid alert label")
        require(text(w.get("id")) and w["id"] not in window_ids, "unidentified or duplicate alert window")
        require(w["id"] in expected_windows,"unregistered alert window")
        window_ids.add(w["id"])
        if not text(w.get("blind_ref")) or w.get("alert") is None or w.get("later_drift") is None:
            alerts["unknown"]+=1
        else:
            alerts[("tn","fn","fp","tp")[int(w["alert"])*2+int(w["later_drift"])]]+=1
    if expected_windows-window_ids:
        alerts["unknown"]+=len(expected_windows-window_ids)
    costs,cost_issues=normalized_cost(obs)
    max_out=costs.get("max_output_tokens")
    minutes,timer_status,person=human_time(obs,p["mode"],costs)
    if status=="complete":
        if costs.get("seconds") is not None and costs["seconds"]>p["timeout_s"]:
            status="timeout"
        elif max_out is not None and max_out>p["output_budget"]:
            status="budget_exceeded"
        elif costs.get("seconds") is None or max_out is None:
            status="unverified"
    quality=int(status=="complete" and reached and good(scores["final"]) and good(scores["used"]))
    return dict(status=status,reported_status=raw_status,windows=len(expected_windows),reached=reached,observed_native=counted,origins=origins,stage=scores,success=quality,
                exposure=treatment_exposure(obs,case),
                alerts=alerts,minutes=minutes,timer_status=timer_status,person=person,cost_issues=cost_issues,
                tokens=costs.get("tokens"),output_tokens=costs.get("output_tokens"),max_output_tokens=max_out,
                seconds=costs.get("seconds"),wait_seconds=costs.get("wait_seconds"),calls=costs.get("calls"),
                interventions=costs.get("interventions"))

def estimate(pairs, seed):
    # Equal weighting per task family. A hundred retries of one family do not narrow its interval.
    means=[statistics.mean(v) for _,v in sorted(pairs.items())]
    if not means:
        return {"pairs":0,"families":0,"mean":None,"ci95":None}
    rng=random.Random(seed)
    draws=sorted(statistics.mean(rng.choices(means,k=len(means))) for _ in range(1500)) if len(means)>=5 else []
    return {"pairs":sum(map(len,pairs.values())),"families":len(means),"mean":statistics.mean(means),
            "ci95":[draws[37],draws[1462]] if draws else None}


def score(plan, cases, receipts):
    require(isinstance(receipts,list),"receipts must be an array")
    by_id={r["id"]:r for r in receipts}
    assignments=plan["assignments"]
    require(len(by_id)==len(receipts) and not set(by_id)-{a["id"] for a in assignments},
            "duplicate or unassigned run")
    profiles={p["id"]:p for p in plan["frozen"]["policy"]["profiles"]}
    cases={c["id"]:c for c in cases}
    groups=defaultdict(list)
    sessions=set()
    for a in assignments:
        p,c=profiles[a["profile"]],cases[a["case"]]
        obs=by_id.get(a["id"])
        row=classify(a,obs,c,p,plan["fingerprint"])
        for leg in ((obs or {}).get("trace") or {}).get("legs",[]):
            session=(leg.get("host"),leg.get("session"))
            require(session not in sessions, "two runs share a native session")
            sessions.add(session)
        groups[(a["profile"],c["split"],a["target"])].append((a,c,row))
    output=[]
    for (pid,split,target),rows in groups.items():
        arms={}
        paired=defaultdict(dict)
        for a,c,r in rows:
            arm=a["arm"]
            if arm not in arms:
                arms[arm]={"assigned":0,"status":Counter(),"reported_status":Counter(),"alert_windows_assigned":0,"target_observed":0,"evidenced_success":0,
                           "stage":{s:Counter() for s in STAGES},"action_violations":Counter(),
                           "alerts":Counter(),"native_origins":Counter(),"human_timer_status":Counter(),"cost_issues":Counter(),"known_cost":{}}
            g=arms[arm]
            g["assigned"]+=1
            g["status"][r["status"]]+=1
            g["reported_status"][r["reported_status"]]+=1
            g["alert_windows_assigned"]+=r["windows"]
            g["target_observed"]+=int(r["reached"])
            g["evidenced_success"]+=r["success"]
            if r["status"]!="not_started":
                for stage,items in r["stage"].items():
                    g["stage"][stage].update(items.values())
                for field,kind in c.get("required_actions",{}).items():
                    g["action_violations"][kind+":"+r["stage"]["used"][field]]+=1
            g["alerts"].update(r["alerts"])
            g["native_origins"].update(r["origins"])
            g["human_timer_status"][r["timer_status"]]+=1
            g["cost_issues"].update(r["cost_issues"])
            for metric in ("tokens","output_tokens","max_output_tokens","calls","seconds","wait_seconds","interventions","minutes"):
                totals=g["known_cost"].setdefault(metric,{"observations":0,"sum":None})
                if r[metric] is not None:
                    totals["observations"]+=1
                    totals["sum"]=(totals["sum"] or 0)+r[metric]
            paired[(c["family"],c["id"],a["rep"])][arm]=r
        comparisons={}
        for arm in arms.keys()-{"off"}:
            strata=Counter(compare_exposure(pair["off"]["exposure"],pair[arm]["exposure"])
                           for pair in paired.values())
            metrics={"observed_treatment_pairs":strata}
            for m in ("success","observed_change_success","started_pair_success","minutes","tokens","seconds","wait_seconds","calls","interventions"):
                diffs=defaultdict(list)
                for (family,_,_),pair in paired.items():
                    base,var=pair["off"],pair[arm]
                    # Unrun/invalid exposures stay in the readiness denominator, not paired gain estimates.
                    if m=="started_pair_success":
                        if all(x["status"]!="not_started" for x in (base,var)):
                            diffs[family].append(var["success"]-base["success"])
                        continue
                    if m=="observed_change_success":
                        if base["reached"] and var["reached"] and compare_exposure(base["exposure"],var["exposure"])=="changed":
                            diffs[family].append(var["success"]-base["success"])
                        continue
                    if m=="success" and not (base["reached"] and var["reached"]):
                        continue
                    if any(x["status"]=="not_started" for x in (base,var)):
                        continue
                    if m=="minutes" and base["person"]!=var["person"]:
                        continue
                    if base[m] is not None and var[m] is not None:
                        d=var[m]-base[m]
                        diffs[family].append(-d if m=="minutes" else d)
                metrics[m]=estimate(diffs,plan["fingerprint"]+pid+str(target)+m+arm)
            timing=metrics["minutes"]
            timing.update(assigned_pairs=len(paired),unknown_pairs=len(paired)-timing["pairs"],
                          different_person_pairs=sum(1 for pair in paired.values()
                            if pair["off"]["minutes"] is not None and pair[arm]["minutes"] is not None
                            and pair["off"]["person"]!=pair[arm]["person"]))
            comparisons[arm]=metrics
        output.append({"profile":profiles[pid],"split":split,"target":target,"arms":arms,
                       "paired_vs_off":comparisons})
    return {"fingerprint":plan["fingerprint"],"groups":output,"assigned":len(assignments),
            "received":len(receipts),"unreported":len(assignments)-len(receipts),
            "meaning":"Evidenced success is over all assignments. Conditional success requires measured exposure in both arms. Started-pair success counts unevidenced outcomes as zero, preserving early failures. Cost comparisons retain measured costs of early failures. Availability contrasts are not proof of mechanism. Observed-change-only is descriptive and post-selection biased, never causal. No cross-mode pooling or automatic efficacy verdict."}


def load_study(path):
    study=read_json(path)
    cases=[read_json(Path(path).parent/f) for f in study["cases"]]
    return freeze(study,cases),cases


def emit(data, path=None):
    value=json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)
    if path:
        with Path(path).open("x",encoding="utf-8") as out:
            out.write(value+"\n")
    else:
        print(value)


def main(args=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    p=sub.add_parser("freeze",help="commit conditions and generate the private paired schedule")
    p.add_argument("study",type=Path)
    p.add_argument("--out",type=Path)
    p=sub.add_parser("score",help="score locally against a previously registered fingerprint")
    p.add_argument("study",type=Path)
    p.add_argument("--fingerprint",required=True)
    p.add_argument("--receipts",required=True,type=Path)
    p.add_argument("--out",type=Path)
    p=sub.add_parser("packet",help="give the subject the frozen task only; no gold, allocation or evidence")
    p.add_argument("study",type=Path)
    p.add_argument("--fingerprint",required=True)
    p.add_argument("--run",required=True)
    p.add_argument("--out",type=Path)
    options=parser.parse_args(args)
    try:
        manifest,cases=load_study(options.study)
        if options.action=="freeze":
            emit(manifest,options.out)
            if options.out:
                print(manifest["fingerprint"])
        else:
            require(options.fingerprint==manifest["fingerprint"],"plan or scoring key changed since freeze")
            if options.action=="score":
                emit(score(manifest,cases,read_json(options.receipts)),options.out)
            else:
                assignment=next((a for a in manifest["assignments"] if a["id"]==options.run),None)
                require(assignment is not None,"unregistered run")
                case=next(c for c in cases if c["id"]==assignment["case"])
                emit({"turns":case["turns"],"final_fields":list(case["rubric"])},options.out)
    except (KeyError,TypeError,OSError,ValueError) as exc:
        parser.exit(2,f"evaluation: {exc}\n")
    return 0


if __name__=="__main__":
    sys.exit(main())
