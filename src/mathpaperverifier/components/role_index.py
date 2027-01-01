"""Author navigation. Keep an exact occurrence for every role at every site.

Only compare prompts between already bound drafts of the same source.
These keys are not evidence of a review and never authorize a Lean input.
"""
from collections import defaultdict
from ..core.contracts import digest

ROLE_RULES = {"term", "only_check", "only_edge", "role_conflict"}


def role_index(node, facts):
    result = {}
    def add(target, role, site):
        result.setdefault(target,{}).setdefault(role,[]).append(site)

    for role in ("statement","proof","context"):
        for dep in node.get(role+"_dependencies",()):
            add(dep,"registered",role)
    for c in node["clauses"]:
        for d in c.get("type_inputs",()):
            add(d,"statement",c["id"])
        roles=c.get("roles",{})
        for role in ("definition","background","check_only"):
            for d in roles.get(role,()):
                add(d,role,c["id"])
        for path in roles.get("via",()):
            add(path["target"],"via",[c["id"],path["provider"]])
    for g in node["required_checks"]:
        for d in g["allowed_dependencies"]:
            add(d,"permitted",g["id"])
    for s in node["proof_steps"]:
        for pid in s["premises"]:
            for d in facts.get(pid,{}).get("dependencies",()):
                add(d,"proof",[s["id"],pid])
        for u in s.get("input_uses",()):
            for name in ("direct","through"):
                for d in u[name]:
                    add(d,"proof_"+name,[s["id"],u["premise"],u["goals"]])
    return result


def role_keys(node, nodes, facts, refs, checks, questions, uses):
    """Bind the question to its clause, providers, consumers and local goals.
    A question about an unlocated edge needs the complete owner. Other roles
    need only their own assertion and object, not every adjacent inference.
    """
    clauses={c["id"]:c for c in node["clauses"]}
    stamps={}
    by_target=defaultdict(list)
    for st in node["proof_steps"]:
        for pid in st["premises"]:
            p=facts.get(pid)
            if p:
                for d in p["dependencies"]:
                    by_target[d].append([st,p,[g for g in checks.values() if g.get("step")==st["id"]]])
    for j,q in enumerate(questions):
        if q["rule"] not in ROLE_RULES:
            continue
        site=[clauses[k] for k in q["parts"] if k in clauses]
        if not site:
            site=list(clauses.values())
        goals=[checks.get(c["check"]) for c in site]
        related=set(q["related"])
        providers=set()
        for c in site:
            providers.update(c.get("type_inputs",()))
            providers.update(c.get("roles",{}).get("definition",()))
        # In an older draft no clause usage can be assumed. Track the
        # available one-hop paths, without treating one as a confirmed use.
        providers.update(d for d in node["statement_dependencies"]
                         if related.intersection(nodes.get(d,{}).get("statement_dependencies",())))
        if q["rule"]=="only_edge":
            goals=list(checks.values())
            providers.update(node["statement_dependencies"])
        pending=list(related|providers)
        inputs={}
        while pending:
            d=pending.pop()
            if d in inputs or d not in nodes:
                continue
            n=nodes[d]
            inputs[d]=[n["source"],n["kind"],n.get("label"),n["clauses"],n["statement_dependencies"],
                       n.get("sources",[]),n.get("context_dependencies",[])]
            pending.extend(n["statement_dependencies"])
        edges={k:sorted(related.intersection(node.get(k+"_dependencies",()))) for k in ("statement","proof","context")}
        def touches(r):
            return (r["source"]["file"]==q["file"] and r["source"]["start_line"]<=q["lines"][1]
                    and r["source"]["end_line"]>=q["lines"][0])
        stamps[str(j)] = digest([node["id"],node["kind"],node["source"],node.get("sources",[]),q,site,goals,
                                 edges,inputs,node.get("risks",[]),[u for u in uses if touches(u)],{d:by_target[d] for d in sorted(related)},
                                 [r for r in refs if touches(r) or r.get("resolved_node") in related]])
    return stamps
