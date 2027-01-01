"""Dependency-ready node branches and serial, checked integration barriers."""
from dataclasses import replace
from pathlib import Path

from ..core.batches import paper_layout
from ..core.contracts import (
    ComponentInfo, Context, DependencyUnavailable, MergeConflict, ProcessFailure, Result, RevisionRequired,
    Task, digest, load_json, require, write_json, receipt_pointer,
)
from ..core.files import freeze_tree, inside, tree_manifest, verify_tree
from ..core.merge import merge_trees
from ..core.obligations import proof_targets
from ..core.policy import data, payload_path, unique
from ..core.store import Store
from .author_layout import write_main_results
from .lean import LeanAudit


def session_ids(saved):
    from ..core.review_reuse import sessions
    return sessions(saved["result"])


def base_reference(task, context):
    key = task.options.get("base_job")
    if key:
        return context.inputs[key], data(context.inputs, key)
    from .revision import reuse_sources
    if not task.options.get("early_statement_section"):
        for root, prior in reuse_sources(context.run):
            if root != context.run / "inputs/baseline":
                return {"artifact": str(root)}, {"project": prior["project"]}
    intake = data(context.inputs, "intake")
    if intake["baseline"]:
        return context.inputs["intake"], {"project": intake["baseline"]}
    return None, None


def merged_step_bindings(prior, preflight, interfaces, steps):
    """Keep preexisting proofs when crossing the global statement barrier.

    The statements aggregate has no nested audit. Its checked inference
    bindings live in interface_checks; later proof merges have their own audit.
    Prefer newer checked bindings for the incoming branch.
    """
    bindings = {}
    for checked in (interfaces, prior.get("audit", {}), preflight):
        for row in checked.get("proof_step_bindings", []):
            bindings[row["node"], row["step"]] = row
    required = {(row["node"], row["step"]) for row in steps}
    missing = required - bindings.keys()
    if missing:
        raise DependencyUnavailable("The controller lacks frozen inference bindings: " + repr(sorted(missing))
                                    + ". Restore the checked handoff; this is not a mathematical proof rework.")
    return [bindings[key] for key in sorted(required)]


class NodePlan:
    info = ComponentInfo("nodes.plan", "4", ("nodes.plan",))

    def execute(self, task, context):
        inventory = data(context.inputs, "inventory")
        clearance = None
        if task.options.get("early_statement_section"):
            from .section_statements import validate_clearance

            clearance = validate_clearance(Store(context.run), task, context.inputs)
        from ..core.spine import execution_rows, proof_placement
        moves = proof_placement(inventory)
        by_id, ordered = unique(execution_rows(inventory, moves)), []
        while len(ordered) != len(by_id):
            ready = [node for node in by_id.values() if node["id"] not in ordered and
                     set(node["statement_dependencies"] + node["proof_dependencies"] + node["context_dependencies"]) <= set(ordered)]
            require(ready, "A frozen source DAG has no ready node.")
            ordered.append(min(ready, key=lambda row: (row["ordinal"], row["id"]))["id"])
        plan = {"schema": "mpv-node-plan/2", "binding": digest(inventory), "order": ordered,
                "nodes": [by_id[nid] for nid in ordered], "kinds": {nid: node["kind"] for nid, node in by_id.items()},
                "module_layout": paper_layout(inventory), "source_change_plan": (
                    data(context.inputs, "source_change_plan") if clearance is None else None)}
        if moves:
            plan["proof_destinations"] = moves
            write_json(context.work / "proof-destinations.json", moves)
        if clearance is not None:
            plan["early_clearance"] = clearance
        from ..core.readiness import material_impacts
        plan["material_impacts"] = material_impacts(inventory)
        write_json(context.work / "node-plan.json", plan)
        return Result(plan)


def accepted_node_phases(prior):
    """Only an integrated independent proof review freezes a proof closure.

    A statement candidate may already contain sibling proofs. Their presence in
    the catalogue is not proof acceptance; an upstream proof can still change
    before those siblings receive their own proof check and review.
    """
    phases = prior.get("accepted_node_phases")
    if phases is None:
        if prior.get("merge", {}).get("phase") == "proof":
            raise DependencyUnavailable("A legacy proof integration lacks phase coverage. Rebuild its integration chain from checked branches; do not reprove the mathematics.")
        return {"statement": set(prior.get("audit", {}).get("node_bindings", {})), "proof": set()}
    require(set(phases) == {"statement", "proof"}, "Invalid integration phase coverage.")
    require(all(isinstance(value, list) and all(isinstance(nid, str) for nid in value) and len(value) == len(set(value))
                for value in phases.values()), "Invalid integrated node IDs.")
    result = {phase: set(nodes) for phase, nodes in phases.items()}
    require(result["proof"] <= result["statement"], "An accepted proof lacks an accepted statement.")
    return result


def integration_binding_changes(before, after, phases, selected):
    """Separate frozen evidence changes from proofs still awaiting review."""
    changes = []
    for nid, original in before.items():
        if nid in selected:
            continue
        actual = after.get(nid)
        fields = [key for key in ("statement", "statement_code", "local_goals", "proof", "proof_code")
                  if actual is None or original[key] != actual[key]]
        if not fields:
            continue
        frozen = [key for key in fields if nid in phases["statement"] and key in {"statement", "statement_code", "local_goals"}
                  or nid in phases["proof"] and key in {"proof", "proof_code"}]
        changes.append({"node": nid, "changed_fields": fields, "frozen_changes": frozen,
                        "decision": "reject" if frozen else "awaiting_proof_review"})
    return changes


def changed_proof_evidence(prior, preflight, integrated, accepted, selected):
    """Proof authors on different trees must converge on the reviewed evidence.

    A helper, a local certificate, or an inference's Lean fragment can change
    even when the printed theorem and the theorem's own proof stay identical.
    """
    from ..core.environment import integrated_review_matches
    from ..core.review_reuse import bound_proof_steps

    changed = []
    for original, nodes in ((prior, accepted - selected), (preflight, selected)):
        for nid in sorted(nodes):
            if (not integrated_review_matches(original, integrated, nid, "proof_review")
                    or bound_proof_steps(original, nid) != bound_proof_steps(integrated, nid)):
                changed.append(nid)
    return changed


def combine_reviews(reviews):
    result = {"verdict": "passed", "checks": [], "matches": [], "findings": [],
              "reason": "Program aggregation of version-bound independent node reviews.",
              "proof_assessments": [], "repair_decisions": []}
    for review in reviews:
        for field in ("checks", "matches", "findings", "proof_assessments", "repair_decisions"):
            result[field].extend(review[field])
        if review["verdict"] != "passed":
            result["verdict"] = review["verdict"]
    return result


def checked_reviews(context, options, selected):
    review_ids = options.get("review_jobs") or [options["review_job"]]
    if len(review_ids) == 1:
        require(not options.get("split_statement_review"), "Statement integration requires both independent review parts.")
        return data(context.inputs, review_ids[0]), [context.inputs[review_ids[0]]["attempt"]]
    parts = ("direct", "round_trip") if options.get("split_statement_review") else (None,)
    coverage = {part: set() for part in parts}
    sessions, records, reviews = set(), [], []
    parent = context.inputs[options["check_job"]]
    for job in review_ids:
        saved = context.inputs[job]
        provenance = load_json(Path(saved["artifact"]) / "controller-context.json")
        settings = provenance["task"]["options"]
        scope = set(settings["target_nodes"])
        part = settings.get("statement_review_part")
        require(part in coverage and scope and not coverage[part] & scope and provenance["task"]["role"] == options["phase"] + "_review",
                "Parallel review scopes overlap or have the wrong role.")
        evidence = provenance["inputs"][options["check_job"]]
        require(evidence == receipt_pointer(parent),
                "Parallel review is bound to a different candidate preflight.")
        if session := saved["result"].get("session_id"):
            require(session not in sessions, "Two fresh review scopes share a native session.")
            sessions.add(session)
        coverage[part].update(scope)
        records.append(saved["attempt"])
        reviews.append(data(context.inputs, job))
    require(all(scope == selected for scope in coverage.values()), "Parallel review scopes do not cover every required part of the exact batch.")
    return combine_reviews(reviews), records


def combine_candidate_records(prior, candidate):
    combined = {"project": "project", "modules": sorted(set(prior.get("modules", [])) | set(candidate["modules"]))}
    for field, identity in (("mappings", "node"), ("local_checks", "id"), ("local_goals", "id"), ("local_contexts", "id"), ("repairs", "id")):
        collection = {row[identity]: row for row in prior[field]}
        if field == "repairs":
            require(all(row[identity] not in collection or collection[row[identity]]["node"] == row["node"] for row in candidate[field]),
                    "A repair ID already belongs to another node; use a globally unique repair ID.")
        collection.update({row[identity]: row for row in candidate[field]})
        combined[field] = list(collection.values())
    steps = {(row["node"], row["step"]): row for row in prior["proof_steps"]}
    steps.update({(row["node"], row["step"]): row for row in candidate["proof_steps"]})
    combined["proof_steps"] = list(steps.values())
    return combined


def add_main_index(project, inventory, prior, preflight, combined, merged):
    mapped = {row["node"]: row for row in prior["mappings"]}
    mapped.update({row["node"]: row for row in preflight["mappings"]})
    if module := write_main_results(project, inventory, mapped.values()):
        combined["modules"] = sorted(set(combined["modules"]) | {module})
        merged["generated_files"] = [module.replace(".", "/") + ".lean"]
        merged["merged_sha256"] = digest(tree_manifest(project))


class NodeMerge:
    supports_archive_precheck = True
    info = ComponentInfo("nodes.merge", "8", ("nodes.merge",))

    def execute(self, task, context):
        nid, options = task.options["node"], task.options
        selected = set(options.get("target_nodes", [nid]))
        review, review_attempts = checked_reviews(context, options, selected)
        worker = context.inputs[options["candidate_job"]]
        candidate = worker["result"]["data"]
        source = inside(Path(worker["artifact"]), candidate["project"])
        worker_context = load_json(Path(worker["artifact"]) / "controller-context.json")
        key = worker_context["task"]["options"].get("base_job")
        if key:
            saved = Store(context.run).completed(only={key})
            require(key in saved and worker_context["inputs"][key] == {
                "attempt": saved[key]["attempt"], "manifest_sha256": saved[key]["manifest"]["sha256"]},
                "The branch's base receipt is stale.")
            verify_tree(Path(saved[key]["artifact"]), saved[key]["manifest"])
            base = payload_path(saved, key, data(saved, key)["project"])
        elif worker_context.get("branch_base"):
            original = worker_context["branch_base"]
            base = inside(context.run, original["path"])
            verify_tree(base, original["manifest"])
        else:
            intake = data(context.inputs, "intake")
            base = payload_path(context.inputs, "intake", intake["baseline"]) if intake["baseline"] else None
        previous = context.inputs.get(options["previous_merge"])
        head = inside(Path(previous["artifact"]), previous["result"]["data"]["project"]) if previous else base
        try:
            merged = merge_trees(base, source, head, context.work / "project")
        except MergeConflict as error:
            raise MergeConflict(options["phase"], str(error)) from error
        prior = previous["result"]["data"] if previous else {"mappings": [], "local_checks": [], "proof_steps": [], "repairs": [], "local_goals": [], "local_contexts": []}
        combined = combine_candidate_records(prior, candidate)
        preflight = data(context.inputs, options["check_job"])
        phases = accepted_node_phases(prior)
        inventory = data(context.inputs, "inventory")
        reviewed_proofs = phases["proof"] | selected
        final_proof_merge = options["phase"] == "proof" and reviewed_proofs == proof_targets(inventory["nodes"])
        if final_proof_merge:
            add_main_index(context.work / "project", inventory, prior, preflight, combined, merged)
        bindings = merged_step_bindings(prior, preflight,
                                        data(context.inputs, "interface_checks") if "interface_checks" in context.inputs else {},
                                        combined["proof_steps"])
        plan = data(context.inputs, "node_plan")
        from .preflight import expected_files as destinations
        expected_files = destinations(plan, selected, options["phase"])
        if options["phase"] == "statement":
            from .preflight import check_layout
            check_layout(candidate["mappings"], expected_files, "statement", context.work)
        check_work = context.work / "post-merge"; check_work.mkdir()
        local_inputs = {key: value for key, value in context.inputs.items() if key in {"inventory", "intake", "interface_checks"}}
        local_inputs["preflight"] = context.inputs[options["check_job"]]
        local_inputs["merged"] = {"artifact": str(context.work), "result": {"data": combined, "session_id": worker["result"].get("session_id"), "origin": worker["result"].get("origin")}}
        if options["phase"] == "proof" and not final_proof_merge:
            # The integrated tree already contains statements and draft proofs from later
            # windows. Continue rebinding every interface, but assess proof closure only
            # on the received independent reviews plus previously integrated proofs.
            require(reviewed_proofs <= {row["node"] for row in combined["mappings"]},
                    "A reviewed proof is absent from the integration catalogue.")
            local_inputs["merged"]["proof_context_nodes"] = sorted(reviewed_proofs)
            merged["proof_context_nodes"] = sorted(reviewed_proofs)
        from ..project import registry_for
        checker_id = context.config["component_bindings"].get("lean.audit", "lean.audit")
        checker = registry_for(context.config).get(checker_id, "lean.audit")
        try:
            checked = checker.execute(Task(task.id + "/postflight", checker_id, task.stage,
                      options={"project_job": "merged", "replay": False, "allow_pending": True,
                               "rebind_locations": True, "step_bindings": bindings,
                               "workspace_scope": "paper:batch" if options.get("paper_batch") else options["phase"] + ":integration",
                               "target_nodes": [row["node"] for row in combined["mappings"]]}),
                          replace(context, work=check_work, inputs=local_inputs))
        except ProcessFailure as error:
            raise MergeConflict(options["phase"], "The integrated branch did not compile; rebase the independently checked candidate. " + str(error)) from error
        except RevisionRequired as error:
            if error.details.get("unbound_source_premises") == "unbound-source-premises.json":
                error.details["unbound_source_premises"] = "post-merge/unbound-source-premises.json"
            raise
        before = {key: data(context.inputs, options["check_job"])["node_bindings"][key] for key in selected}
        after = {key: checked.data["node_bindings"][key] for key in selected}
        dimensions = ("statement", "statement_code", "local_goals") + (("proof", "proof_code") if options["phase"] == "proof" else ())
        from ..core.environment import integrated_review_matches
        if (any(before[node][key] != after[node][key] for node in selected for key in dimensions)
                or options["phase"] == "statement" and any(
                    not integrated_review_matches(preflight, checked.data, node, "statement_review") for node in selected)):
            raise MergeConflict(options["phase"], "Integration changed the independently reviewed node; rebase and review it again.")
        frozen_bindings = dict(prior.get("audit", {}).get("node_bindings", {}))
        if options["phase"] == "proof":
            interfaces = data(context.inputs, "interface_checks")["node_bindings"]
            frozen_bindings = {**interfaces, **frozen_bindings}
            phases["statement"].update(interfaces)
        require(phases["statement"] | phases["proof"] <= frozen_bindings.keys(), "Integrated phase coverage lacks checked bindings.")
        changes = integration_binding_changes(frozen_bindings, checked.data["node_bindings"], phases, selected)
        write_json(context.work / "integration-differences.json", {"phase": options["phase"], "changes": changes})
        rejected = [row for row in changes if row["decision"] == "reject"]
        if rejected:
            detail = "; ".join(row["node"] + ": " + ", ".join(row["frozen_changes"]) for row in rejected)
            raise MergeConflict(options["phase"], "Integration changed accepted evidence: " + detail + ". See integration-differences.json.",
                                details={"integration_changes_sha256": digest(changes)})
        if options["phase"] == "proof":
            changed = changed_proof_evidence(prior.get("audit", {}), preflight, checked.data, phases["proof"], selected)
            if changed:
                raise MergeConflict("proof", "Rebase and review the changed proof evidence for " + ", ".join(changed) + ".")
        phases["statement"].update(selected)
        if options["phase"] == "proof":
            phases["proof"].update(selected)
        combined["accepted_node_phases"] = {phase: sorted(nodes) for phase, nodes in phases.items()}
        combined["mappings"] = checked.data["mappings"]
        if options["phase"] == "proof":
            from .preflight import check_layout
            check_layout(combined["mappings"], expected_files, "proof", context.work)
        combined["proof_steps"] = checked.data["proof_steps"]
        audit = checked.data
        audit["catalogue_file"] = "post-merge/" + audit["catalogue_file"]
        audit["project"] = "post-merge/" + audit["project"]
        if (check_work / "deferred-source-premises.json").is_file():
            merged["deferred_proof_contexts"] = "post-merge/deferred-source-premises.json"
        merged.update({"node": nid, "phase": options["phase"], "index": options["merge_index"],
                       "nodes": sorted(selected),
                       "deferred_proof_changes": [row for row in changes if row["decision"] == "awaiting_proof_review"],
                       "review_attempt": review_attempts[0], "review_attempts": review_attempts,
                       "preflight": digest(before), "postflight": digest(after), "ok": True})
        write_json(context.work / "merge.json", merged)
        combined.update(audit=audit, merge=merged,
                        producer_sessions=sorted(session_ids(worker) | (session_ids(previous) if previous else set())),
                        node_review=review)
        return Result(combined, synthetic=worker["result"]["synthetic"] or bool(previous and previous["result"]["synthetic"]))


class NodeAggregate:
    supports_archive_precheck = True
    info = ComponentInfo("nodes.aggregate", "3", ("nodes.aggregate",))

    def execute(self, task, context):
        kind = task.options["aggregate"]
        role = {"statements": "statement_merge", "proofs": "proof_merge"}.get(kind, kind)
        saved = [value for key, value in context.inputs.items() if key.startswith("node/") and ("/" + role + ":") in key]
        if kind in {"statements", "proofs"}:
            if not saved:
                require(kind == "proofs", "There are no accepted statement branches.")
                saved = [context.inputs["statements"]]
            last = max(saved, key=lambda value: value["result"]["data"].get("merge", {}).get("index", -1))
            candidate = last["result"]["data"]
            freeze_tree(inside(Path(last["artifact"]), candidate["project"]), context.work / "project")
            result = {key: candidate[key] for key in ("modules", "mappings", "local_checks", "local_goals", "local_contexts", "proof_steps", "repairs")}
            phases = accepted_node_phases(candidate)
            inventory = data(context.inputs, "inventory")
            expected = {row["id"] for row in inventory["nodes"]}
            require(phases["statement"] == expected, "Statement integrations do not cover the frozen inventory.")
            if kind == "proofs":
                require(phases["proof"] == proof_targets(inventory["nodes"]),
                        "Proof integrations do not cover all required independent proof reviews.")
            result["accepted_node_phases"] = {phase: sorted(nodes) for phase, nodes in phases.items()}
            result.update(project="project", producer_sessions=sorted(set().union(*(session_ids(value) for value in saved))))
            if kind == "proofs":
                if module := write_main_results(context.work / "project", inventory, result["mappings"]):
                    result["modules"] = sorted(set(result["modules"]) | {module})
        elif kind == "backtranslation":
            result = {"translations": [], "local_translations": []}
            for value in saved:
                for field in result:
                    result[field].extend(value["result"]["data"][field])
        else:
            result = combine_reviews(value["result"]["data"] for value in saved)
        result["producer_sessions"] = sorted(set().union(*(session_ids(value) for value in saved))) if saved else []
        result["node_receipts"] = [{"attempt": value["attempt"], "manifest_sha256": value["manifest"]["sha256"],
                                   "origin": value["result"].get("origin")} for value in saved]
        return Result(result, synthetic=any(value["result"]["synthetic"] for value in saved))
