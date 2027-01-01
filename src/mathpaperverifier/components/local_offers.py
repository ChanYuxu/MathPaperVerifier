"""Expose a finished local branch to Step 3 while sibling authors work.

The event names immutable text and selections, never a compiler product.
Nothing here is a passing check. Only a complete, independently cleared
statement task can consume an offer and it must go through ordinary gates.
"""
from pathlib import Path

from ..core.contracts import digest, require, write_json, digest_without
from ..core.files import freeze_files, inside, verify_tree, read_json_at
from ..core.policy import data
from ..core.obligations import mandatory_goals
from .early_author import primary_sources

EVENT = "local_statement_offer"


def offer(context, root, index, plan, proposal, frozen, lead, coauthors, *, early=False):
    from .evidence_work import joined_index
    result, edits, error = proposal
    if (error or result.outcome != "complete" or result.synthetic or not result.session_id
            or result.origin or result.continuation or result.additional_sessions or result.prior_producers
            or result.reused_items or result.data.get("ready_for_checks") or plan.get("block")
            or len(plan["editable"]) != 1 or context.cancelled()):
        return
    file, = plan["editable"]
    if set(edits)-{file}:
        return
    sessions=[lead,result.session_id,*coauthors]
    require(all(sessions) and len(sessions)==len(set(sessions)), "Missing or shared author identity.")
    basis=plan["basis"]
    require(digest_without(plan, "basis_sha256")==plan["basis_sha256"]
            and basis["intake"]==context.inputs["intake"]["manifest"]["sha256"],
            "Local author scope changed.")
    base=primary_sources(root/"base",file)
    if not base or (early and primary_sources(context.work/"project",file) != base):
        return
    require(all(frozen["files"][k]==v for k,v in base.items()),"Joined base changed.")
    # Materialize only the local import closure using controller-held bytes.
    path=root/"offers"/str(index)
    project=path/"project"
    require(freeze_files(root/"base",project,list(base))["files"]==base,"Stale lead source.")
    if file in edits:
        with inside(project,file).open("ab") as stream:
            stream.write(edits[file])
    files=primary_sources(project,file)
    require(files and files.keys()==base.keys(),"Local edit changed the import closure.")
    snapshot={"sha256":digest(files),"files":files}
    verify_tree(project,snapshot)
    selected=joined_index([(plan,result.data)])
    require(selected["nodes"].keys() <= {n["id"] for n in plan["nodes"]},"Unassigned local owner.")
    write_json(path/"bindings.json",selected)
    context.emit(EVENT,dict(module=file[:-5].replace("/","."), intake_sha256=basis["intake"],
                 root=project.relative_to(context.run).as_posix(),base=base,manifest=snapshot,
                 selected=digest(selected),nodes=sorted(selected["nodes"]),producers=sessions,
                 assignment=plan["basis_sha256"],inventory=basis["inventory_manifest"],
                 source_attempt=basis["source_attempt"],checks_attempt=basis["checks_attempt"],
                 early_base=frozen["sha256"] if early else None, approval=False))


def active(source,inputs,project,targets, *, permitted=None):
    record = inputs["inventory"]
    file=source["module"].replace(".","/")+".lean"
    return (source["approval"] is False and source["job"]=="primary_draft"
            and source["intake_sha256"]==inputs["intake"]["manifest"]["sha256"]
            and ((source["inventory"]==record["manifest"]["sha256"]
                  and source["source_attempt"]==record["attempt"]
                  and source["checks_attempt"]==inputs["inventory_checks"]["attempt"])
                 or (permitted is not None and targets and targets <= permitted))
            and set(targets)<=set(source["nodes"])
            and primary_sources(project,file)==source["base"])


def explicit_offer(task,context,source,session):
    from .author_index import expand
    require(task.role=="statements" and not task.options.get("early_proof") and
            task.options.get("early_statement_section") and source["producers"][0]==session,
            "Only Step 3 can use a local statement offer.")
    project=inside(context.run,"work/"+source["attempt"]+"/project")
    targets=set(task.options["target_nodes"])
    from ..core.store import Store
    permitted = eligible(Store(context.run), source, context.inputs)
    require(active(source,context.inputs,project,targets,permitted=permitted),"Stale local evidence receipt.")
    inventory=data(context.inputs,"inventory")
    root=inside(context.run,source["root"])
    index=read_json_at(root.parent, "bindings.json")
    require(digest(index)==source["selected"] and set(index["nodes"])==set(source["nodes"]),
            "Local bindings changed after publication.")
    # Resolve actual declaration and fragment locations in the restored project.
    if source["source_attempt"] != context.inputs["inventory"]["attempt"]:
        index = statement_index(index, inventory, targets)
    value,_=expand(index,context.work,inventory)
    goals=mandatory_goals(inventory,targets)
    for field in ("mappings","proof_steps"):
        value[field]=[r for r in value[field] if r["node"] in targets]
    for field in ("local_checks","local_goals","local_contexts"):
        value[field]=[r for r in value[field] if r["id"] in goals]
    return value


def transfer_scope(before, after, requested):
    """Reopen proof work. Only exact statement and local obligation contracts may be offered."""
    from ..core.revision import impact
    from .author_scope import unchanged_local_targets
    changed = {row["node"] for row in impact(before, after)["statement"]}
    return unchanged_local_targets(before, after, set(requested) - changed)


def eligible(store, source, inputs):
    from .section_statements import bound_json
    if source["intake_sha256"] != inputs["intake"]["manifest"]["sha256"]:
        return set()
    current = inputs["inventory"]
    if current["attempt"] == source["source_attempt"]:
        return (set(source["nodes"]) if current["manifest"]["sha256"] == source["inventory"]
                and inputs["inventory_checks"]["attempt"] == source["checks_attempt"] else set())
    prior = store.committed_attempt(source["source_attempt"])
    require(prior and prior["manifest"]["sha256"] == source["inventory"]
            and bound_json(prior, "component-result.json") == prior["result"],
            "The assigned inventory no longer matches the controller receipt.")
    return transfer_scope(prior["result"]["data"], data(inputs, "inventory"), source["nodes"])


def live_targets(store, attempt, inputs, offered):
    """A batching hint only. The actual candidate must independently survive restore and compile."""
    targets = set()
    seen = set()
    events = store.events(kinds=(EVENT,"local_evidence_joined"))
    for event in reversed(events):
        source = event["payload"]
        if source.get("attempt") != attempt:
            continue
        if event["kind"] == "local_evidence_joined":
            return set()
        if source["module"] in seen:
            continue
        seen.add(source["module"])
        if offered.intersection(source["nodes"]):
            targets.update(eligible(store, source, inputs) & offered)
    return targets


def statement_index(index, inventory, targets):
    """Strip every proof selector before rebinding to another reviewed source snapshot."""
    from .author_index import starter, _selection
    result = starter()
    for node in targets:
        name, _, witness = _selection(index["nodes"][node])
        result["nodes"][node] = {"statement":name,"construction":witness} if witness else name
    for key in mandatory_goals(inventory, targets):
        result["goals"][key] = _selection(index["goals"][key])[0]
    return result
