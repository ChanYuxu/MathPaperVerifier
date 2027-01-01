"""Actionable, registry-only author checks before the independent census is joined."""
from collections import defaultdict

from ..core.source import passage_identity


def author_questions(candidate, view, targets=None):
    """One row per consumer. Report observable differences, never infer missing mathematics."""
    rows = []
    names, premises = defaultdict(list), defaultdict(list)
    for n in candidate["nodes"]:
        names[n["id"]].append(n)
    for p in candidate["premises"]:
        premises[p["id"]].append(p)

    spans = {}

    def intersects(a,b):
        if a["file"] != b["file"] or a["end_line"] < b["start_line"] or b["end_line"] < a["start_line"]:
            return False
        for s in (a,b):
            if id(s) not in spans:
                spans[id(s)] = passage_identity(s,view)
        (_,i,j),(_,k,l) = spans[id(a)],spans[id(b)]
        return i < l and k < j

    for n in candidate["nodes"]:
        if targets is not None and n["id"] not in targets:
            continue
        goals = defaultdict(list)
        for check in n["required_checks"]:
            goals[check.get("step")].append(check)
        for step in n["proof_steps"]:
            site = step["source"]
            issues = {}
            if not goals[step["id"]]:
                issues["no_local_goal"] = True
            for ref in step["premises"]:
                if len(premises[ref]) != 1:
                    continue  # The assembly contract handles absent, duplicate and regional IDs.
                p = premises[ref][0]
                if p.get("node") != n["id"] or p.get("step") or not p.get("source"):
                    continue
                evidence = [p["source"], *(e["source"] for e in p.get("supporting_sources", []))]
                if (p["kind"] in ("definition","earlier_result") and
                        not any(intersects(s,site) for s in evidence)):
                    issues.setdefault("check_use_site",[]).append(ref)
                if p["kind"] != "earlier_result":
                    continue
                for target in p["dependencies"]:
                    if target == n["id"] or len(names[target]) != 1:
                        continue
                    producer = names[target][0]
                    if not producer["proof_steps"]:
                        continue
                    # A reference to a theorem usually needs only its statement.
                    # A specialization supported entirely at the use cannot by
                    # itself identify a construction inside that theorem's proof.
                    if (any(s["role"] == "specialization" for s in p.get("supporting_sources",[]))
                            and not any(intersects(s,t["source"]) for s in evidence for t in producer["proof_steps"])):
                        issues.setdefault("statement_or_construction",[]).append([ref,target])
            if issues:
                rows.append(dict(node=n["id"],step=step["id"],at=[site["file"],site["start_line"],site["end_line"]],
                                 **issues))
    return rows


def incomplete_ranges(inventory, bindings):
    """Keep a supplied starting page distinct from a reproducible full range."""
    out = []
    for n in inventory["nodes"]:
        for part,key in (("statement","pdf_location"),("proof","proof_pdf_location")):
            row = bindings.get(n["id"],{}).get(part,{})
            if row.get("status") == "unresolved" and (loc := n.get(key)):
                out.append(dict(node=n["id"],part=part,file=loc["file"],pointer=loc["page"],
                                missing=[k for k in ("start","end") if not row.get("anchors",{}).get(k)],
                                reason=row["reason"]))
    return out
