"""Hand a superseded writer's ideas to a fresh writer, never to a proof gate."""
from ..core.contracts import digest, digest_without, index_by_id, load_json, require


def interrupted_text(work, base, prior, current):
    """Return just an unsubmitted append. Never recover decisions or a compiled product."""
    from hashlib import sha256
    from ..core.files import inside
    from ..runtime.usage import codex_observation
    from .evidence_work import additions

    for plan in (prior, current):
        require(digest_without(plan, "basis_sha256") == plan["basis_sha256"],
                "Changed assignment for an unfinished section.")
    require(prior["editable"] == current["editable"] and prior["basis"]["intake"]
            and prior["basis"]["intake"] == current["basis"]["intake"]
            and load_json(inside(work, "evidence-plan.json")) == prior,
            "A draft idea must belong to this file and the same edition.")
    receipt = load_json(inside(work,"execution/receipt.json"))
    response = work / "response.json"
    if (receipt.get("interrupted") is not True or receipt.get("timeout") is not False
            or receipt.get("ended") is None or receipt.get("cwd") != str(work)
            or response.is_symlink() or response.exists() and (not response.is_file() or response.stat().st_size)):
        return None
    observed = load_json(inside(work,"usage-observation.json"))
    sid = observed.get("session_id")
    log = codex_observation(inside(work,"execution/stdout.jsonl"))
    require(sid and observed.get("synthetic") is False and not log["completed"]
            and observed.get("completed") is False and observed["sessions"] == log["sessions"] == [sid],
            "No single interrupted native producer for this section.")
    edits = additions(work,base,prior)
    if not edits or sum(map(len,edits.values())) > 512 * 1024:
        return None
    require(additions(work,base,prior) == edits, "Earlier text changed after interruption.")
    return {"advisory_only":True, "acceptance_inherited":False, "explicit_selection_required":True,
            "previous_assignment":prior["basis_sha256"],"current_assignment":current["basis_sha256"],
            "prior_outcome":"interrupted", "objections":None, "guide":None, "options":{},
            "session_digest":digest(sid), "receipt_digest":digest(receipt),
            "append_sha256":{k:sha256(v).hexdigest() for k,v in edits.items()},
            "prior_append_text":{k:v.decode("utf-8") for k,v in edits.items()}}


def bindings(plan):
    """Compare named mathematical inputs, not a transient batch's ordinal aliases."""
    owners = {n["key"]:n["id"] for n in plan["nodes"]}
    goals = {g["key"]:g["id"] for g in plan["goals"]}
    def fields(row, *n):
        return {k:v for k,v in row.items() if k not in {"key", *n}}
    facts = {r["key"]:{**fields(r,"uses"),"uses":[goals[g] for g in r["uses"]]}
             for r in plan["premises"]}
    by_id = index_by_id(facts.values())
    steps = {s["key"]:{**fields(s,"owner","premises"),"owner":owners[s["owner"]],
                       "premises":[by_id.get(p, {"id":p}) for p in s["premises"]]}
             for s in plan["steps"]}
    nodes = {n["id"]:fields(n) for n in plan["nodes"]}
    for n in plan["nodes"]:
        yield ("nodes",n["id"]),n["key"],nodes[n["id"]]
    for s in plan["steps"]:
        owner = owners[s["owner"]]
        yield ("steps",(owner,s["id"])),s["key"],[nodes[owner],steps[s["key"]]]
    for g in plan["goals"]:
        owner = owners[g["owner"]]
        yield ("goals",g["id"]),g["key"],[nodes[owner],fields(g,"owner","premises","step"),
              [facts[p] for p in g["premises"]],steps[g["step"]] if g["step"] else None]


def advice(prior, current, result, changes):
    """Issue suggestions only. Even a renamed declaration needs explicit selection."""
    for plan in (prior,current):
        require(digest_without(plan, "basis_sha256") == plan["basis_sha256"],
                "A section assignment changed.")
    intake = prior["basis"]["intake"]
    require(intake and intake == current["basis"]["intake"] and result.session_id and not result.synthetic
            and result.data["basis_sha256"] == prior["basis_sha256"]
            and prior["editable"] == current["editable"] and changes.keys() <= set(current["editable"]),
            "Only matching in-run section proposals can inform a fresh writer.")
    index = result.data["index"]
    old = {token:record for token,_,record in bindings(prior)}
    steps = {(r["node"],r["step"]):r for r in index.get("steps",[])}
    options = {}
    for token,label,new in bindings(current):
        field,key = token
        if old.get(token) != new:
            continue
        value = (steps if field == "steps" else index.get(field,{})).get(key)
        if value and not (field == "steps" and value.get("at_line") is not None):
            options[label] = {"field":field,"id":key,"value":value}
    if not options and not changes:
        return
    return {"advisory_only":True,"acceptance_inherited":False,"explicit_selection_required":True,
            "previous_assignment":prior["basis_sha256"],"current_assignment":current["basis_sha256"],
            "prior_outcome":result.outcome, "objections":result.message, "guide":result.data.get("guide"),
            "options":options, "prior_append_text":{k:v.decode("utf-8") for k,v in changes.items()}}
