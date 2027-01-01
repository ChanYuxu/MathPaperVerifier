#!/usr/bin/env python3
"""Compare machine checks on one actual checked snapshot; no model calls."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mathpaperverifier.components.lean import LeanAudit, run_audit
from mathpaperverifier.core.contracts import Context, Task, digest, load_json, require, write_json
from mathpaperverifier.core.files import freeze_tree, inside, verify_tree
from mathpaperverifier.core.store import Store
from mathpaperverifier.core.environment import binding_value


def same_bindings(before, after):
    return before.keys() == after.keys() and all(
        before[nid].keys() == after[nid].keys() and
        all(binding_value(before[nid], key) == binding_value(after[nid], key) for key in before[nid])
        for nid in before)


def benchmark(run, job, output, subject=None):
    require(not output.exists(), "Use a new benchmark directory.")
    selected = Store(run).checkpoint(subject or job)
    checked = selected[job]; spec = checked["spec"]
    require(spec["stage"] == 3 and checked["result"]["data"].get("ok"), "Choose a completed checked statement snapshot.")
    verify_tree(Path(checked["artifact"]), checked["manifest"])
    candidate = selected[spec["options"]["project_job"]]
    require(not candidate["result"]["data"]["repairs"], "This matched check benchmark expects a snapshot without repair records.")
    output.mkdir(parents=True)
    source = inside(Path(checked["artifact"]), checked["result"]["data"]["project"])
    frozen = freeze_tree(source, output / "candidate/project")
    data = dict(candidate["result"]["data"]); data["project"] = "project"
    inputs = {key: selected[key] for key in ("inventory", "intake")}
    inputs["candidate"] = {"artifact": str(output / "candidate"), "result": {**candidate["result"], "data": data}}
    config = {**load_json(run / "request.json"), "incremental_checks": True}
    events = []
    work = output / "cold"; work.mkdir()
    context = Context(output, work, "matched-machine-check", config, inputs, lambda: False,
                      lambda kind, value: events.append({"kind": kind, **value}))
    task = Task("benchmark", "lean.audit", 3, options={**spec["options"], "project_job": "candidate", "workspace_scope": "matched-source"})
    started = time.monotonic()
    first = LeanAudit().execute(task, context)
    cold_wall = time.monotonic() - started
    write_json(work / "component-result.json", {"data": first.data})
    require(same_bindings(first.data["node_bindings"], checked["result"]["data"]["node_bindings"]), "The optimized check changed an actual frozen node binding.")
    first_catalogue = load_json(work / first.data["catalogue_file"])
    warm = output / "warm"; warm.mkdir()
    warm_context = replace(context, work=warm, audit_workspace="matched-source")
    roots = [row["statement"] for row in data["mappings"]]
    roots += [row["construction"] for row in data["mappings"] if row["construction"]]
    roots += [name for row in data["proof_steps"] for name in row["declarations"]]
    started = time.monotonic()
    second, _, _ = run_audit(warm_context, output / "candidate/project", data["modules"], first.data["checked_certificates"],
                             warm / "checks", replay=False, inspect=roots, reuse=False)
    warm_wall = time.monotonic() - started
    require(first_catalogue["declarations"] == second["declarations"], "Incremental reuse changed compiler-derived declaration evidence.")
    before = load_json(Path(checked["artifact"]) / checked["result"]["data"]["catalogue_file"])
    attempts = [row for row in Store(run).attempts(with_results=False) if row["id"] == checked["attempt"]]
    def timings(catalogue):
        return {key: catalogue["execution_evidence"][key]["elapsed_seconds"] for key in ("build", "extraction")}
    result = {"schema": "mpv-incremental-benchmark/1", "baseline_run": str(run), "baseline_job": job,
              "baseline_attempt": checked["attempt"], "source_manifest_sha256": frozen["sha256"], "same_node_bindings": True,
              "same_actual_declarations_on_reuse": True, "no_model_calls": True,
              "baseline": {"wall_seconds": attempts[0]["ended"] - attempts[0]["started"], **timings(before)},
              "optimized_cold": {"wall_seconds": cold_wall, **timings(first_catalogue), "module_reuse": first_catalogue["module_reuse"]},
              "optimized_warm": {"wall_seconds": warm_wall, **timings(second), "module_reuse": second["module_reuse"]},
              "limits": "Observed same-source machine checks, not a cold whole-paper speedup. Host load and cache warmth may differ from the earlier run.",
              "events": events}
    write_json(output / "comparison.json", result)
    print(json.dumps({"report": str(output / "comparison.json"), "same_node_bindings": True,
                      "baseline_seconds": result["baseline"]["wall_seconds"], "cold_seconds": cold_wall, "warm_seconds": warm_wall}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("run", type=Path); parser.add_argument("--job", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--subject", help="Exact historical attempt when current jobs were invalidated")
    args = parser.parse_args()
    benchmark(args.run.resolve(), args.job, args.output.resolve(), subject=args.subject)
