"""Disjoint secondary uses in a returned section. Never an automatic approval."""
from .graph_local import Impact, footprint
from ..core.contracts import ContractError


def secondary_uses(old, new, candidates, findings, checks, matches, veto):
    """Both versions must identify the same support path outside all objections.

    Only remove the requirement to rewrite a previous explanation. The caller
    still checks the entire evidence digest, reviewer independence and requires
    a new coverage-impact decision for each use. Owners stay on the full path.
    """
    if not findings or any(not f.get("source") or f["node"] not in new.nodes for f in findings):
        return {}
    names = {iid: m["node"] for iid, m in matches.items()}
    disputed = [key for key, check in checks.items() if check["decision"] not in {"consistent", "valid"}]
    try:
        audits = [(ev, Impact(ev, findings, disputed, names, matches)) for ev in (old,new)]
    except (ContractError, KeyError, ValueError, TypeError, OSError):
        return {}
    def paths(ev, impact, key):
        item, aspect = key
        if aspect == "coverage" and item.startswith("census:"):
            match = matches.get(item[7:])
            if not match or not match["node"] or not match["checks"]:
                return None
            uses = [(match["node"], item, match)]
        elif aspect == "dependency_role":
            rows = [ev.references[item]] if item in ev.references else ev.reference_occurrences.get(item, [])
            uses = [(r["node"], r["node"]+"/"+r["candidate"]["id"], None) for r in rows]
        else:
            return None
        result = []
        for owner, ref, selected in uses:
            if owner in veto or owner in impact.blocked or owner not in ev.nodes:
                return None
            path = footprint(ev, owner, ref, selected)
            if (not path or impact.collision(owner, path)
                    or set(path["upstream"]) & (veto | impact.contested)):
                return None
            result.append([owner, ref, path])
        return result
    cleared = {}
    for key in sorted(candidates):
        try:
            a,b = [paths(ev, impact, key) for ev,impact in audits]
            if a and a == b:
                cleared[key] = a
        except (KeyError, ValueError, TypeError, OSError, ContractError):
            continue
    return cleared
