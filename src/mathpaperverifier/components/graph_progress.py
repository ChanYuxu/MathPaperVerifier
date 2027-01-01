"""Review workload and recurrence diagnostics. No field is an acceptance signal."""
from collections import Counter, defaultdict
from ..core.contracts import require
from ..core.source import passage_identity


def open_sections(prior, keys):
    return [row for record in prior.values() for row in record["candidate"]["checks"]
            if (row["item"], row["aspect"]) in keys and row["item"].startswith("census-section:")
            and row["decision"] not in {"consistent","valid"}]


def reading_order(index, positions, analysis):
    """One visit per source starting line within a shard. No implicit verdicts."""
    notes = {tuple(r["key"]):r for r in analysis.get("rows", [])}
    positions_by_line = defaultdict(list)
    for row in index["rows"]:
        key = row["item"],row["aspect"]
        change = notes.get(key,{})
        guards = change.get("guards", [])
        # Do not pass on a prior editor's answer or match, even implicitly.
        reason = "independent_read" if "independence" in guards else change.get("reason","read")
        positions_by_line[positions.get(key,("",0))].append([row["id"],reason])
    groups = [{"file":file,"line":line,"rows":rows}
              for (file,line),rows in sorted(positions_by_line.items())]
    return {"checklist_sha256":index["sha256"], "positions":groups,
            "guide":"[ID, reason] in reading order. Line 0 is global. Verify each full span, judgment and link."}


def round_summary(required, assigned, retained, analysis, previous, current, view):
    from .graph_review import finding_identity
    fresh = set().union(*assigned.values())
    kept = {tuple(k) for record in retained.values() for k in record["rows"]}
    require(fresh.isdisjoint(kept) and fresh | kept == required
            and sum(len(r["rows"]) for r in retained.values()) == len(kept)
            and sum(map(len,assigned.values())) == len(fresh), "Review coverage accounting disagrees.")
    notes = {tuple(r["key"]):r for r in analysis.get("rows", [])}
    def classify(key):
        row = notes.get(key, {})
        if "independence" in row.get("guards", []):
            return "independence"
        return row.get("reason","whole_read")
    causes = Counter(map(classify,fresh))
    def site(f):
        if not f.get("source"):
            return None
        try:
            return (f["node"], passage_identity(f["source"], view))
        except (ValueError, OSError, KeyError, TypeError):
            return None
    locations = defaultdict(list)
    identities = {finding_identity(f,view): f["id"] for f in previous}
    for f in previous:
        if key := site(f):
            locations[key].append(f["id"])
    history = []
    for f in current:
        prior = identities.get(finding_identity(f,view))
        nearby = locations.get(site(f), [])
        history.append({"id":f["id"],"node":f["node"],"exact":prior,"same_location":nearby})
    counts = {"required":len(required),"fresh":len(fresh),"retained":len(kept),
              "independence":causes["independence"],"added":causes["new"],
              "findings":len(history),"repeated":sum(bool(row["exact"]) for row in history),
              "same_site_only":sum(bool(row["same_location"] and not row["exact"]) for row in history)}
    guarded = sum(len(row.get("guarded_rows",[])) for row in retained.values())
    owners = sum(len(row.get("owner_rows",[])) for row in retained.values())
    if guarded or owners:
        counts.update(impact=guarded, owner_bound=owners, direct_reuse=len(kept)-guarded-owners)
    return {"counts":counts,"fresh_causes":dict(causes),"history":history}
