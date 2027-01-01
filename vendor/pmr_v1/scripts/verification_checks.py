"""Execute final Lean checks and bind their independent review to Step 6."""
from copy import deepcopy
from hashlib import file_digest
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

import research as records
from lean_environment_audit import imported_module_fingerprints, pinned_tools, source_snapshot
from verification_evidence import AXIOMS, FrozenSources, array, dictionary, review_evidence, text
from verification_impact import NON_PROOF, fingerprint, names
from verification_interface import (
    CANDIDATE, PROOF, actual_audit, artifact, final_interface_evidence, graph_record, inspected_names, lean_mapping,
    readiness, save_record,
)
from verification_proof import HANDOFF as PROOF_HANDOFF, PREFLIGHT, final_proof_evidence
from verification_task import read_task

PLAN = "lean-check-plan"
CHECKS = "lean-checks"
STEP6 = "step6-subject"
REPLAY_MARKER = "PMR_LEAN_REPLAY_JSON:"
CHECK_KINDS = (
    "lean-placeholder-scan", "lean-project-build", "lean-clean-build", "lean-dependency-audit", "lean-kernel-replay",
)
LAYOUT_CHECKS = {"lean-module-layout": "build", "lean-clean-module-layout": "clean_build"}
TOOLS = ("lean_source_audit.py", "lean_environment_audit.py", "lean_environment_audit.lean.in",
         "lean_kernel_replay.lean", "verification_checks.py")


def store(run, state, kind, session, value, plan, *, claims=()):
    return save_record(run, state, kind, session, value, {"graph": plan["graph"], "node": sorted(plan["declarations"])},
                       claims=claims)


def math_nodes(report):
    return {node["id"]: node for node in report["nodes"] if node["kind"] not in NON_PROOF}


def plan_bindings(run, state, draft, *, read, read_scope=None, stages=None):
    """Resolve the exact receipts required for Step 5 without opening Lean audits."""
    def receipt(identifier, kind):
        records.require(state["artifacts"].get(identifier, {}).get("kind") == kind,
                        f"Expected a {kind} record: {identifier}.")
        return read(identifier)

    report = read(draft)
    graph_id = report["source_graph_artifact"]
    graph = read(graph_id)
    from verification_contract import enabled as contract_enabled, validate_frozen_inventory
    if contract_enabled(state):
        validate_frozen_inventory(graph, report)
    ids = names([node["id"] for node in report["nodes"]], "Report nodes")
    records.require(ids == names(report["inventory"], "Report inventory") == set(graph["inventory"]),
                    "Use exactly the inventory of the frozen source graph.")
    records.require(report["input_sha256"] == state["input"]["sha256"], "Report refers to a different source snapshot.")
    if stages is None:
        stages = readiness(state, graph_id, graph)["nodes"]
    local = math_nodes(report)
    records.require(local.keys() == stages.keys(), "The report changed mathematical node kinds or scope.")
    declarations, interfaces, candidates, proofs, refutations = {}, {}, {}, {}, {}
    graph_review = None
    for nid in sorted(stages):
        stage = stages[nid]
        main = stage["statement"]
        records.require(main["state"] == "accepted", f"{nid}: missing current Step 3 approval.")
        candidate = receipt(main["candidate"], CANDIDATE)
        records.require(candidate["source_kind"] == local[nid]["kind"], f"{nid}: report changed the source node kind.")
        interfaces[nid] = main["assessment"]
        candidates[nid] = main["candidate"]
        graph_review = candidate["graph_review"]
        declarations[nid] = candidate["declarations"]
        if "proof" in stage:
            proof = stage["proof"]
            records.require(proof["state"] in {"complete", "refuted"}, f"{nid}: missing current Lean proof completion.")
            proofs[nid] = proof["receipt"]
            verified = receipt(proof["receipt"], PROOF)
            declarations[nid] = list(verified["proofs"])
            if verified.get("refutation"):
                refutations[nid] = verified["refutation"]
        submitted = local[nid].get("lean_declarations")
        records.require(submitted is None or names(submitted, nid) == set(declarations[nid]),
                        f"{nid}: draft declarations differ from the current Step 3 or Step 4 receipt.")
    records.require(declarations, "Select a source graph with mathematical items.")
    task = read_task(run, state, read_scope) or {}
    required = set(task.get("required_proof_ids", [])) or set(proofs)
    handoffs = sorted(names(report.get("proof_handoff_artifacts", []), "Step 4 proof handoffs"))
    covered = set()
    for aid in handoffs:
        handoff = receipt(aid, PROOF_HANDOFF)
        receipts = handoff["proof_receipts"]
        nodes = set(handoff["nodes"])
        records.require(handoff["graph"] == graph_id and nodes == receipts.keys() and not (nodes & covered)
                        and all(proofs.get(nid) == receipt for nid, receipt in receipts.items()),
                        f"{aid}: stale, duplicate or out-of-scope Step 4 receipt.")
        covered.update(nodes)
    records.require(required <= covered, "Missing Step 4 proof handoffs: " + ", ".join(sorted(required - covered)))
    scope = {"draft": draft, "graph": graph_id, "graph_review": graph_review, "declarations": declarations,
             "interfaces": interfaces, "candidates": candidates, "proofs": proofs, "proof_handoffs": handoffs}
    from verification_assurance import enabled as local_enabled, requests
    from verification_manuscript import local_refutations
    registry = report["source_registry"]
    negative = set(local_refutations(registry))
    if local_enabled(state):
        inspected, positive, refutations_needed = requests(registry)
        negative.update(refutations_needed)
        if inspected:
            scope["local_inspect"] = sorted(inspected)
        if positive:
            scope["local_comparisons"] = [list(pair) for pair in sorted(positive)]
    if negative:
        scope["local_refutations"] = [list(pair) for pair in sorted(negative)]
    return scope | ({"refutations": refutations} if refutations else {})


def plan_scope(run, state, draft):
    def read(identifier):
        return records.artifact_json(run, state, identifier, unique_keys=True)

    scope = plan_bindings(run, state, draft, read=read)
    graph_record(run, state, scope["graph"], scope["graph_review"])
    inspected = set(registered_names(read(draft), scope["declarations"])) | set(scope.get("local_inspect", []))
    for aid in scope["candidates"].values():
        inspected.update(read(aid)["signature"]["declarations"])
    inspections = {}
    for aid in scope["proof_handoffs"]:
        handoff = read(aid)
        packet = artifact(run, state, handoff["preflight"], PREFLIGHT)
        inspected.update(inspected_names(run, state, packet["audit"], inspections))
    return {**scope, "inspect": sorted(inspected)}


def dependency_layout(root, manifest, source, packages_dir):
    """Describe dependency paths without rewriting the frozen Lake manifest."""
    packages = manifest["packages"]
    if not packages:
        return {"source": None, "links": {}, "absolute": {}, "prefix": "."}
    records.require(source, "Provide --dependencies-from with the existing pinned Lean worktree.")
    worktree = Path(source).expanduser().resolve(strict=True)
    config = "lakefile.lean" if (root / "lakefile.lean").is_file() else "lakefile.toml"
    for pin in ("lean-toolchain", config, "lake-manifest.json"):
        records.require((worktree / pin).read_bytes() == (root / pin).read_bytes(),
                        f"Dependency worktree differs from the frozen {pin}.")
    links, absolute = {}, {}
    for item in packages:
        if item["type"] == "git":
            name = item["name"]
            records.require(re.fullmatch(r"[A-Za-z0-9_.-]+", name) and name not in {".", ".."},
                            "Invalid pinned package name.")
            target = worktree / packages_dir / name
            revision = subprocess.run(["git", "-C", str(target), "rev-parse", "HEAD"],
                                      capture_output=True, text=True, check=False, timeout=30)
            records.require(revision.returncode == 0 and revision.stdout.strip() == item["rev"],
                            f"{name}: the existing dependency checkout must match the frozen revision.")
            status = subprocess.run(["git", "--no-optional-locks", "-C", str(target),
                                     "status", "--porcelain", "--untracked-files=no"],
                                    capture_output=True, text=True, check=False, timeout=60)
            records.require(status.returncode == 0 and not status.stdout, f"{name}: the pinned dependency has tracked edits.")
            links[target.parent] = target.parent.resolve(strict=True)
        elif item["type"] == "path":
            path = Path(item["dir"])
            if path.is_absolute():
                absolute[item["name"]] = str(path.resolve(strict=True))
            else:
                target = Path(os.path.abspath(worktree / path))
                records.require((target / item.get("configFile", "lakefile.toml")).is_file(),
                                f"{item['name']}: the pinned relative dependency is missing.")
                if not target.is_relative_to(worktree):
                    links[target] = target.resolve(strict=True)
        else:
            raise ValueError(f"Unsupported frozen Lake dependency kind: {item['type']}")
    anchor = Path(os.path.commonpath([worktree, *links]))
    return {"source": str(worktree), "prefix": worktree.relative_to(anchor).as_posix(),
            "links": {key.relative_to(anchor).as_posix(): str(value) for key, value in sorted(links.items())},
            "absolute": absolute}


def freeze_plan(run, state, args):
    from verifier_custody import protected, work_directory

    records.require(state["role"] == "verifier", "Lean checks require a Verifier run.")
    scope = plan_scope(run, state, args.subject)
    report = records.artifact_json(run, state, args.subject, unique_keys=True)
    project = report["project_artifact"]
    project_record = state["artifacts"][project]
    root = run / project_record["path"]
    files, modules = source_snapshot(root, layout_timeout=60, worker_root=work_directory(run) if protected(state) else None)
    # A portable source snapshot must rebuild local Lean artifacts.
    compiled = [path for path in project_record["files"]
                if path.endswith((".olean", ".olean.server", ".olean.private", ".ilean", ".ir"))]
    records.require(not compiled, "Checkpoint a source-only Lean project. Found: " + ", ".join(compiled))
    manifest = records.load(root / "lake-manifest.json")
    config = None
    if "lakefile.toml" in files:
        with (root / "lakefile.toml").open("rb") as stream:
            config = tomllib.load(stream)
    package, packages_dir = (config or manifest)["name"], manifest.get("packagesDir", ".lake/packages")
    records.require(package == manifest["name"] and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", package),
                    "Expected the same root package name in the frozen Lake configuration and manifest.")
    records.require(packages_dir.startswith(".lake/") and records.manifest_path(packages_dir),
                    "Use a project-local Lake packages directory under .lake.")
    lean_dir = None
    if config is not None:
        build_dir, lib_dir = config.get("buildDir", ".lake/build"), config.get("leanLibDir", "lib/lean")
        records.require(records.manifest_path(build_dir) and records.manifest_path(lib_dir),
                        "Lake build and Lean library directories must be project-relative.")
        lean_dir = (Path(build_dir) / lib_dir).as_posix()
    deps = dependency_layout(root, manifest, args.dependencies_from, packages_dir)
    lean, lake, pin = pinned_tools(root, dict(os.environ))
    scripts = records.ROOT / "scripts"
    tools = {str(path): records.sha(path.read_bytes()) for path in
             (lean, lake, *(scripts / name for name in TOOLS))}
    plan = {**scope, "project_artifact": project, "project_sha256": project_record["sha256"],
            "input_sha256": state["input"]["sha256"], "files": files, "modules": modules,
            "targets": ["@" + package, *("+" + name for name in modules)],
            "lean_dir": lean_dir, "packages_dir": packages_dir, "dependencies": deps,
            "toolchain": pin, "lean": str(lean), "lake": str(lake), "tool_hashes": tools}
    return store(run, state, PLAN, args.session, plan, plan, claims=getattr(args, "claim", ()))


def isolated_copy(root, project, plan):
    deps = plan["dependencies"]
    stage = root / deps["prefix"]
    shutil.copytree(project, stage)
    for relative, source in sorted(deps["links"].items(), key=lambda item: (len(Path(item[0]).parts), item[0])):
        path, source = root / relative, Path(source)
        if path.exists():
            if path.resolve() == source:
                continue
            # A path package can be an ancestor of the task, as with FormalizationBase.
            records.require(stage.is_relative_to(path), f"Conflicting dependency path in the staging tree: {relative}")
            for child in source.iterdir():
                target = path / child.name
                if not target.exists() and not target.is_symlink():
                    target.symlink_to(child, target_is_directory=child.is_dir())
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(source, target_is_directory=True)
    return stage


def layout_argv(plan):
    return [plan["lake"], "query", "--json", "--no-build", "--no-cache",
            *(f"+{name}:olean" for name in plan["modules"])]


def layout_paths(stdout, stage, plan):
    lines = stdout.splitlines()
    records.require(len(lines) == len(plan["modules"]), "Lake query did not return each built module.")
    outputs = {}
    for name, line in zip(plan["modules"], lines):
        value = json.loads(line)
        records.require(isinstance(value, str), f"Lake query returned no compiled module path for {name}.")
        path = (stage / value).resolve()
        module_path = name.replace(".", "/") + ".olean"
        records.require(path.is_relative_to(stage) and path.as_posix().endswith("/" + module_path),
                        f"{name}: Lake reported an unexpected project module path.")
        outputs[name] = path.relative_to(stage).as_posix()
    return outputs


def compiled_parts(stage, plan, layout=None):
    modules, bindings = {}, set()
    for name in plan["modules"]:
        base = (stage / layout[name] if layout is not None else
                stage / plan["lean_dir"] / (name.replace(".", "/") + ".olean"))
        records.require(base.is_file() and base.resolve().is_relative_to(stage),
                        f"Missing project-local compiled module: {name}")
        parts = {part.relative_to(stage).as_posix(): records.sha(part.read_bytes())
                 for suffix in (".olean", ".olean.private", ".olean.server", ".ir")
                 for part in [base.with_suffix(suffix)] if part.is_file()}
        modules[name] = parts
        bindings.update(stage / part for part in parts)
    return modules, sorted(bindings)


def replay_rows(stdout, plan, catalogue):
    payloads = [line[len(REPLAY_MARKER):] for line in stdout.splitlines() if line.startswith(REPLAY_MARKER)]
    records.require(len(payloads) == 1, "Expected one actual kernel replay result.")
    result = json.loads(payloads[0], object_pairs_hook=records.unique_json_object)
    records.require(result["schema_version"] == "pmr-lean-kernel-replay/1", "Unsupported kernel replay evidence.")
    paths = dict(result["modules"])
    records.require(len(paths) == len(result["modules"]) and plan["modules"].keys() <= paths.keys(),
                    "Kernel replay omitted a project module or reported duplicates.")
    rows = catalogue["declarations"] + catalogue["inspected_declarations"]
    expected_skips = {(row["lean_name"], row["module"]) for row in rows if row["unsafe"] or row["partial"]}
    expected = {(row["lean_name"], row["module"]) for row in rows} - expected_skips
    reported = {tuple(item) for item in result["declarations"]}
    skipped = {tuple(item) for item in result["skipped"]}
    missing = sorted(name for name, _ in expected - reported)
    extra = sorted(name for name, _ in reported - expected)
    skip_diff = sorted(name for name, _ in (skipped ^ expected_skips))
    records.require(not (missing or extra or skip_diff) and len(reported) == len(result["declarations"])
                    and len(skipped) == len(result["skipped"]),
                    f"Kernel replay declaration coverage differs. Missing: {missing}. Extra: {extra}. "
                    f"Unexpected skipped coverage: {skip_diff}.")
    return paths, sorted(name for name, _ in reported), sorted(name for name, _ in skipped)


def replay_output(stdout, plan, stage, catalogue, compiled):
    paths, declarations, skipped = replay_rows(stdout, plan, catalogue)
    for name, parts in compiled.items():
        local = next(path for path in parts if path.endswith(".olean"))
        records.require(Path(paths[name]).resolve() == (stage / local).resolve(),
                        f"{name}: replay loaded a different compiled module.")
    imported = imported_module_fingerprints({"actual_imported_modules": list(paths),
                                             "external_module_paths": [[name, path] for name, path in paths.items()
                                                                       if name not in plan["modules"]]},
                                            plan["modules"], stage)
    records.require(imported.items() <= catalogue["imported_module_fingerprints"].items(),
                    "Kernel replay used different compiled imports from the declaration audit.")
    return {"modules": sorted(compiled), "declarations": declarations, "skipped": skipped,
            "import_sha256": fingerprint(imported)}


def final_report(run, state, plan, binding, rows):
    report = deepcopy(records.artifact_json(run, state, plan["draft"], unique_keys=True))
    for key in ("step5_checks_artifact", "step5_review_id"):
        report.pop(key, None)
    report.update(binding)
    for nid, node in math_nodes(report).items():
        for key in (*NODE_CHOICES, "statement_reason", "model_reason", "original_proof_reason",
                    "lean_proof_correspondence_reason"):
            node.pop(key, None)
        declarations = plan["declarations"][nid]
        refutation = plan.get("refutations", {}).get(nid)
        node.update(lean_mapping(rows, declarations))
        supporting = node.get("supporting_declarations", [])
        for name in supporting:
            row = rows.get(name, {})
            source_file = row.get("source_file")
            records.require(source_file in plan["files"] and row.get("source_sha256") == plan["files"][source_file],
                            f"{nid}: supporting declaration {name} has no audited local source.")
        node["lean_sources"].update(lean_mapping(rows, supporting)["lean_sources"])
        node.update(expanded_type_fingerprint=rows[declarations[0]]["expanded_type_fingerprint"],
                    axioms=sorted({axiom for name in declarations for axiom in rows[name]["axioms"]}),
                    formal_status="defined" if node["kind"] == "definition" else "refuted" if refutation else "proved")
        if refutation:
            node["refutation_interfaces"] = refutation
        else:
            node.pop("refutation_interfaces", None)
    return report


def run_checks(run, args):
    from verification_workflow import guard_receipt

    run, state = records.state_of(run)
    session = records.session_id(args.session)
    plan = artifact(run, state, args.subject, PLAN)
    claims = getattr(args, "claim", ())
    guard_receipt(run, state, CHECKS, session, {"plan": args.subject}, claims)
    records.require(args.timeout > 0, "Pass a positive --timeout.")
    records.require(all(plan[key] == value for key, value in plan_scope(run, state, plan["draft"]).items()),
                    "Step 3 or Step 4 changed. Freeze a new Lean check plan.")
    records.require(all(records.sha(Path(path).read_bytes()) == digest for path, digest in plan["tool_hashes"].items()),
                    "A planned Lean executable or audit script changed. Freeze a new check plan.")
    root = run / state["artifacts"][plan["project_artifact"]]["path"]
    manifest = records.load(root / "lake-manifest.json")
    records.require(plan["dependencies"] == dependency_layout(root, manifest, plan["dependencies"]["source"],
                                                                plan["packages_dir"]),
                    "Pinned dependency locations changed since planning.")
    scripts = records.ROOT / "scripts"
    env = {key: value for key, value in os.environ.items()
           if key not in {"LEAN_PATH", "LEAN_SRC_PATH", "LEAN_SYSROOT", "LAKE_HOME", "LAKE_CONFIG"}}
    env["PATH"] = str(Path(plan["lean"]).parent) + os.pathsep + env.get("PATH", "")
    env["GIT_ALLOW_PROTOCOL"] = ""
    result = {"plan": args.subject, "ok": False, "commands": {}, "coverage": {}, "diagnostics": []}
    cmds = result["commands"]
    with TemporaryDirectory(prefix="pmr-step5-", dir=run / "work") as directory:
        directory = Path(directory)
        stage = "isolated staging"
        try:
            normal = isolated_copy(directory / "project", root, plan)
            clean = isolated_copy(directory / "rebuild", root, plan)

            def run_one(kind, argv, cwd, extra=(), timeout=args.timeout):
                bindings = [cwd / path for path in plan["files"]] + list(extra)
                receipt = records.command(run, [str(arg) for arg in argv], cwd=cwd, bindings=bindings,
                                          timeout=timeout, kind=kind, env=env)
                cmds[kind] = receipt["id"]
                records.require(receipt["exit_code"] == 0 and receipt["inputs_unchanged"],
                                f"{kind} failed or changed its inputs. See {receipt['id']}.")
                records.require(all(receipt["before"].get(str(Path(path).resolve())) == plan["tool_hashes"][str(path)]
                                    for path in extra if str(path) in plan["tool_hashes"]),
                                f"{kind} did not use the planned tool bytes.")
                if kind == "lean-clean-build":
                    records.require(receipt["clean_environment"]["outputs_before"] == [],
                                    "The isolated rebuild started with local Lean outputs.")
                return run / "commands" / receipt["id"] / "stdout.txt"

            stage = "placeholder scan"
            scanner = scripts / "lean_source_audit.py"
            scan = records.load(run_one("lean-placeholder-scan", [sys.executable, scanner, clean], clean, [scanner]))
            records.require(scan["complete"] and scan["findings"] == [] and scan["scanned_files"] == plan["files"],
                            "The source scan does not cover the frozen Lean source and pin manifest.")
            stage = "full project build"
            build = [plan["lake"], "build", *plan["targets"], "--no-cache"]
            run_one("lean-project-build", build, normal, [plan["lake"], plan["lean"]])
            layout = None
            if plan["lean_dir"] is None:
                output = run_one("lean-module-layout", layout_argv(plan), normal, [plan["lake"], plan["lean"]])
                layout = layout_paths(output.read_text(), normal, plan)
            result["coverage"]["build"], _ = compiled_parts(normal, plan, layout)
            stage = "isolated rebuild"
            run_one("lean-clean-build", build, clean, [plan["lake"], plan["lean"]])
            if plan["lean_dir"] is None:
                output = run_one("lean-clean-module-layout", layout_argv(plan), clean, [plan["lake"], plan["lean"]])
                clean_layout = layout_paths(output.read_text(), clean, plan)
                records.require(clean_layout == layout, "Different module layout in the isolated rebuild.")
                layout = clean_layout
            compiled, outputs = compiled_parts(clean, plan, layout)
            result["coverage"]["clean_build"] = compiled
            stage = "type and axiom audit"
            audit = scripts / "lean_environment_audit.py"
            template = scripts / "lean_environment_audit.lean.in"
            request = [arg for name in plan["inspect"] for arg in ("--inspect", name)]
            for interface, proof in plan.get("local_comparisons", []):
                request.extend(("--compare", interface, proof))
            for interface, proof in planned_negations(plan):
                request.extend(("--compare-not", interface, proof))
            audit_out = run_one(
                "lean-dependency-audit", [sys.executable, audit, clean, *plan["modules"], *request,
                                          "--receipt-dir", directory / "audit", "--stdout-only",
                                          "--timeout", str(args.timeout)],
                clean, [audit, template, plan["lean"], plan["lake"], *outputs], timeout=4 * args.timeout + 60)
            catalogue_file = directory / "catalogue.json"
            records.copy_archive_file(audit_out, catalogue_file)
            catalogue = records.checkpoint(run, catalogue_file, session)
            result["declaration_catalog_artifact"] = catalogue["id"]
            binding = {"project_artifact": plan["project_artifact"], "declaration_catalog_artifact": catalogue["id"],
                       "project_commands": cmds}
            _, state = records.state_of(run)
            context = actual_audit(run, state, binding)
            rows = context["rows"]
            catalogue = {key: context[key] for key in ("modules", "scanned_files", "statement_comparisons",
                                                        "statement_negations")}
            catalogue.update(declarations=[rows[name] for name in context["declarations"]],
                             inspected_declarations=[row for row in rows.values() if "module_sha256" in row],
                             imported_module_fingerprints=context["metadata"]["imported"])
            catalogue_policy(plan, catalogue, rows)
            check_statement_targets(plan, catalogue)
            report = final_report(run, state, plan, binding, context["rows"])
            stage = "frozen Lean interfaces and proof handoffs"
            interface_blockers, _ = final_interface_evidence(run, state, report, context=context)
            proof_blockers, _, _ = final_proof_evidence(run, state, report, context=context)
            records.require(not (interface_blockers or proof_blockers), "\n".join(interface_blockers + proof_blockers))
            stage = "fresh kernel replay"
            replay = scripts / "lean_kernel_replay.lean"
            replay_request = directory / "audit" / "replay-targets.json"
            records.save(replay_request, {"modules": list(plan["modules"]),
                                          "inspected": [row["lean_name"] for row in catalogue["inspected_declarations"]]})
            stdout = run_one("lean-kernel-replay",
                             [plan["lake"], "env", plan["lean"], "--run", replay, replay_request],
                             clean, [replay, replay_request, plan["lean"], plan["lake"], *outputs])
            result["coverage"]["kernel_replay"] = replay_output(stdout.read_text(), plan, clean, catalogue, compiled)
            result["coverage"]["types_and_axioms"] = sorted(context["rows"])
            from verifier_local_evidence import enabled as lazy_evidence_enabled, write_blobs
            if lazy_evidence_enabled(state):
                write_blobs(directory / "audit", root, report, rows)
            result["report"] = report
            result["ok"] = True
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
            result["diagnostics"].append({"stage": stage, "message": str(error)})
        if (directory / "audit").is_dir() and any((directory / "audit").rglob("*.*")):
            result["audit_evidence_artifact"] = records.checkpoint(run, directory / "audit", session)["id"]
    with records.locked(run):
        _, state = records.state_of(run)
        result["command_hashes"] = {cid: state["commands"][cid]["sha256"] for cid in cmds.values()}
        return store(run, state, CHECKS, session, result, plan, claims=claims)


def registered_names(draft, declarations):
    """Inspect the mapped names and explicitly registered imported bridges and results."""
    registry = draft["source_registry"]
    bindings = []
    for item in registry["definitions"].values():
        bindings.extend(item.get("bridges", []))
    for use in registry["uses"].values():
        bindings.extend(use.get("bridges", []))
        if use.get("lean", {}).get("status") in {"proved", "conditional"}:
            bindings.append(use["lean"])
    from verification_manuscript import annotated_names
    return sorted({binding["name"] for binding in bindings}
                  | {name for group in declarations.values() for name in group}
                  | set(annotated_names(registry)))


def catalogue_policy(plan, raw, rows):
    records.require(raw["modules"] == plan["modules"] and raw["scanned_files"] == plan["files"],
                    "The actual declaration audit differs from the planned project modules and files.")
    missing = set(plan["inspect"]) - rows.keys()
    records.require(not missing, "Mapped declarations missing from the type/axiom audit: " + ", ".join(sorted(missing)))
    required, pending = set(), set(plan["inspect"])
    while pending:
        name = pending.pop()
        required.add(name)
        pending.update((set(rows[name]["dependencies"]) & rows.keys()) - required)
    invalid = []
    for name, row in sorted(rows.items()):
        unproved = set(row["axioms"]) - AXIOMS
        if (unproved or (row["kind"] == "axiom" and name not in AXIOMS)
                or (name in required and (row["unsafe"] or row["partial"]))):
            invalid.append(f"{name} ({', '.join(sorted(unproved)) or row['kind']}; unsafe={row['unsafe']}, partial={row['partial']})")
    records.require(not invalid, "Declarations outside strict Lean trust: " + "; ".join(invalid))


def planned_negations(plan):
    pairs = {tuple(pair) for pair in plan.get("local_refutations", [])}
    pairs.update(pair for group in plan.get("refutations", {}).values() for pair in group.items())
    return sorted(pairs)


def check_statement_targets(plan, catalogue):
    comparisons = sorted(map(tuple, plan.get("local_comparisons", [])))
    for field, wanted, label in (("statement_comparisons", comparisons, "local"),
                                 ("statement_negations", planned_negations(plan), "negated")):
        if wanted:
            observed = sorted((row["interface"], row["proof"])
                              for row in catalogue.get(field, []) if row["equal"] is True)
            records.require(wanted == observed, f"Lean did not verify exactly the planned {label} targets.")


def repair_source_artifacts(state, report):
    from verification_graph import evidence_artifacts
    from verification_assurance import enabled as local_enabled
    return set(evidence_artifacts(report["source_registry"].get("repairs", {}))) if local_enabled(state) else set()


def additional_review_artifacts(run, state, report):
    from verification_contract import FIELD, enabled
    from verification_graph import evidence_artifacts

    if not enabled(state):
        return set()
    registry = report["source_registry"]
    contract = registry.get(FIELD, {})
    bound = set(evidence_artifacts(contract))
    if contract.get("edition"):
        bound.add(contract["edition"])
    for row in contract.get("issues", {}).values():
        if row.get("kind") == "translation" and row.get("repair"):
            identifier = row["repair"]["baseline"]
            candidate = artifact(run, state, identifier, CANDIDATE)
            bound.update((identifier, candidate["project"], candidate["audit"]["declaration_catalog_artifact"]))
    for aid, kit, spec in historical_comparison_artifacts(run, state, registry):
        bound.update((aid, kit, spec))
    return bound


def historical_comparison_artifacts(run, state, registry):
    from verification_historical import enabled

    if not enabled(state):
        return
    sources = FrozenSources(run, state)
    for claim in registry.get("contributions", {}).values():
        for comparison in claim.get("comparisons", {}).values():
            if aid := comparison.get("history_artifact"):
                raw, _, _ = sources.file("history.json", aid)
                receipt = json.loads(raw, object_pairs_hook=records.unique_json_object)
                yield aid, receipt["kit"]["artifact"], receipt["spec"]["artifact"]


def review_artifacts(run, state, checks):
    from verification_review_edits import evidence_ids, linked_edits

    plan_id = checks["plan"]
    plan = artifact(run, state, plan_id, PLAN)
    report = checks["report"]
    repairs = repair_source_artifacts(state, report) | additional_review_artifacts(run, state, report)
    edits = evidence_ids(linked_edits(run, state, report))
    return sorted({plan_id, plan["draft"], plan["graph"], plan["graph_review"], plan["project_artifact"],
                   checks["declaration_catalog_artifact"], checks["audit_evidence_artifact"], *plan["proof_handoffs"],
                   *plan["interfaces"].values(), *plan["candidates"].values(), *plan["proofs"].values(), *repairs, *edits})


def review_scope(report, rows):
    fields = ("lean_name", "source_file", "source_sha256", "expanded_type_fingerprint")
    return [{"id": nid, "kind": node["kind"], "source_sha256": node["source_sha256"],
             "source_excerpt_sha256": node["source_excerpt_sha256"],
             "mapped_declarations": [{key: rows[name][key] for key in fields}
                                     for name in node["lean_declarations"]]}
            for nid, node in sorted(math_nodes(report).items())]


def review_packet(run, state, checks, *, checks_id=None):
    from verification_review_edits import linked_edits

    records.require(checks["ok"], "Complete the Lean checks before requesting an independent review.")
    report = checks["report"]
    evidence, context = records.verifier_evidence(run, state, report, checks_id=checks_id)
    records.require(context and evidence, "The review packet needs a verified current catalogue.")
    required = review_artifacts(run, state, checks)
    edits = linked_edits(run, state, report)
    return {"source_evidence": evidence, "required_evidence_artifacts": required,
            **({"source_review_edits": edits} if edits else {}),
            "node_verdict_bindings": review_scope(report, context["rows"]),
            "command_hashes": checks["command_hashes"],
            "command_receipts": {kind: str(run / state["commands"][cid]["path"] / "receipt.json")
                                 for kind, cid in checks["commands"].items()}}


def check_commands(run, state, checks, plan):
    cmds = checks["commands"]
    layout_checks = LAYOUT_CHECKS if plan["lean_dir"] is None else {}
    records.require(set(cmds) == set(CHECK_KINDS) | layout_checks.keys() and len(set(cmds.values())) == len(cmds),
                    "The Step 5 record is missing a distinct command receipt.")
    records.require(checks["command_hashes"] == {cid: state["commands"][cid]["sha256"] for cid in cmds.values()},
                    "A frozen command receipt no longer matches the Step 5 record.")
    for kind, cid in cmds.items():
        command = state["commands"][cid]
        directory = run / command["path"]
        for name in ("receipt.json", "stdout.txt"):
            path = directory / name
            records.require(path.resolve().is_relative_to(run.resolve()), f"{kind}: unbound command evidence path.")
            with path.open("rb") as stream:
                records.require(file_digest(stream, "sha256").hexdigest() == command["files"][name]["sha256"],
                                f"{kind}: altered command evidence ({name}).")
        receipt = records.load(directory / "receipt.json")
        root = Path(receipt["cwd"])
        records.require(receipt["kind"] == kind and receipt["exit_code"] == 0 and receipt["inputs_unchanged"]
                        and receipt["before"] == receipt["after"]
                        and all(receipt["before"].get(str(root / path)) == digest for path, digest in plan["files"].items()),
                        f"{kind}: receipt does not bind the exact project file paths.")
        if kind in {"lean-project-build", "lean-clean-build"}:
            field = "build" if kind == "lean-project-build" else "clean_build"
            records.require(receipt["argv"] == [plan["lake"], "build", *plan["targets"], "--no-cache"]
                            and checks["coverage"][field].keys() == plan["modules"].keys(),
                            f"{kind}: build targets or compiled output coverage is incomplete.")
        if kind in {"lean-dependency-audit", "lean-kernel-replay"}:
            records.require(all(receipt["before"].get(str(root / path)) == digest
                                for parts in checks["coverage"]["clean_build"].values() for path, digest in parts.items()),
                            f"{kind}: compiled inputs differ from the isolated rebuild.")
        if kind == "lean-clean-build":
            records.require(receipt["clean_environment"] == {"observed": True, "outputs_before": []},
                            "The isolated rebuild did not start with a clean project.")
        if kind in layout_checks:
            field = layout_checks[kind]
            peer = cmds["lean-clean-build" if field == "clean_build" else "lean-project-build"]
            output = (run / state["commands"][cid]["path"] / "stdout.txt").read_text()
            paths = layout_paths(output, root, plan)
            peer_receipt = records.load(run / state["commands"][peer]["path"] / "receipt.json")
            records.require(receipt["argv"] == layout_argv(plan) and receipt["cwd"] == peer_receipt["cwd"]
                            and all(path in checks["coverage"][field][name] for name, path in paths.items()),
                            f"{kind}: the module layout does not match the built outputs.")
    raw = records.artifact_json(run, state, checks["declaration_catalog_artifact"], unique_keys=True)
    check_statement_targets(plan, raw)
    replay_dir = run / state["commands"][cmds["lean-kernel-replay"]]["path"]
    paths, declarations, skipped = replay_rows((replay_dir / "stdout.txt").read_text(), plan, raw)
    coverage = checks["coverage"]["kernel_replay"]
    records.require(coverage["modules"] == sorted(plan["modules"]) and coverage["declarations"] == declarations
                    and coverage.get("skipped", []) == skipped,
                    "The kernel coverage summary differs from the actual replay.")
    root = Path(records.load(replay_dir / "receipt.json")["cwd"])
    for name, parts in checks["coverage"]["clean_build"].items():
        path = next(path for path in parts if path.endswith(".olean"))
        records.require(Path(paths[name]) == root / path,
                        f"{name}: recorded replay loaded a different compiled project module.")


NODE_CHOICES = {
    "statement_fidelity": {"passed", "failed", "unresolved"},
    "model_fidelity": {"passed", "failed", "unresolved"},
    "assumptions_relation": {"exact", "encoding_equivalent", "different", "unresolved"},
    "conclusion_relation": {"exact", "encoding_equivalent", "different", "unresolved"},
    "model_relation": {"exact", "definitionally_equivalent", "proved_equivalent",
                       "representation_refinement_with_bridge", "different", "unresolved"},
    "original_proof": {"faithful", "minor_completion", "major_gap", "invalid", "unavailable", "unresolved"},
    "lean_proof_correspondence": {"faithful", "different_valid_route", "failed", "not_in_manuscript", "unresolved"},
}


def proof_authors(run, state, plan, report):
    takes = [artifact(run, state, aid, PROOF)["take"] for aid in plan["proofs"].values()]
    repairs = repair_source_artifacts(state, report)
    sources = [identifier for _, kit, spec in historical_comparison_artifacts(run, state, report["source_registry"])
               for identifier in (kit, spec)]
    return {state["artifacts"][aid]["producer_session_id"] for aid in
            (plan["draft"], plan["project_artifact"], *plan["proofs"].values(),
             *plan["candidates"].values(), *takes, *repairs, *sources)}


def reviewed_report(run, state, check_id, review_id):
    checks = artifact(run, state, check_id, CHECKS)
    records.require(checks["ok"], "Step 5 Lean checks are incomplete.")
    plan = artifact(run, state, checks["plan"], PLAN)
    records.require(all(plan[key] == value for key, value in plan_scope(run, state, plan["draft"]).items()),
                    "Step 3 or Step 4 changed since the checked snapshot.")
    check_commands(run, state, checks, plan)
    review = records.checked_review(run, state, check_id, review_id,
                                    verdicts=("passed", "needs_work", "rejected", "inconclusive"))
    recorded = state["artifacts"][review_id]["metadata"]["evidence_hashes"]
    required = {aid: state["artifacts"][aid]["sha256"] for aid in review_artifacts(run, state, checks)}
    records.require(required.items() <= recorded.items(), "Step 5 review omits exact evidence from its review packet.")
    report = deepcopy(checks["report"])
    records.require(state["artifacts"][review_id]["producer_session_id"] not in proof_authors(run, state, plan, report),
                    "Use an independent reviewer of the Step 5 proof/project evidence.")
    evidence, context = records.verifier_evidence(run, state, report, checks_id=check_id)
    records.require(context and evidence, "Step 5 review needs current source evidence and a verified Lean catalogue.")
    records.require(not evidence["diagnostics"],
                    "The current source evidence has binding diagnostics.\n" + "\n".join(evidence["diagnostics"]))
    semantic = review_evidence(evidence, review)
    raw = dictionary(review.get("source_evidence_review"), "Source evidence review")
    task = read_task(run, state) or {}
    required_routes = set(task.get("required_proof_ids", [])) or set(evidence["proofs"])
    records.require(not semantic["diagnostics"], "Resolve the Step 5 review diagnostics.\n" + "\n".join(semantic["diagnostics"]))
    records.require(raw.get("evidence_sha256") == evidence["sha256"]
                    and required_routes <= semantic["proofs"].keys()
                    and semantic["proofs"].keys() == raw.get("proofs", {}).keys(),
                    "Step 5 review must cover the current source registry, proof steps and differences.")
    local = math_nodes(report)
    verdicts = array(review.get("node_verdicts"), "Step 5 node verdicts")
    records.require(all(isinstance(row, dict) for row in verdicts), "Each node verdict must be an object.")
    records.require(names([row["id"] for row in verdicts], "Reviewed nodes") == local.keys(),
                    "Step 5 review must cover each mathematical node exactly once.")
    for verdict in verdicts:
        nid = verdict["id"]
        node = local[nid]
        records.require(verdict.get("kind", node["kind"]) == node["kind"]
                        and all(verdict.get(key) == node[key] for key in ("source_sha256", "source_excerpt_sha256")),
                        f"{nid}: review refers to a different source span.")
        actual = {name: context["rows"][name] for name in node["lean_declarations"]}
        declarations = array(verdict.get("mapped_declarations"), "Reviewed declarations")
        records.require(all(isinstance(row, dict) for row in declarations), "Each reviewed declaration must be an object.")
        records.require(names([row["lean_name"] for row in declarations], "Reviewed declarations") == actual.keys()
                        and all(all(row.get(key) == actual[row["lean_name"]][key]
                                    for key in ("source_file", "source_sha256", "expanded_type_fingerprint"))
                                for row in declarations), f"{nid}: review differs from the actual mapped Lean declarations.")
        required_fields = NODE_CHOICES if node["kind"] != "definition" else {
            key: choices for key, choices in NODE_CHOICES.items() if key not in {"original_proof", "lean_proof_correspondence"}}
        for key, choices in required_fields.items():
            records.require(verdict.get(key) in choices, f"{nid}: invalid independent {key} decision.")
            node[key] = verdict[key]
        if "contract" in evidence:
            clauses = {cid: row for cid, row in evidence["contract"]["interfaces"].items() if row["node"] == nid}
            resolved_differences = semantic.get("contract", {}).get("interfaces", {})
            for dimension, kinds in (("assumptions_relation", {"binder", "assumption"}),
                                     ("conclusion_relation", {"conclusion"}), ("model_relation", {"model"})):
                if node[dimension] in {"different", "unresolved"}:
                    records.require(any(row["kind"] in kinds and resolved_differences.get(cid, {}).get("decision")
                                        in {"stronger", "weaker", "different", "missing", "unresolved"}
                                        for cid, row in clauses.items()),
                                    f"{nid}: describe the non-equivalent {dimension} at an exact frozen clause.")
        for reason in ("statement_reason", "model_reason"):
            node[reason] = text(verdict.get(reason), f"{nid} {reason}")
        if node["kind"] != "definition":
            if node.get("formal_status") == "refuted":
                records.require(node["original_proof"] in {"invalid", "unavailable"}
                                and node["lean_proof_correspondence"] in {"failed", "not_in_manuscript"},
                                f"{nid}: the independent proof review conflicts with the checked refutation.")
            for reason in ("original_proof_reason", "lean_proof_correspondence_reason"):
                node[reason] = text(verdict.get(reason), f"{nid} {reason}")
            route = semantic["proofs"].get(nid)
            records.require(not route or route["decision"] == node["lean_proof_correspondence"],
                            f"{nid}: node and reviewed proof route disagree.")
    if semantic.get("repairs"):
        from verification_assurance import repair_conflicts
        originals = {nid: decision["steps"] for aid in plan["proof_handoffs"]
                     for nid, decision in records.artifact_json(run, state, aid)["decisions"]["original_proofs"].items()}
        conflicts = list(repair_conflicts(evidence, semantic, local, originals))
        records.require(not conflicts, "\n".join(reason for _, reason in conflicts))
    report.update(step5_checks_artifact=check_id, step5_review_id=review_id)
    return report, plan, semantic


def checked_final_review(run, state, report, subject, review_id):
    check_id, step5_review = report["step5_checks_artifact"], report["step5_review_id"]
    record = state["artifacts"][review_id]
    checks = artifact(run, state, check_id, CHECKS)
    plan = artifact(run, state, checks["plan"], PLAN)
    required = {*review_artifacts(run, state, checks), check_id, step5_review}
    records.require(review_id != step5_review and record["metadata"]["subject_id"] == subject
                    and record["producer_session_id"] != state["artifacts"][step5_review]["producer_session_id"]
                    and record["producer_session_id"] not in proof_authors(run, state, plan, report)
                    and all(record["metadata"]["evidence_hashes"].get(aid) == state["artifacts"][aid]["sha256"]
                            for aid in required),
                    "The final independent review must bind the Step 5 checks and review.")


def final_check_evidence(run, state, report):
    """Read the exact Step 6 handoff, with no new Lean execution."""
    check_id, review_id = report.get("step5_checks_artifact"), report.get("step5_review_id")
    try:
        expected, _, semantic = reviewed_report(run, state, check_id, review_id)
        records.require(report == expected, "The report differs from the exact Step 5 handoff.")
        review_state = state["artifacts"][review_id]["metadata"]["verdict"]
        blockers = list(semantic["formalization_blockers"])
        if review_state != "passed":
            blockers.append("Step 5 independent review needs work.")
        return blockers, semantic["paper_blockers"], {"checks": check_id, "review": review_id}
    except (ValueError, KeyError, TypeError, OSError) as error:
        return [f"Step 5 checks and review: {error}"], [], None


def add_cli(sub):
    from verification_workflow import add_claim_option

    for name, help_text in (
        (PLAN, "Freeze the complete Lean check plan for a report draft and its Step 4 handoffs"),
        ("lean-check-run", "Execute a frozen build, scan, audit and kernel replay plan"),
        ("lean-check-handoff", "Validate exact independent Step 5 review and freeze the Step 6 subject"),
    ):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("run")
        parser.add_argument("--subject", required=True)
        parser.add_argument("--session")
        add_claim_option(parser)
        if name == PLAN:
            parser.add_argument("--dependencies-from", help="Existing worktree for frozen Lake dependencies")
        elif name == "lean-check-run":
            parser.add_argument("--timeout", type=int, default=1800, help="Positive per-command timeout in seconds")
        else:
            parser.add_argument("--review", required=True)


def run_cli(args):
    if args.action == "lean-check-run":
        return run_checks(args.run, args)
    with records.locked(args.run):
        run, state = records.state_of(args.run)
        if args.action == PLAN:
            return freeze_plan(run, state, args)
        report, plan, _ = reviewed_report(run, state, args.subject, args.review)
        return store(run, state, STEP6, args.session, report, plan, claims=getattr(args, "claim", ()))
