"""Review the written argument as soon as its source graph is approved."""
from dataclasses import replace

from ..runtime.usage import observed_usage
from .registry import AgentComponent
from ..core.contracts import ComponentInfo, ContractError, Result, require, write_json
from ..core.policy import data, review_requirements, written_proof_requirements
from ..core.review_reuse import repair_review_nodes, rework_review_scope, sessions
from ..core.schemas import SCHEMAS, validate


def indexed_checks(rows):
    indexed = {(row["item"], row["aspect"]): row for row in rows}
    require(len(indexed) == len(rows), "A written-proof judgment was submitted twice.")
    return indexed


class WrittenProofAudit(AgentComponent):
    info = ComponentInfo("review.written-proofs", "1", ("review.written-proofs",))

    def execute(self, task, context):
        agent = self.agent_for(task)
        scope = task.options["target_nodes"]
        written = review_requirements("written_proof_review", context.inputs, scope)
        candidate = None
        checks = {}
        failure = None
        if written:
            limit = min(context.config["agent_timeout_seconds"], context.config["written_proof_audit_seconds"])
            worker = replace(context, config={**context.config, "agent_timeout_seconds": limit})
            try:
                candidate = agent.execute(replace(task, role="written_proof_review"), worker)
                candidate.validate()
                if candidate.outcome == "complete":
                    validate(candidate.data, SCHEMAS["written_proof_review"])
                    actual = candidate.session_id
                    forbidden = set().union(*(sessions(row["result"]) for row in context.inputs.values()))
                    require(actual and actual not in forbidden and not candidate.origin,
                            "Written-proof review needs its actual independent producer.")
                    checked = indexed_checks(candidate.data["checks"])
                    require(checked.keys() == written, "The written audit does not cover its exact original item and step checklist.")
                    checks = checked
                else:
                    failure = candidate.message
            except (ContractError, FileNotFoundError) as error:
                failure = str(error)
        observed = observed_usage(context.work)
        result = {"intake_sha256": context.inputs["intake"]["manifest"]["sha256"],
                  "inventory_sha256": context.inputs["inventory"]["manifest"]["sha256"],
                  "graph_sha256": context.inputs["graph_review"]["manifest"]["sha256"],
                  "checks": list(checks.values()), "reason": failure or (candidate.data["reason"] if checks else "No original proof assigned."),
                  "source_only": True}
        context.emit("early_written_proof_audit", {"rows": len(checks), "expected": len(written),
                                                   "partial_native_usage": bool(observed.get("session_id") and not observed.get("completed"))})
        return Result(result, session_id=candidate.session_id if candidate else observed.get("session_id"),
                      usage=candidate.usage if candidate else observed.get("usage", {}),
                      synthetic=agent.info.synthetic or bool(candidate and candidate.synthetic))


def exact_approved_items(task, context):
    key = task.options.get("written_proof_job")
    if not key or key not in context.inputs:
        return {}
    receipt = context.inputs[key]
    previous = receipt["result"]["data"]
    bindings = (("intake", "intake"), ("inventory", "inventory"), ("graph", "graph_review"))
    if not receipt["result"]["session_id"] or any(previous[field + "_sha256"] != context.inputs[input_name]["manifest"]["sha256"]
                                                for field, input_name in bindings):
        return {}
    by_key = indexed_checks(previous["checks"])
    proof = data(context.inputs, "proofs")
    current = data(context.inputs, "inventory")
    repaired = repair_review_nodes(current, proof["repairs"])
    contested, unscoped = rework_review_scope(context.config.get("rework", []), "proof_review")
    if unscoped:
        return {}  # The previous objection cannot be localized to a smaller source scope.
    proved = {row["node"] for row in proof["mappings"] if row["status"] == "proved"}
    targets = set(task.options["target_nodes"]) & (proved - repaired - contested)
    refuted = {row["id"] for row in data(context.inputs, "proof_checks")["checked_certificates"]
               if row["outcome"] == "refuted"}
    result = {}
    for node in current["nodes"]:
        if node["id"] not in targets or not node["proof_steps"] or any(row["id"] in refuted for row in node["required_checks"]):
            continue
        needed = written_proof_requirements([node])
        conclusion = (node["id"], "original_proof")
        if conclusion not in needed or conclusion not in by_key or by_key[conclusion]["decision"] != "valid":
            continue
        if needed <= by_key.keys() and all(by_key[check]["decision"] in {"consistent", "valid"} for check in needed):
            result[node["id"]] = [by_key[check] for check in sorted(needed)]
    return result


def route_task(task, context):
    approved = exact_approved_items(task, context)
    if task.role == "proof_review":
        for nid, source in context.written_history.items():
            approved[nid] = source["rows"]
    if not approved:
        return task, {}
    omitted = sorted(indexed_checks([row for checks in approved.values() for row in checks]))
    return replace(task, options={**task.options, "approved_written_items": sorted(approved),
                                  "approved_written_checks": omitted}), approved


def join_route_review(task, context, result, approved):
    if not approved or result.outcome not in {"complete", "needs_revision"} or result.retry_self:
        return result
    original = indexed_checks([row for checks in approved.values() for row in checks])
    actual = indexed_checks(result.data["checks"])
    required = review_requirements("proof_review", context.inputs, task.options["target_nodes"])
    if result.outcome == "needs_revision" and actual.keys() != required - original.keys():
        return result  # An incomplete adverse submission can never donate an approved judgment.
    require(actual.keys() == required - original.keys(), "The specific Lean proof-route review has missing or unexpected judgments.")
    if result.data["verdict"] in {"passed", "completed_with_findings"}:
        assessments = {row["node"]: row for row in result.data["proof_assessments"]}
        require(all(nid in assessments and assessments[nid]["original_proof"] == "valid" for nid in approved),
                "An approved written proof disagrees with the current proof audit. Report the disagreement and its source.")
    result.data["checks"].extend(original.values())
    sources = []
    history = context.written_history
    early = set(approved) - history.keys()
    if early:
        saved = context.inputs[task.options["written_proof_job"]]
        sources.extend({"attempt": saved["attempt"], "artifact_sha256": saved["manifest"]["sha256"],
                        "record": task.options["written_proof_job"], "role": "written_proof_review",
                        "session_id": saved["result"]["session_id"], "node": nid} for nid in sorted(early))
        result.synthetic |= saved["result"]["synthetic"]
    for nid in sorted(approved.keys() & history.keys()):
        saved = history[nid]
        sources.append({key: value for key, value in saved.items() if key != "rows"})
        result.synthetic |= saved["synthetic"]
    reviewers = {sid for source in sources for sid in (source.get("evidence_sessions") or [source["session_id"]])}
    if reviewers & {result.session_id, *result.additional_sessions}:
        raise ContractError("The current proof-route reviewer must be independent of the retained written proof review.")
    result.reused_items.extend({**source, "scope": "written_checks"} for source in sources)
    write_json(context.work / "checks/written-proof-evidence.json",
               {"sources": sources, "nodes": sorted(approved), "checks": sorted(original)})
    context.emit("ready_written_proof_evidence", {"checked_nodes": len(approved), "checked_rows": len(original)})
    return result
