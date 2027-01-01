"""Build an isolated final-tree candidate during the last independent proof review."""
from dataclasses import replace
from pathlib import Path

from ..core.contracts import digest, load_json, require, write_json
from ..core.files import tree_manifest
from ..core.merge import merge_trees
from ..core.obligations import proof_targets
from ..core.policy import data, payload_path
from .nodes import accepted_node_phases, add_main_index, combine_candidate_records


def preview_context(context):
    inputs = context.inputs
    writers = [k for k in inputs if "/proof:" in k and k.startswith("node/")]
    # A preceding rolling author can also be present as the merge base.
    checks = [k for k in inputs if "/proof_check:" in k and k.startswith("node/")]
    require(len(checks) == 1, "No unique last proof preflight.")
    check = checks[0]
    writer = check.replace("/proof_check:", "/proof:", 1)
    require(writer in writers, "The final writer did not supply the checked branch.")
    parent = [k for k in inputs if k == "statements" or "/proof_merge:" in k]
    require(len(parent) == 1, "Unknown preceding integration.")
    previous = parent[0]
    def provenance(key):
        return load_json(payload_path(inputs, key, "controller-context.json"))

    job, checked = provenance(writer), provenance(check)
    base = job["task"]["options"]["base_job"]
    require(base in inputs and job["task"]["id"] == writer and checked["task"]["id"] == check
            and checked["task"]["options"]["project_job"] == writer, "The preflight belongs to another branch.")
    for record, key in ((job, base), (job, "inventory"), (checked, writer), (checked, "inventory")):
        ref = record["inputs"].get(key, {})
        require(ref.get("attempt") == inputs[key]["attempt"] and ref.get("manifest_sha256") == inputs[key]["manifest"]["sha256"],
                "The preview input changed: " + key)
    prior, candidate = data(inputs, previous), data(inputs, writer)
    inventory, preflight = data(inputs, "inventory"), data(inputs, check)
    selected = set(job["task"]["options"]["target_nodes"])
    already = accepted_node_phases(prior)["proof"]
    require(selected == set(checked["task"]["options"]["target_nodes"])
            and selected <= {row["node"] for row in preflight["mappings"]}
            and not selected & already and selected | already == proof_targets(inventory["nodes"]),
            "Last proof branch leaves a gap or contains an overlap.")
    def project(key):
        return payload_path(inputs, key, data(inputs, key)["project"])

    root = context.work / "archive-candidate"
    target = root / "project"
    merged = merge_trees(project(base), project(writer), project(previous), target)
    combined = combine_candidate_records(prior, candidate)
    # Consume actual preflight locations, pending full post-merge verification.
    checked_rows = {row["node"]: row for row in preflight["mappings"]}
    combined["mappings"] = [checked_rows.get(row["node"], row) for row in combined["mappings"]]
    add_main_index(target, inventory, prior, preflight, combined, merged)
    require({row["node"] for row in combined["mappings"]} == {n["id"] for n in inventory["nodes"]},
            "The predicted integration is incomplete.")
    receipt = {"writer": writer, "check": check, "previous": previous, "base": base,
               "source_sha256": digest(tree_manifest(target)), "accepted": False}
    write_json(root / "preview.json", receipt)
    context.emit("archive_candidate_ready", receipt)
    return replace(context, inputs={**inputs, "proofs": {"artifact": str(root), "result": {"data": combined}}})
