"""Lossless indexed transport for an explicitly decided review checklist."""
from collections import Counter
from pathlib import Path

from ..core.contracts import ContractError, digest, load_json, require, digest_without, index_by_id
from ..core.files import inside, file_sha256, read_json_at
from ..core.pdf_anchors import requested_ranges, verified_request
from ..core.schemas import NULL_TEXT, SCHEMAS, STRINGS, TEXT, arr, obj, validate


def schema(base, *, link_census=False, read_only=False):
    if read_only:
        from copy import deepcopy
        base = deepcopy(base)
        base["properties"]["findings"]["items"]["properties"]["registry_edits"]["maxItems"] = 0
    properties = base["properties"]
    check = properties["checks"]["items"]["properties"]
    numbered = {"type": "array", "minItems": 3, "maxItems": 3, "items": False,
                "prefixItems": [{"type": "integer", "minimum": 1}, check["decision"], check["reason"]]}
    compact = {**properties, "checks": arr(numbered), "checklist_sha256": TEXT}
    # Preserve optional metadata on both indexed formats.
    required = [*base["required"], "checklist_sha256"]
    formats = [base, obj(compact, required)]
    if link_census:
        paired = {"type": "array", "minItems": 6, "maxItems": 6, "items": False,
                  "prefixItems": [*numbered["prefixItems"], NULL_TEXT, STRINGS, NULL_TEXT]}
        formats.append(obj({**{key: value for key, value in compact.items() if key != "matches"},
                            "census_matches": arr(paired)}, [key for key in required if key != "matches"] + ["census_matches"]))
    return {"anyOf": formats}


def checklist(assigned):
    rows = [{"id": i, "item": item, "aspect": aspect} for i, (item, aspect) in enumerate(sorted(assigned), 1)]
    return {"sha256": digest(rows), "rows": rows}


class ChecklistError(ContractError):
    """Structured preview diagnostics. Never used to fill in a missing judgment."""
    def __init__(self, message, **details):
        super().__init__(message)
        self.diagnostics = {**details, "publication": False}


def preview_rows(payload, index):
    """Report all invalid IDs before expansion, with no inferred group decisions."""
    if "checklist_sha256" not in payload:
        return
    if payload["checklist_sha256"] != index["sha256"]:
        raise ChecklistError("Compact review refers to a different assigned checklist.",
                             stale_checklist=True, expected_sha256=index["sha256"])
    ids = Counter(row[0] for field in ("checks", "census_matches") for row in payload.get(field, []))
    known = {row["id"] for row in index["rows"]}
    repeated, unexpected = sorted(i for i, n in ids.items() if n > 1), sorted(ids.keys() - known)
    missing = sorted(known - ids.keys()) if not (payload.get("confirmed_dependency_groups") or payload.get("context_reviews")) else []
    if repeated or unexpected or missing:
        raise ChecklistError("Correct the indexed review coverage. Preserve each independent judgment.",
                             missing_ids=missing, repeated_ids=repeated, unexpected_ids=unexpected)


def preview_expanded(checks, expected):
    counts = Counter(checks)
    if len(checks) != len(expected) or counts.keys() != expected:
        raise ChecklistError("The submitted review does not cover the exact assigned checks.",
                             missing=sorted(expected - counts.keys()), unexpected=sorted(counts.keys() - expected),
                             repeated=sorted(key for key, count in counts.items() if count > 1))


def check_graph_closure(review, inputs):
    """Use the publication rule on the entire census, including new objections."""
    from ..core.policy import validate_review_disposition
    try:
        validate_review_disposition("graph_review", review, inputs=inputs)
    except ContractError as error:
        if review.get("verdict") != "completed_with_findings":
            raise
        from ..core.graph_disputes import GraphSubjects
        from ..core.review_findings import uncovered
        subjects = GraphSubjects(inputs, review)
        missing = [subjects.describe(*key) for key in uncovered("graph_review", review, inputs)]
        if not missing:
            raise
        raise ChecklistError(str(error), unbound_graph_judgments=missing,
            finding_action="Recheck the listed occurrences and owners. Keep the original findings. "
                           "Bind each adverse judgment to evidence at its own occurrence, including any "
                           "consequence of an earlier error. Do not extend an unrelated span or change a "
                           "judgment just to pass. Run preflight again here or return blocked.") from error


def preview_decisions(work, request, review, report):
    if request.get("adjudication"):
        from ..core.disputes import validate_decisions
        try:
            prior = read_json_at(work, "dispute-request.json")
            inputs = None
            if prior.get("job") == "graph_review":
                from .graph_witness import evidence_inputs
                manifests = {k: v["manifest_sha256"] for k, v in prior["current_inputs"].items()}
                inputs = evidence_inputs(request, manifests)
                require(all(request["inputs"][k].get("manifest_sha256") == manifests[k] for k in inputs),
                        "Graph preflight refers to a different frozen evidence version.")
                if signature := request.get("task",{}).get("options",{}).get("adjudication_scope_sha256"):
                    from . import graph_adjudication as ga
                    packet = read_json_at(work, ga.PACKET)
                    require(signature == packet["sha256"] == digest_without(packet, "sha256")
                            and digest(prior) == packet["request_sha256"], "Stale adjudication assignment.")
                    evidence = []
                    decisions = read_json_at(work, ga.ANSWER)
                    review, kept = ga.expand(packet,decisions,review,inputs,evidence=evidence)
                    conditional = {n for s in packet.get("interfaces",[]) if s["anchors"] for n in s["members"]}
                    report.update(assembled_checks=len(review["checks"]),retained_checks=len(kept),
                                  conditional_checks=sum(r["id"] in conditional for r in kept),
                                  within_theorem=sum(r["mode"]=="local" for r in kept),
                                  boundary_reviews=len(decisions.get("boundaries",[])),
                                  page_reviews=len(decisions.get("pages",[])),
                                  explicit_responses=len(review["checks"])-len(kept),
                                  evidence_updates=dict(Counter(r["mode"] for r in evidence)))
                check_graph_closure(review, inputs)
            validate_decisions(read_json_at(work, "adjudication.json"), prior, review, inputs=inputs)
        except (ValueError, OSError, KeyError, TypeError) as error:
            if isinstance(error, ChecklistError):
                report.update(ok=False, adjudication_error=str(error), **error.diagnostics)
                return report
            report.update(ok=False, adjudication_error=str(error),
                          adjudication_action="Check every listed owner and passage in the source, correct any "
                          "clerical errors and repeat preflight here. If still unresolved, preserve the issues and return blocked.")
    return report


def expand(payload, index):
    if "checklist_sha256" not in payload:
        return payload
    require(payload["checklist_sha256"] == index["sha256"], "Compact review refers to a different assigned checklist.")
    enabled = index_by_id(index["rows"])
    checks = []
    def entry_for(number, decision, reason):
        require(number in enabled, "The checklist ID is unknown or repeated.")
        entry = enabled.pop(number)
        checks.append({"item": entry["item"], "aspect": entry["aspect"], "decision": decision, "reason": reason})
        return entry

    for number, decision, reason in payload["checks"]:
        entry_for(number, decision, reason)
    matches = list(payload.get("matches", []))
    for number, decision, reason, node, obligations, match_reason in payload.get("census_matches", []):
        entry = entry_for(number, decision, reason)
        require(entry["aspect"] == "coverage" and entry["item"].startswith("census:"),
                "A combined census match must name an assigned census observation.")
        matches.append({"observed": entry["item"].removeprefix("census:"), "node": node, "checks": obligations,
                        "reason": reason if match_reason is None else match_reason})
    # For a terminal dependency group the canonical validator also requires an
    # explicit group confirmation for every remaining assigned item.
    return {**{key: value for key, value in payload.items() if key not in {"checklist_sha256", "census_matches"}},
            "checks": checks, **({"matches": matches} if "matches" in payload or "census_matches" in payload else {})}


def preview_source_edits(inventory, view, findings):
    """Dry run the real registration rules on exactly this reviewer's proposals.

    An objection remains an objection even if it has no applicable patch.
    Never assign a favorable decision or change an edit to make it fit.
    """
    from ..core.policy import validate_inventory
    from .registry_edits import compatible_suggestions

    rows = [f for f in findings if f.get("registry_edits") and not f.get("pdf_locator_parts")]
    _, applied, pending = compatible_suggestions(inventory, rows, view, lambda value: validate_inventory(value, view))
    return {"eligible_proposals": len(rows), "locally_applicable": sorted({e["finding"] for e in applied}),
            "requires_attention": pending, "publication": False,
            "scope": "This review assignment only. The combined, independently checked manuscript remains authoritative."}


def check_locator_passages(inventory, view, findings):
    """Page requests cannot express two different passages with one source."""
    from ..core.source import passage_identity
    nodes = index_by_id(inventory["nodes"])
    fields = {"statement":"source", "proof":"proof_source"}
    problems = []
    for finding in findings:
        require(requested_ranges(finding), "Give one exact physical PDF range for each requested part.")
        submitted = passage_identity(finding["source"], view)
        node = nodes.get(finding["node"], {})
        mismatch = []
        for part in finding["pdf_locator_parts"]:
            span = node.get(fields[part])
            if not span or passage_identity(span, view) != submitted:
                mismatch.append({"part":part, "registered_source":span})
        if mismatch:
            problems.append({"finding": finding["id"], "mismatch": mismatch,
                "action":"Give a separate finding per exact source span, even on the same page. "
                         "If the registered span itself is wrong, retain a source objection without PDF-only fields."})
    return problems


def preflight_graph_candidate(work, filename):
    """Check an unsubmitted graph review's transport and exact assignment."""
    index = load_json(work / "review-index.json")
    request = load_json(work / "request.json")
    require(request["task"]["role"] == "graph_review", "This preflight is for source-graph reviews.")
    template = load_json(work / "review-template.json")
    rows = {(row["item"], row["aspect"]) for row in template["checks"]}
    require(index == checklist(rows), "The graph checklist does not match the assigned template.")
    payload = read_json_at(work, filename)
    from . import graph_delta
    contract = schema(SCHEMAS["graph_review"], link_census=True,
                      read_only=request["task"].get("options", {}).get("source_reader_only", False))
    signature = request["task"].get("options", {}).get("graph_context_sha256")
    changes = load_json(work / graph_delta.PACKET) if signature else None
    if signature:
        require(changes["sha256"] == signature, "Graph comparison packet differs from the assignment.")
        graph_delta.validate_objections(work, changes)
        contract = graph_delta.extend_schema(contract)
    if assignment := request["task"].get("options", {}).get("argument_sha256"):
        from . import argument_review
        packet = read_json_at(work, argument_review.PACKET)
        argument_review.verify(packet, assignment, index, changes)
        argument_review.check_files(work, packet)
        if book := request.get("argument_book"):
            from .argument_book import FILE
            require(book.get("file")==FILE and file_sha256(inside(work,FILE))==book.get("sha256"),
                    "Assigned mathematical reading changed. Restore the original worker input.")
        validate(payload, argument_review.extend_schema(contract))
        payload, _joint_answers = argument_review.expand(payload, packet, index, changes)
    validate(payload, contract)
    preview_rows(payload, index)
    result = expand(payload, index)
    selection_inputs = None
    if changes and any("witness" in row for group in result.get("context_reviews",[]) for row in group["rows"]):
        from .graph_witness import evidence_inputs
        selection_inputs = evidence_inputs(request,changes["inputs"])
    result, _ = graph_delta.expand(result, changes, index, inputs=selection_inputs)
    validate(result, SCHEMAS["graph_review"])
    checks = [(row["item"], row["aspect"]) for row in result["checks"]]
    preview_expanded(checks, rows)
    from ..core.policy import unknown_graph_owners, validate_graph_matches, validate_review_disposition

    binding = load_json(work / "census-matching.json")
    require(binding["observations"].keys() == {row["observed"] for row in template["matches"]},
            "The graph matching data does not agree with the assigned template.")
    validate_graph_matches(result["matches"], binding)
    if (result["verdict"] in {"passed", "completed_with_findings"} or
            (assignment and _joint_answers)) and (locked := binding.get("retained_sibling_checks")):
        from .graph_review import validate_retained_clause_context
        validate_retained_clause_context(result["matches"], locked)
    validate_review_disposition("graph_review", result)
    impact = request["task"].get("options",{}).get("impact_sha256")
    if impact and result["verdict"] in {"passed","completed_with_findings"}:
        from .graph_continuity import validate_impact
        packet = read_json_at(work, "coverage-impact.json")
        require(packet["sha256"]==impact, "Different coverage impact assignment.")
        validate_impact(packet,read_json_at(work, "coverage-impact-answer.json"))
    report = {"ok": True, "checks": len(checks), "census_matches": len(result["matches"]), "publication": False}
    if bad := unknown_graph_owners(result["findings"], binding["checks_by_node"]):
        report.update(ok=False, unknown_finding_owners=bad,
                      owner_action="Use the affected registered node from checks_by_node with the original source. "
                                   "Never invent an owner for a missing item. If none applies, keep the scope blocked.")
    missing = [[r["item"], r["aspect"]] for r in result["checks"]
               if r["decision"] == "not_applicable" and r["aspect"] in {"inventory", "dependencies", "coverage"}]
    if missing and result["verdict"] == "needs_revision":
        report.update(ok=False, undecided_mandatory_rows=missing,
                      action="Give an evidence-based decision for each mandatory row. A verified exclusion "
                             "or repetition needs a reason. Preserve all uncertainties as unresolved or adverse findings.")
    inputs = request.get("inputs", {})
    if result["findings"] and inputs.get("intake", {}).get("artifact"):
        from ..core.source_locators import normalize_findings
        from ..core.policy import source_span
        root = Path(inputs["intake"]["artifact"])
        view = inside(root, read_json_at(root, "component-result.json")["data"]["view"])
        if changes := normalize_findings(result["findings"], view):
            report["automatic_locator_corrections"] = changes
        for row in result["findings"]:
            if row.get("source"):
                try:
                    source_span(row["source"], view)
                except (ContractError, OSError) as error:
                    report["ok"] = False
                    report.setdefault("unbound_source_findings", []).append({"id":row["id"], "reason":str(error)})
    if (request.get("assigned_source_evidence") and any("/step:" in m["observed"] for m in result["matches"])
            and all(inputs.get(k, {}).get("artifact") for k in ("inventory", "independent_inventory"))):
        from .graph_witness import anchor_cues
        def record(name):
            return read_json_at(Path(inputs[name]["artifact"]), "component-result.json")["data"]
        notices = anchor_cues(record("independent_inventory"), record("inventory"), result["matches"])
        if notices:
            report.update(census_location_cues=notices, census_action=(
                "Check the resolved ID against the written step and its related matches. A nonlocal check can "
                "be right. Explain the connection in the match reason or correct the ID and preflight again. "
                "Line overlap is only a navigation cue. Never accept or replace a goal from this alone."))
    if (any(f.get("registry_edits") for f in result["findings"]) and
            all(inputs.get(k, {}).get("artifact") for k in ("inventory", "intake"))):
        inventory = read_json_at(Path(inputs["inventory"]["artifact"]), "component-result.json")["data"]
        root = Path(inputs["intake"]["artifact"])
        view = inside(root, read_json_at(root, "component-result.json")["data"]["view"])
        report["edit_preview"] = preview_source_edits(inventory, view, result["findings"])
    if any(edit["operation"] == "register_premise" for finding in result["findings"]
           for edit in finding.get("registry_edits", [])):
        from .registry_edits import premise_edit_diagnostics
        artifact = Path(request["inputs"]["inventory"]["artifact"])
        inventory = read_json_at(artifact, "component-result.json")["data"]
        errors = premise_edit_diagnostics(inventory, result["findings"])
        if errors:
            report.update(ok=False, premise_origin_errors=errors)
    incomplete = [row["id"] for row in result["findings"]
                  if row.get("pdf_locator_parts") and not requested_ranges(row)]
    if incomplete:
        report.update(ok=False, unbound_locator_findings=incomplete,
                      locator_action="Bind each part to an exact source and physical PDF range. For a disputed "
                                     "passage or mathematical objection, retain it as a separate source finding.")
    locator_findings = [row for row in result["findings"] if row.get("pdf_locator_ranges")]
    if locator_findings:
        intake = request["inputs"]["intake"]
        artifact = Path(intake["artifact"])
        source = read_json_at(artifact, "component-result.json")["data"]
        view = inside(artifact, source["view"])
        packet = read_json_at(work, request["assigned_source_evidence"])
        inventory_file = inside(Path(inputs["inventory"]["artifact"]), "component-result.json")
        errors = check_locator_passages(load_json(inventory_file)["data"], view, locator_findings)
        if errors:
            report.update(ok=False, locator_passage_errors=errors)
        diagnostics = []
        for finding in locator_findings:
            require(requested_ranges(finding), "Give one exact physical PDF range for each requested part.")
            if verified_request(finding, packet["pdf_anchors"], view):
                diagnostics.append({"finding": finding["id"], "status": "already_verified",
                                    "action": "Recheck the assigned judgments with the existing physical page range."})
        if diagnostics:
            # A verified physical span says nothing about the mathematical
            # reading. Require a new decision, never erase the objection.
            report.update(ok=False, locator_action="Read the existing exact binding. If its scope is wrong, "
                          "give an ordinary source objection. Reassess these IDs before submitting.")
        report["locator_diagnostics"] = diagnostics
    if (binding.get("whole") and not request.get("adjudication") and report["ok"]
            and result["verdict"] == "completed_with_findings"):
        from .graph_witness import evidence_inputs
        check_graph_closure(result, evidence_inputs(request, {k: v["manifest_sha256"] for k, v in inputs.items()}))
    return preview_decisions(work, request, result, report)

def preflight_review_candidate(work, filename):
    """Check indexed rows and the explicit verdict before publication."""
    from ..core.policy import validate_review_disposition
    from .final_dependency_review import expand_confirmations

    request = read_json_at(work, "request.json")
    role = request["task"]["role"]
    require(role in {"statement_review", "proof_review", "final_review", "written_proof_review"},
            "Select an independent written, Lean or final evidence review.")
    index = read_json_at(work, "review-index.json")
    expected = {(row["item"], row["aspect"]) for row in index["rows"]}
    require(index == checklist(expected), "The indexed review checklist changed.")
    payload = read_json_at(work, filename)
    validate(payload, read_json_at(work, "candidate-schema.json"))
    preview_rows(payload, index)
    result = expand(payload, index)
    if "confirmed_dependency_groups" in result:
        groups = read_json_at(work, "dependency-review-groups.json")
        expand_confirmations(result, groups)
    rows = [(row["item"], row["aspect"]) for row in result["checks"]]
    preview_expanded(rows, expected)
    if role == "written_proof_review":
        require(index["sha256"] == request.get("written_checklist_sha256"),
                "The assigned written checklist changed.")
        validate(result, SCHEMAS[role])
        require(all(aspect in {"original_proof", "original_step"} for _, aspect in expected),
                "A written review covers original items and steps only.")
        return {"ok": True, "publication": False, "rows": len(rows),
                "checklist_sha256": index["sha256"],
                "message": "Structure checked. The decisions remain the independent reader's responsibility."}
    report = preview_decisions(work, request, result, {"ok": True, "publication": False})
    if role == "final_review":
        from ..core.policy import validate_interface_decisions
        try:
            validate_interface_decisions(result, {item for item, aspect in expected if aspect == "interface_revision"})
        except ContractError as error:
            report.update(ok=False, interface_revision_error=str(error))
    owners = None
    if role == "final_review" and request.get("finding_owners"):
        from ..core.policy import finding_errors
        owners = read_json_at(work, request["finding_owners"])
        errors = finding_errors(result["findings"], owners)
        if errors:
            report.update(ok=False, finding_errors=errors)
    try:
        disposition = validate_review_disposition(role, result, owners=owners)
    except ContractError as error:
        from ..core.review_findings import positive_decisions
        positive = positive_decisions(role)
        from ..core.fidelity import DIFFERENCES
        differences = [{key: row[key] for key in ("item", "aspect", "decision")}
                       for row in result["checks"] if row["decision"] not in positive or
                       (row["aspect"] in DIFFERENCES and
                        (row["decision"] not in {"consistent", "valid"} or not row["reason"].strip()))]
        return {**report, "ok": False, "error": str(error), "adverse_checks": differences}
    if role == "proof_review" and request.get("proof_repair_inventory"):
        from ..core.dispositions import validate_repair_review

        binding = read_json_at(work, request["proof_repair_inventory"])
        missing = validate_repair_review(result, binding["repairs"], binding["nodes"])
        if missing and disposition is None:
            return {**report, "ok": False, "error": "The proof author must supply the required version-bound repair records.",
                    "missing_proof_repair_records": missing, "rework_category": "proof", "publication": False}
    open_judgments = [{"item": row["item"], "aspect": row["aspect"], "reason": row["reason"]}
                      for row in result["checks"] if row["decision"] == "unresolved"]
    return {**report, "checks": len(rows),
            **({"open_judgments": open_judgments} if open_judgments else {})}
