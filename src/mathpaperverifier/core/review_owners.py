"""Resolve registered checklist pairs without decoding user-defined IDs."""
from .contracts import require
from .obligations import citation_goal_id


def checklist_owners(inventory, audits=(), repairs=()):
    """A slash can belong to either identifier. Index the actual pairs once."""
    index = {}
    def bind(item, aspect, owner):
        require(index.setdefault((item, aspect), owner) == owner,
                f"Ambiguous review owner for {item} ({aspect}).")
    for node in inventory["nodes"]:
        nid = node["id"]
        for step in node.get("proof_steps", ()):
            bind(nid + "/" + step["id"], "original_step", nid)
        for goal in node.get("required_checks", ()):
            for aspect in ("local_goal", "context_availability"):
                bind(nid + "/" + goal["id"], aspect, nid)
    for use in inventory.get("citation_uses", ()):
        if use.get("role") == "proof":
            for premise in [None, *use.get("premises", ())]:
                for aspect in ("local_goal", "context_availability"):
                    bind(use["node"] + "/" + citation_goal_id(use, premise), aspect, use["node"])
    for row in repairs:
        for aspect in ("repair_kind", "repair_coverage", "repair_semantics", "repair_route"):
            bind(row["id"], aspect, row["node"])
    for audit in audits:
        for nid, edges in audit.get("source_dependency_comparison", {}).items():
            for dep in edges:
                for aspect in ("dependency_difference", "statement_dependency_difference", "final_dependency_difference"):
                    bind(nid + "/" + dep, aspect, nid)
        for step, edges in audit.get("step_dependency_comparison", {}).items():
            nid = index.get((step, "original_step"))
            if nid is not None:
                for dep in edges:
                    for aspect in ("step_dependency_difference", "final_step_dependency_difference"):
                        bind(step + "/" + dep, aspect, nid)
    return index


def check_owners(row, nodes, index):
    item, aspect = row.get("item"), row.get("aspect", "")
    if not isinstance(item, str):
        return set()
    if (item, aspect) in index:
        return {index[item, aspect]}
    if aspect in {"local_goal", "context_availability", "original_step"} or aspect.endswith("dependency_difference"):
        # Legacy rows lacking registered children cannot pick one ambiguous prefix.
        return {nid for nid in nodes if item.startswith(nid + "/")}
    return {item} if item in nodes else set()
