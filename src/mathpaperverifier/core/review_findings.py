"""Bind negative judgments to their own evidence, before and after adjudication."""
from .fidelity import DIFFERENCES
from .obligations import citation_goal_id
from .source_access import CITATION_ASPECTS

POSITIVES = frozenset({"consistent", "valid", "minor_completion", "not_applicable"})


def positive_decisions(role):
    return POSITIVES | {"alternative"} if role == "proof_review" else POSITIVES


def citation_finding(item, aspect, finding, use=None):
    if finding.get("kind") != "citation" or finding.get("use") != item:
        return False
    if use and use["node"] != finding.get("node"):
        return False
    if aspect == "citation_source" or (use and use["role"] == "background"):
        return finding.get("scope") == "source" and bool(finding.get("source"))
    if not use and aspect == "citation" and finding.get("scope") == "source":
        return bool(finding.get("source"))
    if finding.get("scope") != "citation":
        return False
    certificate = finding.get("certificate") or ""
    target = use or {"id": item}
    consequence = certificate == citation_goal_id(target)
    premise = (certificate in {citation_goal_id(use, p) for p in use["premises"]} if use
               else certificate.startswith(citation_goal_id(target, "")))
    return ((aspect != "citation_premises" and consequence) or
            (aspect != "citation_consequence" and premise))


def matches(item, aspect, finding, *, uses=None):
    """Use structured IDs. Both theorem and step IDs can themselves contain '/'."""
    node = finding.get("node")
    if aspect in CITATION_ASPECTS:
        return citation_finding(item, aspect, finding, (uses or {}).get(item))
    if aspect.startswith("prior_"):
        return (finding.get("kind") == "literature" and finding.get("component") == "prior:" + item
                and item.startswith((finding.get("contribution") or "") + "/"))
    if aspect == "original_step":
        return (finding.get("kind") == "proof" and finding.get("scope") in {"proof_step", "source"}
                and finding.get("step") and item == node + "/" + finding["step"])
    if aspect == "contribution":
        return finding.get("scope") == "contribution" and finding.get("contribution") == item
    if aspect in {"local_goal", "context_availability"}:
        return bool(finding.get("certificate") and item == node + "/" + finding["certificate"])
    if aspect in {"original_proof", "proof_route"}:
        return node == item and finding.get("kind") in {"proof", "citation"}
    if aspect in {"direct", "round_trip", "model", "quantifiers", "construction", "scope", "clauses", "nonvacuity"}:
        return node == item and finding.get("kind") == "statement"
    return item == node


def uncovered(role, review, inputs=None, *, confirmed=None, citation_context=None):
    """Return only missing obligations. Dependency differences have a dedicated
    step/edge and repair check in fidelity_status.
    """
    findings = [f for f in review.get("findings", ()) if confirmed is None or f["id"] in confirmed]
    graph = None
    uses = {u["id"]:u for u in citation_context["uses"]} if citation_context else None
    allowed = positive_decisions(role)
    for row in review.get("checks", ()):
        item, aspect = row["item"], row["aspect"]
        if row["decision"] in allowed or aspect in DIFFERENCES or row["decision"] == "unresolved":
            continue
        if role == "graph_review" and aspect in {"coverage", "dependency_role"}:
            # Partial preflights lack the complete independent census.
            if not inputs or "independent_inventory" not in inputs:
                continue
            if graph is None:
                from .graph_disputes import GraphSubjects
                graph = GraphSubjects(inputs, review)
            covered = any(graph.covers(item, aspect, f) for f in findings)
        elif aspect.startswith(("repair_", "historical_")) or aspect in {
                "publication_date", "problem_scope", "interface_revision"}:
            # These are record IDs rather than node IDs.
            covered = any(f.get("component") == item for f in findings)
        else:
            if inputs and aspect in CITATION_ASPECTS and uses is None:
                uses = {u["id"]: u for u in inputs["inventory"]["result"]["data"]["citation_uses"]}
            covered = any(matches(item, aspect, f, uses=uses) for f in findings)
        if not covered:
            yield item, aspect
