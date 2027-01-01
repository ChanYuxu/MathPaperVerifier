"""Results and reproducibility data bound to the selected Verifier snapshot."""
from __future__ import annotations

from hashlib import file_digest, sha256
import json
from pathlib import Path, PurePosixPath

from lean_source_audit import ROOT_CONFIGS
from verification_evidence import AXIOMS
from verifier_monitor import binds_project, lake_build, saved_build_log
from verifier_resources import try_read


CHECK_KINDS = ("lean-project-build", "lean-clean-build", "lean-placeholder-scan",
               "lean-dependency-audit", "lean-kernel-replay")


def read_payload(path, expected, limit, prefix=None):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit or sha256(raw).hexdigest() != expected:
        raise ValueError("Monitor evidence exceeds its display limit or has changed.")
    if prefix:
        raw, = (line[len(prefix):] for line in raw.splitlines() if line.startswith(prefix))
    return raw


def hash_matches(path, expected):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest() == expected


def scan_result(raw, project):
    value = json.loads(raw)
    findings = value["findings"]
    if (value["schema_version"] != "pmr-lean-placeholder-scan/1"
            or value["scanned_files"] != project["files"] or not isinstance(findings, list)):
        return None
    return {"state": "passed" if value["complete"] is True and not findings else "failed",
            "found": len(findings), "files": len(value["scanned_files"])}


def declaration_result(raw, project):
    value = json.loads(raw)
    if (value["schema_version"] != "pmr-lean-declarations/1" or value["complete"] is not True
            or value["scanned_files"] != project["files"] or set(value["modules"]) != project["modules"]):
        return None
    declarations = value["declarations"] + value["inspected_declarations"]
    if not declarations or not all(isinstance(row["type"], str) and row["type"].strip()
                                    and isinstance(row["axioms"], list) for row in declarations):
        return None
    all_axioms = {name for row in declarations for name in row["axioms"]}
    return {"state": "failed" if all_axioms - AXIOMS else "passed",
            "declarations": len({row["lean_name"] for row in declarations}),
            "axioms": sorted(all_axioms)[:24], "outside_standard_axioms": len(all_axioms - AXIOMS)}


def replay_result(raw, project):
    value = json.loads(raw)
    if value["schema_version"] != "pmr-lean-kernel-replay/1":
        return None
    modules = project["modules"] & dict(value["modules"]).keys()
    return {"state": "passed" if modules == project["modules"] else "partial",
            "modules": len(modules), "declarations": len(value["declarations"]), "skipped": len(value["skipped"])}


def current_check_records(report, project, state, read_artifact):
    checks = read_artifact(report.get("step5_checks_artifact"), "lean-checks")
    if not checks:
        return {}
    plan = read_artifact(checks.get("plan"), "lean-check-plan")
    if (not plan or plan.get("project_artifact") != report.get("project_artifact")
            or plan.get("project_sha256") != project["sha256"] or plan.get("files") != project["files"]
            or set(plan.get("modules", {})) != project["modules"] or plan.get("input_sha256") != state["input"]["sha256"]
            or checks.get("commands") != report.get("project_commands")):
        return {}
    hashes = {cid: state["commands"].get(cid, {}).get("sha256") for cid in checks["commands"].values()}
    return checks.get("coverage", {}) if all(hashes.values()) and checks.get("command_hashes") == hashes else {}


def command_meta(receipt):
    fields = ("id", "kind", "exit_code", "started_at", "ended_at", "node_id", "resource_sample")
    return {name: receipt[name] for name in fields if name in receipt}


def argv_preview(argv):
    return {"args": [str(arg)[:320] for arg in argv[:12]], "more": max(0, len(argv) - 12)}


def build_result(receipt, prefix, modules, coverage, frozen):
    outputs, progress, has_log = set(), None, False
    modules_key = tuple(sorted(modules))
    for filename in ("stdout.txt", "stderr.txt"):
        log = frozen(prefix + filename, ("lake", modules_key),
                     lambda p, sha: saved_build_log(p, sha, modules))
        if log:
            has_log = True
            outputs.update(log[0])
            progress = progress or log[1]
    unchanged = receipt.get("inputs_unchanged") is True and receipt.get("after") == receipt["before"]
    field = "build" if receipt["kind"] == "lean-project-build" else "clean_build"
    verified = coverage.get(field)
    covered = (unchanged and receipt["exit_code"] == 0 and isinstance(verified, dict)
               and bool(modules) and modules == verified.keys())
    if covered:
        outputs.update(verified)
    module_count = {"completed": len(outputs) if has_log or covered else None,
                    "total": len(modules), "basis": "coverage" if covered else "log"}
    return command_meta(receipt) | {"modules": module_count, "lake": progress, "argv": argv_preview(receipt["argv"])}


def monitor_evidence(run, state, saved, safe_path, versioned):
    report = saved["role_data"]["report"]
    project_id = report.get("project_artifact")
    item = state["artifacts"].get(project_id) if isinstance(project_id, str) else None
    paths = {row["path"]: row for row in saved["files"] if row.get("sha256")}

    def frozen(relative, purpose, read):
        row = paths.get(relative)
        if row is None:
            return None
        expected = row["sha256"]
        def load():
            path = safe_path(run, relative)
            return versioned(path, ("monitor", purpose, expected), lambda: read(path, expected))
        return try_read(load)

    def read_artifact(identifier, kind):
        item = state["artifacts"].get(identifier) if isinstance(identifier, str) else None
        if item and item["kind"] == kind and len(item["files"]) == 1:
            path = item["path"] + "/" + next(iter(item["files"]))
            return frozen(path, kind, lambda p, sha: json.loads(read_payload(p, sha, 16_000_000)))
        return None

    inputs = state["input"]["files"]
    source = {"total_files": len(inputs), "bytes": sum(row["bytes"] for row in inputs.values()),
              "verified_files": sum(frozen("input/" + path, "integrity", hash_matches) is True for path in inputs),
              "sha256": state["input"]["sha256"],
              "files": ["input/" + path for path in sorted(inputs, key=lambda p: (not p.endswith((".pdf", ".tex")), p))][:8]}
    result = {"source": source, "project": None, "checks": {}, "build": None, "environment": {}}
    if not item:
        return result, None

    files = {name: file["sha256"] for name, file in item["files"].items()
             if name in ROOT_CONFIGS or name.endswith(".lean")}
    modules = {PurePosixPath(name).with_suffix("").as_posix().replace("/", ".")
               for name in files if name.endswith(".lean") and name != "lakefile.lean"}
    project = {"sha256": item["sha256"], "files": files, "modules": modules}
    result["project"] = {"id": project_id, "sha256": item["sha256"], "module_count": len(modules)}
    pin = item["path"] + "/lean-toolchain"
    manifest = item["path"] + "/lake-manifest.json"
    toolchain = frozen(pin, "toolchain", lambda p, sha: read_payload(p, sha, 4096).decode("utf-8").strip())
    dependencies = frozen(manifest, "dependencies", lambda p, sha: json.loads(read_payload(p, sha, 2_000_000)))
    mathlib = next((pkg.get("rev") for pkg in (dependencies or {}).get("packages", [])
                    if pkg.get("name", "").lower() == "mathlib"), None)
    result["environment"] = {"toolchain": toolchain, "mathlib_revision": mathlib,
                             "toolchain_path": pin if toolchain else None,
                             "manifest_path": manifest if dependencies else None}
    if report.get("input_sha256") != state["input"]["sha256"]:
        return result, project

    receipts = {row["id"]: row for row in saved["commands"]}
    coverage = current_check_records(report, project, state, read_artifact)
    project_commands = report.get("project_commands") or {}
    builds = {}
    for kind in CHECK_KINDS:
        cid = project_commands.get(kind)
        receipt = receipts.get(cid)
        if receipt is None or receipt["kind"] != kind or not binds_project(receipt, files):
            continue
        prefix = state["commands"][cid]["path"] + "/"
        row = {"state": "failed" if receipt["exit_code"] != 0 else "recorded", "command": cid}
        result["checks"][kind] = row
        unchanged = receipt.get("inputs_unchanged") is True and receipt.get("after") == receipt["before"]
        if not unchanged:
            row["state"] = "changed"
        if lake_build(receipt):
            builds[cid] = build_result(receipt, prefix, modules, coverage, frozen)
            row["modules"], row["lake"] = builds[cid]["modules"], builds[cid]["lake"]
            if unchanged and receipt["exit_code"] == 0 and modules and row["modules"]["completed"] == len(modules):
                row["state"] = "passed"
            continue

        if row["state"] != "recorded":
            continue
        parse, limit, marker = {
            "lean-placeholder-scan": (scan_result, 16_000_000, None),
            "lean-dependency-audit": (declaration_result, 64_000_000, None),
            "lean-kernel-replay": (replay_result, 16_000_000, b"PMR_LEAN_REPLAY_JSON:"),
        }.get(kind, (None, None, None))
        if parse:
            detail = frozen(prefix + "stdout.txt", (kind, item["sha256"]),
                            lambda p, sha: parse(read_payload(p, sha, limit, marker), project))
            if detail:
                row.update(detail)
    # A finished build becomes visible while the rest of Step 5 is still
    # running. Only the selected report's receipts label the audit results.
    latest = next((row for row in reversed(saved["commands"])
                   if lake_build(row) and binds_project(row, files)), None)
    if latest:
        cid = latest["id"]
        result["build"] = builds.get(cid) or build_result(
            latest, state["commands"][cid]["path"] + "/", modules, {}, frozen)
    return result, project
