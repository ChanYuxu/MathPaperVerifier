"""One pass over documentary evidence before a literature author hands it off.

The current acceptance policy owns the substantive blockers. These observations
never publish a verdict, replace a primary source or approve a Lean comparison.
"""
from jsonschema import Draft202012Validator

from ..core.evidence_dates import validate_evidence_date
from ..core.files import file_binding, inside
from ..core.policy import (contribution_kinds, data, historical_limits, literature_document,
                           payload_path, source_span, validate_comparison_links, validate_literature_evidence)
from ..core.schema_diagnostics import explain
from ..core.schemas import SCHEMAS
from .final_delta import historical_works
from .history import comparison_kit


def preview(candidate, context):
    """Report independent defects together, and distinguish open math from bad transport."""
    inventory = data(context.inputs, "inventory")
    contributions = {row["id"] for row in inventory["contributions"]}
    problems = {row["id"]: row for row in inventory["problems"]}
    nodes = {row["id"] for row in inventory["nodes"]}
    novelty = context.config["check_novelty"]
    errors, blockers, units = [], [], {}
    schema_errors = sorted(Draft202012Validator(SCHEMAS["literature"]).iter_errors(candidate),
                           key=lambda err: str(err.path))
    invalid = set()
    for issue in schema_errors:
        path = list(issue.absolute_path)
        # One malformed prior should not suppress diagnostics for the other
        # works compared against that same contribution.
        nested = len(path) >= 4 and path[2] in {"priors", "parts"} and isinstance(path[3], int)
        invalid.add(tuple(path[:4 if nested else 2]))
        errors.append({"path": path, "message": explain([issue])})

    def report(path, message, *, target=None):
        errors.append({"path": path, "message": message, **({"item": target} if target else {})})

    def check(path, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (ValueError, OSError) as exc:
            report(path, str(exc))
            return None

    def entries(group, parent=(), record=candidate):
        rows = record.get(group) if isinstance(record, dict) else None
        if not isinstance(rows, list):
            return
        for i, row in enumerate(rows):
            prefix = (*parent, group, i)
            if prefix not in invalid:
                yield list(prefix), row

    def unique_ids(pairs, expected=None, *, path):
        found = set()
        for location, row in pairs:
            iid = row["id"]
            if iid in found:
                report(location + ["id"], "Duplicate identifier.", target=iid)
            found.add(iid)
            if expected is not None and iid not in expected:
                report(location + ["id"], "Not present in the frozen registry.", target=iid)
        if expected is not None and not any(key[:-1] == tuple(path) for key in invalid):
            for iid in sorted(expected - found):
                report(path, "Required item is missing.", target=iid)

    def primary(path, row, fields):
        documents = {}
        for field in fields:
            if not row[field]:
                continue
            source = row[field]
            location = path + [field, "file"]
            document = check(location, literature_document, context.work, source["file"])
            if document is not None:
                documents[field] = check(location, file_binding, document)
            for key in ("locator", "excerpt"):
                if not source[key].strip():
                    report(path + [field, key], "Identify the exact published passage.")
        return documents

    def hold(key, path, message):
        blockers.append({"item": key, "path": path, "message": message})

    searches, claims, comparisons, questions = (list(entries(key)) for key in
                                                 ("searches", "claims", "comparisons", "problem_reviews"))
    unique_ids(claims, contributions, path=["claims"])
    unique_ids(comparisons, path=["comparisons"])
    unique_ids(questions, set(problems) if novelty else None, path=["problem_reviews"])
    coverage = set()
    for path, row in searches:
        check(path + ["date"], validate_evidence_date, row["date"])
        declared = set(row.get("claims", contributions))
        for unknown in sorted(declared - contributions):
            report(path + ["claims"], "Unregistered contribution in search scope.", target=unknown)
        coverage.update(declared)
    if novelty:
        for missing in sorted(contributions - coverage):
            report(["searches"], "Supply a scoped or common search for this contribution.", target=missing)

    by_id = {row["id"]: row for _, row in comparisons}
    prior_origins = {key: "comparison" for key in by_id}
    for path, claim in claims:
        cid = claim["id"]
        if claim.get("kind_correction"):
            check(path + ["kind_correction"], contribution_kinds, inventory, {"claims": [claim]})
        bridge = by_id.get(claim.get("comparison"))
        check(path + ["comparison"], validate_comparison_links,
              {"claims": [claim], "comparisons": [bridge] if bridge else []})
        if claim["decision"] == "prior_result" and not claim["priors"]:
            report(path + ["priors"], "A confirmed precedent needs primary evidence.", target=cid)
        if novelty and claim["decision"] == "outside_scope":
            report(path + ["decision"], "The authorized comparison cannot be dropped.", target=cid)
        for field in ("decision", "adequacy"):
            if claim[field] == "unresolved":
                hold(cid, path + [field], "The contribution still needs a supported judgment.")
        priors = list(entries("priors", path, claim))
        unique_ids(priors, path=path + ["priors"])
        for location, prior in priors:
            key = cid + "/" + prior["id"]
            if key in prior_origins:
                report(location + ["id"], f"Ambiguous priors review ID {key!r}. Already used by {prior_origins[key]}. "
                       "Choose distinct IDs.", target=key)
            else:
                prior_origins[key] = (cid, prior["id"])
            check(location + ["publication_date"], validate_evidence_date, prior["publication_date"], publication=True)
            files = primary(location, prior, ("date_source", "statement_source", "proof_source"))
            units.setdefault(key, {"evidence": {"prior": prior, "files": files}})
            for reason in historical_limits(claim, prior):
                hold(key, location, reason)

    for path, problem in questions:
        primary(path, problem, ("source",))
        if problem["id"] not in problems:
            if not novelty:
                report(path + ["id"], "Unregistered original problem.", target=problem["id"])
            continue
        parts = list(entries("parts", path, problem))
        unique_ids(parts, {part["id"] for part in problems[problem["id"]]["parts"]}, path=path + ["parts"])
        for location, part in parts:
            key = problem["id"] + "/" + part["id"]
            if set(part["nodes"]) - nodes or (part["decision"] == "covered" and not part["nodes"]):
                report(location + ["nodes"], "A covered part needs actual registered nodes.", target=key)
            if part["decision"] == "unresolved":
                hold(key, location + ["decision"], "The original problem's coverage remains open.")

    for path, row in comparisons:
        check(path + ["publication_date"], validate_evidence_date, row["publication_date"], publication=True)
        files = primary(path, row, ("publication_source", "prior_source", "proof_source"))
        if row["target_claim"] not in contributions:
            report(path + ["target_claim"], "Unknown historical comparison target.", target=row["target_claim"])
        source = check(path + ["project"], inside, context.work, row["project"])
        if source is not None:
            check(path + ["project"], comparison_kit, row, source)
        intake = data(context.inputs, "intake")
        manuscript = payload_path(context.inputs, "intake", intake["view"])
        check(path + ["target_source"], source_span, row["target_source"], manuscript)
        units[row["id"]] = {"evidence": {"comparison": row, "files": files}}

    # The original policy has the last word, including any future requirements.
    if not errors:
        check([], validate_literature_evidence, candidate, context)
    shared = sorted(sorted(group) for group in historical_works(units).values() if len(group) > 1)
    blocked = {row["item"] for row in blockers}
    related = sorted({key for group in shared if not blocked.isdisjoint(group) for key in group} - blocked)
    return {"ok": not errors, "searches": len(searches), "contributions": len(claims),
            "historical_comparisons": len(comparisons), "publication": False, "errors": errors,
            "ready_for_review": not (errors or blockers), "acceptance_blockers": blockers,
            "shared_evidence": shared, "related_items_to_check": related, "independent_review_required": True}
