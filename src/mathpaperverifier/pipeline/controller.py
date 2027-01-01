"""Three scheduling boundaries, orthogonal to the unchanged seven-step acceptance DAG."""
from ..core.contracts import Task, require

MODES=("legacy","sequential","pipelined","external")
MILESTONES=("formalization","verification","delivery")
AUTHORS={"primary_draft","support_draft","interface_draft","candidate_snapshot"}


def validate_mode(req):
    mode=req["execution"]
    if mode=="legacy":
        return
    if mode=="external":
        require(req["lean_project"] and not req["fresh_manuscript"] and not req["baseline"]
                and req["trust_project_build"] and not req["handoff"],
                "External verification needs a local Lean project and explicit trust_project_build for its Lake code. No inherited review.")
    else:
        require(req["fresh_manuscript"] and req["author_mode"]=="continuous"
                and req["execution_profile"]=="prompt-paced",
                "Use a fresh, managed whole-paper scaffold for autonomous formalization.")


def tasks_for_mode(tasks, request):
    mode=request["execution"]
    if mode != "legacy" and request.get("novelty_mode") == "research":
        # Research needs the registered claims, not a second graph reading. Normal
        # invalidation of the inventory also invalidates this actual assessment.
        from dataclasses import replace
        tasks = [replace(t, dependencies=("intake", "inventory", "inventory_checks"))
                 if t.id == "literature" else t for t in tasks if t.id != "literature_draft"]
    if request.get("source_mode")=="tex" and (mode!="legacy" or request.get("review_request") or request.get("fresh_manuscript")):
        # Rendering can finish after the author starts. It never creates an
        # edition obligation or substitutes for original manuscript review.
        tasks=[*tasks,Task("tex_preview","source.preview",1,("intake",))]
    if mode=="legacy":
        return tasks
    external=mode=="external"
    audit=Task("candidate_snapshot","pipeline.candidate",3,("intake",) if external else ("intake","primary_draft"),
               options={"external":external})
    from dataclasses import replace
    bound=[]
    for task in tasks:
        # Carry the actual accepted records into reporting. Independent Lean-only
        # roles must never gain additional source inputs through a scheduling barrier.
        extra=[]
        if task.id in {"report_draft","delivery"}:
            extra.append("candidate_snapshot")
            if any(t.id=="tex_preview" for t in tasks):
                extra.append("tex_preview")
        if task.id == "literature" and request.get("novelty_mode") == "research":
            # Keep first-pass acquisition parallel. On a return the previous
            # search stays available but no assessment restarts on a moving target.
            task=replace(task, options={**task.options,"revision_gate":"graph_review"})
        if task.id == "final_review/literature" and request.get("novelty_mode") == "research":
            # Search can overlap registry review. Do not pay for a final reader
            # before the source scope is stable, or show it the graph verdict.
            task=replace(task, options={**task.options,"phase_gate":"graph_review"})
        if task.id in {"inventory","independent_inventory"} and mode in {"external","sequential"}:
            # This is a scheduling prerequisite only. It carries no input in the blind packet.
            task=replace(task,options={**task.options,"phase_gate":"candidate_snapshot"})
        bound.append(replace(task, dependencies=task.dependencies+tuple(extra)) if extra else task)
    return [audit,*bound]


def phase(job,stage):
    if job in {"intake","tex_preview"}:
        return "initialization"
    if job in AUTHORS:
        return "formalization"
    if stage==7 or job in ("report_draft","archive_reproduction","archive_precheck"):
        return "delivery"
    return "verification"


def author_only(config, completed, until):
    """The proof queue must never depend on work this scheduler cannot dispatch."""
    return until=="formalization" or (config.get("execution")=="sequential" and "candidate_snapshot" not in completed)


def isolated_draft(config):
    """The per-attempt flag also covers a pipelined run stopped at formalization."""
    return config.get("author_only") is True or config.get("execution")=="sequential"


def select(ready,config,completed,until, *, generations=None, live_jobs=()):
    mode=config.get("execution","legacy")
    # A stale branch (notably a written-proof reader) can have all its
    # source inputs before the replacement plan has even been installed.
    # Keep this a scheduling barrier, never an input to a blind reader.
    if "node_plan" not in completed:
        ready=[t for t in ready if not t.id.startswith("node/")]
        if any(job.startswith("node/") for job in live_jobs):
            ready=[t for t in ready if t.id != "node_plan"]
    generations = generations or {}
    ready=[t for t in ready if not t.options.get("phase_gate") or t.options["phase_gate"] in completed]
    ready=[t for t in ready if not t.options.get("revision_gate") or not generations.get(t.id,0)
           or t.options["revision_gate"] in completed]
    if mode=="legacy":
        return [t for t in ready if until == "delivery" or t.stage != 7]
    if mode=="external" and "candidate_snapshot" not in completed:
        return [t for t in ready if t.id in {"intake","candidate_snapshot"}]
    if author_only(config,completed,until):
        return [t for t in ready if t.id in AUTHORS|{"intake","tex_preview"}]
    # report_draft and independent review of the actual rendered report remain mandatory in Step 5.
    return [t for t in ready if (t.stage!=7 or until=="delivery")
            and (t.id!="acceptance" or "candidate_snapshot" in completed)]


def reached(completed,until):
    return {"formalization":"candidate_snapshot","verification":"acceptance",
            "delivery":"delivery"}[until] in completed


def check_target(config,until):
    require(until in MILESTONES,"Invalid execution milestone.")
    require(until!="formalization" or config.get("execution") in {"sequential","pipelined"},
            "A formalization checkpoint requires an autonomous author.")
