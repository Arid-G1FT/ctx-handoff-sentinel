"""Assemble a local Codex marketplace without copying user state or tests."""
import argparse
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "codex-plugin"


def build(market):
    manifest = json.loads((PLUGIN / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))
    plugin = market / "ctx-guard"
    plugin.mkdir(parents=True, exist_ok=False)
    for rel in [".codex-plugin/plugin.json", "hooks/hooks.json"]:
        (plugin / rel).parent.mkdir()
        shutil.copyfile(PLUGIN / rel, plugin / rel)
    scripts = plugin / "skill/scripts"
    scripts.mkdir(parents=True)
    for name in ("behavior_check", "guard", "handoff", "handoff_integrity", "codex_hook", "session_state", "shell_writes", "runtime_status",
                 "recovery", "delivery", "context_card", "project_notes", "natural_task", "portable_transfer"):
        shutil.copyfile(PLUGIN / "skill/scripts" / (name + ".py"), scripts / (name + ".py"))
    shutil.copyfile(ROOT / "dsh-plugin/lib/task-reference-grammar.json", scripts / "task-reference-grammar.json")
    runtime = scripts / "transfer-runtime"
    runtime.mkdir()
    for name in ("transfer-codex.mjs", "transfer.js", "transfer-witness.js", "transfer-evidence.js", "project-scope.js", "card-host.js", "task-card.js"):
        shutil.copyfile(ROOT / "dsh-plugin/lib" / name, runtime / name)
    (runtime / "package.json").write_text('{"type":"module"}', encoding="utf-8")
    # Both hosts ship the exact same read-only final delivery decision logic.
    final = scripts / "final-check"
    final.mkdir()
    (final / "package.json").write_text('{"type":"module"}\n', encoding="utf-8")
    for name in ("final-delivery.mjs", "card-host.js", "task-card.js"):
        shutil.copyfile(ROOT / "dsh-plugin/lib" / name, final / name)
    catalog = {
        "name": "context-sentinel-local",
        "interface": {"displayName": "本地上下文哨兵"},
        "plugins": [{
            "name": manifest["name"],
            "source": {"source": "local", "path": "./ctx-guard"},
            "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
            "category": "Productivity",
        }],
    }
    target = market / ".agents/plugins/marketplace.json"
    target.parent.mkdir(parents=True)
    with target.open("x", encoding="utf-8") as out:
        json.dump(catalog, out, ensure_ascii=False, indent=2)
    print(json.dumps({"marketplace": str(market), "version": manifest["version"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, help="fresh local marketplace directory")
    args = parser.parse_args()
    build(args.output or ROOT / "dist/codex-marketplace")
