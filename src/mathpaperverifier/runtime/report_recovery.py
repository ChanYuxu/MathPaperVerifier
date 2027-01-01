"""A new delivery epoch for unchanged checked mathematics after a report fault.

This is deliberately narrower than a new verification run or general upgrade:
only report rendering / its CLI wrapper may change. Actual mathematical attempts,
identities, usage, timings, input bindings and adverse findings remain verbatim.
The original failed run is never updated. Final review, acceptance and archive
reproduction still execute normally in the new bound controller.
"""
from pathlib import Path
from contextlib import closing
import json
import shutil
import sqlite3
import time
import uuid

from ..core.contracts import Task, canonical, digest, load_json, require, write_json
from ..core.files import freeze_tree, inside, snapshot_copy, verify_tree, file_sha256
from ..core.store import Store, decode_result
from ..components.browser_runtime import copy_browser_runtime
from ..project import ROOT, code_manifest, registry_for
from .engine import Engine, exclusive_engine


PRESENTATION_FILES = frozenset({
    "pyproject.toml", "src/mathpaperverifier/__init__.py",
    "src/mathpaperverifier/cli.py", "src/mathpaperverifier/presentation.py",
    "src/mathpaperverifier/assets/reader.js", "src/mathpaperverifier/assets/reader.css",
    "src/mathpaperverifier/assets/report_check.mjs",
    "src/mathpaperverifier/core/interface_history.py",
    "src/mathpaperverifier/components/browser_runtime.py",
    "src/mathpaperverifier/runtime/report_recovery.py",
    ".agents/skills/math-paper-verifier/references/incremental-and-batches.md",
    ".agents/skills/math-paper-verifier/references/report-recovery.md",
})
FINAL_TASKS = frozenset({"report_draft", "final_review", "acceptance", "delivery"})


def validate_controller(previous, current):
    changed = sorted(name for name in previous["files"].keys() | current["files"].keys()
                     if previous["files"].get(name) != current["files"].get(name))
    require(set(changed) <= PRESENTATION_FILES,
            "Report-only recovery cannot inherit changed mathematical code/rules: " + ", ".join(set(changed) - PRESENTATION_FILES))
    require(all(previous[key] == current[key] for key in ("policy", "dependencies", "vendor_sha256")),
            "Report-only recovery requires the same policy, dependencies and compatibility tools.")
    return changed


def recover_report(source, destination):
    source, destination = Path(source).resolve(strict=True), Path(destination).absolute()
    require(not destination.exists(), "Report recovery needs a new run directory.")
    require(not destination.resolve().is_relative_to(source), "Store a recovery outside the original run.")
    staging = destination.with_name(destination.name + ".staging-" + uuid.uuid4().hex)
    with exclusive_engine(source):
        old = Store(source)
        require(old.control() in {"failed", "paused", "blocked", "complete"}, "Stop the original executor before report recovery.")
        jobs = old.jobs(with_results=False)
        final_tasks = FINAL_TASKS | {row["id"] for row in jobs if row["spec"]["options"].get("final_part") == "report"}
        repeated_archive = any(row["id"] == "archive_reproduction" for row in jobs)
        if repeated_archive:
            final_tasks = final_tasks | {"archive_reproduction"}
        require(not any(row["state"] == "running" for row in jobs), "Report recovery cannot copy a live attempt.")
        require(FINAL_TASKS <= {row["id"] for row in jobs}, "Report recovery requires the complete final delivery pipeline.")
        unfinished = [row["id"] for row in jobs if row["id"] not in final_tasks and row["state"] != "done"]
        require(not unfinished, "Mathematical checking is incomplete: " + ", ".join(unfinished))
        request, binding = load_json(source / "request.json"), load_json(source / "bindings.json")
        require(digest(request) == binding["request_sha256"], "The original frozen request changed.")
        controller = code_manifest()
        changed = validate_controller(binding["controller"], controller)
        for name, sha in binding["controller"]["files"].items():
            require(file_sha256(inside(source / "rules/controller", name)) == sha,
                    "An original controller source changed.")
        vendored = load_json(source / "rules/controller/vendor/manifest.json")
        require(digest(vendored) == binding["controller"]["vendor_sha256"], "The original compatibility manifest changed.")
        for name, row in vendored["files"].items():
            require(file_sha256(inside(source / "rules/controller/vendor/pmr_v1", name)) == row["sha256"],
                    "An original compatibility source changed.")
        for key, relative in (("source", "manuscript"), ("baseline", "lean-baseline"),
                              ("revision_baseline", "baseline"), ("handoff", "handoff")):
            if binding.get(key):
                verify_tree(source / "inputs" / relative, binding[key])
        # Verify every retained published attempt, including superseded findings.
        # Checking current jobs alone would lose the history used by the report.
        with old.transaction() as db:
            records = [dict(row) for row in db.execute("SELECT id,result,artifact,artifact_manifest FROM attempts WHERE artifact IS NOT NULL")]
        for row in records:
            artifact = inside(source, row["artifact"])
            verify_tree(artifact, json.loads(row["artifact_manifest"]))
            require(load_json(artifact / "component-result.json") == decode_result(row["result"]),
                    "An original attempt differs from its actual immutable result.")
        frontier = old.frontier_state()
        try:
            staging.mkdir(parents=True)
            if binding.get("plan"):
                require(digest(load_json(source/"plan.json")) == binding["plan"], "Frozen execution plan changed.")
                if not (staging/"plan.json").exists():
                    write_json(staging/"plan.json",load_json(source/"plan.json"))
            if binding.get("backbone"):
                freeze_tree(source / "graphs", staging / "graphs")
            freeze_tree(source / "inputs", staging / "inputs")
            freeze_tree(source / "artifacts", staging / "artifacts")
            freeze_tree(source / "rules", staging / "rules")
            for adapter in binding["components"]["components"].values():
                if manifest := adapter.get("bindings",{}).get("native_bundle"):
                    from ..components.codex_runtime import restore_modes
                    restore_modes(inside(staging,"rules/runtime/codex"),manifest)
            copy_browser_runtime(source, staging)
            freeze_tree(source / "rules/controller", staging / "recovery/original-controller")
            shutil.rmtree(staging / "rules/controller")
            for name in controller["files"]:
                target = staging / "rules/controller" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                snapshot_copy(ROOT / name, target)
            shutil.copytree(ROOT / "vendor", staging / "rules/controller/vendor",
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"), copy_function=snapshot_copy)
            snapshot_copy(source / "request.json", staging / "request.json")
            # SQLite backup keeps all actual historical attempts and measured
            # usage, rather than synthesizing new successful mathematical jobs.
            with closing(sqlite3.connect(source / "state.sqlite3")) as db, closing(sqlite3.connect(staging / "state.sqlite3")) as target:
                db.backup(target)
            write_json(staging / "recovery/original-bindings.json", binding)
            epoch = {"kind": "report-only", "source_run": str(source), "created": time.time(),
                     "mathematical_epoch": digest({row["id"]: row["attempt"] for row in jobs if row["id"] not in final_tasks}),
                     "original_controller": binding["controller"]["sha256"], "controller": controller["sha256"],
                     "changed_files": changed, "preserved_attempts": len(records),
                     "mathematical_checks_rerun": False, "fresh_final_review_required": True,
                     "fresh_archive_reproduction_required": True,
                     "timing_and_usage": "Original attempts retained; recovery is not a new whole-paper speed benchmark."}
            write_json(staging / "report-recovery.json", epoch)
            write_json(staging / "bindings.json", {**binding, "controller": controller,
                       "report_recovery": {"file": "report-recovery.json", "sha256": digest(epoch)}})
            current = Store(staging)
            affected = current.invalidate("report_draft", "Report-only recovery; unchanged mathematical epoch and actual receipts retained.")
            if repeated_archive:
                affected = set(affected) | set(current.invalidate("archive_reproduction", "Verify the archive anew for this delivery epoch."))
            require(set(affected) == final_tasks, "A report recovery cannot invalidate mathematical work.")
            if not repeated_archive:
                # Both this job and the reader review can start from immutable
                # receipts. Only publication needs to wait for both of them.
                archive = Task("archive_reproduction", "delivery.reproduce", 5, ("citations", "citation_checks"))
                with current.transaction() as db:
                    db.execute("INSERT INTO jobs(id,spec,state) VALUES(?,?,'pending')",
                               (archive.id, canonical(archive.json()).decode()))
                    delivery = json.loads(db.execute("SELECT spec FROM jobs WHERE id='delivery'").fetchone()[0])
                    delivery["dependencies"].append(archive.id)
                    db.execute("UPDATE jobs SET spec=? WHERE id='delivery'", (canonical(delivery).decode(),))
            current.control("ready")
            current.event("report_recovery", epoch)
            # This checks actual component implementations and native executable
            # configuration as well as the new immutable controller source.
            Engine(staging, registry_for(request)).verify_bindings()
            require(old.frontier_state() == frontier, "The original run changed while capturing report recovery.")
            staging.rename(destination)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    from ..presentation import write_live
    write_live(destination)
    return destination
