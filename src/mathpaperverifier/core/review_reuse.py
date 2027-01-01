"""Rebind individual, unchanged judgments before dispatching a delta review.

The evidence still covers every original item. Only independently reviewed,
exactly source/code/environment-bound rows can avoid a new model invocation.
"""
from copy import deepcopy
from dataclasses import replace
from itertools import chain

from pathlib import Path

from .traversal import reachable
from .contracts import POLICY, ContractError, Result, Task, digest, load_json, require, index_by_id, receipt_pointer
from .environment import review_inputs_match
from .policy import data, review_requirements, validate_candidate, written_proof_requirements
from .review_findings import positive_decisions
from .revision import node_fingerprints, impact

ROLES = {"backtranslation", "statement_review", "proof_review"}


def clear_review_item(review, nid, checks, role):
    """A finding about one item does not erase another item's clear evidence.

    Never inherit a finding, unknown check or unavailable proof as a passing
    judgment. The caller also checks exact coverage and every source/Lean hash.
    """
    if any(row["node"] == nid for row in review["findings"]):
        return False
    if review["verdict"] == "passed":
        return True  # Its actual, full passing-policy gate already executed.
    if review["verdict"] not in {"completed_with_findings", "needs_revision"} or any(
            row["decision"] not in {"consistent", "valid"} for row in checks):
        return False
    if role == "proof_review":
        assessments = [row for row in review["proof_assessments"] if row["node"] == nid]
        if not assessments or any(row["original_proof"] != "valid" or row["route"] not in {"faithful", "conventional_completion"} for row in assessments):
            return False
    return True


def sessions(result):
    origin = result.get("origin") or {}
    return ({result.get("session_id"), origin.get("session_id"), result.get("data", {}).get("producer_session")}
            | set(result.get("additional_sessions", []))
            | set(result.get("prior_producers", []))
            | set(result.get("data", {}).get("producer_sessions", []))
            | {row.get("session_id") for row in result.get("reused_items", [])}
            | {sid for row in result.get("reused_items", []) for sid in row.get("evidence_sessions", [])}
            | {row.get("session_id") for row in origin.get("records", [])}
            | set(origin.get("producer_sessions", []))) - {None}


def shared_written_session(task, context, sources):
    """A contributor may reappear solely as the very same, checked source-only input."""
    key = task.options.get("written_proof_job")
    if not key or key not in context.inputs:
        return set()
    current = context.inputs[key]
    sid = current["result"].get("session_id")
    if not sid or not current["result"]["data"].get("source_only"):
        return set()
    if any(sid in sessions(row["result"]) for name, row in context.inputs.items()
           if name != key and row is not current):
        return set()  # A shared author or translator is never exempt.
    if any(row.get("role") == "written_proof_review" and row.get("record") == key
           and row.get("attempt") == current["attempt"] and row.get("session_id") == sid
           and row.get("artifact_sha256") == current["manifest"]["sha256"] for row in sources):
        return {sid}
    return set()


def independent_review_inputs(task, result, context):
    forbidden = set().union(*(sessions(row["result"]) for row in context.inputs.values()))
    primary = {result.session_id, (result.origin or {}).get("session_id"), *result.additional_sessions}
    primary.update(row.get("session_id") for row in result.reused_items if row.get("scope") != "written_checks")
    if primary & forbidden:
        return False
    conflicts = sessions(vars(result)) & forbidden
    if not conflicts:
        return True
    origins = []
    for row in result.reused_items:
        if row.get("scope") == "written_checks":
            origins.append(row)
        origins.extend(row.get("written_receipts", []))
    return not (conflicts - shared_written_session(task, context, origins))


def proof_scope(inputs, targets):
    """A node review must not inherit other nodes' dependency-difference duties.

    This is only a reading/dispatch projection. Final validation still sees the
    original complete inputs and requires every difference and repair exactly.
    """
    targets = set(targets)
    output = dict(inputs)
    inventory = data(inputs, "inventory")
    steps = {node["id"] + "/" + row["id"] for node in inventory["nodes"] if node["id"] in targets for row in node["proof_steps"]}
    for alias in ("proof_checks",):
        saved = inputs[alias]
        value = dict(saved["result"]["data"])
        value["source_dependency_comparison"] = {key: row for key, row in value.get("source_dependency_comparison", {}).items() if key in targets}
        value["step_dependency_comparison"] = {key: row for key, row in value.get("step_dependency_comparison", {}).items() if key in steps}
        projected = {**saved, "result": {**saved["result"], "data": value}}
        # Aliases of the same receipt must expose the same scoped view.
        for key, row in list(output.items()):
            if row is saved:
                output[key] = projected
    return output


def local_review_epoch(task, context, check_key):
    """Read the latest committed review of this batch, even before its first merge."""
    from .store import Store

    if not (context.run / "state.sqlite3").is_file():
        return False, None
    store = Store(context.run)
    previous = next((row for row in reversed(store.attempts(only=task.id, with_results=False))
                     if row["state"] in {"done", "needs_revision", "blocked", "failed"}), None)
    if previous is None:
        return False, None
    return True, load_local_review_epoch(task, context, check_key, store, previous)


def input_reference(spec, references, name):
    return references.get(spec.get("options", {}).get("input_aliases", {}).get(name, name))


def checked_revision(task, result, context):
    """Only a complete, independently submitted adverse review can donate clear rows."""
    value = result.data
    if (task.role not in {"statement_review", "proof_review"} or result.outcome != "needs_revision"
            or result.retry_self or not result.session_id or result.origin or value.get("verdict") != "needs_revision"):
        return False
    try:
        validate_candidate(task, deepcopy(result), context)
    except ContractError:
        return False
    clear = positive_decisions(task.role)
    if not value["findings"] and all(row["decision"] in clear for row in value["checks"]):
        return False  # An unexplained request may apply to the entire review.
    return independent_review_inputs(task, result, context)


def load_local_review_epoch(task, context, check_key, store, previous, *, early=False):
    from .files import verify_tree

    if previous["state"] not in {"done", "needs_revision"}:
        return None

    verified = {}

    def bound_record(attempt, manifest_sha256=None, *, revision=False):
        if attempt not in verified:
            saved = store.revision_submission(attempt, task.id) if revision else store.committed_attempt(attempt)
            if saved is None and revision:
                return None, {}
            require(saved, "A prior same-run review input is missing.")
            root = Path(saved["artifact"])
            verify_tree(root, saved["manifest"])
            require(load_json(root / "component-result.json") == saved["result"],
                    "A same-run review or its compiled evidence changed since publication.")
            provenance = load_json(root / "controller-context.json")
            verified[attempt] = {**saved, "spec": provenance["task"]}, provenance["inputs"]
        saved, references = verified[attempt]
        if manifest_sha256:
            require(saved["manifest"]["sha256"] == manifest_sha256, "A prior review input changed since dispatch.")
        return saved, references

    adverse = previous["state"] == "needs_revision"
    record, references = bound_record(previous["id"], revision=adverse)
    if record is None:
        return None
    spec = record["spec"]
    key = spec["options"].get("input_aliases", {}).get(check_key, check_key)
    if key not in references:
        return None
    require(spec["id"] == task.id and spec["role"] == task.role,
            "A retained review has a different mathematical role or assignment.")
    check = references[key]
    checked, checked_inputs = bound_record(check["attempt"], check["manifest_sha256"])
    inventory = input_reference(checked["spec"], checked_inputs, "inventory")
    if not inventory or input_reference(spec, references, "inventory") not in (None, inventory):
        return None
    prior_inventory, _ = bound_record(inventory["attempt"], inventory["manifest_sha256"])
    translation = spec["options"].get("input_aliases", {}).get("backtranslation", "backtranslation")
    records = {key: checked, task.id: record}
    if check_key == "proof_checks":
        author = checked["spec"]["options"].get("project_job")
        if author in checked_inputs:
            reference = checked_inputs[author]
            records[author], _ = bound_record(reference["attempt"], reference["manifest_sha256"])
    if translation in references:
        reference = references[translation]
        records[translation], translation_inputs = bound_record(reference["attempt"], reference["manifest_sha256"])
        if input_reference(records[translation]["spec"], translation_inputs, check_key) != check:
            return None
    if adverse:
        archived_inputs = {name: bound_record(ref["attempt"], ref["manifest_sha256"])[0]
                           for name, ref in references.items()}
        old_task = Task(**record["spec"])
        old_context = replace(context, inputs=archived_inputs)
        prior_result = Result(**record["result"])
        if not checked_revision(old_task, prior_result, old_context):
            # Earlier executors archived a delta response without joining its
            # already retained rows. Only the newly submitted scope is present.
            if not prior_result.reused_items:
                return None
            retained = {row["node"] for row in prior_result.reused_items if row.get("scope") != "written_checks"}
            fresh = [nid for nid in old_task.options["target_nodes"] if nid not in retained]
            old_task = replace(old_task, options={**old_task.options, "target_nodes": fresh})
            if not checked_revision(old_task, prior_result, old_context):
                return None
    clearance = None
    if early:
        reference = input_reference(spec, references, "early_clearance")
        if (not reference or input_reference(checked["spec"], checked_inputs, "early_clearance") != reference
                or not checked["result"]["data"].get("ok") or not checked["result"]["data"].get("review_inputs")):
            return None
        certified, approved_inputs = bound_record(reference["attempt"], reference["manifest_sha256"])
        if input_reference(certified["spec"], approved_inputs, "inventory") != inventory:
            return None
        clearance = certified["result"]["data"].get("early_clearance", {})
        if (clearance.get("section") != spec["options"].get("early_statement_section")
                or not set(spec["options"]["target_nodes"]) <= set(clearance.get("targets", []))):
            return None
        clearance = {**clearance, "receipt": reference}
    finished_event = next((event["seq"] for event in reversed(store.events(kind="task_finished"))
                           if event["payload"]["attempt"] == previous["id"]), None)
    return context.run, {"policy": POLICY, "binding": load_json(context.run / "bindings.json"),
                         "request": load_json(context.run / "request.json"), "validated_adverse_review": previous["id"] if adverse else None,
                         "inventory": prior_inventory["result"]["data"], "source": "inputs/manuscript",
                         "records": records, "local_review_finished_event": finished_event, "section_clearance": clearance}


def early_review_epochs(task, context, targets):
    """Only committed early Step 3/4 results may donate matching final-scope evidence."""
    if (task.role not in ROLES or task.options.get("early_statement_section")
            or not (context.run / "state.sqlite3").is_file()):
        return
    from .files import verify_tree
    from .store import Store

    store = Store(context.run)
    assignments = [Task(**row["spec"]) for row in store.jobs(with_results=False, include_inactive=True, manifest_summary=True)
                   if row["spec"].get("role") == task.role and row["spec"]["options"].get("early_statement_section")
                   and targets.intersection(row["spec"]["options"].get("target_nodes", []))]
    if not assignments:
        return
    from ..components.section_clearance import scope_fingerprints

    fields = {"intake", "inventory", "inventory_checks", "independent_inventory", "graph_review"}
    current = store.completed(only=fields)
    if current.keys() != fields or data(current, "graph_review").get("verdict") not in {"passed", "completed_with_findings"}:
        return
    for value in current.values():
        verify_tree(Path(value["artifact"]), value["manifest"])
    graph_context = load_json(Path(current["graph_review"]["artifact"]) / "controller-context.json")
    if graph_context["inputs"] != {key: receipt_pointer(row) for key, row in current.items() if key != "graph_review"}:
        return
    proof = task.role == "proof_review"
    check_key = "proof_checks" if proof else "interface_checks"
    audit = context.inputs[check_key]
    audit_context = load_json(Path(audit["artifact"]) / "controller-context.json")
    registry = current["inventory"]
    reference = receipt_pointer(registry)
    if input_reference(audit_context["task"], audit_context["inputs"], "inventory") != reference:
        return
    if "inventory" in context.inputs and receipt_pointer(context.inputs["inventory"]) != reference:
        return
    current_fingerprints = scope_fingerprints(current, targets, statement_only=not proof)
    earlier = []
    for assignment in assignments:
        previous = next((row for row in reversed(store.attempts(only=assignment.id, with_results=False))
                         if row["state"] in {"done", "needs_revision", "blocked", "failed"}), None)
        if previous:
            earlier.append((previous, assignment))
    adverse = set()
    for previous, assignment in sorted(earlier, key=lambda row: row[0]["ended"] or row[0]["started"], reverse=True):
        if proof and (not assignment.options.get("early_proof") or previous["state"] != "done"):
            adverse.update(assignment.options["target_nodes"])
            continue
        candidate = load_local_review_epoch(assignment, context, check_key, store, previous, early=True)
        if candidate is None:
            continue
        root, prior = candidate
        saved = prior["section_clearance"].get("node_fingerprints" if proof else "statement_fingerprints", {})
        if proof and prior["records"][assignment.id]["result"]["data"]["verdict"] != "passed":
            adverse.update(assignment.options["target_nodes"])
            continue
        eligible = {nid for nid in assignment.options["target_nodes"]
                    if nid in current_fingerprints and saved.get(nid) == current_fingerprints[nid]} - adverse
        if prior["validated_adverse_review"]:
            verdict = prior["records"][assignment.id]["result"]["data"]
            adverse.update(row["node"] for row in verdict["findings"] if row["node"] in eligible)
        if eligible:
            yield root, {**prior, "eligible_early_nodes": eligible}


def bound_proof_steps(checked, nid):
    return {row["step"]: (row["owner"], row["source_sha256"], row["start_offset"], row["end_offset"],
                          row["mapping"]["file"], row["mapping"]["declarations"], row["mapping"]["explanation"])
            for row in checked.get("proof_step_bindings", []) if row["node"] == nid}


def translated_item(value, nid, goals):
    statements = [row for row in value["translations"] if row["node"] == nid]
    rows = [row for row in value["local_translations"] if row["id"] in goals]
    local = index_by_id(rows)
    if len(statements) != 1 or local.keys() != goals or len(rows) != len(local):
        return None
    return {"statement": statements[0], "local_goals": local}


def downstream_nodes(inventory, roots, *, include_context=False):
    """Reach all direct and indirect consumers, including the roots themselves."""
    affected = set(roots)
    if not affected:
        return affected
    fields = ("statement_dependencies", "proof_dependencies")
    if include_context:
        fields += ("context_dependencies",)
    children = {}
    for node in inventory["nodes"]:
        for key in fields:
            for parent in node[key]:
                children.setdefault(parent, set()).add(node["id"])
    return reachable(affected, lambda key: children.get(key, ()))


def repair_review_nodes(inventory, repairs):
    """Keep a repaired result and all potential source consumers in fresh review."""
    roots = {nid for row in repairs for nid in [row["node"], *row["affected_nodes"]]}
    return downstream_nodes(inventory, roots, include_context=True)


def repair_changes(before_inventory, after_inventory, before, after, previous, current):
    """Keep adverse/unknown repair evidence fresh. Compare both removed and new scopes."""
    def bindings(records, checked):
        nodes = checked.get("review_inputs", {}).get("nodes", {})
        return {row["id"]: (row, nodes.get(row["node"], {}).get("repairs", {}).get(row["id"]))
                for row in records}

    left, right = bindings(before, previous), bindings(after, current)
    changed = {rid for rid in left.keys() | right.keys()
               if rid not in left or rid not in right or left[rid] != right[rid] or not left[rid][1]}
    before_rows = [left[rid][0] for rid in changed if rid in left]
    after_rows = [right[rid][0] for rid in changed if rid in right]
    affected = repair_review_nodes(before_inventory, before_rows) | repair_review_nodes(after_inventory, after_rows)
    # Earlier original-proof rows are safe candidates only for additions of routine
    # evidence. Removing/changing a previous repair, or proposing a stronger one,
    # reopens the source judgment as well as the proof-route judgment.
    source_affected = repair_review_nodes(before_inventory, before_rows) | repair_review_nodes(
        after_inventory, [row for row in after_rows if row["id"] in left or not right[row["id"]][1]
                          or row["kind"] != "routine_completion"])
    return affected, source_affected


def previous_written_rows(node, review):
    nid = node["id"]
    required = written_proof_requirements([node])
    rows = [row for row in review["checks"] if (row["item"], row["aspect"]) in required]
    if (not node["proof_steps"] or not required or {(row["item"], row["aspect"]) for row in rows} != required
            or any(row["decision"] not in {"consistent", "valid"} for row in rows)
            or not any(row["aspect"] == "original_proof" and row["decision"] == "valid" for row in rows)
            or any(row["node"] == nid for row in review["findings"])
            or not any(row["node"] == nid and row["original_proof"] == "valid" for row in review["proof_assessments"])):
        return []
    return rows


def rework_review_scope(rework, role, statement_part=None):
    """Force the affected lane. All current source and compiler bindings still have to match."""
    forced, unscoped = set(), []
    for event in rework:
        review = event.get("review") or {}
        if role == "proof_review" and review.get("proof_impact"):
            impact = review["proof_impact"]
            # Independently checked downstream jobs remain conditional on
            # re-integration. A direct objection always wins.
            held = set(impact.get("held_nodes", ())) if impact.get("complete") else set()
            forced.update(set(impact["nodes"]) - held)
            forced.update(impact.get("roots", ()))
            continue
        if by_category := review.get("mathematical_rework_nodes_by_category"):
            excluded = {"proof"} if role in {"statement_review", "backtranslation"} else set()
            if role == "proof_review" or (role == "statement_review" and statement_part == "direct"):
                excluded.add("backtranslation")
            for category, nodes in by_category.items():
                if category not in excluded:
                    forced.update(nodes)
        elif nodes := review.get("mathematical_rework_nodes"):
            forced.update(nodes)
        elif role == "proof_review" and review.get("prior_proof_conflicts"):
            # Only the affected earlier window failed integration. Current
            # source, compiled bindings, proof steps, diagnostics, repairs
            # and reviewer independence must still be checked for every row.
            forced.update(review["prior_proof_conflicts"])
        else:
            unscoped.append(event.get("target", ""))
    return forced, unscoped


def plan(task, context):
    challenged = (context.config.get("review_request") or {}).get("node")
    if task.role not in ROLES or not task.options.get("target_nodes"):
        return None
    from ..components.revision import reuse_sources
    from ..project import ROOT
    from .files import file_binding
    from .source import source_context_changed
    targets = list(task.options["target_nodes"])
    check_key = "proof_checks" if task.role == "proof_review" else "interface_checks"
    current = data(context.inputs, check_key)
    inventory = data(context.inputs, "inventory") if "inventory" in context.inputs else None
    repairs = data(context.inputs, "proofs")["repairs"] if task.role == "proof_review" else []
    written = {}
    forbidden = set().union(*(sessions(row["result"]) for row in context.inputs.values()))
    forbidden.add(current.get("producer_session"))
    from .bindings import POLICY_FILES
    required_files = POLICY_FILES
    selected, partial_statements = {}, {}
    found_local, local = local_review_epoch(task, context, check_key)
    candidates = ([local] if local else []) if found_local else chain(
        early_review_epochs(task, context, set(targets)), reuse_sources(context.run))
    for root, prior in candidates:
        if prior.get("policy") != POLICY or any(prior["binding"]["controller"]["files"].get(name) != file_binding(ROOT / name)["sha256"]
                                                for name in required_files):
            continue
        old_nodes = index_by_id(prior["inventory"]["nodes"])
        nodes = index_by_id(inventory["nodes"]) if inventory else {}
        eligible = prior.get("eligible_early_nodes", targets)
        boundary = prior.get("local_review_finished_event")
        rework = [event for event in context.config.get("rework", [])
                  if boundary is None or event.get("event") is None or event["event"] > boundary]
        forced, unscoped_targets = rework_review_scope(rework, task.role, task.options.get("statement_review_part"))
        changed = set()
        if inventory:
            if not prior.get("source") or source_context_changed(root / prior["source"], prior["inventory"], context.run / "inputs/manuscript", inventory, prior["request"].get("pdf"), context.config["pdf"]):
                continue
            changes = impact(prior["inventory"], inventory)
            changed = {row["node"] for row in changes["statement"] + (changes["proof"] if task.role == "proof_review" else [])}
        for key, saved in reversed(list(prior["records"].items())):
            spec, result = saved["spec"], saved["result"]
            adverse = saved["attempt"] == prior.get("validated_adverse_review")
            if spec.get("role") != task.role or not (result["outcome"] == "complete" or adverse):
                continue
            sid = result.get("session_id") or (result.get("origin") or {}).get("session_id")
            if not sid or sid in forbidden:
                continue
            old = result["data"]
            if task.role != "backtranslation" and not (adverse or old.get("verdict") in {"passed", "completed_with_findings"}):
                continue
            alias = spec.get("options", {}).get("input_aliases", {}).get(check_key, check_key)
            if alias not in prior["records"]:
                continue
            checked = prior["records"][alias]
            previous = checked["result"]["data"]
            preferred_part = task.options.get("statement_review_part")
            early_part = spec["options"].get("statement_review_part") if prior.get("section_clearance") else None
            combine_parts = task.role == "statement_review" and not preferred_part and early_part in {"direct", "round_trip"}
            fresh_repairs, source_repairs = set(), set()
            if task.role == "proof_review":
                author = checked.get("spec", {}).get("options", {}).get("project_job")
                if author in prior["records"]:
                    old_repairs = data(prior["records"], author)["repairs"]
                elif any(row["id"].startswith("repair:") for row in previous.get("checked_certificates", [])):
                    continue  # The old repair's exact scope is unavailable.
                else:
                    old_repairs = []
                fresh_repairs, source_repairs = repair_changes(prior["inventory"], inventory, old_repairs, repairs, previous, current)
            for nid in targets:
                # A sibling in the same section does not inherit the challenge.
                if nid == challenged or nid not in eligible:
                    continue
                original = next((row for row in result.get("reused_items", []) if row["node"] == nid and row.get("scope") != "written_checks"), None)
                item_sid = original["session_id"] if original else sid
                contributors = ({item_sid, *original.get("evidence_sessions", [])} if original else
                                {item_sid, *result.get("additional_sessions", [])})
                written_receipts = list(original.get("written_receipts", [])) if original else []
                for row in result.get("reused_items", []):
                    if row["node"] == nid and row.get("scope") == "written_checks":
                        contributors.update([row["session_id"], *row.get("evidence_sessions", [])])
                        written_receipts.extend(row.get("written_receipts", []))
                        if row.get("role") == "written_proof_review":
                            written_receipts.append({k: row[k] for k in ("record", "role", "attempt", "artifact_sha256", "session_id")})
                shared = shared_written_session(task, context, written_receipts) if written_receipts else set()
                if not item_sid or item_sid in forbidden or contributors & (forbidden - shared):
                    continue
                if (nid in selected or nid in changed or nid in forced
                        or nid not in current.get("node_bindings", {}) or nid not in previous.get("node_bindings", {})):
                    continue
                # A newer explicit mathematical finding must not be overridden
                # by an old passing opinion, even if code happened not to change.
                # A batch is named for its first member. Its job ID alone
                # identifies an affected node only without a recorded scope.
                batch_name = task.options.get("node")
                if any(not target or target == task.id or target.endswith(":" + nid)
                       or (batch_name and target.endswith(":" + batch_name)) for target in unscoped_targets):
                    continue
                if inventory:
                    if nid not in old_nodes or nid not in nodes:
                        continue
                    a, b = node_fingerprints(old_nodes[nid], prior["inventory"]), node_fingerprints(nodes[nid], inventory)
                    fields = ("statement", "proof") if task.role == "proof_review" else ("statement", "goal_sources")
                    if any(a[field] != b[field] for field in fields):
                        continue
                a, b = previous["node_bindings"][nid], current["node_bindings"][nid]
                if task.role == "statement_review" and task.options.get("statement_review_part") != "round_trip":
                    from .fidelity import interface_edges
                    if interface_edges(previous, nid) != interface_edges(current, nid):
                        continue
                fields = ("statement", "statement_code", "local_goals") + (("proof", "proof_code") if task.role == "proof_review" else ())
                if any(a[field] != b[field] for field in fields):
                    continue
                reading = None
                if not review_inputs_match(previous, current, nid, task.role):
                    # Only a dedicated same-edition reading can survive completion
                    # of open premises. The direct reviewer owns context availability.
                    if (task.role != "statement_review" or preferred_part != "round_trip"
                            or spec["options"].get("statement_review_part") != preferred_part
                            or adverse or root != context.run or boundary is None or not inventory
                            or prior.get("section_clearance") or prior["inventory"] != inventory):
                        continue
                    from .translation_carry import reading_only
                    reading = reading_only(previous, current, nid, old)
                    if not reading:
                        continue
                if task.role == "proof_review":
                    from ..components.final_dependency_review import diagnostics
                    source_steps = {row["id"] for row in nodes[nid]["proof_steps"]}
                    steps = {nid + "/" + step for step in source_steps}
                    earlier_steps = bound_proof_steps(previous, nid)
                    if (earlier_steps.keys() != source_steps or earlier_steps != bound_proof_steps(current, nid)
                            or diagnostics(previous, nid, steps) != diagnostics(current, nid, steps)):
                        continue
                evidence = {"node": nid, "role": task.role, "record": key, "attempt": saved["attempt"],
                            "session_id": item_sid, "evidence_sessions": sorted(contributors),
                            "artifact_sha256": saved["manifest"]["sha256"], "current_binding": digest(b),
                            "synthetic": result.get("synthetic", False)}
                if reading:
                    evidence["round_trip_only"] = reading
                if clearance := prior.get("section_clearance"):
                    evidence["early_source_clearance"] = {**clearance["receipt"],
                                                         "section": clearance["section"],
                                                         "node_sha256": clearance["node_fingerprints" if task.role == "proof_review" else "statement_fingerprints"][nid]}
                if written_receipts:
                    evidence["written_receipts"] = list({digest(row): row for row in written_receipts}.values())
                if nid in fresh_repairs:
                    # A full review remains necessary for the actual Lean route and repair.
                    # Only preserve a known-clear original proof on a matched compiler slice.
                    inputs = current.get("review_inputs", {}).get("nodes", {}).get(nid, {})
                    if (nid not in source_repairs and context.config.get("supports_written_carry", False) and root == context.run
                            and inputs.get("status") == "proved" and inputs.get("proof") and inputs.get("context")
                            and previous.get("review_inputs")
                            and not any(row["outcome"] == "refuted" for row in current["checked_certificates"]
                                        if row["id"] in b["local_goals"] or row["id"] == "node:" + nid)
                            and (rows := previous_written_rows(nodes[nid], old))):
                        written.setdefault(nid, {**evidence, "rows": rows})
                    continue
                if task.role == "backtranslation":
                    translations = [row for row in old["translations"] if row["node"] == nid]
                    goals = set(b["local_goals"])
                    local = [row for row in old["local_translations"] if row["id"] in goals]
                    if len(translations) != 1 or {row["id"] for row in local} != goals:
                        continue
                    payload = {"translations": translations, "local_translations": local}
                else:
                    scoped = proof_scope(context.inputs, [nid]) if task.role == "proof_review" else context.inputs
                    required = review_requirements(task.role, scoped, [nid],
                                                   statement_part=early_part if combine_parts else preferred_part)
                    checks = [row for row in old["checks"] if (row["item"], row["aspect"]) in required]
                    if {(row["item"], row["aspect"]) for row in checks} != required or not clear_review_item(old, nid, checks, task.role):
                        continue
                    if (nid, "round_trip") in required:
                        old_translation = spec["options"].get("input_aliases", {}).get("backtranslation", "backtranslation")
                        if old_translation not in prior["records"] or "backtranslation" not in context.inputs:
                            continue
                        current_translation = translated_item(data(context.inputs, "backtranslation"), nid, set(b["local_goals"]))
                        earlier_translation = translated_item(data(prior["records"], old_translation), nid, set(b["local_goals"]))
                        if not current_translation or earlier_translation != current_translation:
                            continue
                    payload = {"checks": checks, "proof_assessments": [row for row in old["proof_assessments"] if row["node"] == nid]}
                if task.role == "proof_review":
                    owned = {row["id"] for row in repairs if row["node"] == nid}
                    decisions = [row for row in old["repair_decisions"] if row["id"] in owned]
                    if ({row["id"] for row in decisions} != owned
                            or any(not row["resolved"] or not row["coverage_complete"] for row in decisions)):
                        continue
                    payload["repair_decisions"] = decisions
                entry = {**evidence, "payload": deepcopy(payload)}
                if combine_parts:
                    parts = partial_statements.setdefault(nid, {})
                    parts.setdefault(early_part, entry)
                    if len(parts) == 2:
                        direct, round_trip = parts["direct"], parts["round_trip"]
                        before = direct["payload"]["proof_assessments"]
                        after = round_trip["payload"]["proof_assessments"]
                        if before and after and before != after:
                            continue  # Conflicting additional judgments require fresh review.
                        source_keys = ("record", "attempt", "session_id", "artifact_sha256", "early_source_clearance")
                        selected[nid] = {**direct, "evidence_sessions": sorted(set(direct["evidence_sessions"] + round_trip["evidence_sessions"])),
                                         "section_statement_receipts": {key: {k: row[k] for k in source_keys} for key, row in parts.items()},
                                         "synthetic": direct["synthetic"] or round_trip["synthetic"],
                                         "payload": {"checks": direct["payload"]["checks"] + round_trip["payload"]["checks"],
                                                     "proof_assessments": before or after}}
                else:
                    selected[nid] = entry
        if len(selected) == len(targets):
            break
    if not selected and not written:
        return None
    return {"reused": list(selected.values()), "fresh": [nid for nid in targets if nid not in selected],
            "written": {nid: entry for nid, entry in written.items() if nid not in selected}}


def dispatch(task, context, reuse):
    fresh = reuse["fresh"]
    options = {**task.options, "target_nodes": fresh, "review_partition": True, "review_scope": "changed-items-only"}
    inputs = deepcopy(context.inputs)
    if task.role == "proof_review":
        inputs = proof_scope(inputs, fresh)
    if task.role == "backtranslation":
        value = inputs["interface_checks"]["result"]["data"]
        packet = value["lean_packet"]
        packet["nodes"] = {nid: row for nid, row in packet["nodes"].items() if nid in fresh}
        goals = {iid for nid in fresh for iid in value["node_bindings"][nid]["local_goals"]}
        packet["local_goals"] = {iid: row for iid, row in packet["local_goals"].items() if iid in goals}
    return replace(task, options=options), replace(context, inputs=inputs, written_history=reuse.get("written", {}))


def combine(task, result, reuse):
    payload = deepcopy(result.data) if result else ({"translations": [], "local_translations": []} if task.role == "backtranslation" else
        {"verdict": "passed", "checks": [], "matches": [], "findings": [], "proof_assessments": [], "repair_decisions": [],
         "reason": "Program rebind of independently reviewed, unchanged items; original identities retained."})
    identities = {"translations": lambda row: row["node"], "local_translations": lambda row: row["id"],
                  "checks": lambda row: (row["item"], row["aspect"]), "proof_assessments": lambda row: row["node"],
                  "repair_decisions": lambda row: row["id"]}
    for reused in reuse["reused"]:
        for field, values in reused["payload"].items():
            present = {identities[field](row): row for row in payload[field]}
            for row in values:
                key = identities[field](row)
                require(key not in present or present[key] == row, "Independent reused judgments disagree; a fresh review is required.")
                if key not in present:
                    payload[field].append(deepcopy(row)); present[key] = row
    metadata = [{k: v for k, v in row.items() if k != "payload"} for row in reuse["reused"]]
    synthetic = any(row["synthetic"] for row in metadata)
    if result is None:
        return Result(payload, synthetic=synthetic, reused_items=metadata,
                      origin={"kind": "inherited", "role": task.role, "session_id": metadata[0]["session_id"], "records": metadata})
    result.data = payload
    result.reused_items.extend(metadata)
    result.synthetic |= synthetic
    return result
