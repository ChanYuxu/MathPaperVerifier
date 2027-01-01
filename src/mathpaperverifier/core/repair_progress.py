"""Scheduling-only evidence. Never grants credit for a review or a Lean check."""
from .contracts import digest


def adjudication_request(request):
    """Only a pending dispute or its exact failed decision can require a judge."""
    return request.get("action") == "adjudicate" or (
        request.get("action") == "hold" and request.get("adjudication_required") is True
        and bool(request.get("issues")))


def ordered(items):
    return sorted(items, key=digest)


def local_basis(inventory, node, *, step=None, component=None, use=None, reference=None):
    """Compare checked local inputs, excluding edit IDs, unrelated goals and prose diagnostics."""
    def fields(row, names):
        return {k:row[k] for k in names.split() if k in row}
    def deps(row, names):
        return {k:({role:ordered(values) for role, values in row[k].items()}
                   if isinstance(row.get(k), dict) else ordered(row.get(k, []))) for k in names.split()}
    def goal(g):
        return [fields(g, "kind claim source"), ordered(g.get("allowed_dependencies", []))]
    def ref(r):
        return fields(r, "source command target resolved_node role use local_step")
    def premise(p):
        return [fields(p, "kind claim source"), ordered(p.get("dependencies", []))]
    checks = node.get("required_checks", [])
    local_use = (ref(reference) if reference else
                 [fields(use, "source step role direction result external transition bibliographic_source"),
                  ordered(use.get("premises", []))] if use else None)
    if step:
        return digest([local_use, fields(step, "claim source"),
                       ordered(premise(p) for p in inventory.get("premises", [])
                               if p["id"] in step.get("premises", [])),
                       ordered(goal(g) for g in checks if g.get("step") == step["id"]
                               and g["kind"] != "statement_clause"),
                       ordered(ref(r) for r in inventory.get("references", [])
                               if r.get("node") == node["id"] and r.get("local_step") == step["id"])])
    if component:
        return digest([local_use, fields(component, "claim source"), deps(component, "roles type_inputs"),
                       ordered(goal(g) for g in checks if g["id"] == component.get("check"))])
    if local_use:
        return digest(local_use)
    return digest([fields(node, "source proof_source"), ordered(node.get("sources", [])),
                   deps(node, "statement_dependencies proof_dependencies context_dependencies"),
                   ordered(ref(r) for r in inventory.get("references", []) if r["node"] == node["id"])])


def census_progress(last, request):
    """Changing the batch or observation ID cannot earn a retry on the same source."""
    key = request["scope_sha256"]
    count = last.get("census_preflights", 0) + 1
    previous = set(last.get("census_passages", []))
    current = {digest([request.get("intake_sha256"), row["source"], ordered(row.get("other_passages", []))])
               for row in request.get("passages", [])}
    # Incomplete/legacy packets keep the conservative fallback.
    stalled = not (current - previous) if current else count >= 4
    result = dict(action="hold" if stalled else "revise", census_preflights=count,
                  census_passages=sorted(previous | current), issues=last.get("issues", []), census_request=key)
    if stalled:
        result["reason"] = "Repeated missing source coverage. Inspect the independent census scope."
    return result


def machine_progress(rows, last):
    """Bound identical failures, oscillation and churn at a single target."""
    history = dict(last.get("fault_history", {}))
    stalled = True
    for row in rows:
        key = row["id"]
        seen = history.get(key, [])
        same = seen.count(row["basis"])
        row["change"] = "unchanged_basis" if same else "changed_basis" if seen else "new"
        row["consecutive"] = 1
        for previous in reversed(seen):
            if previous != row["basis"]:
                break
            row["consecutive"] += 1
        if seen:
            row["previous_basis"] = seen[-1]
        # Only an unlocalized technical error needs a fallback against churn.
        if same < 2 and (len(row["target"]) > 1 or len(seen) < 8):
            stalled = False
        history[key] = [*seen, row["basis"]]
    return dict(action="hold" if stalled else "revise", fault_history=history)
