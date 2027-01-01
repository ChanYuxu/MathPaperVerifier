"""Rebind development subsets of an immutable, stronger compiler receipt.

This never supplies a new mathematical judgment or satisfies a final replay.
Every requested goal/proof comparison must already have an actual Lean answer.
"""
from copy import deepcopy
from pathlib import Path

from ..core.contracts import Interrupted, digest, load_json, require, write_json
from ..core.files import file_binding, inside, snapshot_copy, tree_manifest, verify_tree, file_sha256, read_json_at


def eligible_comparisons(catalogue, checks, inspected):
    rows = {row["lean_name"]: row for row in catalogue["declarations"] + catalogue.get("inspected_declarations", [])}
    if not set(inspected) <= rows.keys():
        return False
    positive = {(row["interface"], row["proof"]): row["equal"] for row in catalogue["statement_comparisons"]}
    negative = {(row["interface"], row["proof"]): row["equal"] for row in catalogue.get("statement_negations", [])}
    from .lean import proved, AXIOMS
    if any(set(row["axioms"]) - AXIOMS or row["kind"] == "axiom" and name not in AXIOMS for name, row in rows.items()):
        return False
    for check in checks:
        pair = (check["goal"], check["proof"])
        if not set(pair) <= rows.keys() or not proved(rows[check["proof"]]):
            return False
        if check["outcome"] == "refuted":
            if negative.get(pair) is not True:
                return False
        elif check["outcome"] == "distinct":
            if positive.get(pair) is not False:
                return False
        elif check["outcome"] == "proved":
            if positive.get(pair) is not True:
                return False
        else:
            return False
    return True


def candidates(context):
    # Only immutable committed inputs qualify. A worker's current build tree or
    # a loose catalogue path is never an admissible compiler receipt.
    seen = set()
    for name, saved in context.inputs.items():
        audit = saved["result"]["data"]
        nested = isinstance(audit.get("audit"), dict)
        value = audit["audit"] if nested else audit
        if not saved.get("manifest") or not value.get("ok") or not value.get("catalogue_file"):
            continue
        identity = saved["manifest"]["sha256"]
        if identity not in seen:
            seen.add(identity)
            yield Path(saved["artifact"]), {"manifest": saved["manifest"], "record": name, "nested_audit": nested}
    from .revision import reuse_sources
    for root, prior in reuse_sources(context.run):
        evidence = [prior.get("compiler_evidence"), *prior.get("phase_compiler_evidence", [])]
        if not any(evidence):
            continue
        # The normative gates and actual compiler/extractor must be unchanged.
        from ..project import ROOT
        from ..core.bindings import checked_policy_files
        if any(prior["binding"]["controller"]["files"].get(name) != sha for name, sha in checked_policy_files(ROOT).items()):
            continue
        for item in evidence:
            if item and item["manifest"]["sha256"] not in seen:
                seen.add(item["manifest"]["sha256"])
                yield inside(root, item["artifact"]), item


def rebind(context, project, modules, checks, inspected, directory):
    if not context.config.get("incremental_checks") or context.config.get("isolated_history"):
        return None
    from .lean import tools_for, TOOLS
    from .audit_cache import extractor_api
    current_source = tree_manifest(project)
    for artifact, evidence in candidates(context):
        verify_tree(artifact, evidence["manifest"])
        original = load_json(artifact / "component-result.json")["data"]
        audit = original["audit"] if evidence["nested_audit"] else original
        if not audit.get("ok") or audit.get("source_manifest") != current_source:
            continue
        work_root = artifact / "post-merge" if evidence["nested_audit"] else artifact
        # Node-merge receipts already store this path relative to their outer
        # artifact (post-merge/checks/...), unlike extraction stdout below.
        catalogue = read_json_at(artifact, audit["catalogue_file"])
        if (not catalogue.get("complete") or not catalogue.get("includes_private") or not catalogue.get("includes_unused")
                or not set(modules) <= catalogue["modules"].keys()):
            continue
        lean, lake = tools_for(project)
        if catalogue["toolchain_executables"] != {"lean": file_binding(lean), "lake": file_binding(lake)}:
            continue
        wrapper = Path(__file__).with_name("incremental.py")
        legacy = TOOLS / "lean_environment_audit.py"
        if catalogue["extractor"]["wrapper_sha256"] not in {file_sha256(wrapper), file_sha256(legacy)}:
            continue
        from .kernel_details import review_template_hash
        incremental = catalogue["extractor"]["wrapper_sha256"] == file_sha256(wrapper)
        if catalogue["extractor"]["template_sha256"] != review_template_hash(
                TOOLS / "lean_environment_audit.lean.in", shared=incremental):
            continue
        if not eligible_comparisons(catalogue, checks, inspected):
            continue
        recorded = Path(catalogue["execution_evidence"]["extraction"]["stdout_file"])
        parts = recorded.parts
        if "checks" not in parts:
            continue
        index = max(i for i, name in enumerate(parts) if name == "checks")
        raw_path = inside(work_root / "checks", Path(*parts[index + 1:]).as_posix())
        api = extractor_api()
        raw = api.read_extraction_payload(raw_path, gzip_encoded=catalogue["execution_evidence"]["extraction"].get("stdout_encoding") == "gzip")
        if context.cancelled():
            raise Interrupted("Compiler receipt rebinding cancelled.")
        try:
            actual_imports = api.imported_module_fingerprints(raw, catalogue["modules"], project)
        except OSError:
            continue
        if actual_imports != catalogue["imported_module_fingerprints"]:
            continue
        selected = {(row["goal"], row["proof"]) for row in checks}
        rebound = deepcopy(catalogue)
        rebound["project"] = str(project)
        rebound["requested_modules"] = list(modules)
        for field in ("statement_comparisons", "statement_negations"):
            rebound[field] = [row for row in rebound.get(field, []) if (row["interface"], row["proof"]) in selected]
        receipt = {"schema": "mpv-machine-rebind/3", "original_receipt_manifest": evidence["manifest"]["sha256"],
                   "original_record": evidence["record"], "receipt_root": str(artifact), "source": digest(current_source),
                   "current_attempt": context.attempt, "imports_rechecked": len(actual_imports),
                   "comparisons_rebound": len(checks), "new_process_execution": False, "final_replay_satisfied": False}
        rebound["execution_evidence"]["rebind"] = receipt
        directory.mkdir(parents=True, exist_ok=True)
        # A rebound receipt must itself remain independently reusable after
        # publication/movement. Carry the exact raw extraction, not a dangling
        # path into a previous temporary work directory.
        from .catalogue_transport import pack
        copied_raw = directory / "extractor" / raw_path.name
        copied_raw.parent.mkdir(parents=True, exist_ok=True)
        snapshot_copy(raw_path, copied_raw)
        rebound["execution_evidence"]["extraction"]["stdout_file"] = str(copied_raw)
        receipt["raw_extraction_sha256"] = file_sha256(copied_raw)
        output = directory / "audit"
        output.mkdir(parents=True, exist_ok=True)
        (output / "stdout.jsonl").write_bytes(pack(rebound, output) + b"\n")
        write_json(directory / "rebind.json", receipt)
        rows = {row["lean_name"]: row for row in rebound["declarations"] + rebound.get("inspected_declarations", [])}
        context.emit("audit_cache_hit", {"key": "verified-subset:" + evidence["manifest"]["sha256"],
                     "imports_rechecked": len(actual_imports), "comparisons_rebound": len(checks), "source": "checked_epoch"})
        return rebound, rows, None
    return None
