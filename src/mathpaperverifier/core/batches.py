"""Subsection ownership and dependency-safe batches; evidence stays per item."""
from math import ceil

from .contracts import digest, require, index_by_id
from .obligations import proof_targets


def heading_layout(rows):
    """Reserve TeX heading slots even when a heading has no formal items."""
    return {row["id"]: f"PaperOrder/Section{index:02}.lean"
            for index, row in enumerate(rows, 1)}


def paper_layout(inventory):
    used = {node["section"] for node in inventory["nodes"]} | {node["proof_section"] for node in inventory["nodes"] if node["proof_section"]}
    rows = sorted(inventory["sections"], key=lambda row: row["ordinal"])
    # Match the provisional single-TeX scaffold. Other inventories keep
    # their dense numbering, including manuscripts without section headings.
    if (len(rows) > 1 and rows[0].get("level") == "document"
            and all(r["id"] == f"section:{r.get('source', {}).get('start_line')}" for r in rows)
            and len({r["source"]["file"] for r in rows}) == 1):
        layout = {rows[0]["id"]: "PaperOrder/Section00.lean", **heading_layout(rows[1:])}
        return {key: value for key, value in layout.items() if key in used}
    return heading_layout(row for row in rows if row["id"] in used)


def review_batches(batch, nodes, count, phase):
    """Build contiguous, workload-aware review scopes on a single compiled batch."""
    if count <= 1:
        return [batch]
    indexes = index_by_id(nodes)
    ordered = [indexes[nid] for nid in batch["nodes"]]
    # Minimum useful scope avoids extra native sessions for small manuscripts.
    count = min(count, ceil(len(ordered) / 8))
    if count <= 1:
        return [batch]

    def weight(node):
        if phase == "statement":
            return 4 + len(node["required_checks"])
        return 2 + 3 * len(node["proof_steps"]) + 2 * len(node["required_checks"]) + len(node["proof_dependencies"])

    remaining = sum(map(weight, ordered))
    partitions, current, used = [], [], 0
    for index, node in enumerate(ordered):
        current.append(node["id"])
        used += weight(node)
        left = count - len(partitions)
        if left > 1 and (used * left >= remaining or len(ordered) - index == left):
            partitions.append(current)
            remaining -= used
            current, used = [], 0
    if current:
        partitions.append(current)
    return [{**batch, "id": batch["id"] + "/review-" + str(i), "nodes": targets, "review_partition": True}
            for i, targets in enumerate(partitions, 1)]


def paper_batches(plan, phase):
    """One coherent author workspace; all mathematical items stay separate."""
    selected = {node["id"] for node in plan["nodes"]} if phase == "statement" else proof_targets(plan["nodes"])
    nodes = [node for node in plan["nodes"] if node["id"] in selected]
    if not nodes:
        return []
    sections = sorted({(node["proof_section"] or node["section"]) if phase == "proof" else node["section"] for node in nodes})
    return [{"id": nodes[0]["id"], "nodes": [node["id"] for node in nodes], "sections": sections,
             "key": digest(["paper", phase])[:16], "dependencies": [], "paper": True}]


def section_batches(plan, phase):
    selected = set(plan["order"]) if phase == "statement" else proof_targets(plan["nodes"])
    nodes = [node for node in plan["nodes"] if node["id"] in selected]
    section = {node["id"]: (node["proof_section"] or node["section"]) if phase == "proof" else node["section"] for node in nodes}
    by_id = index_by_id(nodes)
    edges = {value: set() for value in section.values()}
    for node in nodes:
        dependencies = node["statement_dependencies"] + node["context_dependencies"] if phase == "statement" else node["proof_dependencies"]
        edges[section[node["id"]]].update(section[dep] for dep in dependencies if dep in section and section[dep] != section[node["id"]])
    # Whole subsections can be mutually dependent even when the item DAG is
    # acyclic. Join only those section SCCs; never invent a cyclic job graph.
    counter, indices, low, stack, active, components = 0, {}, {}, [], set(), []
    def visit(name):
        nonlocal counter
        indices[name] = low[name] = counter; counter += 1
        stack.append(name); active.add(name)
        for dep in sorted(edges[name]):
            if dep not in indices:
                visit(dep); low[name] = min(low[name], low[dep])
            elif dep in active:
                low[name] = min(low[name], indices[dep])
        if low[name] == indices[name]:
            found = set()
            while True:
                item = stack.pop(); active.remove(item); found.add(item)
                if item == name:
                    break
            components.append(found)
    for name in sorted(edges):
        if name not in indices:
            visit(name)
    groups = []
    owner = {name: index for index, group in enumerate(components) for name in group}
    pending = set(range(len(components)))
    while pending:
        ready = [index for index in pending if not {owner[dep] for name in components[index] for dep in edges[name] if owner[dep] != index} & pending]
        require(ready, "Section batching produced a dependency cycle.")
        index = min(ready, key=lambda i: min(plan["order"].index(nid) for nid in section if section[nid] in components[i]))
        selected = [nid for nid in plan["order"] if nid in by_id and section[nid] in components[index]]
        identifier = selected[0]
        groups.append({"id": identifier, "nodes": selected, "sections": sorted(components[index]),
                       "key": digest([phase, sorted(components[index])])[:16]})
        pending.remove(index)
    membership = {nid: group["id"] for group in groups for nid in group["nodes"]}
    for group in groups:
        parents = set()
        for nid in group["nodes"]:
            node = by_id[nid]
            dependencies = node["statement_dependencies"] + node["context_dependencies"] if phase == "statement" else node["proof_dependencies"]
            parents.update(membership[dep] for dep in dependencies if dep in membership and membership[dep] != group["id"])
        group["dependencies"] = [other["id"] for other in groups if other["id"] in parents]
    return groups
