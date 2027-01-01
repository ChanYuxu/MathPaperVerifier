"""Authorize a common immutable author tree, never common review verdicts."""
from pathlib import Path

from .author_reuse import proof_payload
from .contracts import digest, load_json
from .fidelity import unresolved_coverage
from .files import inside, file_sha256
from .obligations import proof_targets
from .policy import AXIOMS, data, unique
from .review_reuse import sessions
from .spine import execution_rows, proof_placement


def prepared_tree(plan, inventory, statements, checked):
    """Check the complete paper even when only the first window is released."""
    moves = proof_placement(inventory)
    if (not checked.get("ok") or checked["open_contexts"] or checked["conditional_targets"]
            or plan["binding"] != digest(inventory) or plan.get("proof_destinations", {}) != moves
            or unique(plan["nodes"]) != unique(execution_rows(inventory, moves))
            or next(unresolved_coverage(inventory, checked, 4), None)):
        return False
    payload = proof_payload(inventory, plan, statements, checked, proof_targets(plan["nodes"]))
    if payload is None:
        return False
    summary = checked["audit_summary"]
    if (not statements["modules"] or not set(statements["modules"]) <= set(summary["modules"])
            or not set(summary["used_axioms"]) <= AXIOMS
            or not 0 < summary["local_declarations"] <= summary["inspected_declarations"]
            or summary["certificates"] != len(checked["checked_certificates"])):
        return False
    candidates = unique(statements["mappings"], "node")
    bindings, proof = checked["node_bindings"], checked["proof_binding"]
    fingerprints = checked["review_inputs"]
    if (bindings.keys() != candidates.keys() or bindings.keys() != set(plan["order"])
            or fingerprints["schema"] != "compiled-review-inputs/1" or not fingerprints["build_config"]
            or proof["sha256"] != digest(proof["declarations"])):
        return False
    for mapping in checked["mappings"]:
        nid = mapping["node"]
        item, printed = bindings[nid], fingerprints["nodes"][nid]
        if (any(mapping[key] != value for key, value in candidates[nid].items())
                or not item["statement"] or not item["statement_code"]
                or printed["status"] != mapping["status"]
                or not all(printed[field] for field in ("interface", "context", "proof"))):
            return False
        if mapping["status"] == "defined":
            continue
        if (mapping["status"] != "proved" or mapping["proof"] not in proof["declarations"]
                or not item["proof_code"] or not item["proof"]):
            return False
    steps = {(row["node"], row["step"]): row for row in payload["proof_steps"]}
    if any(row["mapping"] != steps.get((row["node"], row["step"])) or not row["source_sha256"]
           for row in checked["proof_step_bindings"]):
        return False
    certificates = unique(checked["checked_certificates"])
    return (all(checked["local_bindings"][row["id"]]["goal"] == row["goal"] for row in payload["local_goals"])
            and all(certificates.get(row["id"]) == row for row in payload["local_checks"]))


def shared_base_ready(plan, completed, author, check):
    """Accept only a real, current preflight on the exact author artifact.

    Old or partial evidence follows the ordinary continuous writer chain.
    Runtime input validation still verifies the full trees at dispatch.
    """
    try:
        writer, compiler = completed[author], completed[check]
        if not sessions(writer["result"]) or any(row["result"]["outcome"] != "complete" for row in (writer, compiler)):
            return False
        name = "controller-context.json"
        path = inside(Path(compiler["artifact"]), name)
        if file_sha256(path) != compiler["manifest"]["files"][name]["sha256"]:
            return False
        record = load_json(path)
        if (record["task"]["id"] != check or record["task"]["stage"] != 3
                or record["task"]["options"]["project_job"] != author
                or any(record["inputs"].get(key) != {"attempt": completed[key]["attempt"],
                        "manifest_sha256": completed[key]["manifest"]["sha256"]}
                       for key in (author, "inventory", "node_plan"))):
            return False
        statements, checked = data(completed, author), data(completed, check)
        prefix = statements["project"] + "/"
        files = {k[len(prefix):]: v for k, v in writer["manifest"]["files"].items() if k.startswith(prefix)}
        return bool(files and files == checked["source_manifest"]
                    and prepared_tree(plan, data(completed, "inventory"), statements, checked))
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return False
