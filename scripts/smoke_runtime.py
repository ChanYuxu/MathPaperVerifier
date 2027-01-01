#!/usr/bin/env python3
"""Exercise the real CLI with synthetic workers and actual Lean checks. No LLM call."""
from pathlib import Path
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from fixture_support import PAPER
from mathpaperverifier.core.store import Store


def main():
    destination = ROOT / ".runtime" / ("smoke-" + time.strftime("%Y%m%dT%H%M%S", time.gmtime()))
    destination.mkdir(parents=True, exist_ok=False)
    source = destination / "source"
    source.mkdir()
    (source / "paper.tex").write_text(PAPER)
    request = {"title": "Synthetic program-driven runtime check", "source_root": str(source), "entrypoint": "paper.tex",
               "agent_component": "fixture.codex", "plugins": [{"factory": "fixture_plugins:agent", "options": {}}]}
    request_file = destination / "request.json"
    request_file.write_text(json.dumps(request))
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "tests") + os.pathsep + str(ROOT / "src")}
    for name in ("CODEX_THREAD_ID", "CODEX_TURN_ID"):
        environment.pop(name, None)
    subprocess.run([str(ROOT / ".venv/bin/python"), "-c", "from pathlib import Path; Path('tests/fixture_codex.py').chmod(0o755)"], cwd=ROOT, check=True)
    run = destination / "run"
    launched = subprocess.run([str(ROOT / ".venv/bin/python"), str(ROOT / "run.py"), "start", "--request", str(request_file), "--run", str(run),
                               "--detach", "--port", "0"], cwd=destination, env=environment, text=True, capture_output=True, check=True)
    startup = json.loads(launched.stdout)
    print(json.dumps(startup), flush=True)
    try:
        deadline = time.time() + 240
        midrun_reader = False
        while time.time() < deadline:
            with urllib.request.urlopen(startup["observer"]["url"] + "api/status", timeout=10) as response:
                status = json.load(response)
            if not status["delivery_available"] and any(row["merged"] for row in status.get("node_progress", {}).values()):
                try:
                    with urllib.request.urlopen(startup["observer"]["url"] + "api/reader?binding=" + status["reader_binding"], timeout=10) as response:
                        packet = json.load(response)
                    midrun_reader |= bool(packet["data"]["lean_files"])
                except urllib.error.HTTPError as error:
                    if error.code != 409: raise
            if status["control"] in {"complete", "failed", "blocked"}:
                break
            time.sleep(.3)
        else:
            raise RuntimeError("CLI smoke test exceeded its operational timeout.")
        if status["control"] != "complete":
            raise RuntimeError(json.dumps(status["jobs"], ensure_ascii=False))
        completed = Store(run).completed()
        if status["acceptance"]["status"] != "interim" or status["usage"]["observed_sessions"]:
            raise RuntimeError("Synthetic workers produced an invalid acceptance/usage claim.")
        artifact = Path(completed["delivery"]["artifact"])
        if json.loads((artifact / "report-display.json").read_text())["status"] == "passed":
            from mathpaperverifier.pipeline.bundles import export_run
            receipt = export_run(run, destination / "public")
            if not receipt["interim"] or receipt["verdict"] != "interim" or receipt["kind"] != "delivery":
                raise RuntimeError("A synthetic publication must remain interim.")
        result = {"ok": True, "run": str(run), "report": str(artifact / "report.html"),
                  "launcher": "python run.py", "caller_thread_binding": False,
                  "lean_zip": str(artifact / "lean-project.zip"), "jobs": len(completed),
                  "quality": status["acceptance"]["status"], "midrun_reader": midrun_reader, "synthetic_sessions": status["usage"]["synthetic_sessions"],
                  "reproduction": json.loads((artifact / "reproduction.json").read_text())["ok"]}
        (ROOT / ".runtime/smoke-result.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result), flush=True)
    finally:
        for name in ("engine", "observer"):
            if name == "engine" and Store(run).control() in {"complete", "paused", "failed", "blocked", "ready"}:
                continue
            try:
                os.kill(startup[name]["pid"], signal.SIGTERM)
            except ProcessLookupError:
                pass


if __name__ == "__main__":
    main()
