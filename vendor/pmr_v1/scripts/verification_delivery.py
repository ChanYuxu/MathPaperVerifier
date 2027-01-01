"""Stage and check a Verifier delivery against one frozen acceptance decision."""
from base64 import b64decode
from gzip import GzipFile
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile, ZipInfo, ZIP_DEFLATED

import research as records
from verification_acceptance import KIND, SCHEMA, acceptance_status, assembly, checked
from verification_cleanup import add_cleanup_option, after_delivery
from verification_impact import fingerprint
from verification_interface import artifact
from verification_report import correspondence_index, source_order
from verifier_offline import LOCAL_IMPORT, MODULES_TAG
from verifier_local_evidence import TAG as DEFERRED_TAG
from verifier_phase_metrics import ATTACHMENT as PHASE_METRICS, SCHEMA as METRICS_SCHEMA, snapshot as phase_metrics

DELIVERY_SCHEMA = "pmr-verifier-delivery/1"
DATA_TAG = '<script type="application/json" id="offline-reader-data">'
REPRODUCTION_CHECK = "reproduction-check.json"
REPLAY_ADAPTER = "replay-adapter.lean"
REPLAY_SOURCE = "lean_kernel_replay.lean"


def archived_json(directory, state, identifier, kind):
    entry = state["artifacts"].get(identifier)
    records.require(entry and entry["kind"] == kind, f"Expected archived {kind}: {identifier}")
    filename, = entry["files"]
    return parse_json_file(directory / "evidence" / identifier / filename)


def planned_replay_sha256(plan):
    hashes = [digest for path, digest in plan["tool_hashes"].items() if Path(path).name == REPLAY_SOURCE]
    records.require(len(hashes) == 1, "The Step 5 plan needs one exact Lean replay adapter binding.")
    return hashes[0]


def replay_adapter(directory, plan):
    """Select a bundled adapter and verify it against the actual Step 5 plan."""
    relative = REPLAY_ADAPTER if (directory / REPLAY_ADAPTER).is_file() else f"rules/{REPLAY_SOURCE}"
    path = directory / relative
    expected = planned_replay_sha256(plan)
    records.require(path.is_file() and records.sha(path.read_bytes()) == expected,
                    "The bundled Lean replay adapter differs from the Step 5 plan.")
    return {"path": relative, "sha256": expected}


def archive_replay_adapter(directory, state, report):
    identifier = report.get("step5_checks_artifact")
    if not identifier or identifier not in state["artifacts"]:
        return None
    checks = archived_json(directory, state, identifier, "lean-checks")
    if not checks["ok"]:
        return None
    plan = archived_json(directory, state, checks["plan"], "lean-check-plan")
    if plan["project_artifact"] != report.get("project_artifact"):
        return None
    expected = planned_replay_sha256(plan)
    command = checks.get("commands", {}).get("lean-kernel-replay")
    checkpoint = next((aid for aid, row in state["artifacts"].items()
                       if row["kind"] == "checkpoint" and
                       row["files"].get(REPLAY_SOURCE, {}).get("sha256") == expected), None)
    candidates = [directory / "rules" / REPLAY_SOURCE]
    if command:
        candidates.append(directory / "commands" / command / REPLAY_SOURCE)
    if checkpoint:
        candidates.append(directory / "evidence" / checkpoint / REPLAY_SOURCE)
    candidates.append(records.ROOT / "scripts" / REPLAY_SOURCE)
    for source in candidates:
        if source.is_file() and records.sha(raw := source.read_bytes()) == expected:
            path = directory / REPLAY_ADAPTER
            path.write_bytes(raw)
            return path
    raise ValueError("The exact Step 5 Lean replay adapter is unavailable for delivery.")


def reproduction(directory, state, report):
    project_id = report.get("project_artifact")
    project = state["artifacts"].get(project_id)
    result = {"project_artifact": project_id, "project_sha256": project["sha256"] if project else None,
              "build_argv": None, "recorded_rebuild": None, "dependencies": []}
    if not project:
        return result
    root = directory / "lean-project"
    if "lean-toolchain" in project["files"]:
        result["toolchain"] = (root / "lean-toolchain").read_text(encoding="utf-8").strip()
    if "lake-manifest.json" in project["files"]:
        value = records.load(root / "lake-manifest.json")
        result["dependencies"] = [{key: entry[key] for key in ("name", "type", "url", "rev", "dir") if key in entry}
                                  for entry in value.get("packages", [])]
    checks_id = report.get("step5_checks_artifact")
    if checks_id and checks_id in state["artifacts"]:
        checks = archived_json(directory, state, checks_id, "lean-checks")
        plan = archived_json(directory, state, checks["plan"], "lean-check-plan")
        if plan["project_artifact"] == project_id and checks["ok"]:
            result["build_argv"] = ["lake", "build", *plan["targets"], "--no-cache"]
            result["recorded_rebuild"] = checks["commands"]["lean-clean-build"]
            result["recorded_replay"] = checks["commands"]["lean-kernel-replay"]
            raw = checks["audit_evidence_artifact"]
            target = f"../evidence/{raw}/replay-targets.json"
            if "replay-targets.json" in state["artifacts"][raw]["files"]:
                adapter = replay_adapter(directory, plan)
                result["replay_argv"] = ["lake", "env", "lean", "--run", "../" + adapter["path"], target]
                if adapter["path"] == REPLAY_ADAPTER:
                    result["replay_adapter"] = adapter
    result["requires_local_dependencies"] = any(row.get("type") == "path" for row in result["dependencies"])
    return result


def zip_lean_project(directory, project):
    """Archive precisely the frozen, source-only project with stable member names."""
    records.require(project, "A Lean source ZIP requires a frozen project.")
    files = project["files"]
    records.require(any(name.endswith(".lean") for name in files)
                    and {"lean-toolchain", "lake-manifest.json"} <= files.keys()
                    and ({"lakefile.toml", "lakefile.lean"} & files.keys()), "The Lean project or its pins are missing.")
    compiled = [name for name in files if name.endswith((".olean", ".olean.private", ".olean.server", ".ilean", ".ir"))]
    records.require(not compiled, "The source ZIP requires a source-only project snapshot.")
    path = directory / "lean-project.zip"
    with ZipFile(path, "x", compression=ZIP_DEFLATED, compresslevel=6) as archive:
        for name, info in sorted(files.items()):
            raw = (directory / "lean-project" / name).read_bytes()
            records.require(len(raw) == info["bytes"] and records.sha(raw) == info["sha256"],
                            f"Frozen Lean source changed during packaging: {name}")
            member = ZipInfo("lean-project/" + name)
            member.external_attr = 0o100644 << 16
            archive.writestr(member, raw, compress_type=ZIP_DEFLATED, compresslevel=6)
    return path


def verify_zip(path, files):
    expected = {name: info for name, info in files.items() if name.startswith("lean-project/")}
    with ZipFile(path) as archive:
        members = archive.infolist()
        records.require(len(members) == len(expected) and {m.filename for m in members} == expected.keys(),
                        "The Lean ZIP member list differs from the frozen project.")
        for member in members:
            raw = archive.read(member)
            entry = expected[member.filename]
            records.require((len(raw), records.sha(raw)) == (entry["bytes"], entry["sha256"]),
                            f"The Lean ZIP differs from the project at {member.filename}.")


def reproduction_evidence(directory, state, report):
    checks = archived_json(directory, state, report.get("step5_checks_artifact"), "lean-checks")
    plan = archived_json(directory, state, checks["plan"], "lean-check-plan")
    project_id = report["project_artifact"]
    records.require(checks["ok"] and plan["project_artifact"] == project_id
                    and plan["project_sha256"] == state["artifacts"][project_id]["sha256"],
                    "Reproduction needs the checked source-only project and its exact build plan.")
    return checks, plan


def reproduce_project(directory, state, report, dependencies_from, timeout, *, archive_execution=False, worker_root=None):
    from lean_environment_audit import execute, pinned_tools, source_snapshot
    from verification_checks import compiled_parts, dependency_layout, isolated_copy, layout_argv, layout_paths, replay_output
    from verifier_custody import protected, worker_argv, worker_environment

    checks, plan = reproduction_evidence(directory, state, report)
    source = directory / "lean-project"
    manifest = parse_json_file(source / "lake-manifest.json")
    env = {key: value for key, value in os.environ.items()
           if key not in {"LEAN_PATH", "LEAN_SRC_PATH", "LEAN_SYSROOT", "LAKE_HOME", "LAKE_CONFIG"}}
    env["GIT_ALLOW_PROTOCOL"] = ""
    lean, lake, pin = pinned_tools(source, env)
    env["PATH"] = str(lean.parent) + os.pathsep + env.get("PATH", "")
    records.require(pin == plan["toolchain"], "The reproduction toolchain must match the checked pin.")
    deps = dependency_layout(source, manifest, dependencies_from, plan["packages_dir"])
    catalogue = archived_json(directory, state, checks["declaration_catalog_artifact"], "checkpoint")
    targets = directory / "evidence" / checks["audit_evidence_artifact"] / "replay-targets.json"
    adapter = replay_adapter(directory, plan)
    replay = directory / adapter["path"]
    records.require(targets.is_file(), "The replay target list must be in the bundle.")
    with TemporaryDirectory(prefix="pmr-reproduce-delivery-", dir=worker_root) as temporary:
        root = Path(temporary).resolve()
        zip_path = directory / "lean-project.zip"
        if zip_path.is_file():
            with ZipFile(zip_path) as archive:
                # Write only independently verified members, never archive-selected paths.
                for relative, info in state["artifacts"][report["project_artifact"]]["files"].items():
                    raw = archive.read("lean-project/" + relative)
                    records.require(len(raw) == info["bytes"] and records.sha(raw) == info["sha256"],
                                    f"Invalid archived source: {relative}")
                    path = root / "extracted" / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(raw)
            source = root / "extracted"
        stages = root / "execution"
        staged = isolated_copy(stages, source, plan | {"dependencies": deps})
        receipts = root / "receipts"
        receipts.mkdir()

        def reproduce_command(argv, label):
            try:
                if protected(state):
                    return execute(worker_argv(root, argv), staged, worker_environment(root, env), receipts, label, timeout)
                return execute(argv, staged, env, receipts, label, timeout)
            except ValueError as error:
                output = ((receipts / f"{label}.stderr.txt").read_text(errors="replace").strip() or
                          (receipts / f"{label}.stdout.txt").read_text(errors="replace").strip())
                raise ValueError(f"Delivery reproduction {label} failed. {output[-1800:]}") from error

        build = reproduce_command([str(lake), "build", *plan["targets"], "--no-cache"], "build")
        layout = None
        if plan["lean_dir"] is None:
            command = reproduce_command(layout_argv(plan | {"lake": str(lake)}), "layout")
            layout = layout_paths(Path(command["stdout_file"]).read_text(), staged, plan)
        compiled, _ = compiled_parts(staged, plan, layout)
        check = reproduce_command([str(lake), "env", str(lean), "--run", str(replay), str(targets)], "replay")
        observed = replay_output(Path(check["stdout_file"]).read_text(), plan, staged, catalogue, compiled)
        records.require(observed == checks["coverage"]["kernel_replay"],
                        "Replay coverage or compiled dependencies differ from the archived checks.")
        layout_root = root if protected(state) else None
        records.require(source_snapshot(staged, layout_timeout=timeout, worker_root=layout_root) == (plan["files"], plan["modules"]),
                        "Reproduction changed the frozen Lean source or layout.")
        if archive_execution:
            shutil.copytree(receipts, directory / "reproduction-evidence")
        return {"status": "passed", "project_sha256": plan["project_sha256"], "checks": report["step5_checks_artifact"],
                "from": "zip" if zip_path.is_file() else "source", "toolchain": pin, "kernel_replay": observed,
                "commands": {name: {key: receipt[key] for key in ("elapsed_seconds", "stdout_sha256", "exit_code")}
                             for name, receipt in (("build", build), ("replay", check))},
                **({"replay_adapter": adapter} if adapter["path"] == REPLAY_ADAPTER else {})}


def reuse_reproduction(run, state, stage, acceptance_id, previous_id):
    """Reuse one verified execution for the same acceptance and exact source archive."""
    prior = next((row for row in state["exports"] if row["id"] == previous_id), None)
    records.require(prior, "Choose a previous export of this run for reproduction reuse.")
    directory = run / prior["path"]
    validation = verify_delivery(directory, prior["manifest_sha256"])
    records.require(validation["ok"] and validation.get("reproduction_status") == "passed",
                    "The previous export does not have a verified reproduction receipt.")
    manifest = parse_json_file(directory / "manifest.json")
    records.require(manifest["acceptance_artifact"] == acceptance_id
                    and parse_json_file(directory / "reproduction.json") == parse_json_file(stage / "reproduction.json"),
                    "The previous execution checked different acceptance or reproduction inputs.")
    for name in ("lean-project.zip", REPLAY_ADAPTER):
        path = stage / name
        actual = records.sha(path.read_bytes()) if path.is_file() else None
        expected = manifest["files"].get(name, {}).get("sha256")
        records.require(actual == expected, f"The previous execution used a different {name}.")
    shutil.copyfile(directory / REPRODUCTION_CHECK, stage / REPRODUCTION_CHECK)
    shutil.copytree(directory / "reproduction-evidence", stage / "reproduction-evidence")
    return {"export_id": previous_id, "manifest_sha256": prior["manifest_sha256"]}


def embedded_json(html, marker):
    _, opening, rest = html.partition(marker)
    payload, closing, _ = rest.partition("</script>")
    records.require(opening and closing, "The standalone HTML lacks its embedded reader data or modules.")
    return json.loads(payload, object_pairs_hook=records.unique_json_object)


def parse_json_file(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=records.unique_json_object)


def checked_archive_tree(files, prefix, record):
    expected = record["files"]
    actual = {path.removeprefix(prefix + "/"): info for path, info in files.items() if path.startswith(prefix + "/")}
    records.require(actual == expected and records.sha(records.encoded(actual)) == record["sha256"],
                    f"The archived files of {prefix} differ from their frozen binding.")


def verify_reader(directory, manifest, frozen, report, acceptance, files, *, allow_unbound=False):
    page = (directory / "report.html").read_text(encoding="utf-8")
    data = embedded_json(page, DATA_TAG)
    modules = embedded_json(page, MODULES_TAG)
    records.require("verifier-offline.js" in modules
                    and all(dependency in modules for source in modules.values()
                            for dependency in LOCAL_IMPORT.findall(source)),
                    "The standalone reader is missing a local module.")
    role = data["role_data"]
    nodes = sorted(report["nodes"], key=lambda node: source_order(node, str(node["id"])))
    records.require(data["run"]["key"] == manifest["run_id"] and role["current_artifact"] == manifest["subject_id"]
                    and role["report"] == {**report, "nodes": nodes} and data["assessment"] == manifest["assessment"],
                    "The standalone reader is not showing the delivered report and assessment.")
    if "verifier-annotations.js" in modules:
        records.require(role.get("subject_sha256") == manifest["subject_sha256"],
                        "The standalone reader has an incorrect annotation subject binding.")
    from verification_review_edits import reviewed_mappings
    expected_mappings = reviewed_mappings(manifest["assessment"], (manifest.get("delivery") or {}).get("status"))
    records.require(role.get("reviewed_source_mappings", []) == expected_mappings,
                    "The standalone reader's corrected locations differ from the accepted review edits.")
    if "verification_manuscript.py" in frozen["rules"]["files"] and not frozen.get("synthetic"):
        source_path = "source-evidence.json"
        records.require(source_path in files and role.get("source_evidence") == parse_json_file(directory / source_path),
                        "The standalone reader is missing the delivered manuscript evidence.")
    binding = data.get("delivery")
    if not allow_unbound:
        records.require(binding == role.get("delivery") == manifest.get("delivery")
                        and binding["acceptance_sha256"] == manifest["acceptance_sha256"],
                        "The standalone reader does not bind the current acceptance receipt.")
    if acceptance:
        records.require(acceptance["subject_sha256"] == manifest["subject_sha256"],
                        "The standalone reader refers to a stale acceptance subject.")
    prefixes = {row["path"]: f"evidence/{aid}" for aid, row in frozen["artifacts"].items()}
    command_paths = {row["path"] for row in frozen["commands"].values()}
    reader_rows = {row["path"]: row for row in data["files"]}
    contents = data["offline"]["files"]
    deferred_entries = DEFERRED_TAG.findall(page)
    deferred = dict(deferred_entries)
    records.require(len(deferred_entries) == len(deferred)
                    and deferred.keys() == {value["deferred"] for value in contents.values() if "deferred" in value},
                    "The standalone reader's deferred files do not match its file index.")
    records.require(len(reader_rows) == len(data["files"]) and (set(reader_rows) - {"audit"}) == contents.keys(),
                    "The reader file index and its embedded files differ.")
    has_metrics = PHASE_METRICS in files
    records.require(role.get("phase_metrics_path") == (PHASE_METRICS if has_metrics else None)
                    and (PHASE_METRICS in contents) == has_metrics,
                    "The standalone reader has an incorrect phase-metrics attachment binding.")
    metrics = role.get("phase_metrics")
    if has_metrics:
        records.require(isinstance(metrics, dict) and metrics == parse_json_file(directory / PHASE_METRICS)
                        and metrics.get("schema_version") == METRICS_SCHEMA and metrics.get("acceptance") is False
                        and metrics.get("run_id") == manifest["run_id"]
                        and metrics.get("input_sha256") == manifest["input_sha256"],
                        "The standalone reader shows different phase metrics from the delivered snapshot.")
    else:
        records.require(metrics is None, "The standalone reader has no archived binding for its phase metrics.")
    if not allow_unbound:
        for field, name in (("acceptance_path", "acceptance.json"), ("reproduction_path", "reproduction.json"),
                            ("reproduction_check_path", REPRODUCTION_CHECK),
                            ("replay_adapter_path", REPLAY_ADAPTER),
                            ("lean_zip", "lean-project.zip")):
            records.require(role.get(field) == (name if name in files else None)
                            and (name in files) == (name in contents),
                            f"The standalone reader has an incorrect attachment binding: {name}")
    for name, payload in contents.items():
        records.require(records.manifest_path(name), f"Invalid embedded file path: {name}")
        path = name
        if name.startswith(("artifacts/", "reviews/", "rounds/")):
            group, aid, remainder = name.split("/", 2)
            path = prefixes[f"{group}/{aid}"] + "/" + remainder
        elif name.startswith("commands/"):
            path = name
            records.require(name.rsplit("/", 1)[0] in command_paths, f"Unknown command evidence: {name}")
        entry = files.get(path)
        records.require(entry is not None, f"Embedded file is outside the delivery manifest: {name}")
        records.require(all(key not in reader_rows[name] or reader_rows[name][key] == value for key, value in entry.items()),
                        f"The reader file index has a stale hash or size: {name}")
        if "deferred" in payload:
            records.require(payload == {"deferred": entry["sha256"]}, f"Invalid deferred file reference: {name}")
            stored = b64decode(deferred[payload["deferred"]], validate=True)
            with GzipFile(fileobj=BytesIO(stored)) as stream:
                raw = stream.read(entry["bytes"] + 1)
        elif "text" in payload:
            raw = payload["text"].encode("utf-8")
        elif "base64" in payload:
            raw = b64decode(payload["base64"], validate=True)
        else:
            stored = b64decode(data["offline"]["compressed"][payload["gzip"]], validate=True)
            with GzipFile(fileobj=BytesIO(stored)) as stream:
                raw = stream.read(entry["bytes"] + 1)
        records.require(len(raw) == entry["bytes"] and records.sha(raw) == entry["sha256"],
                        f"The reader embedded a different file version: {name}")
    for view in data["presentation"]["nodes"].values():
        for entry in view.get("snippets", []) + view.get("supporting_snippets", []) + view.get("supplemental_snippets", []):
            records.require(entry["path"] in contents and
                            reader_rows[entry["path"]].get("sha256") == entry["sha256"],
                            f"Unbound reader Lean snippet: {entry['path']}")
        for region in view.get("regions", []):
            pictures = data["offline"]["pdfs"][view["pdf_sha256"]]["images"]
            records.require(reader_rows.get(view.get("pdf_file"), {}).get("sha256") == view["pdf_sha256"]
                            and 1 <= region["page"] <= len(pictures),
                            "Reader PDF location points outside the embedded PDF pages.")
    project_files = {item["file"] for item in data["presentation"]["lean_project"]["modules"]}
    for item in data["presentation"]["lean_project"]["modules"]:
        records.require(item["path"] in contents and reader_rows[item["path"]].get("sha256") == item["sha256"],
                        f"Missing embedded Lean module: {item['file']}")
    expected_files = {name.removeprefix("lean-project/") for name in files if name.startswith("lean-project/")
                      and name.endswith(".lean") and Path(name).name != "lakefile.lean"}
    records.require(project_files == expected_files, "The reader does not contain every delivered Lean module.")
    for pdf in data["offline"]["pdfs"].values():
        records.require(len(pdf["images"]) == len(pdf["page_sizes"]) and pdf["images"],
                        "The reader embeds an incomplete PDF page series.")
    for position in expected_mappings:
        pdf = position["mapping"]["pdf"]
        records.require(reader_rows.get(pdf["path"], {}).get("sha256") == pdf["sha256"]
                        and 1 <= pdf["page"] <= len(data["offline"]["pdfs"].get(pdf["sha256"], {}).get("images", [])),
                        "A corrected location lacks its exact embedded PDF page.")
    return {"lean_modules": len(project_files), "pdfs": len(data["offline"]["pdfs"]),
            "embedded_files": len(contents), "notices": data["offline"]["notices"]}


def verify_delivery(bundle, expected=None):
    result, raw, files = records.verify_bundle(bundle, expected)
    if not result["ok"]:
        return result
    directory = Path(result["bundle"])
    try:
        manifest = json.loads(raw)
        records.require(manifest["kind"] == "verification_report", "Choose a Verifier evidence bundle.")
        frozen = parse_json_file(directory / "run-record.json")
        subject = manifest["subject_id"]
        original = frozen["artifacts"][subject]
        subject_file, = original["files"]
        report = parse_json_file(directory / "subject" / subject_file)
        assessment = parse_json_file(directory / "assessment.json")
        index = parse_json_file(directory / "correspondence.json")
        impact = parse_json_file(directory / "change-impact.json")
        records.require(frozen["role"] == "verifier" and frozen["id"] == manifest["run_id"]
                        and frozen["input"]["sha256"] == manifest["input_sha256"]
                        and original["sha256"] == manifest["subject_sha256"]
                        and assessment == manifest["assessment"], "The delivered subject, source or assessment differs from its manifest.")
        canonical_index = correspondence_index(report)
        records.require({key: index[key] for key in canonical_index} == canonical_index
                        and index["run_id"] == manifest["run_id"] and index["input_sha256"] == manifest["input_sha256"],
                        "The delivered correspondence index is for a different report.")
        records.require(impact["after"]["subject_sha256"] == manifest["subject_sha256"]
                        and impact["after"]["subject_id"] == subject
                        and impact["after"]["run_id"] == manifest["run_id"]
                        and impact["sha256"] == fingerprint({k: v for k, v in impact.items() if k != "sha256"}),
                        "The delivered revision comparison is stale.")
        source = None
        if "source-evidence.json" in files:
            source = parse_json_file(directory / "source-evidence.json")
            records.require(source["input_sha256"] == manifest["input_sha256"]
                            and index["source_evidence"]["sha256"] == source["sha256"]
                            and source["sha256"] == fingerprint({k: v for k, v in source.items() if k != "sha256"}),
                            "The delivered source registry or index binding is stale.")
        project = frozen["artifacts"].get(report.get("project_artifact"), {})
        archive = {name.removeprefix("lean-project/"): info for name, info in files.items() if name.startswith("lean-project/")}
        records.require(archive == project.get("files", {}), "The delivered Lean project differs from the frozen project.")
        acceptance = None
        if manifest.get("delivery"):
            from verification_task import read_task
            from verifier_custody import intake_binding, protected

            for prefix, entry in (("input", frozen["input"]), ("subject", original), ("rules", frozen["rules"])):
                checked_archive_tree(files, prefix, entry)
            for aid, item in frozen["artifacts"].items():
                checked_archive_tree(files, "evidence/" + aid, item)
            for item in frozen["commands"].values():
                checked_archive_tree(files, item["path"], item)
            acceptance = parse_json_file(directory / "acceptance.json")
            if protected(frozen):
                records.require(acceptance.get("custody") == intake_binding(frozen),
                                "The delivered acceptance is missing its original custody seal binding.")
            delivery = manifest["delivery"]
            aid = manifest["acceptance_artifact"]
            archived = frozen["artifacts"][aid]
            name, = archived["files"]
            records.require(delivery["schema_version"] == DELIVERY_SCHEMA and archived["kind"] == KIND
                            and delivery["export_id"] == manifest["id"]
                            and delivery["acceptance_artifact"] == aid and delivery["status"] == acceptance["status"]
                            and acceptance["status"] == acceptance_status(assessment)
                            and archived["sha256"] == manifest["acceptance_sha256"] == delivery["acceptance_sha256"]
                            and files["acceptance.json"] == files[f"evidence/{aid}/{name}"]
                            and acceptance["schema_version"] == SCHEMA and acceptance["assessment"] == assessment
                            and acceptance["input_sha256"] == manifest["input_sha256"]
                            and acceptance["subject"] == subject and acceptance["review"] == manifest["review_id"]
                            and acceptance["subject_sha256"] == manifest["subject_sha256"]
                            and acceptance["rules_sha256"] == frozen["rules"]["sha256"]
                            and acceptance["run_id"] == manifest["run_id"]
                            and acceptance["source_evidence_sha256"] == (source["sha256"] if source else None)
                            and acceptance["impact_sha256"] == impact["sha256"],
                            "The delivery is not bound to its exact Step 6 acceptance record.")
            if manifest["review_id"]:
                records.require(acceptance["review_sha256"] == frozen["artifacts"][manifest["review_id"]]["sha256"],
                                "The delivered final review differs from the acceptance binding.")
            instructions = reproduction(directory, frozen, report)
            records.require(parse_json_file(directory / "reproduction.json") == instructions,
                            "The reproduction instructions differ from the frozen project or check plan.")
            if "lean-project.zip" in files:
                verify_zip(directory / "lean-project.zip", files)
            if REPRODUCTION_CHECK in files:
                receipt = parse_json_file(directory / REPRODUCTION_CHECK)
                checks, plan = reproduction_evidence(directory, frozen, report)
                if origin := delivery.get("reproduction_origin"):
                    records.require(any(row["id"] == origin["export_id"]
                                        and row["manifest_sha256"] == origin["manifest_sha256"]
                                        for row in frozen["exports"]),
                                    "The reused reproduction does not refer to an archived export of this run.")
                commands = receipt["commands"]
                records.require(receipt["status"] == "passed" and delivery.get("reproduction_status") == "passed"
                                and receipt["project_sha256"] == plan["project_sha256"]
                                and receipt["checks"] == report["step5_checks_artifact"]
                                and receipt["from"] == ("zip" if "lean-project.zip" in files else "source")
                                and receipt["toolchain"] == plan["toolchain"]
                                and receipt.get("replay_adapter") == instructions.get("replay_adapter")
                                and receipt["kernel_replay"] == checks["coverage"]["kernel_replay"]
                                and commands.keys() == {"build", "replay"}
                                and all(item["exit_code"] == 0 and item["elapsed_seconds"] >= 0
                                        and re.fullmatch(r"[a-f0-9]{64}", item["stdout_sha256"])
                                        for item in commands.values()),
                                "The independent reproduction receipt is stale or incomplete.")
                for name, item in commands.items():
                    prefix = f"reproduction-evidence/{name}"
                    execution = parse_json_file(directory / (prefix + ".process.json"))
                    records.require(all(execution[key] == value for key, value in item.items())
                                    and files[prefix + ".stderr.txt"]["sha256"] == execution["stderr_sha256"]
                                    and files[prefix + ".stdout.txt"]["sha256"] == execution["stdout_sha256"],
                                    "The independent reproduction process evidence differs from its receipt.")
                    if name == "replay" and REPLAY_ADAPTER in files:
                        records.require(Path(execution["argv"][-2]).name == REPLAY_ADAPTER,
                                        "The reproduction did not execute the bundled Step 5 replay adapter.")
                result["reproduction_status"] = "passed"
            else:
                task = read_task(directory, frozen) or {}
                required = task.get("require_reproduction")
                pending = "pending" if required and acceptance["status"] == "interim" else None
                records.require(delivery.get("reproduction_status") == pending and (not required or pending),
                                "The export is missing its required reproduction receipt.")
                if pending:
                    result["reproduction_status"] = pending
        result["reader"] = verify_reader(directory, manifest, frozen, report, acceptance, files,
                                         allow_unbound=not acceptance)
        result["acceptance_status"] = acceptance["status"] if acceptance else None
        result["lean_zip"] = "lean-project.zip" in files
    except (ValueError, KeyError, TypeError, AttributeError, OSError, EOFError, BadZipFile) as error:
        result.update(ok=False, diagnostics=[str(error)])
    return result


def staged_finder_metadata(stage, names):
    root = stage.resolve()
    metadata = []
    for name in names:
        if not records.manifest_path(name):
            return []
        path = root / name
        if (path.name != ".DS_Store" or path.resolve() != path or path.is_symlink()
                or (path.exists() and not path.is_file())):
            return []
        metadata.append(path)
    return metadata


def verify_staged_delivery(stage, manifest_sha256):
    checked = verify_delivery(stage, manifest_sha256)
    for _ in range(2):
        if checked.get("missing") or checked.get("changed"):
            break
        metadata = staged_finder_metadata(stage, checked.get("unexpected", []))
        if not metadata:
            break
        # Finder can write metadata anywhere in a new stage during verification.
        for path in metadata:
            path.unlink(missing_ok=True)
        checked = verify_delivery(stage, manifest_sha256)
    details = list(checked.get("diagnostics", []))
    for kind in ("missing", "unexpected", "changed"):
        if rows := checked.get(kind):
            names = [row["path"] if isinstance(row, dict) else row for row in rows[:3]]
            details.append(f"{kind} files: {len(rows)} ({', '.join(names)})")
    records.require(checked["ok"], "Staged delivery check failed: " + "; ".join(details))
    return checked


def write_export(run, state, subject, rid, package, *, acceptance_id=None, lean_zip=False,
                 reproduce=False, reuse_reproduction_from=None, dependencies_from=None, timeout=600,
                 session=None, claims=(), cleanup=None):
    """Verify and publish a staged delivery while the caller holds the run lock."""
    from verifier_offline import build_offline_report
    from verification_task import read_task
    from verification_workflow import guard_receipt
    from verifier_custody import protected, work_directory

    report, assessment, evidence, impact = package
    index = correspondence_index(report)
    index.update(run_id=state["id"], input_sha256=state["input"]["sha256"])
    if evidence:
        index["source_evidence"] = {"path": "source-evidence.json", "sha256": evidence["sha256"]}
        if "verification_task" in evidence:
            index["verification_task"] = evidence["verification_task"]
    eid = records.ident("EXPORT")
    root = run / "exports"
    root.mkdir(exist_ok=True)
    destination = root / eid
    checked_delivery = None
    guarded = {}
    acceptance = None
    if acceptance_id:
        acceptance = artifact(run, state, acceptance_id, KIND)
        delivery_binding = {"acceptance_artifact": acceptance_id, "status": acceptance["status"],
                            "review": acceptance["review"]}
        guarded = guard_receipt(run, state, "export", session, delivery_binding, claims)
    staging_root = run / ".delivery-staging"
    staging_root.mkdir(exist_ok=True)
    # A file browser can create metadata during removal of a staging directory.
    # Keep scratch space outside the published tree and retain the verified
    # publication even if the final removal of scratch metadata fails.
    with TemporaryDirectory(prefix=".pending-", dir=staging_root, ignore_cleanup_errors=True) as temporary:
        stage = Path(temporary) / eid
        stage.mkdir()
        shutil.copytree(run / "input", stage / "input")
        shutil.copytree(run / state["artifacts"][subject]["path"], stage / "subject")
        shutil.copytree(run / "rules", stage / "rules")
        for aid, entry in state["artifacts"].items():
            shutil.copytree(run / entry["path"], stage / "evidence" / aid, copy_function=records.copy_archive_file)
        for cid, entry in state["commands"].items():
            shutil.copytree(run / entry["path"], stage / "commands" / cid, copy_function=records.copy_archive_file)
        project = state["artifacts"].get(report.get("project_artifact"))
        if project:
            shutil.copytree(run / project["path"], stage / "lean-project")
        records.save(stage / "problem.json", records.problem_from(run, state))
        records.save(stage / "assessment.json", assessment)
        records.save(stage / "run-record.json", state)
        records.save(stage / "correspondence.json", index)
        records.save(stage / "change-impact.json", impact)
        if evidence:
            records.save(stage / "source-evidence.json", evidence)
        manifest = {"schema_version": records.SCHEMA, "kind": "verification_report", "id": eid, "run_id": state["id"],
                    "created_at": records.now(), "synthetic": bool(state.get("synthetic")),
                    "input_sha256": state["input"]["sha256"], "subject_id": subject,
                    "subject_sha256": state["artifacts"][subject]["sha256"], "review_id": rid, "assessment": assessment}
        delivery, extras = None, []
        if acceptance_id:
            digest = state["artifacts"][acceptance_id]["sha256"]
            name, = state["artifacts"][acceptance_id]["files"]
            shutil.copyfile(stage / "evidence" / acceptance_id / name, stage / "acceptance.json")
            adapter = archive_replay_adapter(stage, state, report)
            records.save(stage / "reproduction.json", reproduction(stage, state, report))
            extras = [stage / "acceptance.json", stage / "reproduction.json"]
            if adapter:
                extras.append(adapter)
            if lean_zip:
                extras.append(zip_lean_project(stage, project))
            delivery = {"schema_version": DELIVERY_SCHEMA, "acceptance_artifact": acceptance_id,
                        "acceptance_sha256": digest, "status": acceptance["status"], "export_id": eid}
            required = (read_task(run, state) or {}).get("require_reproduction")
            if reuse_reproduction_from:
                delivery["reproduction_origin"] = reuse_reproduction(run, state, stage, acceptance_id,
                                                                       reuse_reproduction_from)
                delivery["reproduction_status"] = "passed"
                extras.append(stage / REPRODUCTION_CHECK)
            elif reproduce or (required and acceptance["status"] != "interim"):
                execution = reproduce_project(stage, state, report, dependencies_from, timeout, archive_execution=True,
                                              worker_root=work_directory(run) if protected(state) else None)
                path = stage / REPRODUCTION_CHECK
                records.save(path, execution)
                extras.append(path)
                delivery["reproduction_status"] = execution["status"]
            elif required:
                delivery["reproduction_status"] = "pending"
            manifest.update(acceptance_artifact=acceptance_id, acceptance_sha256=digest, delivery=delivery)
        metrics = phase_metrics(run, state)
        if metrics["recorded"]:
            records.save(stage / PHASE_METRICS, metrics)
            extras.append(stage / PHASE_METRICS)
        page = build_offline_report(run, state, subject, report, assessment, index, evidence, impact,
                                    delivery=delivery, attachments=extras)
        (stage / "report.html").write_text(page, encoding="utf-8")
        copied = {"input": state["input"], "subject": state["artifacts"][subject], "rules": state["rules"]}
        copied.update(("evidence/" + aid, entry) for aid, entry in state["artifacts"].items())
        copied.update(("commands/" + cid, entry) for cid, entry in state["commands"].items())
        if project:
            copied["lean-project"] = project
        bound_metadata = {f"{prefix}/{name}" for prefix, entry in copied.items()
                          for name in entry["files"] if Path(name).name == ".DS_Store"}
        for path in stage.rglob(".DS_Store"):
            name = path.relative_to(stage).as_posix()
            if name not in bound_metadata:
                for metadata in staged_finder_metadata(stage, [name]):
                    metadata.unlink(missing_ok=True)
        manifest["files"] = records.manifest(stage)
        records.save(stage / "manifest.json", manifest, exclusive=True)
        manifest_sha256 = records.sha((stage / "manifest.json").read_bytes())
        if acceptance_id:
            checked_delivery = verify_staged_delivery(stage, manifest_sha256)
            guarded = guard_receipt(run, state, "export", session, delivery_binding, claims)
        stage.rename(destination)
    state["exports"].append({"id": eid, "path": destination.relative_to(run).as_posix(),
                             "manifest_sha256": manifest_sha256})
    details = {"id": eid, "subject": subject, "impact_review_status": assessment["change_impact_review"]["status"],
               **guarded}
    if evidence and not evidence["diagnostics"] and not impact.get("definition_number_conflicts"):
        details["body_definition_numbers"] = {nid: row["number"] for nid, row in evidence["definitions"].items()}
    if acceptance_id:
        details["acceptance_artifact"] = acceptance_id
    records.persist(run, state, "exported", details)
    result = {"export": str(destination), "manifest": manifest, "manifest_sha256": manifest_sha256}
    if checked_delivery:
        result["delivery_check"] = {**checked_delivery, "bundle": str(destination)}
        if process_cleanup := after_delivery(run, state, delivery, cleanup):
            result["process_cleanup"] = process_cleanup
    return result


def export_verifier(run, state, subject, rid):
    report, assessment, evidence, impact, _, _ = assembly(run, state, subject, rid)
    return write_export(run, state, subject, rid, (report, assessment, evidence, impact))


def add_cli(sub):
    from lean_environment_audit import positive_seconds
    from verification_workflow import add_claim_option

    deliver = sub.add_parser("deliver", help="Stage and verify a Verifier bundle from a saved acceptance decision")
    deliver.add_argument("run")
    deliver.add_argument("--subject", required=True, help="Saved acceptance artifact ID")
    deliver.add_argument("--lean-zip", action="store_true", help="Include a Lean source ZIP and its offline download")
    replay = deliver.add_mutually_exclusive_group()
    replay.add_argument("--reproduce", action="store_true", help="Rebuild and replay the staged bundle before delivery")
    replay.add_argument("--reuse-reproduction", metavar="EXPORT_ID",
                        help="Reuse a verified build and replay of the same acceptance and archive")
    deliver.add_argument("--dependencies-from", help="Worktree with matching local or pinned Lake packages")
    deliver.add_argument("--timeout", type=positive_seconds, default=600)
    deliver.add_argument("--session")
    add_claim_option(deliver)
    add_cleanup_option(deliver)
    verify = sub.add_parser("verify-delivery", help="Verify the exact files and readability bindings of a Verifier export")
    verify.add_argument("bundle")
    verify.add_argument("--expected-manifest-sha256")
    reproduce = sub.add_parser("reproduce-delivery", help="Rebuild and replay a verified export in a fresh directory")
    reproduce.add_argument("bundle")
    reproduce.add_argument("--expected-manifest-sha256")
    reproduce.add_argument("--dependencies-from")
    reproduce.add_argument("--timeout", type=positive_seconds, default=600)


def run_cli(args):
    if args.action in {"verify-delivery", "reproduce-delivery"}:
        result = verify_delivery(args.bundle, args.expected_manifest_sha256)
        if args.action == "reproduce-delivery" and result["ok"]:
            directory = Path(args.bundle).expanduser().resolve()
            try:
                state = parse_json_file(directory / "run-record.json")
                manifest = parse_json_file(directory / "manifest.json")
                subject = state["artifacts"][manifest["subject_id"]]
                name, = subject["files"]
                report = parse_json_file(directory / "subject" / name)
                result["reproduction"] = reproduce_project(directory, state, report, args.dependencies_from, args.timeout)
            except (ValueError, KeyError, TypeError, OSError) as error:
                result.update(ok=False, diagnostics=[str(error)])
        return result
    with records.locked(args.run):
        run, state = records.state_of(args.run)
        receipt, package = checked(run, state, args.subject)
        return write_export(run, state, receipt["subject"], receipt["review"], package,
                            acceptance_id=args.subject, lean_zip=args.lean_zip,
                            reproduce=args.reproduce, reuse_reproduction_from=args.reuse_reproduction,
                            dependencies_from=args.dependencies_from, timeout=args.timeout,
                            session=records.session_id(args.session) if args.claim else None, claims=args.claim,
                            cleanup=args.cleanup)
