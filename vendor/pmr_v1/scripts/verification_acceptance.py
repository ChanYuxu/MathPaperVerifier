"""Evaluate and freeze a Verifier decision separately from file delivery."""
from pathlib import Path

import research as records
from verification_evidence import review_evidence
from verification_impact import NON_PROOF, assess_review, fingerprint, names
from verification_interface import artifact, save_record
from verification_review_edits import checked_outcomes, evidence_ids, linked_edits

KIND = "verifier-acceptance"
BASELINE = "verifier-revision-baseline"
SCHEMA = "pmr-verifier-acceptance/1"
REVIEW_CHECKS = {
    "scope": "Check the frozen source, scope, coverage and report mappings.",
    "lean_evidence": "Check that the actual Lean project and recorded checks cover this report.",
    "reviews": "Check the Step 5 judgments and any outstanding changes against the evidence.",
    "claims_and_limits": "Check that statuses, findings, conditions and reproduction instructions follow the evidence.",
}


def current_policy(state):
    return "verification_acceptance.py" in state.get("rules", {}).get("files", {}) and not state.get("synthetic")


def review_contract(state, subject, report, impact, *, edits=None):
    referenced = {key: report[key] for key in
                  ("project_artifact", "step5_checks_artifact", "step5_review_id", "revision_baseline_artifact")
                  if key in report}
    bound = {key: {"id": aid, "sha256": state["artifacts"].get(aid, {}).get("sha256")}
             for key, aid in referenced.items() if isinstance(aid, str)}
    value = {"run_id": state["id"], "input_sha256": state["input"]["sha256"],
             "subject_id": subject, "subject_sha256": state["artifacts"][subject]["sha256"],
             "evidence": bound, "impact_sha256": impact["sha256"],
             "node_ids": sorted(node["id"] for node in report["nodes"] if node["kind"] not in NON_PROOF),
             "checks": dict(REVIEW_CHECKS)}
    if edits:
        value["source_edits"] = {aid: {"sha256": row["sha256"], "disposition": row["disposition"]}
                                 for aid, row in sorted(edits.items())}
        value["checks"].update({f"source_edit/{aid}/{key}": description
                                for aid, row in sorted(edits.items())
                                for key, description in row["review_plan"]["judgments"].items()})
    return {**value, "sha256": fingerprint(value)}


def validate_review_contract(review, contract, *, passing):
    value = review.get("acceptance_review")
    records.require(isinstance(value, dict) and value.get("evidence_sha256") == contract["sha256"],
                    "The independent acceptance review must bind the current report, checks and revision digest.")
    records.require(names(value.get("node_ids"), "Acceptance review node IDs") == set(contract["node_ids"]),
                    "The independent acceptance review must cover every in-scope mathematical node exactly once.")
    checks = value.get("checks")
    records.require(isinstance(checks, dict) and checks.keys() == contract["checks"].keys(),
                    "The independent acceptance review must cover every required check.")
    decisions = ("consistent",) if passing else ("consistent", "issue", "unresolved")
    for check, row in checks.items():
        records.require(isinstance(row, dict) and row.get("decision") in decisions,
                        f"Acceptance review check {check} requires a decision of {', '.join(decisions)}.")
        records.require(isinstance(row.get("reason"), str) and row["reason"].strip(),
                        f"Acceptance review check {check} requires a specific reason.")


def final_review(run, state, subject, rid, report, assessment, contract, *, structured, edits):
    if rid is None:
        return None, {"status": "pending", "message": "No independent whole-report review was supplied."}
    try:
        review = records.checked_review(run, state, subject, rid,
                                        verdicts=("passed", "rejected", "needs_work", "inconclusive", "quarantined"))
        passing = review["verdict"] == "passed"
        if assessment.get("step5"):
            from verification_checks import checked_final_review
            checked_final_review(run, state, report, subject, rid)
        if structured and (passing or "acceptance_review" in review):
            validate_review_contract(review, contract, passing=passing)
            baseline = contract["evidence"].get("revision_baseline_artifact")
            if baseline:
                records.require(state["artifacts"][rid]["metadata"]["evidence_hashes"].get(baseline["id"])
                                == baseline["sha256"], "The final review is missing the selected revision baseline.")
            bound = state["artifacts"][rid]["metadata"]["evidence_hashes"]
            records.require(all(bound.get(aid) == state["artifacts"][aid]["sha256"] for aid in evidence_ids(edits)),
                            "The final review must bind the source edits and their exact original report versions.")
        if not passing:
            return None, {"status": "needs_work", "artifact": rid, "verdict": review["verdict"],
                          "message": review["summary"], "issues": review.get("issues", []),
                          "checks": review.get("acceptance_review", {}).get("checks", {})}
        return review, {"status": "passed", "artifact": rid, "evidence_sha256": contract["sha256"]}
    except (ValueError, KeyError, TypeError, OSError) as error:
        return None, {"status": "invalid", "artifact": rid, "message": str(error)}


def written_proof_blockers(report, evidence, assessment):
    accepted = {"faithful", "minor_completion"}
    proofs = [node for node in report["nodes"] if node["kind"] not in NON_PROOF | {"definition"}]
    scoped = set(evidence.get("verification_task", {}).get("required_proof_ids", []))
    selected = scoped or {node["id"] for node in proofs}
    blockers = [f"{node['id']}: the original written proof needs review or repair."
                for node in proofs if node["id"] in selected and node.get("original_proof") not in accepted]
    decisions = assessment["source_evidence_review"]["uses"]
    for uid, use in evidence["uses"].items():
        if use["role"] == "proof" and use["node"] in selected and (
                decisions.get(uid, {}).get("decision") != "applicable"
                or not evidence["results"][use["result"]]["source"]):
            blockers.append(f"{use['node']}/{uid}: the original cited result or its applicability is unresolved.")
    for handoff in assessment.get("proof_handoffs", []):
        for nid, verdict in handoff["decisions"]["original_proofs"].items():
            if nid in selected and verdict["decision"] not in {"valid", "minor_completion"}:
                blockers.append(f"{nid}: Step 4 records an unresolved or faulty original proof.")
    for finding in report.get("findings", []):
        if (finding.get("scope") == "original_proof" and finding.get("status") != "resolved"
                and finding.get("severity") in {"critical", "major", "high", "blocking"}
                and (not finding.get("node_id") or finding["node_id"] in selected)):
            blockers.append("The requested original proof has an unresolved high-severity finding.")
    return blockers


def assembly(run, state, subject, rid=None, *, structured=None):
    """The same policy feeds a saved decision, export, and delivery recheck."""
    records.require(state["role"] == "verifier", "Acceptance checks require a Verifier run.")
    report = records.artifact_json(run, state, subject, unique_keys=True)
    if rid is not None:
        records.require(state["artifacts"].get(rid, {}).get("kind") == "review", "Unknown review artifact.")
    evidence, context = records.verifier_evidence(run, state, report)
    assessment = records.assess_verification(run, state, report, evidence, context=context)
    synthetic = bool(state.get("synthetic"))
    assessment["synthetic"] = synthetic
    impact = records.change_impact(run, state, subject, report=report, evidence=evidence, context=context)
    edit_errors = []
    try:
        edits = linked_edits(run, state, report)
    except (OSError, ValueError, KeyError, TypeError) as error:
        edits = {}
        edit_errors.append(str(error))
    contract = review_contract(state, subject, report, impact, edits=edits)
    structured = (current_policy(state) if structured is None else structured) or bool(edits)
    review, review_status = final_review(run, state, subject, rid, report, assessment, contract,
                                         structured=structured, edits=edits)
    assessment["final_review"] = review_status
    formal = assessment["formalization_blockers"]
    paper = assessment["paper_proof_blockers"]
    if review is None:
        formal.append("Final independent whole-report review has not cleared.")
    impact_review = assess_review(impact, review)
    assessment["change_impact_review"] = impact_review
    if ("verification_impact.py" in state["rules"]["files"]
            and impact_review["status"] in {"pending", "needs_work"}):
        formal.append("Independent revision review has not cleared the program-selected nodes.")

    route_required = False
    original_blockers = []
    semantic = {}
    if evidence:
        if "verification_task" in evidence:
            assessment["verification_task"] = evidence["verification_task"]
        source_review = review
        if assessment.get("step5"):
            source_review = records.artifact_json(run, state, assessment["step5"]["review"], unique_keys=True)
        semantic = review_evidence(evidence, source_review)
        assessment["source_evidence_review"] = semantic
        formal.extend(semantic["formalization_blockers"])
        paper.extend(semantic["paper_blockers"])
        for nid in impact.get("definition_number_conflicts", []):
            formal.append(f"{nid}: a historical body-text definition number was reassigned.")
        route = evidence.get("required_route_diagnostics", evidence["route_diagnostics"]) + semantic["route_blockers"]
        assessment["original_proof_route_blockers"] = route
        assessment["original_proof_route_complete"] = (not route and not evidence["diagnostics"]
                                                        and review is not None and not synthetic)
        route_required = evidence["proof_route_required"]
        if route_required:
            original_blockers = written_proof_blockers(report, evidence, assessment)
            assessment["required_original_proof_blockers"] = original_blockers

    if edits or edit_errors:
        if edits and not context:
            try:
                context = records.verified_catalogue(run, state, report)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                context = None
        outcomes, issues = checked_outcomes(run, state, subject, report, edits, evidence, context, semantic)
        edit_errors.extend(issues)
        assessment["source_review_edits"] = outcomes
        assessment["source_review_edit_blockers"] = edit_errors
        formal.extend(edit_errors)

    # A report or a generated reader can never grant a stronger result than
    # these combined evidence gates on the same current subject.
    if formal:
        assessment["strict_formalization_complete"] = False
    if formal or paper:
        assessment["machine_paper_correctness_supported"] = False
    assessment["blockers"] = list(dict.fromkeys(formal + paper))
    assessment["requested_verification_complete"] = (
        assessment["strict_formalization_complete"]
        and (not route_required or (assessment.get("original_proof_route_complete", False) and not original_blockers)))
    if evidence and evidence.get("manuscript_policy"):
        from verification_manuscript import audit_assessment
        outcome = audit_assessment(report, assessment, evidence, semantic,
                                   positive=assessment["requested_verification_complete"])
        assessment["manuscript_review"] = outcome
        assessment["requested_verification_complete"] = outcome["status"] == "passed"
    return report, assessment, evidence, impact, contract, structured


def acceptance_status(assessment):
    if assessment.get("source_review_edit_blockers"):
        return "interim"
    if assessment.get("manuscript_review", {}).get("status") == "completed_with_findings":
        return "completed_with_findings"
    return "accepted" if assessment["requested_verification_complete"] else "interim"


def record_value(run, state, subject, rid=None, *, structured=None):
    from verifier_custody import check

    report, assessment, evidence, impact, contract, structured = assembly(run, state, subject, rid, structured=structured)
    receipt = {"schema_version": SCHEMA, "run_id": state["id"], "subject": subject,
               "subject_sha256": state["artifacts"][subject]["sha256"], "input_sha256": state["input"]["sha256"],
               "rules_sha256": state["rules"]["sha256"], "review": rid,
               "review_sha256": state["artifacts"][rid]["sha256"] if rid else None,
               "structured_review": structured, "review_contract_sha256": contract["sha256"],
               "source_evidence_sha256": evidence["sha256"] if evidence else None, "impact_sha256": impact["sha256"],
               "status": acceptance_status(assessment),
               "assessment": assessment, "return_to": next_steps(report, assessment, impact)}
    if custody := check(run, state):
        receipt["custody"] = custody
    return receipt, (report, assessment, evidence, impact)


def next_steps(report, assessment, impact):
    outcome = assessment.get("manuscript_review")
    if outcome and outcome["scope_complete"] and not assessment.get("source_review_edit_blockers"):
        return []
    task = assessment.get("verification_task") or {}
    exact_routes = set(task.get("required_proof_ids", []))
    items = []
    if report.get("coverage", {}).get("complete") is not True or impact.get("definition_number_conflicts"):
        items.append({"step": 2, "reason": "Review the source inventory and numbering."})
    for node in report["nodes"]:
        if node["kind"] in NON_PROOF:
            continue
        nid = node["id"]
        if (node.get("statement_fidelity"), node.get("model_fidelity")) != ("passed", "passed"):
            items.append({"step": 3, "node": nid, "reason": "Review the statement and model."})
        if node["kind"] == "definition":
            continue
        if node.get("formal_status") != "proved" and nid not in assessment.get("refuted_nodes", []):
            items.append({"step": 4, "node": nid, "reason": "Resolve the remaining Lean proof obligation."})
        if (task.get("proof_route") == "required" and (not exact_routes or nid in exact_routes)
                and (node.get("lean_proof_correspondence") not in {None, "faithful"}
                     or node.get("original_proof") not in {"faithful", "minor_completion"})):
            items.append({"step": 4, "node": nid, "reason": "Review the original argument and its Lean correspondence."})
    if "step5" in assessment and not assessment["step5"]:
        items.append({"step": 5, "reason": "Complete the version-bound Lean checks and integrated review."})
    for issue in assessment.get("source_review_edit_blockers", []):
        items.append({"step": 5, "reason": issue})
    if assessment["change_impact_review"]["status"] in {"pending", "needs_work"}:
        items.append({"step": 6, "reason": "Review the current statement and proof impact queue.",
                      "queues": impact.get("review_queues", {"all": impact.get("review_queue", [])}),
                      **({"literature": impact["literature_queue"]} if "literature_queue" in impact else {})})
    if assessment["final_review"]["status"] != "passed":
        items.append({"step": 6, "reason": assessment["final_review"]["message"]})
    if outcome:
        items.extend(outcome["pending"])
    return items


def store(run, state, receipt, session, *, claims=()):
    summary = {"graph": receipt["subject"], "node": receipt["review"]}
    if edits := receipt["assessment"].get("source_review_edits"):
        summary["source_edits"] = sorted(edits)
    return save_record(run, state, KIND, session, receipt, summary, claims=claims)


def checked(run, state, identifier):
    saved = artifact(run, state, identifier, KIND)
    current, package = record_value(run, state, saved["subject"], saved["review"],
                                    structured=saved["structured_review"])
    records.require(saved == current, "The acceptance evidence changed. Recheck the current report in Step 6.")
    return saved, package


def selected_baseline(run, state, identifier):
    saved = artifact(run, state, identifier, BASELINE)
    previous_run = Path(saved["run"])
    older, prior = (run, state) if previous_run == run else records.state_of(previous_run)
    expected = saved["binding"]
    records.require(prior["id"] == expected["run_id"] and prior["input"]["sha256"] == expected["input_sha256"]
                    and prior["artifacts"][expected["subject_id"]]["sha256"] == expected["subject_sha256"],
                    "The selected revision baseline differs from the frozen binding.")
    return older, prior, expected["subject_id"]


def bind_baseline(run, state, subject, previous_run, session):
    older, prior = records.state_of(previous_run) if previous_run else (run, state)
    records.require(state["role"] == "verifier" and prior["role"] == "verifier",
                    "Both the current run and baseline must be Verifier runs.")
    revision = records.verification_revision(older, prior, subject)
    binding = revision["binding"]
    value = {"run": str(older), "binding": binding, "diagnostics": revision["diagnostics"]}
    return save_record(run, state, BASELINE, session, value, {"graph": subject, "node": prior["id"]})


def add_cli(sub):
    from verification_workflow import add_claim_option

    check = sub.add_parser("acceptance-check", help="Evaluate the exact current Verifier report and independent review")
    check.add_argument("run")
    check.add_argument("--subject", required=True)
    check.add_argument("--review")
    check.add_argument("--save", action="store_true")
    check.add_argument("--session")
    add_claim_option(check)
    baseline = sub.add_parser("acceptance-baseline", help="Bind an exact previous Verifier report for revision review")
    baseline.add_argument("run")
    baseline.add_argument("--subject", required=True, help="Prior report artifact ID")
    baseline.add_argument("--baseline-run", help="Prior run directory when it differs from the current run")
    baseline.add_argument("--session")


def run_cli(args):
    if args.action == "acceptance-baseline":
        with records.locked(args.run):
            run, state = records.state_of(args.run)
            return bind_baseline(run, state, args.subject, args.baseline_run, args.session)
    if not args.save:
        records.require(not getattr(args, "claim", ()), "Use --save to commit a claimed acceptance receipt.")
        run, state = records.state_of(args.run)
        return record_value(run, state, args.subject, args.review, structured=True)[0]
    with records.locked(args.run):
        run, state = records.state_of(args.run)
        receipt, _ = record_value(run, state, args.subject, args.review, structured=True)
        return store(run, state, receipt, args.session, claims=getattr(args, "claim", ()))
