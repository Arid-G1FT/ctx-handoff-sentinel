"""Opt-in: compare the built Codex checker and installed DSH in an ephemeral local profile."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "skill/tests"))
from test_final_delivery import FinalDeliveryTests


def launch(dsh):
    exe = Path(dsh).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="ctx52-real-") as temp:
        tmp = Path(temp)
        market = tmp / "market"
        subprocess.run([sys.executable, "-B", str(ROOT / "scripts/build_codex_plugin.py"), "--output", str(market)],
                       check=True, capture_output=True)
        home = tmp / "home"
        profile = home / "profiles/headless"
        plugin = profile / "node_modules/@local/dsh-context-guard"
        driver = plugin.with_name("ctx52-final-native")
        cwd = tmp / "synthetic-ctx52"
        cwd.mkdir()
        driver.mkdir(parents=True)
        src = ROOT / "dsh-plugin"
        pkg = json.loads((src/"package.json").read_text(encoding="utf8"))
        for name in ["package.json",*pkg["files"]]:
            f=(src/name).resolve(strict=True)
            if not f.is_file() or not f.is_relative_to(src):
                raise ValueError("invalid plugin package member")
            dest=plugin/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(f,dest)
        shutil.copyfile(ROOT/"tests/compat/final-native-driver.mjs",driver/"index.js")
        (driver/"package.json").write_text(json.dumps(dict(name="@local/ctx52-final-native",
            version="0.0.0",private=True,type="module",main="index.js")),encoding="utf8")
        (profile/"package.json").write_text(json.dumps({"name":"dsh-profile-headless","private":True,"dependencies":{},
            "dsh":{"profile":{"bundles":["@deepseek-ai/dsh-base","@deepseek-ai/dsh-headless","@local/dsh-context-guard"]}}}),encoding="utf8")
        for name in ["cordis.yml","cordis.patch.yml"]:
            (profile/name).write_text("[]\n",encoding="utf8")
        cards=tmp/"private"
        patch=tmp/"patch.yml"
        patch.write_text((ROOT/"tests/compat/dsh-native-smoke/test.patch.yml").read_text(encoding="utf8")
                         .replace("ctx46-native-smoke","ctx52-final-native").replace("autoProbe: false",
                             "autoProbe: false\n    taskCardDir: "+json.dumps(str(cards))),encoding="utf8")
        cases=[]
        flow_failures=[]
        modes=["positive", "negative", "unknown", "stale-snapshot", "scope-mismatch", "changed-artifact",
               "changed-receipt", "different-task", "commit-only", "merged-not-deployed",
               "same-bytes-same-origin", "rebound-path", "rebound-source", "renewed-origin",
               "digest-only", "pending-deploy-checklist", "resolved-deploy-checklist",
               "flow-baseline","flow-missing","flow-restored","flow-upstream-fail"]
        for idx,name in enumerate(modes):
            f=FinalDeliveryTests("test_exact_and_stage_progress")
            sid=f"ctx52-{name}"
            f.seed(tmp/f"fixture-{idx}",sid,cards)
            if name=="negative":
                f.receipts["test"]["status"]="FAIL"
                f.refresh("test")
            elif name=="unknown":
                (f.d/"proof-test.json").unlink()
            elif name in ("scope-mismatch","stale-snapshot"):
                rec=f.receipts["test"]
                if name=="scope-mismatch":
                    rec["scope"]["branch"]="other-branch"
                else:
                    rec["target"]["snapshot"]="previous"
                f.refresh("test")
            elif name=="changed-artifact":
                (f.cwd/"demo.txt").write_bytes(b"new")
            elif name=="changed-receipt":
                (f.d/"proof-test.json").write_bytes(b"{}")
            elif name=="same-bytes-same-origin":
                (f.cwd/"demo.txt").write_bytes(b"example")
            elif name in ("rebound-path","rebound-source","renewed-origin"):
                f.rebind(name!="rebound-source")
                if name=="renewed-origin":
                    for k in f.receipts:
                        f.receipts[k]["artifacts"]["document"]=f.reviewed_artifact()
                        f.refresh(k)
            elif name=="digest-only":
                for k in f.receipts:
                    f.receipts[k]["artifacts"]["document"]=f.art["artifact"]["sha256"]
                    f.refresh(k)
            elif name in ("pending-deploy-checklist","resolved-deploy-checklist"):
                f.steps[4]["requires"].append("deployment-checklist")
                if name=="resolved-deploy-checklist":
                    check=dict(id="deployment-checklist",kind="constraint",value="check health",source="checklist#1")
                    f.items.append(check)
                    f.observed.append({k:check[k] for k in ("id","value","source")})
                    f.receipts["release"]["basis"].append(check.copy())
                    f.refresh("release")
            elif name.startswith("flow-"):
                f.shared_flow(name)
            elif name=="different-task":
                f.current["scope"]=dict(f.scope,task="other")
            elif name in ("commit-only","merged-not-deployed"):
                (f.d/"proof-release.json").unlink()
                if name=="commit-only":
                    (f.d/"proof-merge.json").unlink()
            f.prepare()
            opt=[sys.executable,"-B",str(market/"ctx-guard/skill/scripts/guard.py"),"--root",str(f.cwd),
                 "--session",sid,"--final-delivery",str(cards)]
            desc=subprocess.check_output(opt,text=True,encoding="utf8").strip()
            out=json.loads(subprocess.check_output(opt+["--json"],text=True,encoding="utf8"))
            expected={"negative":"FAIL","unknown":"unverified","stale-snapshot":"historical","scope-mismatch":"historical",
                      "changed-artifact":"unverified","changed-receipt":"conflict","different-task":"unverified","digest-only":"unverified",
                      "rebound-path":"conflict","rebound-source":"conflict"}.get(name,"PASS")
            if name.startswith("flow-"):
                intended=dict(commit="PASS",merge="PASS",test="FAIL" if name=="flow-upstream-fail" else "PASS",
                              acceptance="PASS",release="unverified" if name in ("flow-missing","flow-upstream-fail") else "PASS")
                test_state="pending" if name=="flow-upstream-fail" else "ready"
                if (out["evidence"]!=intended or out["receiptEvidence"]["release"]!="PASS" or
                    out["steps"][2]["state"]!=test_state or (name=="flow-missing" and out["steps"][4]["issues"]!=["deployment-checklist"])):
                    flow_failures.append((name,out["evidence"],out["steps"][2],out["steps"][4]))
            else:
                assert out["evidence"]["test"]==expected,(name,out["evidence"])
            if name in ("commit-only","merged-not-deployed"):
                assert out["evidence"]["commit"]=="PASS" and out["evidence"]["release"]=="unverified"
                assert out["evidence"]["merge"]==("unverified" if name=="commit-only" else "PASS")
            if name in ("rebound-path","rebound-source"):
                assert set(out["evidence"].values())=={"conflict"} and set(out["receiptEvidence"].values())=={"historical"}
                assert out["steps"][-1]["state"]=="ready"
            if name=="pending-deploy-checklist":
                assert out["evidence"]["release"]=="unverified" and out["receiptEvidence"]["release"]=="PASS"
                assert "deployment-checklist" in out["next"] and out["steps"][4]["state"]=="pending"
                assert all(v=="PASS" for k,v in out["evidence"].items() if k!="release")
            if name in ("resolved-deploy-checklist","renewed-origin","same-bytes-same-origin"):
                assert set(out["evidence"].values())=={"PASS"}
            cases.append(dict(id=sid,root=str(f.cwd),kind="error" if name=="different-task" else "success",text=desc))
        data=tmp/"cases.json"
        data.write_text(json.dumps(cases),encoding="utf8")
        dest=tmp/"result.json"
        keep={"PATH","PATHEXT","SYSTEMROOT","WINDIR","COMSPEC","TEMP","TMP","LOCALAPPDATA","PROGRAMFILES","PROCESSOR_ARCHITECTURE"}
        env={k:v for k,v in os.environ.items() if k.upper() in keep}
        env.update(DSH_HOME=str(home),DSH_PERMISSION_MODE="read-only",HOME=str(tmp),USERPROFILE=str(tmp),
                   APPDATA=str(tmp/"roaming"),CTX52_RESULT=str(dest),CTX52_CASES=str(data),NO_COLOR="1")
        run=subprocess.run([str(exe),"--profile","headless","--patch",str(patch)],cwd=cwd,env=env,
                           capture_output=True,encoding="utf8",errors="replace",timeout=90)
        if run.returncode or not dest.is_file():
            raise RuntimeError((run.stdout+run.stderr)[-2600:])
        print(dest.read_text(encoding="utf8"))
        if flow_failures:
            raise AssertionError(("Both real host commands agree but violate directed prerequisites",flow_failures))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--dsh",required=True,help="existing installed DSH CLI")
    launch(parser.parse_args().dsh)
