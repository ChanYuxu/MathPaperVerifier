"""Single validation boundary for preview, creation and dynamically scheduled jobs."""
from dataclasses import replace
from graphlib import CycleError, TopologicalSorter

from ..core.contracts import digest, require, ContractError


def bind(tasks, request, registry):
    roles, aliases = request["role_bindings"], request["component_bindings"]
    from ..core.schemas import SCHEMAS
    require("policy.accept" not in aliases, "The acceptance kernel is fixed by the policy, not a replaceable worker component.")
    require(aliases.keys() <= {task.component for task in tasks} | {"nodes.merge", request["agent_component"]},
            "Unknown component binding.")
    require(roles.keys() <= SCHEMAS.keys(), "Unknown mathematical role binding.")
    for provider in roles.values():
        registry.get(provider, "agent")
    result = []
    for task in tasks:
        capability = task.capability
        implementation = roles.get(task.role, aliases.get(task.component, task.component))
        options = {**task.options, "capability": capability}
        if task.role == "inventory" and request["author_mode"] != "continuous" and request["execution_granularity"] == "paper" and request["scope"] == "whole-paper":
            options["whole_paper_author"] = True
        if task.id == "inventory" and request["source_partition_count"]:
            options.update(registry_author=implementation, source_partition_count=request["source_partition_count"],
                           whole_paper_author=False)
            implementation = "source.inventory-assembly"
        result.append(replace(task, component=implementation, options=options))
    validate_tasks(result, registry)
    return result


def validate_tasks(tasks, registry):
    names = {task.id for task in tasks}
    require(len(names) == len(tasks), "Duplicate task ID in the execution plan.")
    topology = TopologicalSorter()
    for task in tasks:
        registry.get(task.component, task.capability)
        require(task.id != "acceptance" or task.component == task.capability == "policy.accept",
                "The acceptance kernel is fixed.")
        if "registry_author" in task.options:
            require(task.options["registry_author"] != task.component, "Choose an actual designated source author.")
            registry.get(task.options["registry_author"], "agent")
        if "agent" in task.options:
            registry.get(task.options["agent"], "agent")
        prerequisites = set(task.dependencies)
        for key in ("phase_gate","revision_gate"):
            if task.options.get(key):
                prerequisites.add(task.options[key])
        missing = prerequisites - names
        require(not missing, f"Unresolved dependencies for {task.id}: {sorted(missing)}")
        topology.add(task.id, *sorted(prerequisites))
    try:
        topology.prepare()
    except CycleError as exc:
        raise ContractError(f"Cycle in the execution plan: {exc.args[1]}") from exc


def summary(tasks):
    from .controller import phase
    from .checkpoints import BOUNDARIES
    rows = [t.json() for t in tasks]
    return {"initial_tasks": len(rows), "plan_sha256": digest(rows),
            "boundaries": [b.summary() for b in BOUNDARIES.values() if any(t.id==b.result for t in tasks)
                           and not (b.milestone=="formalization" and any(t.options.get("external") for t in tasks))],
            "ownership": {t.id: ("verification" if t.id=="candidate_snapshot" and t.options.get("external") else phase(t.id,t.stage))
                          for t in tasks},
            "dependencies": {t.id:list(t.dependencies) for t in tasks},
            "scheduling_only": {t.id: t.options["phase_gate"] for t in tasks if t.options.get("phase_gate")},
            "on_return_only": {t.id: t.options["revision_gate"] for t in tasks if t.options.get("revision_gate")},
            "steps": {str(i): [task.id for task in tasks if task.stage == i] for i in range(1, 8)},
            "bindings": {t.id: {"component": t.component, "capability": t.capability} for t in tasks}}
