"""Compute proof consumers independently of the order in which workers ran."""
from collections import defaultdict, deque

from .contracts import require


def prerequisites(inventory, *, reading=False):
    """Source obligations. Reading links alone cannot force proof rework."""
    nodes = {row["id"]: row for row in inventory["nodes"]}
    premises = {row["id"]: row for row in inventory.get("premises", [])}
    graph = {}
    owned = defaultdict(list)
    for row in premises.values():
        owned[row.get("node")].append(row["id"])
    for key, node in nodes.items():
        pending = [dep for field in ("statement_dependencies", "proof_dependencies")
                   for dep in node.get(field, [])]
        if reading:
            pending.extend(node.get("context_dependencies", ()))
        pending.extend(dep for step in node.get("proof_steps", []) for dep in step.get("premises", []))
        pending.extend(owned[key])
        pending.extend(dep for check in node.get("required_checks", []) for dep in check.get("allowed_dependencies", []))
        if node.get("parent_item"):
            pending.append(node["parent_item"])
        seen = set()
        while pending:
            dep = pending.pop()
            if dep in seen:
                continue
            seen.add(dep)
            if dep in premises:
                row = premises[dep]
                pending.extend(row.get("dependencies", []))
                pending.append(row.get("node"))
        graph[key] = seen.intersection(nodes) - {key}
    return graph


def compiled_edges(inventory, checked, branches=()):
    """None denotes incomplete compiler coverage. Never infer independence from missing data."""
    graph = {n["id"]: set() for n in inventory["nodes"]}
    all_nodes = graph.keys()
    counts = checked.get("dependency_receipt", {}).get("counts", {})
    # Partial author trees have no authority to exclude a possible consumer.
    if (not checked.get("ok") or counts.get("deferred") != 0 or counts.get("nodes") != len(graph)
            or set(checked.get("source_dependency_comparison", {})) != all_nodes):
        return None
    steps = {row["id"]+"/"+step["id"]:row["id"] for row in inventory["nodes"] for step in row.get("proof_steps",[])}
    if set(checked.get("step_dependency_comparison", {})) != steps.keys():
        return None
    for audit in (checked, *branches):
        for field in ("source_dependency_comparison","step_dependency_comparison"):
            for item, edges in audit.get(field, {}).items():
                key = item if field == "source_dependency_comparison" else steps.get(item)
                if key not in graph:
                    return None
                for dep, info in edges.items():
                    alignment = info.get("alignment") or {}
                    if dep in graph and (alignment.get("observed") or alignment.get("paths")
                                         or info.get("path") or info.get("type_or_combined_path")
                                         or info.get("owner_path") or not alignment):
                        graph[key].add(dep)
    return graph


def review_graph(inventory, checked):
    compiled = compiled_edges(inventory, checked)
    if compiled is None:
        return prerequisites(inventory, reading=True)
    return {k: deps | compiled[k] for k, deps in prerequisites(inventory).items()}


def consumers(inventory, changed, checked, branches=()):
    graph = prerequisites(inventory)
    targets = set(changed)
    require(targets and targets <= graph.keys(), "Unknown originating proof node.")
    compiled = compiled_edges(inventory, checked, branches)
    if compiled is None:
        return {"roots":sorted(targets), "nodes":sorted(graph), "complete":False, "paths":{},
                "source_paths":reach(graph,targets), "lean_paths":None}
    paths = reach({key:graph[key]|compiled[key] for key in graph},targets)
    return {"roots":sorted(targets), "nodes":sorted(paths), "paths":paths, "complete":True,
            "source_paths":reach(graph,targets), "lean_paths":reach(compiled,targets)}


def reach(graph, targets):
    downstream = defaultdict(set)
    for owner, deps in graph.items():
        for dep in deps:
            downstream[dep].add(owner)
    paths = {key:[key] for key in sorted(targets)}
    queue = deque(paths)
    while queue:
        key = queue.popleft()
        for nxt in sorted(downstream[key]):
            if nxt not in paths:
                paths[nxt] = [*paths[key], nxt]
                queue.append(nxt)
    return paths


def retained_consumers(jobs, merges, candidates, roots):
    """Keep signed sibling work on a common frozen interface.

    Only retain a previously accepted consumer when serial integration MUST
    revisit it after an edited predecessor. The merge checks the compiled
    bindings and actual review inputs again. No merge/coverage, no shortcut.
    """
    by_id = {r["id"]:r for r in jobs}
    ordered = {j["spec"]["options"].get("candidate_job"): j for j in jobs
               if j["spec"]["options"].get("phase") == "proof" and
               j["spec"].get("component") == "nodes.merge"}
    held = set()
    for m in merges:
        writer = m["candidate_job"]
        if writer not in candidates or writer in roots or writer not in ordered:
            continue
        merge = ordered[writer]
        options = by_id[writer]["spec"]["options"]
        reviews = m.get("review_jobs", [])
        required = {writer, m.get("check_job"), m.get("previous_merge"), *reviews}
        if (not options.get("shared_proof_base") or not reviews or merge["state"] != "done"
                or not required <= set(merge["spec"]["dependencies"])
                or any(by_id.get(k, {}).get("state") != "done" for k in required)
                or any(((by_id[k].get("result") or {}).get("summary") or {}).get("verdict") != "passed"
                       for k in reviews)):
            continue
        # Require a continuous checked chain back through each edited owner.
        chain, seen, parent = set(), set(), m.get("previous_merge")
        while parent in by_id and parent not in seen:
            seen.add(parent)
            prior = by_id[parent]["spec"]
            opts = prior["options"]
            owner = opts.get("candidate_job")
            if (prior.get("component") != "nodes.merge" or owner not in prior["dependencies"]
                    or opts.get("phase") != "proof"):
                break
            chain.add(owner)
            parent = opts.get("previous_merge")
            if parent not in prior["dependencies"]:
                break
        if roots and set(roots) <= chain:
            held.add(writer)
    return held


def proof_targets(store, jobs, roots, targets, review):
    """Invalidate real consumers. Serial merge and archive gates still run again."""
    writers = [r for r in jobs if r["spec"]["role"] == "proofs" and r["spec"]["options"].get("node")
               and not r["id"].startswith("early-statement/")]
    shared = [r for r in writers if r["spec"]["options"].get("shared_proof_base")]
    if not shared:
        return targets
    base = {r["spec"]["options"]["input_aliases"]["interface_checks"] for r in shared}
    require(len(base)==1, "Rolling proof windows no longer agree on their checked interface.")
    check = next(iter(base))
    snapshots = store.completed(only={"inventory",check})
    inventory = snapshots["inventory"]["result"]["data"]
    if not roots:
        roots = {nid for r in writers if r["id"] in targets for nid in r["spec"]["options"]["target_nodes"]}
    # Include the checked deltas of previously revised writers, not just the initial tree.
    revisions = [row["id"] for row in jobs if row["state"]=="done" and
                 row["spec"]["options"].get("layout_phase")=="proof" and row["spec"]["options"].get("project_job")]
    extra = [saved["result"]["data"] for saved in store.completed(only=revisions).values()] if revisions else []
    scope = consumers(inventory,roots,snapshots[check]["result"]["data"],extra)
    affected = set(scope["nodes"])
    owners = {r["id"] for r in writers if affected.intersection(r["spec"]["options"]["target_nodes"])}
    # Workers that actually consume an earlier repaired window must read its validated merge.
    # Never add a backward edge to the merge chain.
    merges = sorted((row["spec"]["options"] for row in jobs
                     if row["spec"]["options"].get("phase") == "proof" and
                     row["spec"]["options"].get("candidate_job") in owners), key=lambda o:o["merge_index"])
    shared_ids = {r["id"] for r in shared}
    held = retained_consumers(jobs, merges, owners, set(targets)) if scope["complete"] else set()
    if held:
        owners -= held
        scope["held_nodes"] = sorted(affected & {nid for r in shared if r["id"] in held
                                                for nid in r["spec"]["options"]["target_nodes"]})
    if scope["complete"]:
        # A writer can own many nodes. A direct return may have siblings in
        # that same batch. Only an identical, separately reviewed receipt can
        # survive review_reuse.plan and the subsequent merge.
        same_batch = {nid for r in writers if r["id"] in targets
                      for nid in r["spec"]["options"]["target_nodes"]}
        conditional = (affected & same_batch) - set(scope["roots"])
        if conditional:
            scope["held_nodes"] = sorted(set(scope.get("held_nodes", ())) | conditional)
    for merge in merges[1:]:
        if merge["candidate_job"] in held:
            continue
        writer = merge["candidate_job"]
        if writer in shared_ids and writer not in targets and merge.get("previous_merge"):
            store.rebase_branch(writer,merge["previous_merge"])
    review["proof_impact"] = scope
    store.event("proof_impact", {**scope, "writers":sorted(owners), "review":review.get("task")})
    return sorted(set(targets) | owners)
