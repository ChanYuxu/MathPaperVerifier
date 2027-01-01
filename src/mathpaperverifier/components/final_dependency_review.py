"""Current-report confirmation of exact, independently reviewed dependencies."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy

from ..core.contracts import digest, load_json, require, write_json
from ..core.files import file_sha256
from ..core.fidelity import needs_review
from ..core.policy import data, payload_path
from ..core.store import Store


def diagnostics(checked, nid, step_ids):
    return {"dependency_difference": checked.get("source_dependency_comparison", {}).get(nid, {}),
            "step_dependency_difference": {step: checked.get("step_dependency_comparison", {}).get(step, {}) for step in step_ids}}


def confirmable_diagnostics(previous, current, nid, steps):
    """Return only exact evidence an independent reader can explicitly reconfirm.

    Keep the entire node binding, step locations and node-level comparison fixed.
    After the first changed step diagnostic, ask for new explicit judgments on
    that step and the rest of the argument. Never derive a positive verdict.
    """
    binding = previous.get("node_bindings", {}).get(nid)
    if not binding or binding != current.get("node_bindings", {}).get(nid):
        return None
    old, new = (diagnostics(check, nid, steps) for check in (previous, current))
    if old["dependency_difference"] != new["dependency_difference"]:
        return None
    before, after = ([row for row in check.get("proof_step_bindings", []) if row["node"] == nid]
                     for check in (previous, current))
    if before != after:
        return None
    if old == new:
        return new
    owners = [nid + "/" + row["step"] for row in before]
    if len(owners) != len(steps) or set(owners) != set(steps):
        return None
    stable = {}
    for step in steps:
        if (step not in previous.get("step_dependency_comparison", {})
                or step not in current.get("step_dependency_comparison", {})
                or old["step_dependency_difference"][step] != new["step_dependency_difference"][step]):
            break
        stable[step] = new["step_dependency_difference"][step]
    # The overall dependency assessment must also be made explicitly.
    return {"dependency_difference": {}, "step_dependency_difference": stable}


_batch = ContextVar("final_review_dependency_batch", default=None)


@contextmanager
def share_dependency_groups(context, scopes):
    """Resolve the frozen receipts once per invocation, never across attempts.

    run_independent copies the caller's context into each reviewer thread.
    Only the controller reads this shared value. Each reviewer receives its
    own subset after the usual exact assigned-row check.
    """
    required = any(aspect in {"final_dependency_difference", "final_step_dependency_difference"}
                   for rows in scopes.values() for _, aspect in rows)
    token = _batch.set((context.inputs, context.attempt, collect(context) if required else []))
    try:
        yield
    finally:
        _batch.reset(token)


def groups(context):
    batch = _batch.get()
    if batch and batch[0] is context.inputs and batch[1] == context.attempt:
        return batch[2]
    return collect(context)


def collect(context):
    inputs = context.inputs
    reviewed = data(inputs, "proof_review")
    current = data(inputs, "citation_checks")
    if reviewed["verdict"] not in {"passed", "completed_with_findings"} or not current.get("ok"):
        return []
    source_nodes = {row["id"]: row for row in data(inputs, "inventory")["nodes"]}
    reviewed_attempts = {row["attempt"]: row["manifest_sha256"] for row in reviewed.get("node_receipts", [])}
    if not reviewed_attempts:
        return []
    combined = {(row["item"], row["aspect"]): row for row in reviewed["checks"]}
    excluded = {row["node"] for row in reviewed["findings"]}
    excluded.update(row["node"] for row in data(inputs, "proofs")["repairs"])
    store = Store(context.run)
    linked_checks = {row["id"]: row["spec"]["options"].get("input_aliases", {}).get("proof_checks")
                     for row in store.jobs(with_results=False) if row["state"] == "done" and row["spec"]["role"] == "proof_review"}
    children = store.completed(only=set(linked_checks))
    checked = store.completed(only={key for key in linked_checks.values() if key})
    output = []
    for key, child in children.items():
        if reviewed_attempts.get(child["attempt"]) != child["manifest"]["sha256"] or linked_checks[key] not in checked:
            continue
        machine_key = linked_checks[key]
        bound = checked[machine_key]
        worker_context = payload_path(children, key, "controller-context.json")
        if file_sha256(worker_context) != child["manifest"]["files"]["controller-context.json"]["sha256"]:
            continue
        worker_inputs = load_json(worker_context)["inputs"]
        if (worker_inputs[machine_key]["attempt"] != bound["attempt"]
                or worker_inputs[machine_key]["manifest_sha256"] != bound["manifest"]["sha256"]
                or worker_inputs["inventory"]["attempt"] != inputs["inventory"]["attempt"]):
            continue
        previous = bound["result"]["data"]
        result = child["result"]["data"]
        child_checks = {(row["item"], row["aspect"]): row for row in result["checks"]}
        for assessed in result["proof_assessments"]:
            nid = assessed["node"]
            if nid in excluded or assessed["original_proof"] != "valid" or assessed["route"] not in {"faithful", "conventional_completion"}:
                continue
            node = source_nodes[nid]
            steps = [nid + "/" + row["id"] for row in node["proof_steps"]]
            comparison = confirmable_diagnostics(previous, current, nid, steps)
            if not comparison:
                continue
            bindings = previous["node_bindings"][nid]
            rows = []
            for aspect, comparisons in (("dependency_difference", {nid: comparison["dependency_difference"]}),
                                        ("step_dependency_difference", comparison["step_dependency_difference"])):
                for owner, dependencies in comparisons.items():
                    for dep, item in dependencies.items():
                        earlier = combined.get((owner + "/" + dep, aspect))
                        if (needs_review(item) and earlier is not None
                                and earlier == child_checks.get((owner + "/" + dep, aspect))
                                and earlier["decision"] in {"consistent", "valid"} and earlier.get("reason", "").strip()):
                            evidence = {"owner":owner, "dependency":dep, "review":earlier, "diagnostic":item}
                            rows.append({**evidence, "row_sha256":digest(evidence)})
            if rows:
                group = {"node": nid, "source": node["source"], "node_binding_sha256": digest(bindings),
                         "original_review": {"attempt": child["attempt"], "manifest_sha256": child["manifest"]["sha256"],
                                             "artifact": child["artifact"], "checked_attempt": bound["attempt"]},
                         "current_check": inputs["citation_checks"]["manifest"]["sha256"],
                         "report_draft": inputs.get("report_draft", {}).get("manifest", {}).get("sha256"), "rows": rows}
                output.append({**group, "sha256": digest(group)})
    return sorted(output, key=lambda row: row["node"])


def transport_schema(schema):
    schema = deepcopy(schema)
    schema["properties"]["confirmed_dependency_groups"] = {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["node", "sha256", "reason"],
        "properties": {key: {"type": "string", "minLength": 1} for key in ("node", "sha256", "reason")}}}
    return schema


def expand_confirmations(payload, expected):
    confirmations = payload.pop("confirmed_dependency_groups", [])
    by_node = {row["node"]: row for row in expected}
    seen = set()
    explicit = {(row["item"], row["aspect"]) for row in payload["checks"]}
    recorded = []
    for row in confirmations:
        nid = row["node"]
        group = by_node.get(nid)
        require(group and nid not in seen and row["sha256"] == group["sha256"] and row["reason"].strip(),
                "Final dependency confirmation does not identify an exact current evidence group.")
        seen.add(nid)
        for item in group["rows"]:
            earlier = item["review"]
            aspect = "final_" + earlier["aspect"]
            require((earlier["item"], aspect) not in explicit, "A final dependency judgment was supplied both explicitly and by confirmation.")
            explicit.add((earlier["item"], aspect))
            payload["checks"].append({**earlier, "aspect": aspect,
                                      "reason": row["reason"].strip() + " Earlier independent review: " + earlier["reason"]})
        recorded.append({"confirmation": row, "original_review": group["original_review"],
                         "checked_items": [item["review"]["item"] for item in group["rows"]]})
    return recorded


def apply_confirmations(payload, expected, work, reviewer):
    recorded = expand_confirmations(payload, expected)
    if recorded:
        write_json(work / "checks/final-dependency-confirmations.json", {"reviewer_session": reviewer, "groups": recorded})
    return recorded
