"""Find other mapped uses of a disputed calculation. No changes to the DAG."""
from collections import Counter, deque


def _paths(rows, root, targets):
    """Shortest named paths without recursion, including cycles in the catalogue."""
    todo = deque([(root, [root])])
    seen = {root}
    found = {}
    while todo:
        name, path = todo.popleft()
        if name in targets:
            found[name] = path
        for child in sorted(rows.get(name, {}).get("dependencies", ())):
            if child in rows and child not in seen:
                seen.add(child)
                todo.append((child, path + [child]))
    return found


def named_consumers(rows, names, mappings, checks=()):
    """One shortest witness per reachable theorem or certificate, with shared roots grouped."""
    if not names:
        return []
    # A multi-source backward walk also finds downstream proofs that
    # reached the helper through a definition or through a private wrapper.
    parents = {}
    for key, row in rows.items():
        for dep in row.get("dependencies", ()):
            if dep in rows:
                parents.setdefault(dep, set()).add(key)
    successor = {key: None for key in sorted(names) if key in rows}
    todo = deque(successor)
    while todo:
        head = todo.popleft()
        for caller in sorted(parents.get(head, ())):
            if caller not in successor:
                successor[caller] = head
                todo.append(caller)
    used = {}

    def add(root, kind, key):
        if root not in successor:
            return
        if root not in used:
            path = [root]
            while successor[path[-1]] is not None:
                path.append(successor[path[-1]])
            used[root] = {"nodes": [], "checks": [], "path": path}
        used[root][kind].append(key)

    for nid, row in sorted(mappings.items()):
        add(row.get("proof"), "nodes", nid)
    for row in sorted(checks, key=lambda x: x["id"]):
        if row.get("outcome") == "proved":
            add(row.get("proof"), "checks", row["id"])
    return [used[k] for k in sorted(used, key=lambda key: (not used[key]["nodes"], len(used[key]["path"]), key))]


def replaced_step_consumers(checked, proposal, mappings, rows):
    """Trace earlier step helpers still reached after a new route is submitted.

    Only the compiler-bound Step 3 map is a baseline. No status can be
    inferred from a path or a disappearing helper. The ordinary acceptance
    rules compare the final terms, mappings, dependencies and reviews.
    """
    earlier = {(r["node"], r["step"]): r["mapping"] for r in checked.get("proof_step_bindings", [])}
    current = {}
    for row in proposal.get("proof_steps", ()):
        current.setdefault(row["node"], set()).update(row["declarations"])
    candidates = {}
    for item in proposal.get("proof_steps", ()):
        nid = item["node"]
        root = mappings.get(nid, {}).get("proof")
        old = earlier.get((nid, item["step"]))
        if not old or root not in rows:
            continue
        dropped = (set(old["declarations"]) & rows.keys()) - current[nid]
        if dropped:
            candidates.setdefault(nid, []).append((item["step"], dropped))
    replaced, helpers = [], set()
    for nid, steps in sorted(candidates.items()):
        reachable = _paths(rows, mappings[nid]["proof"], set().union(*(names for _, names in steps)))
        for step, names in steps:
            removed = sorted(names - reachable.keys())
            if removed:
                helpers.update(removed)
                replaced.append({"node": nid, "step": step, "removed": removed})
    users = named_consumers(rows, helpers, mappings, proposal.get("local_checks", ()))
    if users:
        return {"earlier_implementation": replaced, "consumers": users, "advisory_only": True,
                "guide": "One shortest path per root. Check all consumers of the earlier construction, "
                         "including local witnesses. Equality of values alone may leave the original argument unused."}


def other_implementations(inventory, bindings, mappings, rows, owner, step, local):
    """Follow both direct premise uses and overlapping passages in compound proofs.

    A later theorem may reach another implementation even after the named
    proof is fixed. The reader must decide whether both follow the source.
    Unknown mappings are omitted. Line overlap alone is a navigation cue.
    """
    nodes = {n["id"]: n for n in inventory["nodes"]}
    source = next((s["source"] for s in nodes[owner].get("proof_steps", []) if s["id"] == step), None)
    if not source or not bindings:
        return []
    owner_names = {mappings[owner]["proof"], local}
    premises = {p["id"] for p in inventory.get("premises", []) if owner in p.get("dependencies", [])}
    stated = {(x["node"], x["step"]): x for x in bindings}
    linked = []
    for nid, n in nodes.items():
        root = mappings.get(nid, {}).get("proof")
        if nid == owner or root not in rows:
            continue
        for s in n.get("proof_steps", []):
            binding = stated.get((nid, s["id"]))
            span = s["source"]
            via = sorted(premises.intersection(s.get("premises", [])))
            covers = (source.get("file") and span.get("file") == source["file"]
                      and span["start_line"] <= source["start_line"] <= source["end_line"] <= span["end_line"])
            if not binding or not (via or covers):
                continue
            labels = set(binding.get("declarations", [])) & rows.keys()
            if not labels:
                continue
            paths = _paths(rows, root, labels | owner_names)
            if paths.keys() & owner_names or not paths:
                continue
            linked.append({"node": nid, "step": s["id"], "source_line": span["start_line"],
                           "direct_premises": via, "enclosing_lines": bool(covers), "paths": paths})
    counts = Counter(name for entry in linked for name in entry["paths"])
    for entry in linked:
        paths = entry.pop("paths")
        # Show common helpers first, then the step's closest declaration.
        names = sorted(paths, key=lambda k: (-counts[k], len(paths[k]), k))
        entry["common_helpers"] = [k for k in names if counts[k] > 1]
        entry["mapped_paths"] = [paths[name] for name in names]
    return linked
