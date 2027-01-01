"""Run an unchanged legacy extractor inside the controller-owned process group.

Legacy subprocesses normally create independent sessions. This adapter contains
them in the one process group recorded by the new runtime, including on timeout.
For final checks it can attach the controller's exact isolated build receipt,
leaving extraction and replay free to read the same completed build.
"""
import importlib.util
import json
import os
from pathlib import Path
import runpy
import signal
import subprocess
import sys


def run_extractor(extractor):
    from tempfile import TemporaryDirectory
    from kernel_details import review_template

    with TemporaryDirectory(prefix="mpv-compiler-template-") as scratch:
        template = "lean_environment_audit.lean.in"
        (Path(scratch) / template).write_text(review_template(extractor.HERE / template))
        extractor.HERE = Path(scratch)
        extractor.main()


def extract_after_build(tool, prepared_path=None):
    spec = importlib.util.spec_from_file_location("mpv_legacy_final_extractor", tool)
    extractor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(extractor)
    if prepared_path is None:
        return run_extractor(extractor)
    execute = extractor.execute
    prepared_path = prepared_path.resolve(strict=True)
    evidence = prepared_path.parent
    prepared = json.loads(prepared_path.read_text())
    build = json.loads((evidence / "receipt.json").read_text())

    def bound_execute(argv, project, env, directory, stage, timeout, **options):
        if stage != "build":
            return execute(argv, project, env, directory, stage, timeout, **options)
        files, modules = extractor.source_snapshot(project, layout_timeout=timeout)
        if (build != prepared["process"] or files != prepared["scanned_files"] or modules != prepared["modules"]
                or build["argv"] != argv or Path(build["cwd"]).resolve() != project or build["exit_code"] != 0
                or not build["pid"] or build["ended"] is None or build["interrupted"] or build["timeout"]):
            raise ValueError("Prepared build does not cover this exact project, tool, and source layout.")
        return {**build, "started_unix": build["started"], "receipt": str(prepared_path),
                "stdout_file": str(evidence / "stdout.jsonl"), "stderr_file": str(evidence / "stderr.txt")}

    extractor.execute = bound_execute
    run_extractor(extractor)


if __name__ == "__main__":
    tool = Path(sys.argv[1]).resolve(strict=True)
    allowed = (Path(__file__).resolve().parents[3] / "vendor/pmr_v1/scripts/lean_environment_audit.py").resolve(strict=True)
    if tool not in {allowed, Path(__file__).with_name("incremental_worker.py").resolve()}:
        raise SystemExit("Only the pinned Lean extractor is supported.")
    original = subprocess.Popen
    original_killpg = os.killpg
    def launch(*args, **kwargs):
        kwargs["start_new_session"] = False
        return original(*args, **kwargs)
    def stop(pid, sig):
        if os.getpgid(pid) == pid:
            return original_killpg(pid, sig)
        return original_killpg(os.getpgrp(), sig)
    subprocess.Popen = launch
    os.killpg = stop
    arguments = sys.argv[2:]
    if arguments[:1] == ["--prepared-build"]:
        if tool != allowed or len(arguments) < 3:
            raise SystemExit("Prepared builds require the pinned final declaration extractor.")
        sys.argv = [str(tool), *arguments[2:]]
        extract_after_build(tool, Path(arguments[1]))
    else:
        sys.argv = [str(tool), *arguments]
        if tool == allowed:
            extract_after_build(tool)
        else:
            runpy.run_path(str(tool), run_name="__main__")
