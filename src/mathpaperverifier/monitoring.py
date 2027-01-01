"""Bounded read-only host/process observations; absent samples remain unknown."""
import importlib.util
import os
from pathlib import Path
import threading
import time

from .core.contracts import load_json
from .core.store import Store

_lock, _samplers, _cached = threading.Lock(), {}, {}


def sample(run):
    with _lock:
        stamp = time.monotonic()
        key = str(run)
        if key in _cached and stamp - _cached[key][0] < 3:
            return _cached[key][1]
        from .project import ROOT
        if "module" not in _samplers:
            spec = importlib.util.spec_from_file_location("mpv_frozen_resource_sampler", ROOT / "vendor/pmr_v1/scripts/verifier_resources.py")
            module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
            _samplers.update(module=module, host=module.MachineSampler())
        module = _samplers["module"]
        machine, processes = _samplers["host"].sample(run), []
        for row in Store(run).jobs(with_results=False):
            if row["state"] != "running":
                continue
            work = run / "work" / row["attempt"]
            for base, directories, files in os.walk(work):
                directories[:] = [name for name in directories if name not in {"project", "isolated-project", ".lake", ".git", "reproduction-project", "reproduction-source"}]
                if "receipt.json" not in files:
                    continue
                try:
                    receipt = load_json(Path(base) / "receipt.json")
                    if receipt.get("ended") is not None or not receipt.get("pid"):
                        continue
                    sampler = _samplers.setdefault((key, receipt["pid"]), module.CommandSampler())
                    result = sampler.sample(receipt, receipt["cwd"], run)
                    if result["process"]:
                        processes.append({"job": row["id"], **result["process"]})
                except (ValueError, OSError, KeyError):
                    continue
        storage = module.try_read(lambda: module.workspace_storage(run))
        result = {"machine": machine, "workspace": storage, "processes": processes,
                  "project_memory_bytes": sum(row["memory_bytes"] for row in processes) if processes else None,
                  "project_cpu_percent": sum(row["cpu_percent"] for row in processes if row["cpu_percent"] is not None) if processes else None,
                  "cpu_basis": "process CPU percentages use one logical core = 100%; normalize by host core count for the bar",
                  "memory_basis": "sum of observed process RSS; shared pages may be counted more than once", "sampled_at": time.time()}
        _cached[key] = (stamp, result)
        return result
