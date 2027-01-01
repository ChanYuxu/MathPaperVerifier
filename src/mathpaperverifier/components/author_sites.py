"""Evidence requests for the author, never independent matches or new permissions."""
from collections import defaultdict

from ..core.obligations import RISK_CHECK_KINDS
from .source_coverage import passage_index


def deficit(edges):
    """A maximum matching and a Hall witness for the unserved clauses.

    Analyze only the displayed, co-located statement certificates. A witness
    says nothing about a remote check, a different owner or semantic validity.
    """
    assigned = {}
    for start in sorted(edges, key=lambda i: len(edges[i])):
        parents, queue = {start: None}, [start]
        for left in queue:
            for right in edges[left]:
                other = assigned.get(right)
                if other is None:
                    while True:
                        assigned[right] = left
                        if parents[left] is None:
                            break
                        left, right = parents[left]
                    break
                if other not in parents:
                    parents[other] = (left, right)
                    queue.append(other)
            else:
                continue
            break
    left = set(edges) - set(assigned.values())
    if not left:
        return None
    pending, right = list(left), set()
    while pending:
        for goal in edges[pending.pop()]:
            right.add(goal)
            if assigned[goal] not in left:
                pending.append(assigned[goal])
                left.add(assigned[goal])
    return dict(clauses=sorted(left), available=sorted(right), shortfall=len(left)-len(right))


def compare(inventory, census, view, matched, *, interval=None):
    """Compare a completed source census with the author's own first draft."""
    interval = interval or passage_index(view)

    def overlap(a,b):
        f,x,y = interval(a)
        g,l,r = interval(b)
        return f==g and x<r and l<y

    def covers(a,b):
        f,x,y = interval(a)
        g,l,r = interval(b)
        return f==g and x<=l and r<=y

    comparisons = []
    by_label = {n["id"]:n for n in inventory["nodes"]}
    # A reference already registered by the author supplies its own exact
    # source. A missing or ambiguous role is not resolved by a text search.
    sites = defaultdict(list)
    for ref in inventory.get("references",[]):
        if ref.get("source") and ref.get("target") and ref.get("node") in by_label:
            sites[interval(ref["source"]),ref["target"]].append(ref)
    for ref in census.get("references",[]):
        if not ref.get("source") or not ref.get("target"):
            continue
        candidates = sites[interval(ref["source"]),ref["target"]]
        if len(candidates)==1 and ref["role"]!=candidates[0]["role"]:
            record=candidates[0]
            comparisons.append(dict(node=record["node"], at=interval(ref["source"]), rule="reference_role",
                                    target=ref["target"], draft=record["role"], other=ref["role"]))
    for obs in census["nodes"]:
        owner=matched.get(obs["id"])
        if owner is None:
            # Different span boundaries with a unique containing statement
            # allow navigation only. Do not choose among nested owners.
            candidates=[n for n in inventory["nodes"] if covers(n["source"],obs["source"])
                        or covers(obs["source"],n["source"])]
            if len(candidates)!=1:
                continue
            owner=candidates[0]
        def ask(rule, site, **fields):
            comparisons.append(dict(node=owner["id"], observation=obs["id"], rule=rule,
                                    at=interval(site), **fields))
        checks=owner.get("required_checks",[])
        clauses=obs.get("clauses",[])
        if len(clauses)>1 and all(c.get("source") and c.get("id") for c in clauses):
            offered={c["id"]:sorted({g["id"] for g in checks if g["kind"]=="statement_clause" and
                    overlap(g["source"],c["source"])}) for c in clauses}
            if short:=deficit(offered):
                ask("distinct_clauses",obs["source"], **short)
        for r in obs.get("risks",[]):
            kind=RISK_CHECK_KINDS.get(r.get("kind"))
            if kind and r.get("source") and not any(
                    c["kind"]==kind and overlap(r["source"],c["source"]) for c in checks):
                ask("local_risk", r["source"], risk=r["id"], kind=kind)
        uses = defaultdict(list)
        for step in obs.get("proof_steps",[]):
            if not step.get("source"):
                continue
            matches = [s for s in owner.get("proof_steps",[]) if covers(s["source"],step["source"])]
            if len(matches)==1:
                uses[matches[0]["id"]].append(step)
        for sid, steps in uses.items():
            goals=[c for c in checks if c.get("step")==sid]
            if not goals or len({interval(s["source"]) for s in steps})>len(goals):
                ask("inference_outputs",steps[0]["source"], step=sid, inferences=[s["id"] for s in steps],
                    goals=[g["id"] for g in goals])
    return {"advisory_only":True, "sites":comparisons,
            "meaning":"Exact character intervals. Verify the possible owner first. Compare remote witnesses, "
                      "distinct conclusions, shared inferences and justified exclusions. No edges or goals inferred."}
