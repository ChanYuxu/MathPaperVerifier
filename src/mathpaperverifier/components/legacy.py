"""Read-only compatibility with the frozen original Verifier implementation."""
from pathlib import Path
import subprocess
import sys
import tempfile

from ..core.contracts import load_json, require
from .lean import TOOLS


def inspect_legacy(path: Path, *, subject=None):
    require(path.is_dir(), "Legacy run or export is missing.")
    if (path / "manifest.json").is_file():
        argv = [sys.executable, str(TOOLS / "research.py"), "verify-delivery", str(path)]
    else:
        state = load_json(path / "run.json")
        if subject is None:
            reports = []
            for aid, artifact in state["artifacts"].items():
                files = artifact.get("files", {})
                if len(files) == 1 and next(iter(files)).endswith(".json"):
                    candidate = load_json(path / artifact["path"] / next(iter(files)))
                    if isinstance(candidate, dict) and "nodes" in candidate and "inventory" in candidate:
                        reports.append(aid)
            require(reports, "Choose a legacy report subject explicitly.")
            subject = reports[-1]
        argv = [sys.executable, str(TOOLS / "research.py"), "acceptance-check", str(path), "--subject", subject]
    # No --save, adoption, progress update or source rewrite is performed.
    before = (path / "run.json").read_bytes() if (path / "run.json").exists() else None
    result = subprocess.run(argv, text=True, capture_output=True, timeout=120)
    require(before is None or before == (path / "run.json").read_bytes(), "Read-only legacy inspection changed the ledger.")
    require(result.returncode == 0, result.stderr.strip() or result.stdout[-2000:])
    import json
    return json.loads(result.stdout)
