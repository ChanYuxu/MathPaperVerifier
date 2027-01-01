"""Apply independently proposed source-registry edits on their exact base."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import re

from ..core.contracts import ContractError, Result, digest, load_json, require, write_json, receipt_pointer
from ..core.files import inside, verify_tree, read_json_at
from ..core.pdf_anchors import requested_ranges, verified_request
from ..core.policy import data, payload_path, source_span, unique
from ..core.review_reuse import sessions
from ..core.schemas import SCHEMAS, validate
from ..core.source import passage_identity, span_binding, tex_references
from ..core.source_locators import normalize
from ..core.store import Store
from .graph_review import FINDING_ORIGINS, OUTCOMES, finding_identity
from .inventory_delta import previous_inventory
from .source import InventoryChecks, derive_proof_edges, inventory_pdf_anchors


PENDING_EDITS = "registry-pending-edits.json"


def add_once(values, value):
    if value not in values:
        values.append(value)


def contains_passage(outer, inner, view):
    file, start, end = passage_identity(outer, view)
    child_file, child_start, child_end = passage_identity(inner, view)
    return file == child_file and start <= child_start <= child_end <= end


def checked_goal(node, finding, edit, view):
    goal = unique(node["required_checks"]).get(edit["id"])
    require(goal and goal["step"] == finding["step"], "The required check or its original inference changed.")
    require(span_binding(goal["source"], view) == span_binding(finding["source"], view),
            "A corrected check must retain the exact original passage.")
    return goal


def correct_check_claim(node, finding, edit, view):
    goal = checked_goal(node, finding, edit, view)
    require(goal["claim"] == edit["previous_claim"], "The required check's original claim changed.")
    goal["claim"] = edit["claim"]


def change_check_dependencies(node, original_node, finding, edit, view):
    goal = unique(node["required_checks"]).get(edit["id"])
    original = unique(original_node["required_checks"]).get(edit["id"])
    require(goal and original and goal["step"] == original["step"]
            and passage_identity(goal["source"], view) == passage_identity(original["source"], view),
            "The required check or its original inference changed.")
    site = finding["source"]
    if goal["step"] == finding["step"]:
        step = unique(original_node["proof_steps"]).get(goal["step"])
        require(contains_passage(goal["source"], site, view) or contains_passage(site, goal["source"], view)
                or step and contains_passage(step["source"], site, view),
                "A dependency edit must identify the registered passage or its exact consuming inference.")
    else:
        step = unique(original_node["proof_steps"]).get(finding["step"])
        require(goal["step"] is None and step and contains_passage(step["source"], site, view)
                and passage_identity(goal["source"], view) == passage_identity(site, view),
                "The related proof step must locate the exact existing statement check.")
    require(original["allowed_dependencies"] == edit["previous_dependencies"], "The original check dependencies changed.")
    if edit["operation"] == "remove_check_dependencies":
        requested = set(edit["remove"])
        require(requested and len(requested) == len(edit["remove"]) and requested <= set(edit["previous_dependencies"]),
                "Remove only distinct dependencies in the original local check.")
        goal["allowed_dependencies"] = [dependency for dependency in goal["allowed_dependencies"] if dependency not in requested]
        return
    additions = set(edit["add"])
    require(additions and len(additions) == len(edit["add"]) and not additions.intersection(original["allowed_dependencies"]),
            "Add only distinct mathematical dependencies absent on the reviewed base.")
    for dependency in edit["add"]:
        add_once(goal["allowed_dependencies"], dependency)


def overlaps_passage(left, right, view):
    first = span_binding(left, view)
    second = span_binding(right, view)
    return (first["file"] == second["file"] and first["start_offset"] < second["end_offset"]
            and second["start_offset"] < first["end_offset"])


def exact_consuming_step(node, original, finding, step_id, view):
    step = unique(node["proof_steps"]).get(step_id)
    reviewed = unique(original["proof_steps"]).get(step_id)
    require(step and reviewed and passage_identity(step["source"], view) == passage_identity(reviewed["source"], view)
            and (finding["step"] == step_id or contains_passage(finding["source"], step["source"], view)
                 or contains_passage(step["source"], finding["source"], view)),
            "The edit needs an unchanged consuming inference at the reviewed source passage.")
    return step, reviewed


def reported_consuming_step(node, finding, premise, view):
    steps = node["proof_steps"]
    if finding["step"] is not None:
        return unique(steps).get(finding["step"])
    # A source-only finding can identify the step by the exact use passage.
    # Overlapping candidates stay open for the author.
    consumed = [step for step in steps if premise in step["premises"]
                and overlaps_passage(finding["source"], step["source"], view)]
    return consumed[0] if len(consumed) == 1 else None


def append_premise_support(premise, support, view):
    target = passage_identity(support["source"], view)
    require(target != passage_identity(premise["source"], view), "The supporting passage is already the primary source.")
    registered = premise.get("supporting_sources", [])
    matches = [row for row in registered if passage_identity(row["source"], view) == target]
    require(not matches or all(row["role"] == support["role"] for row in matches),
            "Two proposals give this exact supporting passage different roles.")
    if matches:
        return premise
    return {**premise, "supporting_sources": [*registered, support]}


def reclassify_cross_reference(candidate, node, finding, edit, view, reviewed, occurrences):
    """Change one occurrence. Another occurrence can still use the old mathematical edge."""
    target, role = edit["resolved_node"], edit["role"]
    require(target != node["id"] and not edit["command"].startswith("cite") and edit["reason"].strip(),
            "A local or external citation needs separate review. Give the evidence for the role.")
    site = passage_identity(finding["source"], view)
    require(sum(1 for ref in occurrences if ref["command"] == edit["command"] and ref["target"] == edit["target"]
                and (ref["source"]["file"], ref["start_offset"], ref["end_offset"]) == site) == 1,
            "The finding needs one exact TeX reference occurrence.")
    targets = [n for n in candidate["nodes"] if n["tex_label"] == edit["target"]]
    require(len(targets) == 1 and targets[0]["id"] == target,
            "The source label does not identify one registered target.")
    label = r"\\label\s*\{\s*" + re.escape(edit["target"]) + r"\s*\}"
    statement = re.sub(r"(?<!\\)%[^\n]*", "", targets[0]["source"]["excerpt"])
    require(re.search(label, statement), "The exact TeX label needs a source-bound target.")
    matches = [
        (index, row) for index, row in enumerate(reviewed)
        if row["node"] == node["id"] and row["command"] == edit["command"] and row["target"] == edit["target"]
        and passage_identity(row["source"], view) == site
    ]
    require(len(matches) == 1, "The exact non-local reference occurrence changed.")
    index, reference = matches[0]
    unbound = reference["resolved_node"] is None and reference["role"] == "background"
    require(reference["role"] == edit["previous_role"] and reference["use"] is None
            and "local_step" not in reference and "local_premise" not in reference
            and (unbound or reference["resolved_node"] == target and role != reference["role"]),
            "The original role or target changed, or this is not a non-local reference correction.")
    if role != "background":
        add_once(node[role + "_dependencies"], target)
    proposed = {**reference, "role": role, "resolved_node": target, "reason": edit["reason"]}
    current = candidate["references"][index]
    # Independent reviewers may choose the same role for this exact occurrence
    # with different explanations. Keep both explanations on the edit receipts.
    if current != reference:
        require(current == {**proposed, "reason": current["reason"]}, "The reference was edited incompatibly.")
        return index, current
    return index, proposed


def bind_clause_check(node, reviewed, finding, edit, view):
    """Link an unchanged obligation without inferring equivalence from matching passages."""
    require(finding.get("scope") == "component" and finding.get("component") == edit["clause"]
            and finding.get("certificate") == edit["id"], "Name both the reviewed clause and existing certificate.")
    clause = unique(node["clauses"]).get(edit["clause"])
    previous = unique(reviewed["clauses"]).get(edit["clause"])
    goal = unique(node["required_checks"]).get(edit["id"])
    require(previous and previous["check"] is None and clause
            and clause["check"] in {None, edit["id"]} and {**clause, "check": None} == previous,
            "Only an unchanged clause with an empty binding can be linked automatically.")
    require(goal and goal["kind"] == "statement_clause" and goal["step"] == finding["step"]
            and goal == unique(reviewed["required_checks"]).get(goal["id"])
            and not any(c["id"] != clause["id"] and c["check"] == goal["id"] for c in node["clauses"]),
            "An exact, unshared existing statement check on the named inference is required.")
    require(passage_identity(clause["source"], view) == passage_identity(goal["source"], view)
            == passage_identity(finding["source"], view), "The clause, certificate and finding must bind the same passage.")
    if goal["step"] is not None:
        step, _ = exact_consuming_step(node, reviewed, finding, goal["step"], view)
        require(contains_passage(step["source"], goal["source"], view),
                "The certificate lies outside the named inference.")
    clause["check"] = goal["id"]
    return {"clause": clause["id"], "previous_check": None, "check": goal["id"]}


def require_premise_origin(premise, owner, consuming_step, earlier_steps):
    require(premise["kind"] in {"hypothesis", "definition", "earlier_result"},
            "An external premise needs a separately registered citation use.")
    require(owner not in premise["dependencies"], "A new premise cannot depend on its own source item's conclusion.")
    require(premise["step"] is None or premise["step"] in earlier_steps
            or premise["step"] == consuming_step and premise["kind"] == "hypothesis",
            f"Premise {premise['id']} names {premise['step']} as its origin and {consuming_step} as its use. "
            "For a definition or earlier result, premise.step must identify a strictly earlier "
            "introducing step, or be null for a fact available independently of these steps. "
            "Keep the consuming step in the outer edit.step. Check the original source for the origin.")


def premise_edit_diagnostics(inventory, findings):
    """Check proposed introduction sites against the same registry and rule used at the join."""
    nodes = unique(inventory["nodes"])
    diagnostics = []
    for finding in findings:
        owner = finding["node"]
        if owner not in nodes:
            continue
        steps = [row["id"] for row in nodes[owner]["proof_steps"]]
        for edit in finding.get("registry_edits", []):
            if edit["operation"] != "register_premise" or edit["step"] not in steps:
                continue
            earlier = steps[:steps.index(edit["step"])]
            premise = edit["premise"]
            try:
                require_premise_origin(premise, owner, edit["step"], earlier)
            except ContractError as error:
                diagnostics.append({"finding": finding["id"], "node": owner, "premise": premise["id"],
                                    "consuming_step": edit["step"], "submitted_origin": premise["step"],
                                    "earlier_steps": earlier, "reason": str(error)})
    return diagnostics


def suggested_inventory(current, findings, view, reviewed_nodes, reviewed_premises, reviewed_references=None):
    candidate = deepcopy(current)
    if reviewed_references is None:
        reviewed_references = current.get("references", [])
    occurrences = None
    nodes, premises = unique(candidate["nodes"]), unique(candidate["premises"])
    applied, pending = [], []
    for finding in findings:
        submitted = finding.get("registry_edits")
        owner = finding["node"]
        if not submitted or not finding.get("source") or finding.get("kind") != "inventory" or owner not in nodes:
            pending.append({"finding": finding["id"], "reason": "The source finding needs an author decision."})
            continue
        node = deepcopy(nodes[owner])
        reviewed_node = reviewed_nodes[owner]
        premise_updates = {}
        reference_updates = {}
        clause_binding = None
        try:
            definition = SCHEMAS["graph_review"]["properties"]["findings"]["items"]["properties"]["registry_edits"]
            validate(submitted, definition)
            edits = deepcopy(submitted)
            corrections = normalize(edits, view)
            source_span(finding["source"], view)
            for edit in edits:
                if edit["operation"] == "add_dependency":
                    require(edit["target"] in nodes and edit["target"] != owner, "Invalid source dependency target.")
                    field = edit["role"] + "_dependencies"
                    require(edit["target"] in node[field] or edit["target"] not in reviewed_node[field],
                            "The proposed addition conflicts with a removal from this dependency list.")
                    add_once(node[field], edit["target"])
                elif edit["operation"] == "remove_dependency":
                    target, role = edit["target"], edit["role"]
                    field = role + "_dependencies"
                    require(target in reviewed_node[field], "The dependency is absent from the reviewed source graph.")
                    if target in node[field]:
                        node[field].remove(target)
                elif edit["operation"] == "attach_premise":
                    step, _ = exact_consuming_step(node, reviewed_node, finding, edit["step"], view)
                    premise = premise_updates.get(edit["premise"], premises.get(edit["premise"]))
                    require(premise and premise["node"] == owner
                            and premise["step"] != step["id"], "The premise has no valid binding to the existing consuming step.")
                    add_once(step["premises"], premise["id"])
                elif edit["operation"] == "register_premise":
                    steps = unique(node["proof_steps"])
                    step = steps.get(edit["step"])
                    premise = edit["premise"]
                    require(step and step["id"] == finding["step"] and premise["node"] == owner
                            and overlaps_passage(step["source"], finding["source"], view),
                            "A new premise needs its exact original consuming inference and source owner.")
                    earlier = list(steps)[:list(steps).index(step["id"])]
                    require_premise_origin(premise, owner, step["id"], earlier)
                    existing = premise_updates.get(premise["id"], premises.get(premise["id"]))
                    require(existing is None or existing == premise, "The premise ID already denotes a different contextual fact.")
                    premise_updates[premise["id"]] = premise
                    add_once(step["premises"], premise["id"])
                elif edit["operation"] == "detach_premise":
                    step, reviewed_step = exact_consuming_step(node, reviewed_node, finding, edit["step"], view)
                    premise = premises.get(edit["premise"])
                    require(premise and premise["node"] == owner and premise["id"] in reviewed_step["premises"],
                            "The reported premise occurrence has changed.")
                    require(overlaps_passage(finding["source"], step["source"], view),
                            "A detached premise must be located at its actual consuming inference.")
                    if premise["id"] in step["premises"]:
                        step["premises"].remove(premise["id"])
                        if "input_uses" in step:
                            step["input_uses"] = [u for u in step["input_uses"] if u["premise"] != premise["id"]]
                elif edit["operation"] in {"rebind_premise", "add_premise_support"}:
                    original = premises.get(edit["premise"])
                    premise = premise_updates.get(edit["premise"], original)
                    step = reported_consuming_step(node, finding, edit["premise"], view)
                    require(step and original and premise and premise["node"] == owner and premise["id"] in step["premises"],
                            "The edited premise must belong to a uniquely located consuming inference.")
                    if edit["operation"] == "add_premise_support":
                        previous = reviewed_premises[edit["premise"]]["source"]
                        support = edit["support"]["source"]
                        require(passage_identity(edit["previous_source"], view) == passage_identity(previous, view)
                                and (passage_identity(premise["source"], view) == passage_identity(previous, view)
                                     or contains_passage(premise["source"], previous, view)
                                     and contains_passage(premise["source"], support, view)),
                                "The premise was rebound to a different passage before this supporting edit.")
                        premise_updates[premise["id"]] = append_premise_support(premise, edit["support"], view)
                    else:
                        require(passage_identity(edit["previous_source"], view) == passage_identity(original["source"], view),
                                "The registered premise source changed before the proposed edit.")
                        source_span(edit["source"], view)
                        updated = (edit["source"], edit["claim"])
                        require((premise["source"], premise["claim"]) in ((original["source"], original["claim"]), updated),
                                "A finding supplied conflicting current contexts for one premise.")
                        premise_updates[premise["id"]] = {**premise, "source": edit["source"], "claim": edit["claim"]}
                elif edit["operation"] == "correct_check_claim":
                    correct_check_claim(node, finding, edit, view)
                elif edit["operation"] in {"extend_check_dependencies", "remove_check_dependencies"}:
                    change_check_dependencies(node, reviewed_node, finding, edit, view)
                elif edit["operation"] == "reclassify_cross_reference":
                    if occurrences is None:
                        occurrences = tex_references(view)
                    index, reference = reclassify_cross_reference(candidate, node, finding, edit, view,
                                                                 reviewed_references, occurrences)
                    require(reference_updates.get(index, reference) == reference,
                            "A finding supplied conflicting roles for one reference occurrence.")
                    reference_updates[index] = reference
                elif edit["operation"] == "bind_clause_check":
                    require(len(edits) == 1, "A pointer-only correction needs its own finding.")
                    clause_binding = bind_clause_check(node, reviewed_node, finding, edit, view)
                elif edit["operation"] == "register_check":
                    if edit["step"] != finding["step"]:
                        # A component finding may also point to the proof step that uses it.
                        clause = unique(node.get("clauses", [])).get(finding.get("component"))
                        step = unique(node["proof_steps"]).get(finding["step"])
                        require(edit["step"] is None and edit["kind"] == "statement_clause"
                                and finding.get("scope") == "component" and clause and step
                                and contains_passage(clause["source"], finding["source"], view)
                                and contains_passage(step["source"], finding["source"], view),
                                "The new local check targets a different original inference.")
                    goal = {key: value for key, value in edit.items() if key != "operation"}
                    goal["source"] = finding["source"]
                    existing = unique(node["required_checks"]).get(goal["id"])
                    require(existing is None or existing == goal, "A different local obligation already has this ID.")
                    if existing is None:
                        node["required_checks"].append(goal)
            if finding.get("scope") == "component":
                # A statement clause can be proved at a named inference. The
                # component link and the step locator are independent obligations.
                clause_goals = [edit["id"] for edit in edits if edit["operation"] == "register_check"
                                and edit["kind"] == "statement_clause" and
                                (edit["step"] is None or finding.get("component"))]
                if clause_goals:
                    clause = unique(node["clauses"]).get(finding.get("component"))
                    require(clause and len(clause_goals) == 1 and contains_passage(clause["source"], finding["source"], view),
                            "A component finding needs one identified clause and one source-bound statement check.")
                    goal = unique(node["required_checks"])[clause_goals[0]]
                    if goal["step"] is not None:
                        step = unique(node["proof_steps"]).get(goal["step"])
                        require(step and step["id"] == finding["step"]
                                and passage_identity(goal["source"], view) == passage_identity(clause["source"], view)
                                and contains_passage(step["source"], clause["source"], view),
                                "A step-bound clause needs the exact clause passage inside its named inference.")
                    original = unique(reviewed_node["clauses"])[clause["id"]]["check"]
                    # An explicitly reviewed split of a shared check keeps that
                    # check as an obligation and adds dedicated component links.
                    shared = original and sum(c["check"] == original for c in reviewed_node["clauses"]) > 1
                    split = shared and passage_identity(clause["source"], view) == passage_identity(goal["source"], view)
                    # Keep an old proof check elsewhere when giving the
                    # clause its own exact, stand-alone statement check.
                    old_goal = unique(reviewed_node["required_checks"]).get(original)
                    promote = (old_goal and old_goal["kind"] == "proof_step" and goal["step"] is None
                               and passage_identity(clause["source"], view) == passage_identity(goal["source"], view)
                               and passage_identity(old_goal["source"], view) != passage_identity(goal["source"], view))
                    require((original in {None, goal["id"]} or split or promote) and clause["check"] in {original, goal["id"]}
                            and not any(c["id"] != clause["id"] and c["check"] == goal["id"] for c in node["clauses"]),
                            "An existing dedicated clause binding needs an explicit author decision.")
                    clause_binding = {"clause": clause["id"], "previous_check": original, "check": clause_goals[0]}
                    clause["check"] = clause_goals[0]
        except ContractError as error:
            pending.append({"finding": finding["id"], "reason": str(error)})
            continue
        nodes[owner] = node
        premises.update(premise_updates)
        for index, reference in reference_updates.items():
            candidate["references"][index] = reference
        receipt = {"finding": finding["id"], "node": owner, "edits": submitted}
        if clause_binding:
            receipt["clause_binding"] = clause_binding
        if corrections:
            receipt["locator_corrections"] = corrections
        applied.append(receipt)
        premise_steps = {edit["step"] for edit in edits if edit["operation"] in {"attach_premise", "detach_premise"}}
        if finding["step"] is not None and premise_steps - {finding["step"]} and not any(
                edit.get("step") == finding["step"] for edit in edits):
            pending.append({"finding": finding["id"], "reason": "The located edit addresses another inference. "
                            "The named inference still needs its own contextual disposition."})
    candidate["nodes"] = list(nodes.values())
    candidate["premises"] = list(premises.values())
    return candidate, applied, pending


def validate_edited_dependencies(candidate, applied, originals, check):
    # Check interacting edits together. A companion finding can detach a precise
    # source fact or add an edge required by a local obligation.
    nodes, premises = unique(candidate["nodes"]), unique(candidate["premises"])
    for owner in {row["node"] for row in applied}:
        node = nodes[owner]
        removed = set(originals[owner]["proof_dependencies"]) - set(node["proof_dependencies"])
        consumed = [premises[pid] for step in node["proof_steps"] for pid in step["premises"]]
        required = {dep for premise in consumed if premise["kind"] in {"definition", "earlier_result"}
                    for dep in premise["dependencies"]}
        require(not removed.intersection(required),
                "An original inference still consumes the proposed removed proof dependency.")
    derive_proof_edges(candidate)
    for receipt in applied:
        node = nodes[receipt["node"]]
        registered = set(node["statement_dependencies"] + node["proof_dependencies"])
        for edit in receipt["edits"]:
            if edit["operation"] == "extend_check_dependencies":
                require(set(edit["add"]) <= registered,
                        "The local check still lacks a registered mathematical dependency in the assembled edits.")
    check(candidate)


def conflicting_findings(findings, view):
    """Detect contradictory writes to the same registered fact before editing it."""
    effects = {}
    for finding in findings:
        if not finding.get("registry_edits") or not finding.get("source") or finding.get("kind") != "inventory":
            continue
        submitted = deepcopy(finding["registry_edits"])
        try:
            validate(submitted, SCHEMAS["graph_review"]["properties"]["findings"]["items"]["properties"]["registry_edits"])
            normalize(submitted, view)
            site = passage_identity(finding["source"], view)
        except ContractError:
            continue
        def record(field, effect):
            effects.setdefault((finding["node"], field), {}).setdefault(effect, set()).add(finding["id"])

        for edit in submitted:
            operation = edit["operation"]
            if operation == "register_check":
                field = ("check", edit["id"])
                effect = digest({**edit, "allowed_dependencies": sorted(edit["allowed_dependencies"]), "site": site})
                if (finding.get("scope") == "component" and finding.get("component")
                        and edit["kind"] == "statement_clause"):
                    record(("clause check", finding["component"]), edit["id"])
            elif operation == "bind_clause_check":
                field = ("clause check", edit["clause"])
                effect = edit["id"]
                record(("certificate owner", edit["id"]), edit["clause"])
            elif operation == "reclassify_cross_reference":
                field = ("reference", edit["command"], edit["target"], *site)
                effect = (edit["previous_role"], edit["role"], edit["resolved_node"])
                if edit["role"] != "background":
                    record(("edge", edit["role"], edit["resolved_node"]), "add_dependency")
            elif operation == "register_premise":
                field = ("premise", edit["premise"]["id"])
                effect = digest(edit["premise"])
                record(("premise use", edit["step"], edit["premise"]["id"]), "attach_premise")
            elif operation in {"extend_check_dependencies", "remove_check_dependencies"}:
                for dependency in edit.get("add", edit.get("remove")):
                    record(("check dependency", edit["id"], dependency), operation)
                continue
            elif operation in {"add_dependency", "remove_dependency"}:
                field = ("edge", edit["role"], edit["target"])
                effect = operation
            elif operation in {"attach_premise", "detach_premise"}:
                field = ("premise use", edit["step"], edit["premise"])
                effect = operation
            elif operation == "rebind_premise":
                field = ("premise source", edit["premise"])
                try:
                    location = passage_identity(edit["source"], view)
                    effect = digest([location, edit["claim"]])
                except ContractError:
                    continue
                record(("primary or supporting passage", edit["premise"], *location), "primary")
            elif operation == "add_premise_support":
                try:
                    location = passage_identity(edit["support"]["source"], view)
                except ContractError:
                    continue
                # Never let the order of graph readers choose which role
                # wins when they cite the identical passage in one premise.
                field = ("primary or supporting passage", edit["premise"], *location)
                effect = ("support", edit["support"]["role"])
            elif operation == "correct_check_claim":
                field = ("check claim", edit["id"])
                effect = edit["claim"]
            else:
                continue
            record(field, effect)
    conflicts = {}
    for (_, field), alternatives in effects.items():
        if len(alternatives) > 1:
            related = sorted(set().union(*alternatives.values()))
            for finding in related:
                conflicts.setdefault(finding, []).append({"record": list(field), "findings": related})
    return conflicts


def compatible_suggestions(original, findings, view, check):
    """Keep independently compatible edits, attaching a reason to any conflict."""
    original_nodes = unique(original["nodes"])
    original_premises = unique(original["premises"])
    conflicts = conflicting_findings(findings, view)

    def reconcile(current, rows):
        candidate, applied, pending = suggested_inventory(current, rows, view, original_nodes, original_premises,
                                                        original.get("references", []))
        if not applied:
            return current, applied, pending
        try:
            validate_edited_dependencies(candidate, applied, original_nodes, check)
        except ContractError as error:
            if len(rows) == 1:
                return current, [], [{"finding": rows[0]["id"], "reason": str(error)}]
            owners = list(dict.fromkeys(row["node"] for row in rows))
            if len(owners) > 1:
                half = set(owners[:len(owners) // 2])
                left = [row for row in rows if row["node"] in half]
                right = [row for row in rows if row["node"] not in half]
            else:
                midpoint = len(rows) // 2
                left, right = rows[:midpoint], rows[midpoint:]
            first, accepted, open_first = reconcile(current, left)
            revised, remaining, open_second = reconcile(first, right)
            return revised, accepted + remaining, open_first + open_second
        return candidate, applied, pending

    candidate, applied, pending = reconcile(original, [row for row in findings if row["id"] not in conflicts])
    pending.extend({"finding": iid, "reason": "Independent proposals disagree about the same bound record.",
                    "conflicts": rows} for iid, rows in sorted(conflicts.items()))
    return candidate, applied, pending


def locator_rebind(node, finding, view):
    """Narrow only to an already registered exact proof passage."""
    parts, target = finding["pdf_locator_parts"], finding["source"]
    proof = node["proof_source"]
    if parts != ["proof"] or not proof or passage_identity(proof, view) == passage_identity(target, view):
        return None
    if not contains_passage(proof, target, view):
        return None
    require(any(row["role"] == "proof" and passage_identity(row["span"], view) == passage_identity(target, view)
                for row in node.get("sources", [])),
            "The proposed exact PDF boundary needs a registered primary proof passage.")
    spans = [step["source"] for step in node.get("proof_steps", [])]
    spans.extend(row["source"] for row in node.get("required_checks", []) if row["step"] is not None)
    require(all(contains_passage(target, span, view) for span in spans),
            "The requested boundary would omit a registered proof step or local check.")
    return target


def apply_locator_findings(base, findings, view, inputs, check, initial):
    """Verify the requested span and record an actual correction before closing a finding."""
    nodes = unique(base["nodes"])
    edits, proposals, applied, pending = [], {}, [], []
    for finding in findings:
        parts = finding["pdf_locator_parts"]
        owner = finding["node"]
        try:
            node = nodes.get(owner)
            require(node and finding["kind"] == "inventory" and finding.get("scope") == "source"
                    and not finding.get("registry_edits") and not finding.get("step") and not finding.get("component")
                    and not finding.get("certificate") and finding.get("source"),
                    "A locator-only finding needs a separate, exact source record.")
            require(set(parts) <= {"statement", "proof"} and len(set(parts)) == len(parts),
                    "Select distinct statement or proof locators.")
            require("pdf_locator_ranges" not in finding or requested_ranges(finding),
                    "Specify one ordered physical PDF range for each requested part.")
            require(any(span and (contains_passage(finding["source"], span, view)
                                  or contains_passage(span, finding["source"], view))
                        for span in (node["source"], node["proof_source"])),
                    "The locator finding does not identify the exact registered statement or proof source.")
            if requested_ranges(finding):
                fields = {"statement": "source", "proof": "proof_source"}
                require(all(node[fields[part]] and passage_identity(node[fields[part]], view)
                            == passage_identity(finding["source"], view) for part in parts),
                        "Register a separate source-boundary review before changing the mathematical passage for a PDF range.")
                target = None
            else:
                target = locator_rebind(node, finding, view)
        except ContractError as error:
            pending.append({"finding": finding["id"], "reason": str(error)})
            continue
        edits.append((finding, target))
        if target:
            proposals.setdefault(owner, {})[passage_identity(target, view)] = target

    original_proofs = {}
    for owner, choices in proposals.items():
        if len(choices) == 1:
            node = nodes[owner]
            original_proofs[owner] = (node["proof_source"], node["proof_pdf_location"])
            node["proof_source"] = next(iter(choices.values()))
    pdf = inventory_pdf_anchors(base, inputs, update=True) if original_proofs else initial
    rejected = {owner for owner in original_proofs if pdf["bindings"].get(owner, {}).get("proof", {}).get("status") != "verified"}
    rejected.update(finding["node"] for finding, target in edits if target and finding["node"] in original_proofs
                    and requested_ranges(finding) and not verified_request(finding, pdf["bindings"], view))
    if original_proofs.keys() - rejected:
        try:
            check(base)
        except ContractError:
            rejected.update(original_proofs)
    for owner in rejected:
        nodes[owner]["proof_source"], nodes[owner]["proof_pdf_location"] = original_proofs[owner]
    if rejected:
        pdf = inventory_pdf_anchors(base, inputs, update=True)
    corrected = {(row["node"], row["part"]) for row in initial["corrections"] + pdf["corrections"]}
    for finding, target in edits:
        owner, parts = finding["node"], finding["pdf_locator_parts"]
        bindings = pdf["bindings"].get(owner, {})
        try:
            require(not target or len(proposals[owner]) == 1, "Independent reviewers propose different exact proof boundaries.")
            require(not target or owner not in rejected, "The requested proof boundaries could not be verified in the frozen PDF.")
            require(all(bindings.get(part, {}).get("status") == "verified" for part in parts),
                    "The frozen PDF anchors do not yet resolve every requested locator.")
            fields = {"statement": "pdf_location", "proof": "proof_pdf_location"}
            boxes = []
            for part in parts:
                location = nodes[owner][fields[part]]
                same_span = bindings[part]["source"] == span_binding(finding["source"], view)
                if same_span and location and location["box"] is not None:
                    boxes.append(part)
            requested = requested_ranges(finding)
            verified = requested and verified_request(finding, pdf["bindings"], view)
            require(not requested or verified, "The requested range differs from the verified frozen PDF boundaries.")
            changed = target or boxes or any((owner, part) in corrected for part in parts)
            require(changed or verified,
                    "The requested PDF location was not changed. Resolve the exact boundary or ambiguity locally.")
        except ContractError as error:
            pending.append({"finding": finding["id"], "reason": str(error)})
            continue
        for part in boxes:
            field = fields[part]
            previous = nodes[owner][field]
            current = {**previous, "box": None}
            nodes[owner][field] = current
            corrected.add((owner, part))
            pdf["corrections"].append({"node": owner, "part": part, "previous": previous, "current": current})
        applied.append({"finding": finding["id"], "node": owner, "edits": [],
                        **({"disposition": "already_verified"} if not changed else {}),
                        "pdf_locators": {part: bindings[part] for part in parts}})
    corrections = initial["corrections"] + (pdf["corrections"] if pdf is not initial else [])
    return applied, pending, corrections


def plan_registry_revision(original, findings, view, inputs, check):
    """Assemble reviewed operations and derive navigation independently of mathematics."""
    base = deepcopy(original)
    pdf = inventory_pdf_anchors(base, inputs, update=True)
    ordinary = [finding for finding in findings if not finding.get("pdf_locator_parts")]
    locators = [finding for finding in findings if finding.get("pdf_locator_parts")]
    applied, pending, corrections = apply_locator_findings(base, locators, view, inputs, check, pdf)
    candidate, edits, unresolved = compatible_suggestions(base, ordinary, view, check)
    if not edits and corrections:
        check(candidate)
    return candidate, applied + edits, pending + unresolved, corrections


def repair_chain(task_id, context):
    """Follow only consecutive self-returns of this source assignment.

    Each author can see these failed proposals. Keep the original graph
    objection and its guards, without opening unrelated revisions.
    """
    returns = []
    for row in reversed(context.config.get("rework", [])):
        if row.get("target") != task_id:
            continue
        review = row.get("review") or {}
        if review.get("task") != task_id:
            return review, returns
        returns.append(review)
    return {}, returns


def returned_authors(task_id, context, returns):
    """Bind the authors of exposed, hash-verified repair drafts before dispatch."""
    if not returns:
        return set()
    intake = context.inputs["intake"]
    snapshot = receipt_pointer(intake)
    authors = set()
    store = Store(context.run)
    for review in returns:
        artifact = Path(review["artifact"])
        saved = store.revision_submission(artifact.name, task_id)
        require(saved and Path(saved["artifact"]) == artifact and
                saved["manifest"]["sha256"] == review["manifest_sha256"],
                "Source self-return is not the archived revision of this assignment.")
        verify_tree(artifact, saved["manifest"])
        require(read_json_at(artifact, "controller-context.json")["inputs"]["intake"] == snapshot
                and read_json_at(artifact, "component-result.json") == saved["result"],
                "The returned author changed source editions or did not supply the archived result.")
        authors.update(sessions(saved["result"]))
    return authors


def edit_lineage(findings, applied, pending, contributors):
    """Keep possible editors separate from people who only raised a question.

    A patch may enter later via apply_findings, a premise correction or
    reconciliation. Track those authors before a worker sees the offer.
    This never labels the proposed edits as adopted.
    """
    automatic = {session for row in applied if row.get("disposition") != "already_verified"
                 for session in contributors[row["finding"]]}
    offered = {r["id"] for r in findings if r.get("registry_edits")}
    suggested = {session for row in pending if row["finding"] in offered
                 for session in contributors[row["finding"]]}
    return sorted(automatic), sorted(suggested - automatic)


def checked_revision(task_id, context, base):
    review, _ = repair_chain(task_id, context)
    if review.get("task") != "graph_review":
        return None
    previous = next((row for row in reversed(Store(context.run).attempts(only="graph_review"))
                     if row["artifact"] and context.run / row["artifact"] == Path(review["artifact"])), None)
    if not previous or previous["state"] != "needs_revision":
        return None
    manifest = json.loads(previous["artifact_manifest"])
    require(manifest["sha256"] == review["manifest_sha256"], "The registry edit review evidence changed.")
    root = inside(context.run, previous["artifact"])
    verify_tree(root, manifest)
    review_result = load_json(root / "component-result.json")
    require(review_result == previous["result"], "The registry edit review differs from its committed result.")
    findings = review_result["data"].get("findings", [])
    if not findings:
        return None
    graph_inputs = load_json(root / "controller-context.json")["inputs"]
    if not base or graph_inputs["inventory"]["attempt"] != base["attempt"]:
        return None
    view = payload_path(context.inputs, "intake", data(context.inputs, "intake")["view"])
    def check(candidate):
        possible = {**context.inputs, "inventory": {"result": {"data": candidate}}}
        InventoryChecks().execute(None, replace(context, inputs=possible))

    # Retain the full sealed review for continuity. Never ask the author to
    # resubmit an unchanged, already adjudicated site in an unrelated batch.
    deferred = set()
    if "revision-decision.json" in manifest["files"]:
        decision = load_json(root / "revision-decision.json")
        deferred = set(decision.get("deferred_registry", []))
        if deferred:
            require(decision["attempt"] == previous["id"] and decision["trigger"] == "split_revision"
                    and deferred < {digest(f) for f in findings if f["kind"] == "inventory"},
                    "Unbound deferred registry assignment.")
    active = [f for f in findings if digest(f) not in deferred]
    candidate, applied, pending, pdf_changes = plan_registry_revision(base["data"], active, view, context.inputs, check)
    editors = sessions(review_result)
    potential = []
    if FINDING_ORIGINS in manifest["files"]:
        origins = read_json_at(root, FINDING_ORIGINS)
        outcomes = read_json_at(root, OUTCOMES)
        require(origins.keys() == unique(findings).keys() and all(
            origins[row["id"]]["sha256"] == digest(row)
            and origins[row["id"]]["session"] in editors
            and outcomes[origins[row["id"]]["scope"]]["session"] == origins[row["id"]]["session"]
            for row in findings), "Graph findings lack their exact reviewer sessions.")
        contributors = {}
        for row in findings:
            origin = origins[row["id"]]
            contributors[row["id"]] = {origin["session"]}
            for report in origin.get("reports", []):
                scope = outcomes[report["scope"]]
                observed = unique(scope["candidate"]["findings"]).get(report["id"])
                require(observed and digest(observed) == report["sha256"] and
                        scope["session"] == report["session"] and report["session"] in editors and
                        finding_identity(observed, view) == finding_identity(row, view),
                        "A grouped finding lacks its original independent observation.")
                contributors[row["id"]].add(report["session"])
        editors, potential = edit_lineage(findings, applied, pending, contributors)
    evidence = {"base_sha256": base["sha256"], "review_attempt": previous["id"], "review_manifest": manifest["sha256"],
                "applied": applied, "pending": pending, "candidate": candidate, "editor_sessions": sorted(editors),
                **({"offered_editor_sessions": potential} if potential else {}),
                **({"deferred_registry": sorted(deferred)} if deferred else {}),
                "pdf_location_corrections": pdf_changes}
    return evidence, review_result


def locator_only_scope(review, inventory):
    """Protect exact mathematical boundaries on an independently scoped page-only return."""
    findings = review.get("findings", [])
    if not findings or not all(requested_ranges(finding) for finding in findings):
        return {}
    owners = {finding["node"] for finding in findings}
    for row in review.get("checks", []):
        if row["decision"] not in {"valid", "consistent", "not_applicable"} and (
                row["item"] not in owners or row["aspect"] != "inventory"):
            return {}
    nodes = unique(inventory["nodes"])
    locks = {}
    for finding in findings:
        node = nodes.get(finding["node"])
        if not node:
            continue
        for part in finding["pdf_locator_parts"]:
            field = "source" if part == "statement" else "proof_source"
            if node[field]:
                locks.setdefault(node["id"], {})[field] = node[field]
    return locks



def rework_basis(task_id, context):
    base = previous_inventory(context.run, context.inputs["intake"])
    preview = context.work / "registry-edit-preview.json"
    if not base or not context.config.get("rework"):
        return base
    checked = checked_revision(task_id, context, base)
    if preview.is_file():
        require(checked and load_json(preview) == checked[0], "The staged source-registry edits changed.")
    if not checked:
        return base
    locks = locator_only_scope(checked[1]["data"], base["data"])
    if not preview.is_file():
        return {**base, "locator_only_scope": locks}
    candidate = checked[0]["candidate"]
    return {**base, "sha256": digest(candidate), "path": str(preview), "record_key": "candidate",
            "data": candidate, "locator_only_scope": locks}


def repair_sites(pending):
    """One editing visit per exact source site. No opinion or witness is discarded."""
    groups = {}
    for item in pending:
        f = item["finding"]
        if not f.get("source") or not f.get("node"):
            continue
        key = digest({field: f.get(field) for field in
                      ("kind", "node", "scope", "source", "step", "component", "use", "contribution")})
        groups.setdefault(key, []).append(f["id"])
    return [ids for ids in groups.values() if len(ids) > 1]


def pending_packet(evidence, review_result, whole_open):
    """Give the author exact unresolved findings without rereading already applied proposals."""
    findings = unique(review_result["data"]["findings"])
    pending = [{"finding": findings[row["finding"]], "application_diagnostic": row["reason"],
                **({"conflicts": row["conflicts"]} if row.get("conflicts") else {})}
               for row in evidence["pending"]]
    owners = {row["finding"]["node"] for row in pending}
    candidate = evidence["candidate"]
    locations = {}
    premise_ids = set()
    for index, node in enumerate(candidate["nodes"], 1):
        if node["id"] not in owners:
            continue
        related = [row["finding"] for row in pending if row["finding"]["node"] == node["id"]]
        edits = [edit for finding in related for edit in (finding.get("registry_edits") or [])]
        steps = {finding.get("step") for finding in related} | {edit.get("step") for edit in edits}
        checks = {edit.get("id") for edit in edits}
        relevant_steps = [step for step in node["proof_steps"] if step["id"] in steps]
        premise_ids.update(pid for step in relevant_steps for pid in step["premises"])
        premise_ids.update(edit["premise"] for edit in edits if isinstance(edit.get("premise"), str))
        locations[node["id"]] = {"row": index, "label": node["label"], "steps": relevant_steps,
                                 "checks": [row for row in node["required_checks"]
                                            if row["id"] in checks or row["step"] in steps - {None}]}
        if any(row["pdf_locator_parts"] for row in related if "pdf_locator_parts" in row):
            locations[node["id"]]["registered_pdf_passages"] = {
                key: node[key] for key in ("source", "proof_source", "pdf_location", "proof_pdf_location", "sources")}
    return {"review_attempt": evidence["review_attempt"], "review_manifest": evidence["review_manifest"],
            "base_sha256": digest(candidate), "node_rows": {key: row["row"] for key, row in locations.items()},
            "local_records": locations,
            "shared_edit_sites": repair_sites(pending),
            "premise_rows": [{"row": index, "record": row} for index, row in enumerate(candidate["premises"], 1)
                             if row["id"] in premise_ids],
            "pending": pending, "applied_independent_edits": len(evidence["applied"]),
            "applied_operations_on_open_findings": [row for row in evidence["applied"]
                                                    if row["finding"] in {item["finding"]["id"] for item in pending}],
            "automatically_aligned_locators": [row for row in evidence.get("pdf_location_corrections", []) if row["node"] in owners],
            "whole_scope_open": whole_open}


def prepared_revision(task, context, *, protected_passages=None, producer_lineage=None):
    if task.role != "inventory" or not context.config.get("rework"):
        return None
    base = previous_inventory(context.run, context.inputs["intake"])
    _, returns = repair_chain(task.id, context)
    authors = returned_authors(task.id, context, returns)
    if base:
        authors.update(base["producer_sessions"])
    if producer_lineage is not None:
        producer_lineage.update(authors)
    checked = checked_revision(task.id, context, base)
    if not checked:
        return None
    evidence, review_result = checked
    if protected_passages is not None:
        protected_passages.update(deepcopy(locator_only_scope(review_result["data"], base["data"])))
    write_json(context.work / "registry-edit-preview.json", evidence)
    editors = evidence["editor_sessions"]
    producers = sorted(authors | set(editors) | set(evidence.get("offered_editor_sessions", ())))
    if producer_lineage is not None:
        # Preserve the exact prior contributors even when one remaining
        # objection causes a mixed automatic + author revision. Take this
        # value before dispatch, never from a file writable by the worker.
        producer_lineage.update(producers)
    accepted_fields = {"consistent", "valid"}
    whole_open = any(row["decision"] not in accepted_fields for row in review_result["data"].get("checks", [])
                     if row["item"] == "task_scope" or row["item"].startswith("census-section:"))
    if evidence["pending"]:
        pending = pending_packet(evidence, review_result, whole_open)
        write_json(context.work / PENDING_EDITS, pending)
        if producer_lineage is not None and not review_result["synthetic"]:
            from .lean_registry import offer
            offer(context, evidence["candidate"], [r["finding"] for r in pending["pending"]], producer_lineage)
    if returns:
        from .registry_returns import offer_recovery
        offer_recovery(context, returns, evidence, locks=locator_only_scope(review_result["data"], base["data"]))
    context.emit("source_registry_edits", {"applied_findings": len(evidence["applied"]), "pending_findings": len(evidence["pending"]),
                                          "whole_scope_open": whole_open})
    if (returns or evidence["pending"] or not evidence["applied"]
            or digest(evidence["candidate"]) == base["sha256"]
            or not editors or review_result.get("retry_self")):
        return None
    return Result(evidence["candidate"], synthetic=review_result["synthetic"],
                  origin={"kind": "review_directed_inventory", "session_id": editors[0], "producer_sessions": producers,
                          "editors": editors,
                          "attempt": evidence["review_attempt"], "artifact_sha256": evidence["review_manifest"], "base_inventory": base["attempt"]})
