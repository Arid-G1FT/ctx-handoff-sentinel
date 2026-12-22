"""Run both existing real decision-code entry points. These are not live host/model trials."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    checks = [
        ("codex", [sys.executable, "-B", str(ROOT / "tests/compat/read_evidence.py")]),
        ("dsh", ["node", "--test", str(ROOT / "tests/compat/read-evidence.test.mjs")]),
    ]
    rows = []
    for host, cmd in checks:
        status = "not_started"
        if shutil.which(cmd[0]):
            try:
                run = subprocess.run(cmd, cwd=ROOT, timeout=120, check=False)
                status = "passed" if run.returncode == 0 else "failed"
            except subprocess.TimeoutExpired:
                status = "timeout"
            except OSError:
                status = "not_started"
        rows.append({"host": host, "status": status})
    print(json.dumps({"layer": "offline_component", "checks": rows, "native_compactions": None,
                      "active_human_minutes": None, "efficacy_verdict": None}))
    return int(any(r["status"] != "passed" for r in rows))


if __name__ == "__main__":
    sys.exit(main())
