"""Opt-in installed headless DSH + packaged Codex hook, synthetic local data and stream only."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[2]


def run(dsh):
    cli = Path(dsh).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="ctx51-synthetic-") as tmp:
        tmp = Path(tmp)
        home = tmp / "dsh-home"
        profile = home / "profiles/headless"
        plugin = profile / "node_modules/@local/dsh-context-guard"
        driver = plugin.with_name("ctx51-transfer-native")
        task = tmp / "synthetic-ctx51"
        task.mkdir()
        subprocess.run(["git", "init", "-b", "main", str(task)], check=True, capture_output=True)
        driver.mkdir(parents=True)
        # Mirror exactly the package's declared source files; tests and user data are not loaded.
        source = ROOT / "dsh-plugin"
        pkg = json.loads((source/"package.json").read_text(encoding="utf-8-sig"))
        for entry in ["package.json", *pkg["files"]]:
            src = (source / entry).resolve(strict=True)
            if not src.is_relative_to(source) or not src.is_file():
                raise ValueError(f"non-file package entry: {entry}")
            out = plugin / entry
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, out)
        shutil.copyfile(source/"test/transfer-native-driver.mjs", driver/"index.js")
        shutil.copyfile(source/"test/transfer-child.mjs",driver/"transfer-child.mjs")
        (driver/"package.json").write_text(json.dumps(dict(name="@local/ctx51-transfer-native",
             version="0.0.0",private=True,type="module",main="index.js")), encoding="utf8")
        (profile/"package.json").write_text(json.dumps({"name":"dsh-profile-headless","private":True,
             "dependencies":{},"dsh":{"profile":{"bundles":["@deepseek-ai/dsh-base","@deepseek-ai/dsh-headless","@local/dsh-context-guard"]}}}),encoding="utf8")
        for name in ["cordis.yml","cordis.patch.yml"]:
            (profile/name).write_text("[]\n",encoding="utf8")
        patch = tmp/"test.patch.yml"
        patch.write_text((ROOT/"tests/compat/dsh-native-smoke/test.patch.yml").read_text(encoding="utf8").replace("ctx46-native-smoke","ctx51-transfer-native"),encoding="utf8")
        market = tmp/"market"
        subprocess.run([sys.executable, "-B", str(ROOT/"scripts/build_codex_plugin.py"), "--output",str(market)], check=True, capture_output=True)
        receipt = tmp/"result.json"
        keep = {"PATH","PATHEXT","SYSTEMROOT","WINDIR","COMSPEC","TEMP","TMP","LOCALAPPDATA","PROGRAMFILES","PROCESSOR_ARCHITECTURE"}
        env = {k:v for k,v in os.environ.items() if k.upper() in keep}
        env.update(DSH_HOME=str(home), DSH_PERMISSION_MODE="read-only", CTX51_RECEIPT=str(receipt), HOME=str(tmp),
                   USERPROFILE=str(tmp), APPDATA=str(tmp/"roaming"), NO_COLOR="1")
        env.update(CTX51_CODEX_HOOK=str(market/"ctx-guard/skill/scripts/codex_hook.py"), CTX51_PYTHON=sys.executable,
                   CTX_GUARD_TRANSFER_DIR=str(tmp/"private-exchange"), CTX_GUARD_SOURCE_DIR=str(tmp/"native-source"), CTX_GUARD_STATE_DIR=str(tmp/"codex"))
        out = subprocess.run([str(cli),"--profile","headless","--patch",str(patch)],env=env,cwd=task,
                             capture_output=True,encoding="utf8",errors="replace",timeout=130)
        if not receipt.is_file() or out.returncode:
            raise RuntimeError((out.stdout+out.stderr)[-2600:])
        summary=json.loads(receipt.read_text(encoding="utf8"))
        # The source process has exited. No DSH log/agent survives or is opened by the receiver.
        payload={"cwd":str(task),"session_id":summary.pop("offlineRecipient"),"turn_id":"after-exit",
                 "hook_event_name":"UserPromptSubmit","prompt":"guard transfer read"}
        checked=subprocess.run([sys.executable,"-B",env["CTX51_CODEX_HOOK"]],input=json.dumps(payload),
                               env=env,cwd=task,encoding="utf8",capture_output=True,timeout=12,check=True)
        rejected=json.loads(json.loads(checked.stdout)["systemMessage"])
        if rejected.get("status")!="blocked" or rejected.get("hostState")!="unknown":
            raise RuntimeError("unreachable DSH source incorrectly accepted")
        summary["offlineDshSource"]="unknown-blocked"
        print(json.dumps(summary))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--dsh", required=True, help="path to an existing installed DSH CLI")
    run(p.parse_args().dsh)
