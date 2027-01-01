#!/usr/bin/env python3
"""Ask the installed Codex to discover repository skills; no model invocation."""
import json
from pathlib import Path
import selectors
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("collector", "prover", "verifier", "writer")


def main():
    executable = shutil.which("codex")
    if not executable:
        print(json.dumps({"ok": False, "error": "Codex CLI is not installed."}))
        return 2
    with tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen([executable, "app-server", "--listen", "stdio://"],
                                   cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=stderr, text=True, bufsize=1)
        selector = selectors.DefaultSelector()
        selector.register(process.stdout, selectors.EVENT_READ)

        def send(value):
            process.stdin.write(json.dumps(value) + "\n")
            process.stdin.flush()

        try:
            send({"id": 1, "method": "initialize", "params": {
                "clientInfo": {"name": "pmr-skill-discovery", "version": "1.0"}}})
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                if not selector.select(timeout=0.5):
                    if process.poll() is not None:
                        raise RuntimeError("Codex app-server stopped before skill discovery.")
                    continue
                line = process.stdout.readline()
                if not line:
                    raise RuntimeError("Codex app-server closed its response stream.")
                message = json.loads(line)
                if "error" in message:
                    raise RuntimeError(str(message["error"]))
                if message.get("id") == 1:
                    send({"method": "initialized"})
                    send({"id": 2, "method": "skills/list", "params": {
                        "cwds": [str(ROOT / "projects" / role) for role in ROLES],
                        "forceReload": True}})
                elif message.get("id") == 2:
                    expected = {"pmr-" + role for role in ROLES}
                    entries = []
                    for entry in message["result"]["data"]:
                        selected = [skill for skill in entry["skills"] if skill["name"] in expected
                                    and str(ROOT) in skill["path"]]
                        entries.append({"cwd": entry["cwd"],
                                        "skills": [{k: skill[k] for k in ("name", "path", "scope", "enabled")} for skill in selected],
                                        "errors": [error for error in entry.get("errors", []) if str(ROOT) in error["path"]]})
                    ok = len(entries) == 4 and all(
                        {s["name"] for s in entry["skills"] if s["enabled"]} == expected
                        and not entry["errors"] for entry in entries)
                    print(json.dumps({"ok": ok, "model_invoked": False, "entries": entries}, indent=2))
                    return 0 if ok else 2
            raise RuntimeError("Codex skill discovery exceeded its 25-second limit.")
        except (RuntimeError, OSError, ValueError, KeyError) as exc:
            print(json.dumps({"ok": False, "model_invoked": False, "error": str(exc)}, indent=2))
            return 2
        finally:
            selector.close()
            process.stdin.close()
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            process.stdout.close()


if __name__ == "__main__":
    raise SystemExit(main())
