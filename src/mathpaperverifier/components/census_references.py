"""Re-read a contested source observation without showing the registry author's position."""
from pathlib import Path

from ..core.contracts import ContractError, digest, load_json, require
from ..core.files import inside, file_sha256
from ..core.review_reuse import sessions


RECEIPT = "checks/census-reference-reading.json"


def subjects(census, numbers):
    refs = census["references"]
    require(all(type(n) is int and 1 <= n <= len(refs) for n in numbers),
            "An independent reference number is outside the original census.")
    return [{"number":n,"target":refs[n-1]["target"],"source":refs[n-1]["source"]}
            for n in sorted(set(numbers))]


def contested(inputs, review, history=()):
    """Return only uniquely located, explicitly disputed census reference roles."""
    from .graph_evidence import ReviewEvidence
    cases = {c["item"] for c in review.get("checks",[]) if c["aspect"] == "dependency_role"
             and c["item"].startswith("census-reference:") and c["decision"] == "different"}
    if not cases:
        return []
    evidence = ReviewEvidence(inputs)
    visited = {digest(row) for event in history
               for scope in [(event.get("review") or {}).get("source_census_recheck") or {}]
               if scope.get("intake_sha256") == evidence.edition["intake"]
               for row in scope.get("reference_targets",[])}
    found = []
    for key in sorted(cases & evidence.reference_occurrences.keys()):
        ref = evidence.observed_references[key]
        uses = evidence.reference_occurrences[key]
        if not any(r["resolution"].get("role") != ref["role"] for r in uses):
            continue
        if not any(f.get("source") and f.get("node") in {r["node"] for r in uses}
                   and evidence.intersects(f["source"],ref["source"]) for f in review.get("findings",[])):
            continue
        n = int(key.split(":")[1])
        if digest(subjects(evidence.census,[n])[0]) not in visited:
            found.append(n)
    return sorted(found)


def validate_reading(original, revised, targets):
    """Protect every source, target and index. Only role and reason may change."""
    a,b = original["references"],revised["references"]
    chosen = {row["number"] for row in targets}
    require(targets == subjects(original,chosen) and len(b) == len(a),
            "The assigned independent reference list changed.")
    for n,(prior,current) in enumerate(zip(a,b,strict=True),1):
        if n not in chosen:
            require(prior == current, f"Preserve unassigned census reference {n}.")
            continue
        require({**prior,"role":current.get("role"),"reason":current.get("reason")} == current
                and current.get("role") in {"statement","proof","background"}
                and isinstance(current.get("reason"),str) and current["reason"].strip()
                and current["reason"].strip() != prior["reason"].strip(),
                f"Give a fresh source-based reason for census reference {n}, preserving the exact occurrence and target.")


def receipt(scope, previous, candidate, reader):
    """Bind both classifications to the original census. No program-selected role."""
    old = previous["result"]["data"]["references"]
    return {"schema":"mpv-independent-reference-reading/1","scope":scope,"reader":reader,
            "before":previous["attempt"],"previous_manifest":previous["manifest"]["sha256"],
            "observations":[{"number":r["number"],"before":old[r["number"]-1],
                             "after":candidate["references"][r["number"]-1]} for r in scope["reference_targets"]]}


def verified_reading(previous, current, intake):
    """A changed reference is never an ordinary append-only census extension."""
    from .census_recheck import scope_digest, validate_supplement
    try:
        if RECEIPT not in current["manifest"].get("files",{}):
            return []
        root = Path(current["artifact"])
        path = inside(root,RECEIPT)
        require(file_sha256(path) == current["manifest"]["files"][RECEIPT]["sha256"],
                "Reference re-reading receipt changed.")
        record = load_json(path)
        scope,old,new = record["scope"],previous["result"],current["result"]
        reader = new.get("session_id")
        lineage = {r["node"]:r["current_binding"] for r in new.get("reused_items",[])
                   if r["role"] == "independent_inventory"}
        require(scope["scope_sha256"] == scope_digest(scope) and scope["intake_sha256"] == intake
                and scope["previous_attempt"] == previous["attempt"]
                and scope["previous_manifest"] == previous["manifest"]["sha256"]
                and old["data"]["census_kind"] == "source-first/1"
                and reader and reader not in sessions(old) and sessions(old) <= sessions(new)
                and lineage == {n["id"]:digest(n) for n in old["data"]["nodes"]}
                and record == receipt(scope,previous,new["data"],reader),
                "Reference re-reading is not bound to the original census and producer.")
        validate_supplement(new["data"],scope,old)
        return [f"census-reference:{row['number']}" for row in scope["reference_targets"]]
    except (ContractError, KeyError, IndexError, TypeError, OSError, ValueError):
        return []


def affected(references, old, new, keys, owners, after_owners):
    """Reopen every consumer and role at these sites, including joint proof uses."""
    from ..core.obligations import PASSAGE_REVIEW
    forced = {("task_scope","coverage")}
    for ev, table in ((old,owners),(new,after_owners)):
        if not set(references) <= ev.reference_occurrences.keys():
            return None
        touched = {r["node"] for key in references for r in ev.reference_occurrences[key]}
        for item,aspect in keys:
            if (item in references or item.startswith("census-section:") or table.get((item,aspect)) in touched
                    or any(r["node"] in touched for r in ev.reference_occurrences.get(item,[]))
                    or (aspect == PASSAGE_REVIEW and any(r["node"] in touched for r in ev.passages[item]["uses"]))):
                forced.add((item,aspect))
    return forced
