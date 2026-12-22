"""Opt-in installed DSH smoke: fresh synthetic cwd/profile, no copied creds, remote provider, or real write."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]


def run(dsh, budget=False, field_event=None):
    cli = Path(dsh).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="ctx50-synthetic-") as tmp:
        tmp = Path(tmp)
        home = tmp / "dsh-home"
        profile = home / "profiles/headless"
        plugin = profile / "node_modules/@local/dsh-context-guard"
        driver = plugin.with_name("ctx50-bounded-native")
        task = tmp / "synthetic-ctx50"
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
        shutil.copyfile(source/"test/bounded-native-driver.mjs", driver/"index.js")
        (driver/"package.json").write_text(json.dumps(dict(name="@local/ctx50-bounded-native",
             version="0.0.0",private=True,type="module",main="index.js")), encoding="utf8")
        (profile/"package.json").write_text(json.dumps({"name":"dsh-profile-headless","private":True,
             "dependencies":{},"dsh":{"profile":{"bundles":["@deepseek-ai/dsh-base","@deepseek-ai/dsh-headless","@local/dsh-context-guard"]}}}),encoding="utf8")
        for name in ["cordis.yml","cordis.patch.yml"]:
            (profile/name).write_text("[]\n",encoding="utf8")
        patch = tmp/"test.patch.yml"
        config = "autoProbe: true\n    probeDelayMs: 0" + ("\n    backgroundProbe: false" if budget else "")
        patch.write_text((ROOT/"tests/compat/dsh-native-smoke/test.patch.yml").read_text(encoding="utf8").replace("ctx46-native-smoke","ctx50-bounded-native").replace("autoProbe: false",config),encoding="utf8")
        receipt = tmp/"result.json"
        keep = {"PATH","PATHEXT","SYSTEMROOT","WINDIR","COMSPEC","TEMP","TMP","LOCALAPPDATA","PROGRAMFILES","PROCESSOR_ARCHITECTURE"}
        env = {k:v for k,v in os.environ.items() if k.upper() in keep}
        env.update(CTX50_FIELD_EVENT=field_event or "", CTX50_BUDGET="1" if budget else "0", DSH_HOME=str(home), DSH_PERMISSION_MODE="read-only", CTX50_RECEIPT=str(receipt), HOME=str(tmp),
                   USERPROFILE=str(tmp), APPDATA=str(tmp/"roaming"), NO_COLOR="1")
        out = subprocess.run([str(cli),"--profile","headless","--patch",str(patch)],env=env,cwd=task,
                             capture_output=True,encoding="utf8",errors="replace",timeout=65)
        if not receipt.is_file() or out.returncode:
            raise RuntimeError((out.stdout+out.stderr)[-2600:])
        print(receipt.read_text(encoding="utf8"))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--dsh", required=True, help="path to an existing installed DSH CLI")
    p.add_argument("--budget", action="store_true", help="exercise actual foreground automatic scheduling with a scripted model")
    p.add_argument("--field-event", choices=["future-prefix","future-suffix","pointer","unmatched","source-from","source-cover","declarative","wrong-old"], help="verify task-scoped recovery through a real surface replacement")
    args = p.parse_args()
    run(args.dsh, args.budget, args.field_event)
