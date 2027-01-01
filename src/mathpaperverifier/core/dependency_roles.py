"""Evidence roles are declared per clause. Never infer mathematics from permission lists."""
from .contracts import ContractError, require, index_by_id


def missing_roles(inventory):
    return [{"node":n["id"], "clause":c["id"]} for n in inventory["nodes"] for c in n["clauses"]
            if "roles" not in c or "type_inputs" not in c]


def validate_roles(node, nodes=None, premises=None):
    """Local checks run in a region, the joined registry also checks paths.

    The historical statement DAG remains the union of declaration types and
    bodies. The new partition is additional evidence, never an exemption.
    """
    clauses = node["clauses"]
    if not any("roles" in c for c in clauses):
        return
    owner = node["id"]
    checks = index_by_id(node["required_checks"])
    semantic, ambient, bound = set(), set(), set()
    for c in clauses:
        tag = f'{owner}/{c["id"]}: '
        require("type_inputs" in c and "roles" in c, tag + "Bind every clause of this node.")
        check = checks.get(c["check"])
        require(check and check["kind"]=="statement_clause",tag+"Missing the local clause check.")
        require(c["check"] not in bound,tag+"Share no check between clauses.")
        bound.add(c["check"])
        roles = c["roles"]
        for name in ("definition","background","check_only"):
            vals = roles[name]
            require(len(set(vals))==len(vals) and owner not in vals,tag+"Duplicate or self input in "+name)
        typed=set(c["type_inputs"])
        require(len(typed)==len(c["type_inputs"]) and owner not in typed,tag+"Duplicate or self statement input.")
        direct = typed | set(roles["definition"])
        background, local = set(roles["background"]), set(roles["check_only"])
        require(not (direct & (background | local) or background & local),
                tag + "Background and local-only roles cannot replace a direct use at this site.")
        require(local <= set(check["allowed_dependencies"]), tag+"Local-only input outside this check's permissions.")
        paths = set()
        for via in roles["via"]:
            target, provider = via["target"], via["provider"]
            require((target,provider) not in paths and provider in direct and target not in
                    ({owner} | direct | background | local), tag+"An indirect use needs a distinct, direct provider.")
            paths.add((target,provider))
            if nodes is not None:
                require(provider in nodes and target in nodes and target in nodes[provider]["statement_dependencies"],
                        tag+"No declaration path through "+provider+" to "+target)
        semantic.update(direct)
        ambient.update(background)
    for label,expected in (("statement",semantic),("context",ambient)):
        actual = set(node[label+"_dependencies"])
        require(actual==expected, f"{owner}: {label} edges disagree with clause roles. "
                f"Unlocated {sorted(actual-expected)}. Missing {sorted(expected-actual)}.")
    if premises is not None:
        consumed = {d for s in node["proof_steps"] for k in s["premises"] if k in premises
                    for d in premises[k]["dependencies"] if d!=owner}
        unused = set(node["proof_dependencies"])-consumed
        require(not unused, f"{owner}: proof edges need actual consuming premises: {sorted(unused)}")


def preflight_roles(candidate, request, *, regional=False):
    """Return both coverage gaps together, plus errors in already mapped owners.

    The canonical gate always validates again. A region may refer to an
    alias or to a premise beyond its window. Check those after assembly.
    """
    from .policy import missing_input_uses
    issues = {}
    if request.get("require_input_uses") and (gaps := missing_input_uses(candidate)):
        issues["missing_input_uses"] = gaps
    if request.get("require_clause_roles"):
        missing = missing_roles(candidate)
        if missing:
            issues["missing_clause_roles"] = missing
        nodes = index_by_id(candidate["nodes"])
        facts = index_by_id(candidate["premises"])
        if regional or len(nodes)!=len(candidate["nodes"]) or len(facts)!=len(candidate["premises"]):
            nodes = facts = None
        for n in candidate["nodes"]:
            try:
                validate_roles(n,nodes,facts)
            except ContractError as e:
                issues.setdefault("invalid_clause_roles",[]).append({"node":n["id"],"error":str(e)})
    if issues:
        return dict(issues,ok=False,publication=False,
                    error="Check each named clause (state or classify) and proof input (reason or describe).")
    return None
