"""Run-local argument index. Never makes a reuse or acceptance decision.

A fact is addressed by its mathematical owner, role and local name. The
canonical text stays in the inventory. A revision follows edges from both
snapshots, including edges deleted by the repair.
"""
from collections import defaultdict, deque

from ..core.contracts import digest, index_by_id, require, write_json


def facts(inventory, *, values=None):
    index = {}
    def add(key, value, inputs=()):
        require(key not in index, "Duplicate argument fact: " + str(key))
        index[key] = (digest(value), tuple(sorted(set(inputs))))
        if values is not None:
            values[key] = value

    premises = index_by_id(inventory.get("premises", []))
    external = index_by_id(inventory.get("external_results", []))
    definitions = {n["id"]: (n["id"], "statement", "") for n in inventory["nodes"]}
    def heads(ids):
        return [definitions[k] for k in ids if k in definitions]

    for node in inventory["nodes"]:
        nid = node["id"]
        head = definitions[nid]
        local = lambda role, name: (nid, role, name)
        clauses = node.get("clauses", [])
        fields = {"proof_steps", "clauses", "risks", "required_checks", "proof_source",
                  "proof_dependencies", "proof_section", "proof_pdf_location", "ordinal"}
        add(head, [{k:v for k,v in node.items() if k not in fields}, [c["id"] for c in clauses]],
            heads(node.get("statement_dependencies", []) + node.get("context_dependencies", []))
            + [local("clause",c["id"]) for c in clauses])
        for clause in clauses:
            add(local("clause",clause["id"]),clause,heads(clause.get("type_inputs") or []))
        steps = node.get("proof_steps", [])
        proof = local("proof","")
        add(proof, [{k:node[k] for k in fields if k.startswith("proof_") and k!="proof_steps" and k in node},
                    [s["id"] for s in steps]], [head]+heads(node.get("proof_dependencies",[])))
        for step in steps:
            links = [proof]
            for use in step.get("input_uses", []):
                links.extend(heads(use["direct"] + use["through"]))
            for pid in step.get("premises", []):
                if pid in premises:
                    links.append((premises[pid]["node"],"premise",pid))
            add(local("step",step["id"]),step,links)
        for check in node.get("required_checks", []):
            links = [head] + heads(check.get("allowed_dependencies",[]))
            links += [local("clause",cl["id"]) for cl in clauses if cl.get("check")==check["id"]]
            if check.get("step"):
                links.append(local("step",check["step"]))
            add(local("check",check["id"]),check,links)
        for risk in node.get("risks", []):
            add(local("risk",risk["id"]),risk,[head]+[local("check",k) for k in risk.get("checks",[])])
    for pid,p in premises.items():
        inputs = heads(p["dependencies"])
        if p.get("step"):
            inputs.append((p["node"],"step",p["step"]))
        for support in p.get("supporting_sources",[]):
            if producer:=support.get("producer"):
                inputs.append((producer["node"],"step",producer["step"]))
        add((p["node"],"premise",pid),p,inputs)
    uses = index_by_id(inventory.get("citation_uses",[]))
    for use in uses.values():
        key = (use["node"],"citation",use["id"])
        links = [(premises[k]["node"],"premise",k) for k in use.get("context",[]) if k in premises]
        add(key,[use,external.get(use["external"])],links)
        if use.get("step"):
            step = (use["node"],"step",use["step"])
            if step in index:
                value, inputs = index[step]
                index[step] = value,tuple(sorted(set(inputs)|{key}))
    # The same target can appear repeatedly. Never collapse its role, location
    # or ordering, including repeated uses in the same inference.
    refs = defaultdict(list)
    for ref in inventory.get("references", []):
        refs[ref["node"],"reference",ref["target"]].append(ref)
    for key,group in refs.items():
        sources = heads([r.get("resolved_node") for r in group])
        sources += [(uses[u]["node"],"citation",u) for r in group if (u:=r.get("use")) in uses]
        add(key,group,sources)
        for ref in group:
            dest = ((key[0],"step",ref["local_step"]) if ref.get("local_step")
                    else (key[0],"proof" if ref["role"]=="proof" else "statement",""))
            if (pid:=ref.get("local_premise")) in premises:
                dest = (premises[pid]["node"],"premise",pid)
            if dest in index:
                value, inputs = index[dest]
                index[dest] = value,tuple(sorted(set(inputs)|{key}))
    return index


def diff(old, new):
    direct = {k for k in old.keys() | new.keys() if old.get(k)!=new.get(k)}
    children = defaultdict(set)
    for graph in (old,new):
        for key,(_,links) in graph.items():
            for link in links:
                children[link].add(key)
    cause = {k:None for k in sorted(direct)}
    q = deque(cause)
    while q:
        parent = q.popleft()
        for child in sorted(children[parent]):
            if child not in cause:
                cause[child] = parent
                q.append(child)
    return dict(added=sorted(new.keys()-old.keys()), removed=sorted(old.keys()-new.keys()),
                edited=sorted(direct & old.keys() & new.keys()),
                follow=[[k,p] for k,p in cause.items() if p is not None],
                unchanged=len(new.keys()-cause.keys()), current=len(new), advisory_only=True)


def compare(before, after, *, details=None):
    left, right = {}, {}
    old, new = facts(before,values=left), facts(after,values=right)
    update = diff(old,new)
    if details is not None:
        for kind in ("added","removed","edited"):
            for key in update[kind]:
                fields = []
                if kind=="edited":
                    fields.extend(changed_fields(left[key],right[key]))
                    if old[key][1]!=new[key][1]:
                        fields.append(dict(path=["@inputs"],before=old[key][1],after=new[key][1]))
                else:
                    fields.append({"path":[], "after" if key in right else "before":
                                   right[key] if key in right else left[key]})
                details.append(dict(key=key,kind=kind,fields=fields))
    update["inventory"] = digest(after)
    update["prior"] = digest(before)
    update["other_fields"] = sorted(k for k in before.keys()|after.keys()
        if k not in {"nodes","premises","citation_uses","references"} and before.get(k)!=after.get(k))
    return update


def changed_fields(left, right, path=()):
    """Keep list order and distinguish missing fields from literal null."""
    if isinstance(left,dict) and isinstance(right,dict):
        for k in sorted(left.keys() | right.keys()):
            if k not in right:
                yield dict(path=path+(k,),before=left[k])
            elif k not in left:
                yield dict(path=path+(k,),after=right[k])
            else:
                yield from changed_fields(left[k],right[k],path+(k,))
    elif isinstance(left,list) and isinstance(right,list) and len(left)==len(right):
        for i,(a,b) in enumerate(zip(left,right,strict=True)):
            yield from changed_fields(a,b,path+(i,))
    elif type(left) is not type(right) or left!=right or (isinstance(left,float) and digest(left)!=digest(right)):
        yield dict(path=path,before=left,after=right)


def publish_changes(work, before, after):
    """Detailed amendments stay out of the author's default preflight response."""
    from ..core.files import file_binding
    details = []
    delta = compare(before,after,details=details)
    path = work/"argument-amendments.json"
    write_json(path,dict(changes=delta,details=details))
    return dict(file=path.name,sha256=file_binding(path)["sha256"],prior=delta["prior"],
                inventory=delta["inventory"],counts={k:len(delta[k]) for k in ("added","removed","edited","follow")},
                other_fields=delta["other_fields"],advisory_only=True)


def encode(index):
    return [[list(k),signature,list(map(list,links))] for k,(signature,links) in sorted(index.items())]


def decode(rows):
    result = {tuple(k):(signature,tuple(map(tuple,inputs))) for k,signature,inputs in rows}
    require(encode(result)==rows,"Ambiguous argument memory.")
    return result
