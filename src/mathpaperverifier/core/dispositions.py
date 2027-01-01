"""Keep original-manuscript findings separate from verified repairs and new proofs."""
from .contracts import digest, require
from .obligations import citation_evidence_conflicts, citation_goal_id
from .policy import source_span, unique
from .repair_positions import POSITION_ERRORS, bind_repairs, compiled_errors, problem, reject


def repair_certificates(candidate, inventory, source, project, context=None, *, owner="proof"):
    work = getattr(context, "work", None)
    bind_repairs(candidate, inventory, source, project, owner=owner, work=work)
    return bound_repair_checks(candidate, context, owner, work)


def bound_repair_checks(candidate, context, owner, work=None):
    """Build certificate requests after the author preview or formal gate binds both sources."""
    checks = []
    for repair in candidate["repairs"]:
        rid, nid = repair["id"], repair["node"]
        if repair["kind"] == "translation_repair":
            try:
                check_translation_before(repair.get("translation_before"), nid, context)
            except POSITION_ERRORS as error:
                reject([problem(repair, "translation_before", error)], owner, work)
        checks.append({"id": "repair:" + rid, "goal": repair["revised_goal"], "proof": repair["revised_proof"], "outcome": "proved"})
        if repair["kind"] in {"routine_completion", "local_repair", "substantive_completion", "alternative_proof", "translation_repair"}:
            # Lean checks equality of the original goal and this actual proof,
            # rather than trusting the Agent's "same statement" label.
            checks.append({"id": "repair-original:" + rid, "goal": repair["original_goal"],
                           "proof": repair["revised_proof"], "outcome": "proved"})
    return checks


def check_translation_before(before, nid, context):
    from pathlib import Path
    from ..components.revision import baseline
    from .files import inside
    from .store import Store
    require(before and context and before["node"] == nid, "A Lean translation repair needs a frozen prior actual declaration.")
    if before["version"] == "baseline":
        prior = baseline(context.run)
        require(prior and before["record"] in prior["records"], "Translation repair baseline record is unavailable.")
        saved = prior["records"][before["record"]]
        old_project = context.run / "inputs/baseline/project"
    else:
        checkpoint = Store(context.run).checkpoint(before["record"])
        saved = next((record for record in checkpoint.values() if record["attempt"] == before["record"]), None)
        require(saved, "Translation repair attempt is not a committed actual checkpoint.")
        old_project = inside(Path(saved["artifact"]), saved["result"]["data"]["project"])
    old_data = saved["result"]["data"]
    require(old_data.get("ok") is True and old_data.get("node_bindings", {}).get(nid),
            "Translation repair must cite an actual checked old interface/proof.")
    old_mapping = unique(old_data["mappings"], "node")[nid]
    require(old_mapping[before["part"]] == before["declaration"], "Translation repair cited a different old declaration.")
    prefix = "" if before["part"] == "statement" else "proof_"
    span = before["source"]
    require(span["file"] == old_mapping[prefix + "file"] and
            old_mapping[prefix + "start_line"] <= span["start_line"] <= span["end_line"] <= old_mapping[prefix + "end_line"],
            "The prior translation snippet belongs to another declaration.")
    source_span(span, old_project)


def dependencies(rows, root):
    todo, seen = [root], set()
    while todo:
        name = todo.pop()
        if name not in seen and name in rows:
            seen.add(name)
            todo.extend(rows[name].get("dependencies", []))
    return seen - {root}


def repair_dependency_errors(candidate, rows, path, inventory=None):
    """One traversal per repair for the writer preview and the formal gate."""
    mappings = unique(candidate["mappings"], "node")
    errors = []
    statements = {item["statement"] for item in mappings.values()}
    if missing := statements - rows.keys():
        return [problem(r, "revised_goal", "Missing compiled statement(s).", missing=sorted(missing))
                for r in candidate["repairs"]]
    modules = {rows[name]["module"] for name in statements}
    local = {name for name,row in rows.items() if row.get("module") in modules}
    for repair in candidate["repairs"]:
        start = len(errors)
        for field in ("revised_goal", "revised_proof", "original_certificate", "added_lemmas", "allowed_dependencies"):
            names = repair[field] if isinstance(repair[field], list) else [repair[field]]
            if missing := [name for name in names if name and name not in rows]:
                errors.append(problem(repair, field, "Missing compiled Lean declaration(s).", missing=missing))
        if len(errors) != start:
            continue
        downstream = {repair["node"]}
        if inventory:
            while True:
                expanded = downstream | {node["id"] for node in inventory["nodes"] if downstream & set(node["statement_dependencies"] + node["proof_dependencies"])}
                if expanded == downstream:
                    break
                downstream = expanded
        else:
            downstream = set(mappings)
        forbidden = {mapping["proof"] for nid, mapping in mappings.items() if mapping["proof"] and nid in downstream}
        forbidden.discard(repair["revised_proof"])
        # A substantive addition cannot be justified with a downstream paper
        # theorem. Helpers must really occur in the repaired proof's closure.
        reached = dependencies(rows, repair["revised_proof"])
        for name in repair["added_lemmas"]:
            if name in {repair["revised_goal"], repair["revised_proof"]}:
                errors.append(problem(repair,"added_lemmas","The target itself cannot be its added lemma.", lemma=name))
            elif name not in reached:
                errors.append(problem(repair,"added_lemmas","Added lemma is not used by the repaired proof.", lemma=name))
            elif cycle := path(rows, name, forbidden):
                errors.append(problem(repair,"added_lemmas","Repair circularly depends on a paper conclusion.", path=cycle))
        allowed = set(repair["allowed_dependencies"])
        missing = (local & reached) - allowed - {repair["revised_goal"], *repair["added_lemmas"]}
        if missing:
            errors.append(problem(repair, "allowed_dependencies",
                    "The compiled proof exceeds its permitted local context. Check the actual dependency path.",
                    path=path(rows, repair["revised_proof"], missing), missing=sorted(missing)))
    return errors


def check_repair_dependencies(candidate, rows, path, inventory=None, *, project, owner, work):
    reject(compiled_errors(candidate, project, rows), owner, work)
    reject(repair_dependency_errors(candidate, rows, path, inventory), owner, work)


def missing_repair_records(assessments, repairs):
    route_kinds = {"conventional_completion": "routine_completion", "local_repair": "local_repair",
                   "substantive_completion": "substantive_completion", "alternative": "alternative_proof"}
    present = {(row["node"], row["kind"]) for row in repairs}
    return [{"node": row["node"], "route": row["route"], "required_kind": route_kinds[row["route"]],
             "reviewer_reason": row["reason"]} for row in assessments
            if row["route"] in route_kinds and (row["node"], route_kinds[row["route"]]) not in present]


def validate_repair_review(value, repairs, nodes):
    expected, actual = unique(repairs), unique(value["repair_decisions"])
    require(actual.keys() == expected.keys(), "Independent repair review must cover each submitted repair exactly once.")
    for rid, decision in actual.items():
        repair = expected[rid]
        require(decision["classification"] == repair["kind"], f"{rid}: the author and reviewer disagree on repair classification.")
        if not decision["resolved"]:
            continue
        require(decision["coverage_complete"], f"{rid}: unresolved affected steps cannot be marked repaired.")
        if repair["kind"] in {"routine_completion", "local_repair", "substantive_completion", "alternative_proof"}:
            require(decision["same_statement"] and decision["no_added_assumptions"], f"{rid}: a statement-preserving repair changed the claim or assumptions.")
        if repair["kind"] in {"routine_completion", "local_repair", "substantive_completion"}:
            require(decision["same_core_method"], f"{rid}: a different core method must be classified as an alternative proof.")
        if repair["kind"] == "alternative_proof":
            require(not decision["same_core_method"], f"{rid}: an alternative proof needs a reviewed substantive route difference.")
    assessments = unique(value["proof_assessments"], "node")
    require(assessments.keys() == {node["id"] for node in nodes if node["kind"] != "definition" and node["scope_role"] == "target"},
            "Independently assess original validity and actual Lean route for each conclusion.")
    for nid, assessment in assessments.items():
        if assessment["route"] == "faithful":
            require(assessment["original_proof"] == "valid", f"{nid}: an invalid or unexamined original proof cannot have faithful acceptance.")
    return missing_repair_records(assessments.values(), repairs)


def assess_manuscript(inventory, candidate, checked, review, findings, *, proof_route, proof_route_nodes=()):
    certificates = unique(checked)
    uses = inventory.get("citation_uses", [])
    bad_uses = {key for key, _ in citation_evidence_conflicts({"citation_uses": uses}, candidate.get("uses", []), checked)}
    disputed = {use["node"] for use in uses if use["id"] in bad_uses and use["role"] == "proof"}
    assessments = unique(review.get("proof_assessments", []), "node")
    repairs, decisions = unique(candidate.get("repairs", [])), unique(review.get("repair_decisions", []))
    mappings = unique(candidate["mappings"], "node")
    result = []
    for node in inventory["nodes"]:
        nid, mapping = node["id"], mappings[node["id"]]
        item_findings = [row for row in findings if row["node"] == nid]
        outside = node["scope_role"] == "prerequisite"
        original = assessments.get(nid, {}).get("original_proof", "outside_scope" if outside else "not_applicable" if node["kind"] == "definition" else "unresolved")
        route = assessments.get(nid, {}).get("route", "outside_scope" if outside else "not_applicable" if node["kind"] == "definition" else "unresolved")
        confirmed, open_findings = [], []
        for finding in item_findings:
            certificate = certificates.get(finding["certificate"])
            valid = False
            if finding["scope"] == "statement":
                valid = bool(certificate and certificate["id"] == "node:" + nid and certificate["outcome"] == "refuted")
            elif finding["scope"] == "component":
                clause = next((row for row in node["clauses"] if row["id"] == finding["component"]), None)
                valid = bool(clause and certificate and certificate["id"] == clause["check"] and certificate["outcome"] == "refuted")
            elif finding["scope"] == "proof_step":
                local = {row["id"] for row in node["required_checks"] if row.get("step") == finding["step"] and row["kind"] == "proof_step"}
                valid = bool(certificate and certificate["id"] in local and certificate["outcome"] == "refuted")
            elif finding["scope"] == "citation":
                use = next((row for row in inventory["citation_uses"] if row["id"] == finding["use"] and row["node"] == nid), None)
                own = {citation_goal_id(use, key) for key in [None, *use["premises"]]} if use and use["role"] == "proof" else set()
                valid = bool(certificate and certificate["id"] in own and certificate["outcome"] == "refuted")
            elif finding["scope"] in {"contribution", "source"}:
                # A bibliographic correction is documentary, not a mathematical
                # refutation; its source and exact independent review still bind.
                valid = bool(finding.get("source")) and (finding["scope"] != "contribution" or finding["contribution"] in unique(inventory["contributions"]))
            (confirmed if valid else open_findings).append(finding["id"])
        repair_states = []
        for rid, repair in repairs.items():
            if repair["node"] != nid:
                continue
            decision = decisions.get(rid, {})
            verified = "repair:" + rid in certificates and decision.get("resolved") is True and decision.get("coverage_complete") is True
            steps = set(repair.get("steps", ()))
            if repair.get("step") is not None:
                steps.add(repair["step"])
            repair_states.append({"id": rid, "kind": repair["kind"], "verified": verified,
                                  "steps": sorted(steps), "original_problem_preserved": True})
        faithful = route in {"faithful", "conventional_completion"}
        proved_original_error = any(row["id"] in confirmed and row["scope"] in {"statement", "proof_step", "citation"} for row in item_findings)
        conflict = nid in disputed or (proved_original_error and original in {"valid", "routine_omission"})
        mathematical_issue = any(row["id"] in confirmed and (row["scope"] in {"statement", "component", "proof_step"}
                                  or row["scope"] == "citation" and any(use["id"] == row["use"] and use["role"] == "proof" for use in inventory["citation_uses"]))
                                 for row in item_findings)
        missing_original = original == "not_expanded" and node["proof_source"] is None and any(row["id"] in confirmed and row["scope"] == "source" for row in item_findings)
        completed_gap = False
        for finding in item_findings:
            if original != "substantive_gap" or finding["id"] not in confirmed or finding["scope"] != "source":
                continue
            step = next((row for row in node["proof_steps"] if row["id"] == finding.get("step")), None)
            local = {row["id"] for row in node["required_checks"] if row["kind"] == "proof_step" and row.get("step") == finding.get("step")}
            supported = any(certificates.get(iid, {}).get("outcome") == "proved" for iid in local)
            repaired = any(state["verified"] and state["kind"] == "substantive_completion" and
                           (repairs[state["id"]].get("step") == finding.get("step") or finding.get("step") in repairs[state["id"]].get("steps", [])) for state in repair_states)
            completed_gap |= bool(step and finding.get("source") == step["source"] and supported and repaired)
        closed_original = (outside or original in {"valid", "routine_omission", "not_applicable"}
                           or original in {"local_error", "invalid", "substantive_gap", "not_expanded"} and mathematical_issue
                           or missing_original or completed_gap)
        closed = mapping["status"] in {"defined", "proved", "refuted"} and closed_original and not open_findings
        mandatory = {row["id"]: row for row in node["required_checks"]}
        negative = [iid for iid in mandatory if iid in certificates and certificates[iid]["outcome"] == "refuted"]
        source_components = {row["check"] for row in node["clauses"] if row["check"]}
        representation_open = any(iid not in source_components and mandatory[iid]["kind"] != "proof_step" for iid in negative)
        if negative and (representation_open or any(not any(finding["certificate"] == iid and finding["id"] in confirmed for finding in item_findings) for iid in negative)):
            closed = False
        if mapping["status"] == "proved" and any(iid in source_components for iid in negative):
            conflict = True; closed = False
        if conflict or mapping["status"] == "refuted" and not any(row["id"] in confirmed and row["scope"] == "statement" for row in item_findings):
            closed = False
        required_route = proof_route == "required" and (not proof_route_nodes or nid in proof_route_nodes)
        if required_route and not faithful and node["kind"] != "definition" and not outside and not (mathematical_issue or missing_original or completed_gap):
            closed = False
        if any(not row["verified"] for row in repair_states):
            closed = False
        result.append({"node": nid, "scope_role": node["scope_role"], "conclusion": mapping["status"], "original_proof": original, "lean_route": route,
                       "original_written_proof_accepted": not conflict and original in {"valid", "routine_omission", "not_applicable"},
                       "review_conflict": conflict,
                       "negative_components": [iid for iid in negative if iid in source_components], "representation_open": representation_open,
                       "original_route_formalized": faithful, "repairs": repair_states,
                       "confirmed_findings": confirmed, "open_findings": open_findings, "closed": closed})
    return {"schema": "mpv-manuscript-assessment/2", "nodes": result,
            "closed": all(row["closed"] for row in result),
            "original_manuscript_passed": all(row["original_written_proof_accepted"] and not row["negative_components"] and row["conclusion"] in {"defined", "proved"} for row in result if row["scope_role"] == "target"),
            "confirmed_findings": sorted({fid for row in result for fid in row["confirmed_findings"]})}
