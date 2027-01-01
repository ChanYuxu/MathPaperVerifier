"""Mechanical comparisons for authors. No inferred mathematical edges or verdicts."""
from collections import defaultdict


def consumers(nodes):
    """Find reverse statement/context cones among the currently known items.

    Regional drafts use line: and label: references. Ambiguous aliases and
    out-of-region references are left unresolved until the authoritative join.
    A proof-only edge does not make a mathematical statement depend on it.
    """
    references = defaultdict(set)
    children = {n["id"]: set() for n in nodes}
    for n in nodes:
        if origin := n.get("source", {}).get("start_line"):
            references["line:" + str(origin)].add(n["id"])
        if label := n.get("tex_label"):
            references["label:" + label].add(n["id"])
    for n in nodes:
        for field in ("statement_dependencies", "context_dependencies"):
            for ref in n.get(field, []):
                if ref not in children:
                    if len(references[ref]) != 1:
                        continue
                    ref = next(iter(references[ref]))
                if ref != n["id"]:
                    children[ref].add(n["id"])
    impact = {}
    for key, direct in children.items():
        if not direct:
            continue
        seen, queue = {key}, list(direct)
        while queue:
            item = queue.pop()
            if item not in seen:
                seen.add(item)
                queue.extend(children[item] - seen)
        impact[key] = len(seen) - 1
    return impact


def priority_rows(nodes, *, targets=None):
    """Prioritize high-impact assumptions before dependent source work."""
    ranking = consumers(nodes)
    rows = []
    for node in nodes:
        nid = node["id"]
        if nid not in ranking or (targets is not None and nid not in targets):
            continue
        direct = [c for c in node["required_checks"] if c["step"] is None]
        if ranking[nid] < 3 and (node.get("kind") != "definition" or direct):
            continue
        rows.append({"node": nid, "line": node["source"]["start_line"],
                     "downstream_statements": ranking[nid], "statement_checks": len(direct),
                     "registered_risks": [r["kind"] for r in node.get("risks", [])]})
    return sorted(rows, key=lambda r: (-r["downstream_statements"], r["line"], r["node"]))


def indirect_permissions(node, origins):
    """Show the shortest registered paths, without inferring mathematical requirements.

    A path walks backwards within one proof. A missing, duplicate or
    non-earlier premise stops that branch. Other files, analogous steps and
    overlapping excerpts cannot supply a producer. Keep direct inputs apart.
    """
    paths, checks, output = {}, defaultdict(list), []
    steps = node.get("proof_steps", [])
    if len({s["id"] for s in steps}) != len(steps):
        return []
    for goal in node.get("required_checks", []):
        checks[goal.get("step")].append(goal)
    for step in steps:
        sid = step["id"]
        routes = {}
        resolved = True
        for ref in step.get("premises", []):
            if len(origins.get(ref, [])) != 1:
                resolved = False
                continue
            origin = origins[ref][0]
            for dep in origin.get("dependencies", []):
                routes[dep] = [ref]
            if (origin.get("kind") != "earlier_result" or origin.get("node") != node["id"]
                    or not origin.get("step")):
                continue
            if origin["step"] not in paths:
                resolved = False
                continue
            for dep, via in paths[origin["step"]].items():
                route = [ref, *via]
                if dep not in routes or len(route) < len(routes[dep]):
                    routes[dep] = route
        if not resolved:
            continue
        paths[sid] = routes
        for goal in checks[sid]:
            for dep in sorted(set(goal["allowed_dependencies"]) & routes.keys()):
                if len(routes[dep]) > 1:
                    output.append({"check": goal["id"], "step": sid, "dependency": dep, "via_premises": routes[dep]})
    return output


def permission_rows(node, origins):
    """Point out differences, never add a permission or choose a Lean proof.

    The dependencies of an available premise can legitimately be encapsulated
    by the premise. A difference only asks the author to inspect that use.
    """
    statement = set(node.get("statement_dependencies", [])) | set(node.get("context_dependencies", []))
    proof_only = set(node.get("proof_dependencies", [])) - statement
    by_step = {step["id"]: step for step in node["proof_steps"]}
    alias = defaultdict(list)
    contrasts = []
    for check in node["required_checks"]:
        allowed = set(check["allowed_dependencies"])
        if allowed:
            alias[tuple(sorted(allowed))].append(check)
        step = by_step.get(check["step"])
        row = {}
        if step:
            used = {d for ref in step["premises"] if len(origins.get(ref, [])) == 1
                    for d in origins[ref][0].get("dependencies", [])}
            if used - allowed:
                row["premise_dependencies_not_listed"] = sorted(used - allowed)
        else:
            if allowed & proof_only:
                row["proof_only_names_on_statement"] = sorted(allowed & proof_only)
            if allowed - statement - proof_only:
                row["outside_node_roles"] = sorted(allowed - statement - proof_only)
        if row:
            contrasts.append({"check": check["id"], **row})
    repeated = [{"allowed": list(deps), "checks": [c["id"] for c in checks]}
                for deps, checks in alias.items() if len(checks) > 1 and len({c["step"] for c in checks}) > 1]
    # A clause has two different questions. Which objects make its type
    # meaningful? Which earlier results establish this clause in the paper?
    # Scope comparisons are advisory. Neither set licenses the other.
    clauses = [q for q in node["required_checks"] if q.get("kind")=="statement_clause" and not q.get("step")]
    scope = {}
    for q in clauses:
        for dependency in sorted(proof_only - set(q["allowed_dependencies"])):
            scope.setdefault(dependency,[]).append(q["id"])
    return {key: value for key, value in (("indirect_permissions", indirect_permissions(node, origins)),
                                          ("compare_clause_proofs", scope),
                                          ("permission_differences", contrasts),
                                          ("same_permissions_across_steps", repeated)) if value}
