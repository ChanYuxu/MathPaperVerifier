"""Program-owned actual Lean checks, initially using the frozen v1 extractor."""
from contextlib import nullcontext
from pathlib import Path
import gzip
import hashlib
import json
import os
import shutil
import sys
import time
from functools import lru_cache
from dataclasses import replace

from ..core.contracts import ComponentInfo, ContractError, DependencyUnavailable, Interrupted, ProcessFailure, Result, RevisionRequired, digest, load_json, require, write_json
from ..core.files import freeze_tree, inside, tree_manifest, file_sha256
from ..core.policy import AXIOMS, data, payload_path, unique
from ..runtime.process import execute, run_independent

from .catalogue_transport import catalogue_path

ROOT = Path(__file__).resolve().parents[3]
TOOLS = ROOT / "vendor/pmr_v1/scripts"


def proved(row):
    return row.get("is_proof") is True and row.get("kind") != "axiom" and not row.get("unsafe") and not row.get("partial") and set(row["axioms"]) <= AXIOMS


def interface_binding(row):
    from .frozen_interfaces import interface_expression
    value = {"kind": row.get("kind"), "type_dependencies": row.get("type_dependencies")}
    for key in ("type_expr_repr", "expanded_type_expr_repr"):
        value[key] = interface_expression(row.get(key))
    dependencies = set(row.get("type_dependencies", []))
    if not row.get("is_proof"):
        body = row.get("body_expr_repr")
        if row.get("body_expr_archive"):
            from .incremental import legacy_api
            body = legacy_api().restore_body_expr_repr(row)
        value.update(body_expr_repr=interface_expression(body), body_expr_archive=None,
                     body_dependencies=row.get("body_dependencies"), body_type_dependencies=row.get("body_type_dependencies"))
        dependencies.update(row.get("body_dependencies", []))
        dependencies.update(row.get("body_type_dependencies", []))
    return {"sha256": digest(value), "dependencies": sorted(dependencies)}


def signature(rows, roots, *, declaration_bindings=None):
    cache = {} if declaration_bindings is None else declaration_bindings
    selected, pending = {}, list(roots)
    while pending:
        name = pending.pop()
        if name in selected:
            continue
        if name not in cache:
            cache[name] = interface_binding(rows[name])
        selected[name] = cache[name]
        pending.extend((set(selected[name]["dependencies"]) & rows.keys()) - selected.keys())
    return {"declarations": selected, "sha256": digest(selected)}


def proof_binding(rows, roots, modules):
    selected, pending = {}, list(roots)
    while pending:
        name = pending.pop()
        if name in selected or name not in rows or rows[name]["module"] not in modules:
            continue
        row = rows[name]
        value = {key: row.get(key) for key in ("kind", "type_expr_repr", "expanded_type_expr_repr", "body_expr_repr",
                                              "body_expr_archive", "dependencies", "type_dependencies", "body_dependencies")}
        selected[name] = digest(value)
        pending.extend(row.get("dependencies", []))
    return {"declarations": selected, "sha256": digest(selected)}


@lru_cache(maxsize=1)
def source_display_tool():
    import importlib.util
    spec = importlib.util.spec_from_file_location("mpv_legacy_source_display", TOOLS / "source_display.py")
    display = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(display)
    return display


def declaration_source(project, row, files=None):
    files = {} if files is None else files
    name = row["source_file"]
    if name not in files:
        files[name] = inside(project, name).read_text().splitlines(keepends=True)
    lines = files[name]
    start, start_col, end, end_col = row["source_range"]
    text = "".join(lines[start-1:end])
    text = text[start_col:]
    if end_col or end > start:
        original_tail = len(lines[end-1]) - end_col
        if original_tail:
            text = text[:-original_tail]
    return text


def lean_snippet(project, row, files=None):
    return source_display_tool().lean_mask(declaration_source(project, row, files), mask_strings=False).strip()


def lean_support(project, rows, frozen, modules, files=None):
    """Actual custom definitions, not fingerprints posing as mathematical text.

    Include the compiled project declarations as well as the signature closure.
    The extractor may unfold aliases or omit constants from a normalized
    dependency list; source snippets preserve those definitions for blind review.
    No manuscript or formalizer explanation is included.
    """
    support = {}
    for name, row in rows.items():
        if name not in frozen["declarations"] and (row.get("module") not in modules or row.get("is_proof")):
            continue
        item = {key: row.get(key) for key in ("kind", "type", "type_expr_repr", "expanded_type_expr_repr",
                                             "body_expr_repr", "body_expr_archive", "type_dependencies", "body_dependencies")}
        if row.get("is_proof"):
            for key in ("body_expr_repr", "body_expr_archive"):
                item.pop(key, None)
        elif row.get("source_file") and row.get("source_range") and (project / row["source_file"]).is_file():
            item["lean"] = lean_snippet(project, row, files)
        support[name] = item
    return support


def dependency_path(rows, root, forbidden, mode="all", *, proof_boundaries=()):
    todo, seen = [[root]], set()
    while todo:
        path = todo.pop()
        name = path[-1]
        if name in forbidden:
            return path
        if name in seen:
            continue
        seen.add(name)
        row = rows.get(name, {})
        if mode == "type" or name in proof_boundaries:
            dependencies = row.get("type_dependencies", [])
        elif mode == "body":
            dependencies = row.get("body_dependencies", [])
        else:
            dependencies = row.get("dependencies", [])
        for dep in dependencies:
            todo.append(path + [dep])
    return None


def proof_step_owners(rows, mapping, step):
    """Check the reference path and compiler range of each proposed owner."""
    proof = mapping["proof"] or mapping["conditional_proof"]
    absent, owners = [], []
    for name in step["declarations"]:
        actual = rows.get(name)
        if not actual or not dependency_path(rows, proof, {name}):
            absent.append(name)
            continue
        position = actual.get("source_range")
        if (actual.get("source_file") == step["file"] and position
                and position[0] <= step["start_line"] <= step["end_line"] <= position[2] - (position[3] == 0)):
            owners.append(name)
    return absent, owners


def proof_step_location_problem(rows, step, absent, owners):
    return {"node": step["node"], "step": step["step"], "outside_proof_closure": absent,
            "range_owners": owners, "candidate_file": step["file"], "candidate_range": [step["start_line"], step["end_line"]],
            "declaration_locations": {name: {"file": rows.get(name, {}).get("source_file"),
                                             "range": rows.get(name, {}).get("source_range")} for name in step["declarations"]}}


def construction_witness_used(rows, mapping):
    if mapping["construction"] == mapping["statement"]:
        return False
    name = {mapping["construction"]}
    return bool(dependency_path(rows, mapping["statement"], name)
                or (mapping["proof"] and dependency_path(rows, mapping["proof"], name)))


def local_dependency_errors(inventory, checks, known_mappings, rows):
    """Trace unavailable mapped conclusions from each actual local certificate."""
    requirements = {item["id"]: (node["id"], item) for node in inventory["nodes"] for item in node["required_checks"]}
    errors = []
    for check in checks:
        if check["id"] not in requirements:
            continue
        node, requirement = requirements[check["id"]]
        allowed = set(requirement["allowed_dependencies"])
        # Empty means no mapped conclusions are available, for every kind.
        forbidden = {}
        own = set()
        for nid, mapping in known_mappings.items():
            if nid != node and nid in allowed:
                continue
            for name in (mapping.get("proof"), mapping.get("conditional_proof")):
                if name:
                    forbidden.setdefault(name, set()).add(nid)
                    if nid == node:
                        own.add(name)
        # Use an explicitly available theorem through its interface. The full
        # proof dependency and axiom audits still inspect that theorem's body.
        boundaries = set()
        for nid in allowed.intersection(known_mappings):
            mapping = known_mappings[nid]
            proof = mapping.get("proof")
            row = rows.get(proof, {})
            if (proof not in forbidden and mapping.get("status") == "proved"
                    and row.get("kind") == "theorem" and isinstance(row.get("type_dependencies"), list) and proved(row)):
                boundaries.add(proof)
        path = dependency_path(rows, check["proof"], forbidden, proof_boundaries=boundaries)
        if not path and boundaries and own:
            # A deliberately or incorrectly registered earlier theorem cannot
            # hide a circular certificate behind its own proof.
            path = dependency_path(rows, check["proof"], own)
        if path:
            errors.append({"check": check["id"], "node": node, "kind": requirement["kind"],
                           "goal": check["goal"], "proof": check["proof"], "path": path,
                           "unavailable_nodes": sorted(forbidden[path[-1]]), "allowed_nodes": sorted(allowed)})
    return errors


def reject_local_dependencies(inventory, candidate, mappings, rows, work, phase, *, compiled):
    errors = local_dependency_errors(inventory, candidate["local_checks"], mappings, rows)
    if not errors:
        return
    name = "local-certificate-dependencies.json"
    write_json(work / name, {"compiled": compiled, "errors": errors})
    first = errors[0]
    raise RevisionRequired(phase, f"Local certificate {first['check']} for {first['node']} uses a conclusion "
                           "unavailable in its frozen context through " + " → ".join(first["path"]) + ".",
                           details={"compiled": compiled, "local_dependency_errors": name,
                                    "findings": [{"node": node} for node in sorted({row["node"] for row in errors})]})


def normalized_mappings(candidate, rows, *, rebind=False):
    normalized = []
    for mapping in candidate["mappings"]:
        actual = rows[mapping["statement"]]
        position = actual.get("source_range")
        require(isinstance(position, list) and len(position) == 4, "Mapped statement lacks a compiler source range.")
        require(rebind or mapping["file"] == actual["source_file"], "Statement file differs from the compiled declaration.")
        row = {**mapping, "file": actual["source_file"], "start_line": position[0], "end_line": position[2] - (position[3] == 0)}
        if mapping["proof"]:
            proof = rows[mapping["proof"]]
            span = proof.get("source_range")
            require(isinstance(span, list) and len(span) == 4, "Mapped proof lacks a compiler source range.")
            row.update(proof_file=proof["source_file"], proof_start_line=span[0], proof_end_line=span[2] - (span[3] == 0))
        normalized.append(row)
    return normalized


def source_dependency_comparison(inventory, mappings, rows, external_uses=()):
    from .dependency_alignment import align_dependencies
    return align_dependencies(inventory, mappings, rows, external_uses=external_uses)


def tools_for(project):
    pin = (project / "lean-toolchain").read_text().strip()
    require(pin and ".." not in pin and "\n" not in pin, "Invalid Lean toolchain pin.")
    directory = Path(os.environ.get("ELAN_HOME", str(Path.home() / ".elan"))) / "toolchains" / pin.replace("/", "--").replace(":", "---") / "bin"
    lean, lake = directory / "lean", directory / "lake"
    if not (lean.is_file() and lake.is_file()):
        raise DependencyUnavailable(f"Install the pinned Lean toolchain: {pin}")
    return lean, lake


def prepare_project(source, destination, config):
    before = freeze_tree(source, destination)
    link_packages(destination, config)
    return before


def link_packages(project, config):
    package_root = config.get("packages_dir")
    if package_root:
        packages = Path(package_root).resolve(strict=True)
        (project / ".lake").mkdir(exist_ok=True)
        (project / ".lake/packages").symlink_to(packages, target_is_directory=True)


def relocate_paths(project, origin):
    """Relocate declared local dependencies in the disposable candidate only."""
    import json
    import re
    import tomllib
    manifest_path = project / "lake-manifest.json"
    if manifest_path.exists():
        manifest = load_json(manifest_path)
        for package in manifest.get("packages", []):
            if package.get("type") == "path":
                package["dir"] = str((origin / package["dir"]).resolve(strict=True))
        write_json(manifest_path, manifest)
    config = project / "lakefile.toml"
    if config.exists():
        pattern = r'''(?m)^(\s*path\s*=\s*)("(?:[^"\\]|\\.)*"|'[^']*')'''
        def replace(match):
            path = tomllib.loads("value = " + match[2])["value"]
            return match[1] + json.dumps(str((origin / path).resolve(strict=True)))
        config.write_text(re.sub(pattern, replace, config.read_text()))


def run_audit(context, project, modules, checks, directory, *, replay, inspect=(), reuse=True, archive_overrides=None):
    if archive_overrides is not None:
        require(replay,"An extracted archive requires full replay.")
        return _run_audit(context, project, modules, checks, directory, replay=True, inspect=inspect,
                          archive_overrides=archive_overrides)
    if replay:
        reuse = False  # Final integrated/extracted-source checks execute anew.
    if reuse and not replay:
        from .receipt_reuse import rebind
        saved = rebind(context, project, modules, checks, inspect, directory)
        if saved is not None:
            return saved
    if context.config.get("incremental_checks") and not replay and not context.config.get("isolated_history"):
        from .incremental import build_workspace
        with build_workspace(context, project) as incremental:
            return _cached_audit(context, incremental, modules, checks, directory, replay=replay, inspect=inspect, reuse=reuse)
    return _cached_audit(context, project, modules, checks, directory, replay=replay, inspect=inspect, reuse=reuse)


def _cached_audit(context, project, modules, checks, directory, *, replay, inspect=(), reuse=True):
    from . import audit_cache
    lean, lake = tools_for(project)
    tools = [lean, lake, Path(__file__).with_name("kernel_details.py"), Path(__file__).with_name("legacy_worker.py"),
             TOOLS / "lean_environment_audit.py", TOOLS / "lean_environment_audit.lean.in",
             TOOLS / "lean_source_audit.py", TOOLS / "lean_kernel_replay.lean"]
    if context.config.get("incremental_checks") and not replay and not context.config.get("isolated_history"):
        tools += [Path(__file__).with_name(name) for name in
                  ("incremental.py", "incremental_worker.py", "shared_type_display.lean.in")]
    key = audit_cache.cache_key(context, project, modules, checks, inspect, replay, tools)
    if reuse:
        saved = audit_cache.get(context, key, project, directory)
        if saved:
            return saved
    result = _run_audit(context, project, modules, checks, directory, replay=replay, inspect=inspect)
    if reuse:
        try:
            audit_cache.put(context, key, project, directory, result[0], result[2])
        except OSError as error:
            import errno
            if error.errno not in {errno.ENOSPC, errno.EDQUOT}:
                raise
            # The check receipt already exists. Optional acceleration storage
            # must not discard it; mandatory publication still fails strictly.
            context.emit("audit_cache_write_skipped", {"key": key, "reason": "storage_unavailable", "errno": error.errno})
    return result


def report_certificate_errors(directory, errors, *, early):
    report = directory / "certificate-type-errors.json"
    write_json(report, {"failed_before_full_extraction": early, "certificates": errors})
    mismatched = [row["certificate"] for row in errors if row["expected"] != "distinct"]
    identical = [row["certificate"] for row in errors if row["expected"] == "distinct"]
    messages = []
    if mismatched:
        messages.append("Lean certificate targets a different proposition. Affected checks: " + ", ".join(mismatched))
    if identical:
        messages.append("Different comparison roles have definitionally identical propositions. Affected checks: " + ", ".join(identical))
    raise ContractError("\n".join(messages) + "\nExact goals and proof declarations: " + str(report))


def early_certificate_errors(directory, checks):
    from ..core.lean_bindings import certificate_type_errors

    marker = "MPV_LEAN_TYPE_REJECTED:"
    for receipt in sorted((directory / "extractor").glob("*/extraction*.process.json")):
        process = load_json(receipt)
        if not process.get("exit_code") or process.get("stdout_encoding") != "gzip":
            continue
        path = inside(receipt.parent, Path(process["stdout_file"]).name)
        with gzip.open(path, "rt", encoding="utf-8") as output:
            for line in output:
                if line.startswith(marker):
                    errors = certificate_type_errors(checks, json.loads(line[len(marker):]), sparse=True)
                    if errors:
                        return errors
    return []


def full_project_build(context, project, directory, env, *, archive=False):
    """Run Lake's default targets, reusing guarded products of this run when available."""
    workspace = nullcontext(project)
    if archive and context.config.get("incremental_checks") and not context.config.get("isolated_history"):
        from .incremental import build_workspace

        scope = "paper:batch" if context.config.get("execution_granularity") == "paper" else "paper:integration"
        workspace = build_workspace(replace(context, audit_workspace=scope), project)
    with workspace as build_project:
        _, lake = tools_for(build_project)
        return execute([str(lake), "build", "--no-cache"], build_project, directory,
                       timeout=context.config["command_timeout_seconds"], cancelled=context.cancelled, env=env)


def extraction_kill(directory, previous=()):
    """Only classify a recorded post-build kill in the current invocation."""
    receipts = set((directory / "extractor").glob("*/extraction*.process.json")) - set(previous)
    if len({p.parent for p in receipts}) != 1:
        return None
    build = next(iter(receipts)).parent / "build.process.json"
    if build.is_file():
        if load_json(build).get("exit_code") != 0:
            return None
    else:
        # The isolated final audit consumes a separately prepared full build.
        prepared = directory / "isolated-build/prepared.json"
        receipt = prepared.with_name("receipt.json")
        if not prepared.is_file() or not receipt.is_file():
            return None
        result = load_json(receipt)
        if (result != load_json(prepared).get("process") or result.get("exit_code") != 0
                or result.get("interrupted") or result.get("timeout")):
            return None
    record = max((load_json(p) for p in receipts), key=lambda r: r.get("started_unix", 0))
    if record.get("exit_code") in (137, -9) and not record.get("timed_out"):
        return record["exit_code"]
    return None


def extract_checked(context, project, directory, argv, checks, cancelled, env):
    """Retry one interrupted extractor on unchanged input, never a failed proof."""
    before = tree_manifest(project)
    for attempt in range(2):
        previous = set((directory / "extractor").glob("*/extraction*.process.json"))
        try:
            result = execute(argv, context.work, directory / "audit",
                             timeout=4 * context.config["command_timeout_seconds"] + 60,
                             cancelled=cancelled, env=env)
        except ProcessFailure as error:
            if cancelled():
                raise Interrupted("Stopped during Lean extraction.") from error
            if errors := early_certificate_errors(directory, checks):
                report_certificate_errors(directory, errors, early=True)
            code = extraction_kill(directory, previous)
            if not code:
                raise
            if attempt or tree_manifest(project) != before:
                raise DependencyUnavailable(
                    f"Lean extraction killed after a successful build ({code}). "
                    "Restore the unchanged project and resume the audit. No mathematical verdict.") from error
            if (directory / "audit").exists():
                (directory / "audit").rename(directory / "interrupted-audit")
            env = {**(os.environ if env is None else env), "LEAN_NUM_THREADS": "1"}
            context.emit("lean_extraction_retry", {"exit_code":code, "attempt":2, "checks":len(checks)})
            continue
        if attempt and tree_manifest(project) != before:
            raise DependencyUnavailable("Lean sources changed across an extraction retry. Recheck from the pinned input.")
        return result


def _run_audit(context, project, modules, checks, directory, *, replay, inspect=(), archive_overrides=None):
    from ..core.lean_bindings import certificate_type_errors

    directory.mkdir(parents=True, exist_ok=True)
    isolated_env = {key: value for key, value in os.environ.items() if key not in {"LEAN_PATH", "LEAN_SRC_PATH", "LEAN_SYSROOT", "LAKE_PACKAGES_DIR", "ELAN_TOOLCHAIN"}} if context.config.get("isolated_history") else None
    if replay:
        full_project_build(context, project, directory / "full-build", isolated_env, archive=archive_overrides is not None)
        clean = directory / "isolated-project"
        if archive_overrides is None:
            prepare_project(project, clean, context.config)
        else:
            from .portable import extract_archive
            write_json(directory / "archive-extraction.json", extract_archive(context.work / "portable", clean, archive_overrides))
            link_packages(clean, context.config)
        require(not list(clean.rglob("*.olean")) and not list(clean.rglob("*.ilean")), "Isolated rebuild contains local compiled output.")
        project = clean
    comparisons = []
    questions = dict.fromkeys((row["outcome"] == "refuted", row["goal"], row["proof"]) for row in checks)
    for negated, goal, proof in questions:
        comparisons.extend(["--compare-not" if negated else "--compare", goal, proof])
    incremental = context.config.get("incremental_checks") and not replay and not context.config.get("isolated_history")
    extractor = Path(__file__).with_name("incremental_worker.py") if incremental else TOOLS / "lean_environment_audit.py"
    argv = [sys.executable, str(Path(__file__).with_name("legacy_worker.py")), str(extractor), str(project), *modules,
            "--receipt-dir", str(directory / "extractor"), "--timeout", str(context.config["command_timeout_seconds"]), *comparisons]
    if incremental:
        argv.extend(["--catalogue-dir", str(directory / "audit")])
        argv.extend(["--module-cache", str(context.run / ".runtime/module-evidence")])
        for row in checks:
            if row["outcome"] == "distinct":
                argv.extend(["--expect-distinct", row["goal"], row["proof"]])
    inspected = sorted(set(inspect) | {name for row in checks for name in (row["goal"], row["proof"])})
    for name in inspected:
        argv.extend(["--inspect", name])
    execute([sys.executable, str(TOOLS / "lean_source_audit.py"), str(project)], context.work, directory / "scan",
            timeout=context.config["command_timeout_seconds"], cancelled=context.cancelled, env=isolated_env)
    scan = load_json(directory / "scan/stdout.jsonl")
    require(scan.get("complete") and not scan.get("findings"), "Lean source scan found placeholders or unsafe trust shortcuts.")
    def extract(cancelled):
        return extract_checked(context, project, directory, argv, checks, cancelled, isolated_env)
    if replay:
        # Finish all writes to this fresh build before the two read-only Lean
        # processes import it. Both derive their targets independently from
        # the full module inventory and the explicitly requested declarations.
        from .incremental import legacy_api
        timeout = context.config["command_timeout_seconds"]
        sources, scope = legacy_api().source_snapshot(project, layout_timeout=timeout)
        require(set(modules) <= scope.keys(), "Requested audit module is absent from the isolated source layout.")
        lean, lake = tools_for(project)
        build = execute([str(lake), "build", *("+" + name for name in scope)], project, directory / "isolated-build",
                        timeout=timeout, cancelled=context.cancelled, env=isolated_env)
        prepared = directory / "isolated-build/prepared.json"
        write_json(prepared, {"scanned_files": sources, "modules": scope, "process": build})
        argv[3:3] = ["--prepared-build", str(prepared)]
        request = directory / "replay.json"
        write_json(request, {"modules": list(scope), "inspected": inspected})
        def replay_kernel(cancelled):
            return execute([str(lake), "env", str(lean), "--run", str(TOOLS / "lean_kernel_replay.lean"), str(request)],
                           project, directory / "replay", timeout=timeout, cancelled=cancelled, env=isolated_env)
        if context.config.get("workers", 1) > 1:
            run_independent((extract, replay_kernel), context.cancelled)
        else:
            extract(context.cancelled)
            replay_kernel(context.cancelled)
    else:
        extract(context.cancelled)
    catalogue = load_json(catalogue_path(directory, isolated=replay))
    require(catalogue.get("complete") is True and catalogue["schema_version"] == "pmr-lean-declarations/1", "Incomplete Lean catalogue.")
    rows = {row["lean_name"]: row for row in catalogue["declarations"] + catalogue.get("inspected_declarations", [])}
    if incremental:
        context.emit("module_evidence_reuse", {"fresh_modules": len(catalogue["module_reuse"]["fresh"]),
                                               "reused_modules": len(catalogue["module_reuse"]["reused"])})
    for name, row in rows.items():
        require(set(row["axioms"]) <= AXIOMS and (row["kind"] != "axiom" or name in AXIOMS), f"Unproved mathematical axiom: {name}")
    started = time.monotonic()
    errors = certificate_type_errors(checks, catalogue)
    if errors:
        report_certificate_errors(directory, errors, early=False)
    for row in checks:
        require(row["proof"] in rows and proved(rows[row["proof"]]), "A local certificate must be an actual proved declaration.")
    context.emit("lean_audit_phase", {"phase": "certificate_comparisons", "seconds": time.monotonic() - started,
                                      "comparisons": len(checks), "isolated": replay})
    replay_result = None
    if replay:
        prefix = "PMR_LEAN_REPLAY_JSON:"
        lines = [line[len(prefix):] for line in (directory / "replay/stdout.jsonl").read_text().splitlines() if line.startswith(prefix)]
        require(len(lines) == 1, "Kernel replay did not produce one actual receipt.")
        replay_result = json.loads(lines[0])
        require(replay_result.get("schema_version") == "pmr-lean-kernel-replay/1" and catalogue["modules"] == scope,
                "The isolated extraction and replay used different module inventories.")
        expected = {(name, row["module"]) for name, row in rows.items() if not row["unsafe"] and not row["partial"]}
        replayed = replay_result["declarations"]
        require(len(replayed) == len(expected) and {tuple(row) for row in replayed} == expected,
                "Kernel replay omitted, duplicated or added audited declarations.")
        skipped = replay_result["skipped"]
        require(len(skipped) == len(rows) - len(expected)
                and {tuple(row) for row in skipped} == {(name, row["module"]) for name, row in rows.items() if row["unsafe"] or row["partial"]},
                "Kernel replay excluded a different set of unsafe or partial declarations.")
    if archive_overrides is not None:
        extraction = load_json(directory / "archive-extraction.json")
        require(extraction["source_sha256"] == digest(tree_manifest(project)), "The extracted archive changed during Lean verification.")
    return catalogue, rows, replay_result


def _bind_proof_steps(task, context, candidate, mappings, rows, project, certificate_owner):
    step_bindings, step_errors, step_files = [], [], {}
    frozen = {}
    if task.options.get("rebind_locations") and candidate["proof_steps"]:
        for row in task.options["step_bindings"]:
            frozen.setdefault((row["node"], row["step"]), row)
    for original_step in candidate["proof_steps"]:
        step = dict(original_step)
        if task.options.get("rebind_locations"):
            previous = frozen.get((step["node"], step["step"]))
            require(previous and previous["owner"] in rows, "A moved inference has no frozen source binding.")
            owner = rows[previous["owner"]]
            step.update(file=owner["source_file"], start_line=owner["source_range"][0] + previous["start_offset"],
                        end_line=owner["source_range"][0] + previous["end_offset"])
        absent, owners = proof_step_owners(rows, mappings[step["node"]], step)
        if absent or not owners:
            step_errors.append(proof_step_location_problem(rows, step, absent, owners))
            continue
        name = owners[-1]
        position = rows[name]["source_range"]
        if step["file"] not in step_files:
            step_files[step["file"]] = inside(project, step["file"]).read_text().splitlines()
        snippet = "\n".join(step_files[step["file"]][step["start_line"]-1:step["end_line"]])
        binding = {"node": step["node"], "step": step["step"], "owner": name,
                   "start_offset": step["start_line"] - position[0], "end_offset": step["end_line"] - position[0],
                   "source_sha256": digest(snippet), "mapping": step}
        if task.options.get("rebind_locations"):
            require(binding["source_sha256"] == previous["source_sha256"], "Integration changed a reviewed inference's actual source fragment.")
        step_bindings.append(binding)
    if step_errors:
        receipt = "proof-step-locations.json"
        write_json(context.work / receipt, {"compiled": True, "errors": step_errors})
        raise RevisionRequired(certificate_owner,
                               f"{len(step_errors)} original inference mappings need correct compiler-bound declarations or ranges.",
                               details={"proof_step_errors": receipt,
                                        "findings": [{"node": nid} for nid in sorted({row["node"] for row in step_errors})]})
    return step_bindings


def _check_citation_dependencies(candidate, inventory, full_inventory, known_mappings, rows):
    from ..core.review_reuse import downstream_nodes

    for use in candidate["uses"]:
        if use["decision"] == "background":
            continue
        source_use = next(row for row in inventory["citation_uses"] if row["id"] == use["id"])
        downstream = downstream_nodes(full_inventory, [source_use["node"]])
        forbidden = {row["proof"] for nid, row in known_mappings.items() if nid in downstream and row["proof"]}
        certificates = [pair["proof"] for pair in use["premises"]]
        if use["conclusion"]:
            certificates.append(use["conclusion"]["proof"])
        if use["result_declaration"]:
            certificates.append(use["result_declaration"])
        for name in certificates:
            require(dependency_path(rows, name, forbidden) is None, "A citation applicability/external proof circularly uses the target or a downstream conclusion.")
        if use["conditional_parameters"]:
            require(all(name in rows and rows[name]["kind"] != "axiom" for name in use["conditional_parameters"]), "External conditions must be named, compiled propositions, never new axioms.")
        else:
            require(use["result_declaration"] in rows and proved(rows[use["result_declaration"]]), "External mathematical results must have actual Lean proofs.")


class LeanAudit:
    supports_archive_precheck = True
    info = ComponentInfo("lean.audit", "15", ("lean.audit",))

    def execute(self, task, context):
        if not task.options.get("archive_precheck"):
            return self.check(task, context)
        uses = data(context.inputs, "inventory")["citation_uses"]
        if any(row["role"] != "background" for row in uses):
            return Result({"replay_ready": False, "reason": "Operative citations can change the checked Lean project."})
        try:
            if "proofs" not in context.inputs:
                from .archive_candidate import preview_context
                context = preview_context(context)
            return self.check(task, context)
        except (ContractError, OSError) as error:
            # The final integrated audit still runs if the speculative check
            # does not produce strong enough evidence for that exact project.
            return Result({"replay_ready": False, "reason": str(error)})

    def check(self, task, context):
        parent = task.options["project_job"]
        candidate = data(context.inputs, parent)
        source = payload_path(context.inputs, parent, candidate["project"])
        project = context.work / "project"
        inventory = data(context.inputs, "inventory")
        full_inventory = inventory
        is_statement = task.stage == 3
        targets = set(task.options.get("target_nodes", [node["id"] for node in inventory["nodes"]]))
        inventory = {**inventory, "nodes": [node for node in inventory["nodes"] if node["id"] in targets]}
        mappings = unique(candidate["mappings"], "node")
        from .preflight import blocking_open_premises, compiled_goal_errors, local_context_records, missing_construction_witnesses
        certificate_owner = "citation" if parent == "citations" else "statement" if is_statement else "proof"
        if missing_witnesses := missing_construction_witnesses(inventory, mappings):
            write_json(context.work / "construction-witnesses.json", {"errors": missing_witnesses})
            raise RevisionRequired(certificate_owner, missing_witnesses[0]["message"],
                                   details={"construction_witnesses": "construction-witnesses.json",
                                            "findings": [{"node": row["node"]} for row in missing_witnesses]})
        checks = list(candidate["local_checks"])
        local_goals = unique(candidate["local_goals"])
        from ..core.obligations import mandatory_goals
        requirements = mandatory_goals(inventory, targets)
        expected_goals = set(requirements)
        require(expected_goals <= local_goals.keys(), "Freeze an actual Lean goal for every required local check before proving it.")
        contexts = unique(candidate["local_contexts"])
        context_errors, context_certificates, open_contexts = local_context_records(inventory, requirements, contexts)
        if context_errors:
            write_json(context.work / "local-context-check.json", {"ok": False, "errors": context_errors})
            raise RevisionRequired(certificate_owner, "Candidate does not match the frozen source premise context.",
                                   details={"local_context_check": "local-context-check.json", "local_context_errors": context_errors,
                                            "findings": [{"node": node} for node in sorted({
                                                requirements[error["goal"]]["node"] for error in context_errors if "goal" in error
                                            })]})
        phase = "statement" if is_statement else certificate_owner
        blocked = blocking_open_premises(inventory, requirements, mappings, open_contexts, phase)
        if task.stage == 4 and parent == "merged" and task.options.get("rebind_locations"):
            # Only NodeMerge supplies this transient receipt. Candidate JSON and normal
            # audit options cannot exempt a node from the final or standalone proof check.
            proof_context_nodes = context.inputs[parent].get("proof_context_nodes")
            if proof_context_nodes is not None:
                reviewed = set(proof_context_nodes)
                require(reviewed and reviewed <= targets, "Invalid integrated proof context coverage.")
                deferred = [{key: row[key] for key in ("node", "goal", "premise")}
                            for row in blocked if row["node"] not in reviewed]
                if deferred:
                    write_json(context.work / "deferred-source-premises.json",
                               {"reviewed_proof_nodes": sorted(reviewed), "deferred_uses": deferred})
                blocked = [row for row in blocked if row["node"] in reviewed]
        if blocked:
            receipt = "unbound-source-premises.json"
            write_json(context.work / receipt, {"phase": phase, "blocking_uses": blocked})
            raise RevisionRequired(certificate_owner, f"{len(blocked)} source premise uses need bound Lean evidence.",
                                   details={"unbound_source_premises": receipt,
                                            "findings": [{"node": node} for node in sorted({row["node"] for row in blocked})]})
        checks.extend(context_certificates)
        if candidate["repairs"]:
            from ..core.dispositions import repair_certificates
            from ..core.repair_positions import frozen_manuscript
            # Reject bad record coordinates before copying or compiling the project.
            checks.extend(repair_certificates(candidate, full_inventory, frozen_manuscript(context.inputs),
                                              source, context, owner=certificate_owner))
        prepare_project(source, project, context.config)
        if task.stage >= 4 and "interface_checks" in context.inputs:
            from .frozen_interfaces import source_changes
            changes = source_changes(context.inputs["interface_checks"], project)
            if changes:
                write_json(context.work / "interface-source-diff.json", {"advisory_only": True, "changes": changes})
        if not is_statement:
            for node in inventory["nodes"]:
                mapping = mappings[node["id"]]
                if node["kind"] == "definition":
                    require(mapping["status"] == "defined", "Definitions must remain definitions.")
                else:
                    if mapping["status"] == "pending" and task.options.get("allow_pending"):
                        continue
                    if mapping["status"] == "conditional":
                        require(mapping["conditional_goal"] and mapping["conditional_proof"], "A conditional result needs a separate exact goal and proof.")
                        checks.append({"id": "conditional:" + node["id"], "goal": mapping["conditional_goal"], "proof": mapping["conditional_proof"], "outcome": "proved"})
                    else:
                        require(mapping["status"] in {"proved", "refuted"} and mapping["proof"], "Every original conclusion needs a proof, exact refutation or explicit conditional result.")
                        checks.append({"id": "node:" + node["id"], "goal": mapping["statement"], "proof": mapping["proof"],
                                       "outcome": mapping["status"]})
        if parent == "citations":
            from ..core.obligations import citation_certificates

            operative, errors = citation_certificates(inventory, candidate["uses"], local_goals)
            if errors:
                path = "citation-certificate-bindings.json"
                write_json(context.work / path, errors)
                raise RevisionRequired("citation", "Operative citation certificate bindings failed for " +
                                       ", ".join(row["use"] for row in errors) + ".",
                                       details={"citation_certificate_errors": path,
                                                "findings": [{"node": node} for node in sorted({row["node"] for row in errors})]})
            checks.extend(operative)
        if not is_statement and not task.options.get("allow_pending"):
            required = expected_goals if parent == "citations" else {
                key for key, row in requirements.items() if row["kind"] not in {"citation_premise", "citation_consequence"}}
            missing = sorted(required - {row["id"] for row in checks})
            if missing:
                owner = "citation" if parent == "citations" else "proof"
                write_json(context.work / "missing-local-checks.json", {"phase": owner, "checks": missing})
                raise RevisionRequired(owner, "Mandatory local Lean checks are missing: " + ", ".join(missing),
                                       details={"missing_local_checks": missing,
                                                "findings": [{"node": node} for node in sorted({requirements[key]["node"] for key in missing})]})
        for row in candidate["local_checks"]:
            if row["id"] in local_goals:
                require(row["goal"] == local_goals[row["id"]]["goal"], "A local certificate changed its frozen goal declaration.")
        for row in checks:
            if row["id"] in local_goals:
                require(row["goal"] == local_goals[row["id"]]["goal"], "A citation or repair certificate changed a frozen local goal.")
        if task.options.get("anticipate_integration"):
            from .preflight import integration_checks
            checks = integration_checks(checks, context.inputs, full_inventory, targets)
        roots = [mapping["statement"] for mapping in mappings.values()]
        roots += [mapping["construction"] for mapping in mappings.values() if mapping["construction"]]
        inspected = roots + [name for row in candidate["proof_steps"] for name in row["declarations"]]
        inspected += [name for mapping in mappings.values() for name in mapping["conditional_parameters"]]
        for repair in candidate["repairs"]:
            inspected.extend([repair["original_goal"], repair["revised_goal"], repair["revised_proof"],
                              *repair["added_lemmas"], *repair["allowed_dependencies"]])
            if repair["original_certificate"]:
                inspected.append(repair["original_certificate"])

        frozen_names = list(data(context.inputs, "interface_checks")["signature"]["declarations"]) if "interface_checks" in context.inputs else []
        inspected += frozen_names
        if parent == "citations":
            inspected += [row["result_declaration"] for row in candidate["uses"] if row["result_declaration"]]
            inspected += [name for row in candidate["uses"] for name in row["conditional_parameters"]]
        known_mappings = {item["node"]: item for item in data(context.inputs, "interface_checks").get("mappings", [])} if "interface_checks" in context.inputs else {}
        if task.options.get("early_proof"):
            from .proof_stream import reviewed_mappings
            known_mappings.update(reviewed_mappings(task, context.inputs))
        worker_context = Path(context.inputs[parent]["artifact"]) / "controller-context.json"
        if worker_context.is_file():
            frozen_context = load_json(worker_context)
            base_key = frozen_context["task"]["options"].get("base_job") if frozen_context["task"].get("role") in {"statements", "proofs"} else None
            if base_key:
                from ..core.store import Store
                base_record = Store(context.run).completed(only={base_key})
                require(base_key in base_record and base_record[base_key]["attempt"] == frozen_context["inputs"][base_key]["attempt"], "A local-check branch has a stale prerequisite baseline.")
                known_mappings.update({item["node"]: item for item in data(base_record, base_key)["mappings"]})
        known_mappings.update(mappings)
        # Identical certificate and forbidden declaration names already settle
        # this check. Successful candidates still need the full compiler audit.
        reject_local_dependencies(inventory, candidate, known_mappings, {}, context.work, certificate_owner, compiled=False)
        audit_context = replace(context, audit_workspace=task.options.get("workspace_scope", task.id))
        check_root = context.work / "checks"
        portable = None
        if task.options.get("check_delivery_archive"):
            from .portable import archive_audit_binding, archive_environment, make_archive, rebind_archive_audit

            binding = archive_audit_binding(source, candidate["modules"], checks, inspected, tools_for(project))
            binding["resolver"] = archive_environment(context.config)
            directory = context.work / "portable"
            started = time.monotonic()
            rebound = rebind_archive_audit(context, source, binding, directory, check_root)
            if rebound is None:
                plan, overrides = make_archive(source, directory)
                context.emit("lean_audit_phase", {"phase": "archive_prepare", "seconds": time.monotonic() - started,
                                                  "mode": "build_new"})
                catalogue, rows, replay = _run_audit(audit_context, project, candidate["modules"], checks, check_root,
                                                    replay=True, inspect=inspected, archive_overrides=overrides)
                receipt = {**load_json(check_root / "archive-extraction.json"), "ok": True, "cache_reuse": False,
                           "declarations": len(catalogue["declarations"]), "kernel_replay": replay, "dependency_plan": plan,
                           "candidate_source_sha256": binding["source"],
                           "checks": {name: file_sha256(check_root / name) for name in (
                               "archive-extraction.json", "full-build/receipt.json", "isolated-build/receipt.json",
                               "isolated-build/prepared.json", "audit/stdout.jsonl", "replay.json", "replay/receipt.json")}}
                write_json(directory / "reproduction.json", receipt)
            else:
                catalogue, rows, replay, receipt = rebound
                context.emit("lean_audit_phase", {"phase": "archive_prepare", "seconds": time.monotonic() - started,
                                                  "mode": "verified_rebind"})
            portable = {"receipt": "portable/reproduction.json", "archive_sha256": receipt["archive_sha256"],
                        "receipt_sha256": file_sha256(directory / "reproduction.json"),
                        "checks_root": "checks"}
            if task.options.get("archive_precheck"):
                return Result({"replay_ready": True, "binding": binding, "portable_archive": portable})
            # Some local dependencies encode their checkout path in compiled
            # output. Keep the independent archive check, and compare frozen
            # interfaces in the original environment when those bytes differ.
            original_imports = data(context.inputs, "proof_checks")["proof_environment"]
            if any(catalogue["imported_module_fingerprints"].get(key) != value for key, value in original_imports.items()):
                check_root = context.work / "original-checks"
                context.emit("archive_environment_differs", {"archive_checks": "checks", "original_environment_checks": "original-checks"})
                catalogue, rows, replay = run_audit(audit_context, project, candidate["modules"], checks, check_root,
                                                   replay=True, inspect=inspected)
        else:
            catalogue, rows, replay = run_audit(audit_context, project, candidate["modules"], checks, check_root,
                                               replay=task.options["replay"], inspect=inspected)
        require(set(roots) <= rows.keys(), "Mapped statements are absent from the actual Lean environment.")
        goal_roots = [item["goal"] for item in local_goals.values()]
        require(set(goal_roots) <= rows.keys(), "A required local goal is absent from the compiled environment.")
        if invalid_targets := compiled_goal_errors(inventory, mappings, local_goals, requirements, rows):
            write_json(context.work / "compiled-proposition-targets.json", {"errors": invalid_targets})
            affected = sorted({row["node"] for row in invalid_targets})
            raise RevisionRequired("statement", "These proof targets do not elaborate to propositions: " + ", ".join(affected),
                                   details={"compiled_proposition_targets": "compiled-proposition-targets.json",
                                            "findings": [{"node": node} for node in affected]})
        from .conditional import check_conditionals
        conditional_targets = check_conditionals(context, project, candidate) if not is_statement else []
        require(all(not rows[name]["unsafe"] and not rows[name]["partial"] for name in roots), "An interface uses unchecked Lean code.")
        for node in inventory["nodes"]:
            mapping = mappings[node["id"]]
            if node["kind"] == "construction":
                require(construction_witness_used(rows, mapping),
                        "The construction specification/proof does not use the designated witness.")
        declaration_bindings = {}
        frozen = signature(rows, roots + goal_roots + frozen_names, declaration_bindings=declaration_bindings)
        frozen["environment"] = {"toolchain": catalogue["lean_toolchain"], "executables": catalogue["toolchain_executables"],
                                  "imports": catalogue["imported_module_fingerprints"]}
        if "interface_checks" in context.inputs:
            original = data(context.inputs, "interface_checks")["signature"]
            from .frozen_interfaces import placement_changes, signature_changes
            from .review_fingerprints import reviewed_interface_changes
            moved = placement_changes(context.inputs, rows)
            affected = reviewed_interface_changes(project, catalogue, data(context.inputs, "interface_checks"))
            differences = signature_changes(original, frozen)
            if moved or affected or any(differences.values()):
                from .frozen_interfaces import reject_compiled_changes
                phase = task.options.get("layout_phase")
                plan = data(context.inputs, "node_plan") if phase else None
                reject_compiled_changes(context.work, certificate_owner, differences, moved, affected,
                                        phase, plan, targets, candidate["mappings"], rows)
        normalized = normalized_mappings(candidate, rows, rebind=task.options.get("rebind_locations", False))
        layout_receipt = None
        if task.options.get("layout_phase"):
            from .preflight import expected_files, check_layout
            phase = task.options["layout_phase"]
            plan = data(context.inputs, "node_plan")
            layout_receipt = check_layout(normalized, expected_files(plan, targets, phase), phase, context.work)
        reject_local_dependencies(inventory, candidate, known_mappings, rows, context.work, certificate_owner, compiled=True)
        if candidate["repairs"]:
            from ..core.dispositions import check_repair_dependencies
            check_repair_dependencies(candidate, rows, dependency_path, full_inventory,
                                      project=project, owner=certificate_owner, work=context.work)
        step_bindings = _bind_proof_steps(task, context, candidate, mappings, rows, project, certificate_owner)
        if parent == "citations":
            _check_citation_dependencies(candidate, inventory, full_inventory, known_mappings, rows)
        proofs = proof_binding(rows, [item["proof"] or item["conditional_proof"] for item in mappings.values() if item["proof"] or item["conditional_proof"]], set(catalogue["modules"]))
        local_bindings = {row["id"]: {"goal": row["goal"], "signature": signature(rows, [row["goal"]], declaration_bindings=declaration_bindings)["sha256"]}
                          for row in candidate["local_goals"]}
        if "interface_checks" in context.inputs:
            original_goals = data(context.inputs, "interface_checks").get("local_bindings", {})
            require(all(original_goals.get(iid) == value for iid, value in local_bindings.items()), "The proof changed a frozen local inference goal.")
        if parent == "citations":
            previous = data(context.inputs, "proof_checks")
            if (proofs != previous["proof_binding"]
                    or any(local_bindings.get(key) != value for key, value in previous["local_bindings"].items())
                    or any(catalogue["imported_module_fingerprints"].get(key) != value
                           for key, value in previous["proof_environment"].items())):
                raise RevisionRequired("proof", "Citation work changed a previously reviewed proof or its dependencies. A fresh proof review is required.")
        exact_sources = {}
        support = lean_support(project, rows, frozen, set(catalogue["modules"]), exact_sources)
        from .review_packets import compact
        packets = tuple(context.inputs[k] for k in ("proof_checks", "interface_checks") if k in context.inputs)
        support = compact(support, context.work, packets=packets)
        write_json(context.work / "lean-support.json", support)
        packet = {"nodes": {nid: {"statement": item["statement"], "type": rows[item["statement"]]["type"],
                                  "lean": lean_snippet(project, rows[item["statement"]], exact_sources),
                                  "body": rows[item["statement"]].get("body_expr_repr"),
                                  "body_archive": rows[item["statement"]].get("body_expr_archive"),
                                  "construction": {"name": item["construction"], "type": rows[item["construction"]]["type"],
                                                    "lean": lean_snippet(project, rows[item["construction"]], exact_sources)} if item["construction"] else None}
                             for nid, item in mappings.items()}, "signature": frozen,
                  "local_goals": {iid: {"goal": item["goal"], "type": rows[item["goal"]]["type"],
                                         "lean": lean_snippet(project, rows[item["goal"]], exact_sources), "body": rows[item["goal"]].get("body_expr_repr")}
                                  for iid, item in local_goals.items()}}
        packet = compact(packet, context.work, packets=packets)
        node_bindings = {}
        environment_reference = {"sha256": digest(frozen["environment"])}
        for nid, item in mappings.items():
            proof_root = item["proof"] or item["conditional_proof"]
            interface_roots = [item["statement"]] + ([item["construction"]] if item["construction"] else [])
            node_bindings[nid] = {"statement": signature(rows, interface_roots, declaration_bindings=declaration_bindings)["sha256"],
                                   "proof": proof_binding(rows, [proof_root] if proof_root else [], set(catalogue["modules"]))["sha256"],
                                   "statement_code": digest([declaration_source(project, rows[item["statement"]], exact_sources),
                                                            declaration_source(project, rows[item["construction"]], exact_sources) if item["construction"] else None]),
                                   "proof_code": digest(declaration_source(project, rows[proof_root], exact_sources)) if proof_root else None,
                                   "local_goals": {iid: local_bindings[iid] for iid, requirement in requirements.items() if requirement["node"] == nid},
                                   "environment": environment_reference}
        from .review_fingerprints import compiled_review_fingerprints
        review_inputs = compiled_review_fingerprints(project, catalogue, candidate, node_bindings)
        external_uses = inventory["citation_uses"] if parent == "citations" else []
        if parent == "citations":
            for use in candidate["uses"]:
                if use["result_declaration"]:
                    known_mappings["external:" + use["id"]] = {"statement": use["result_declaration"], "proof": use["result_declaration"]}
        dependencies = source_dependency_comparison(inventory, known_mappings, rows, external_uses)
        from .dependency_alignment import align_steps
        from ..core.fidelity import dependency_receipt
        step_dependencies = align_steps(inventory, known_mappings, rows, step_bindings,
                                        external_uses=external_uses)
        alignment = dependency_receipt(inventory, dependencies, step_dependencies, step_bindings, normalized)
        context.emit("dependency_alignment", {"stage": task.stage, **alignment["counts"]})
        unique(checks)
        checked_source = tree_manifest(project)
        if task.id in {"proof_checks", "citation_checks"}:
            from .reader_links import check_links
            links = check_links(project, normalized, [row["mapping"] for row in step_bindings],
                                context.work / "reader-links.json", targets)
            context.emit("reader_links_checked", links)
        author_build = None
        if context.config.get("incremental_checks") and not task.options["replay"]:
            from .author_build import author_build_binding

            author_build = author_build_binding(context.run, catalogue.get("project"), checked_source)
        return Result({"ok": True, "project": "project", "catalogue_file": catalogue_path(check_root, isolated=task.options.get("replay")).relative_to(context.work).as_posix(), "signature": frozen,
                       "producer_session": context.inputs[parent]["result"].get("session_id") or (context.inputs[parent]["result"].get("origin") or {}).get("session_id"),
                       "proof_binding": proofs, "proof_environment": catalogue["imported_module_fingerprints"],
                       "local_bindings": local_bindings,
                       "node_bindings": node_bindings, "review_inputs": review_inputs,
                       "open_contexts": open_contexts, "conditional_targets": conditional_targets,
                       "mappings": normalized, "source_layout": layout_receipt,
                       "proof_steps": [row["mapping"] for row in step_bindings], "proof_step_bindings": step_bindings,
                       "source_dependency_comparison": dependencies, "step_dependency_comparison": step_dependencies,
                       "dependency_receipt": alignment,
                       "lean_packet": packet, "checked_certificates": checks, "kernel_replay": replay,
                       "source_manifest": checked_source,
                       "audit_summary": {"modules": list(catalogue["modules"]), "local_declarations": len(catalogue["declarations"]),
                                         "inspected_declarations": len(rows), "certificates": len(checks),
                                         "used_axioms": sorted({axiom for row in rows.values() for axiom in row["axioms"]}),
                                         "allowed_axioms": sorted(AXIOMS)},
                       **({"portable_archive": portable} if portable else {}),
                       **({"author_build": author_build} if author_build else {})})
