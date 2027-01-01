"""Proof readiness from exact statement, context and proof dependencies."""
from .contracts import canonical, require


def required_reviews(plan, reviews):
    dependencies = {}
    for node in plan["nodes"]:
        nid = node["id"]
        parents = set(node["statement_dependencies"] + node["proof_dependencies"] + node["context_dependencies"])
        require(nid not in dependencies and reviews.get(nid) and parents <= dependencies.keys(),
                "Invalid review coverage or source dependency order.")
        dependencies[nid] = set(reviews[nid]).union(*(dependencies[parent] for parent in parents))
    return dependencies


def proof_windows(plan, batches, reviews, *, groups=None):
    """Initial queue or a validated replacement for its never-started suffix."""
    if not batches:
        require(not groups, "Unexpected proof targets.")
        return []
    batch, = batches
    dependencies = required_reviews(plan, reviews)
    nodes = batch["nodes"]
    if groups is None:
        initial = dependencies[nodes[0]]
        cut = next((i for i, nid in enumerate(nodes) if not dependencies[nid] <= initial), len(nodes))
        groups = [part for part in (nodes[:cut], nodes[cut:]) if part]
    flat = [n for part in groups for n in part]
    require(all(groups) and len(flat) == len(set(flat)) == len(nodes) and set(flat) == set(nodes),
            "Proof windows must partition every proof target exactly once.")
    position = {nid: i for i, nid in enumerate(flat)}
    sections = {}
    # Include transitive prerequisite paths through definitions with no proof job.
    upstream = {}
    for node in plan["nodes"]:
        nid = node["id"]
        sections[nid] = node["proof_section"] or node["section"]
        parents = set(node["statement_dependencies"] + node["proof_dependencies"] + node["context_dependencies"])
        upstream[nid] = parents.union(*(upstream[n] for n in parents))
        if nid in position:
            require(all(position[n] < position[nid] for n in upstream[nid] if n in position),
                    "A proof window precedes a required source dependency.")
    return [{**batch, "id": group[0], "nodes": group, "sections": sorted({sections[nid] for nid in group}),
             "required_reviews": sorted(set().union(*(dependencies[nid] for nid in group)))}
            for group in groups]


def ready_groups(plan, reviews, completed, fixed):
    """Coalesce all currently released items. A delayed reviewer blocks only its cone."""
    from .obligations import proof_targets

    deps = required_reviews(plan, reviews)
    targets = proof_targets(plan["nodes"])
    previous = {nid for group in fixed for nid in group}
    require(previous <= targets, "A submitted proof belongs to another plan.")
    available, pending = [], []
    for row in plan["nodes"]:
        nid = row["id"]
        if nid in targets - previous:
            (available if deps[nid] <= completed else pending).append(nid)
    if not available:
        return None
    return [*fixed, available] + ([pending] if pending else [])


def stable_groups(plan, groups, fixed, checked):
    """Keep unsettled file moves in one window without delaying unrelated proofs.

    A cross-section proof can force a refactor of imports and declarations in
    both files. If either file still has pending readers, freezing neighbours
    now can invalidate their proof closures at the next merge. Only use actual
    checked locations. The original DAG, review jobs and claimed prefix stand.
    """
    if not groups or len(groups) != len(fixed) + 2:
        return groups
    ready, waiting = map(set, groups[-2:])
    suffix = ready | waiting
    rows = {row["node"]: row for row in checked.get("mappings", []) if row["node"] in suffix}
    layout = plan["module_layout"]
    files, moves = {}, []
    for node in plan["nodes"]:
        nid = node["id"]
        if nid not in suffix:
            continue
        row = rows.get(nid, {})
        actual = row.get("proof_file")
        expected = layout[node["proof_section"] or node["section"]]
        files[nid] = {layout[node["section"]], expected, row.get("file"), actual} - {None}
        if row.get("status") == "proved" and actual and actual != expected:
            moves.append({actual, expected})
    if not moves:
        return groups
    unsettled = set().union(*(files[n] for n in waiting))
    affected = set()
    while True:
        new = set().union(*(pair for pair in moves if pair & unsettled)) - affected
        if not new:
            break
        affected.update(new)
        unsettled.update(new)
    if not affected:
        return groups
    delayed, first, later = set(), [], []
    for node in plan["nodes"]:
        nid = node["id"]
        parents = node["statement_dependencies"] + node["proof_dependencies"] + node["context_dependencies"]
        if (nid in waiting or files.get(nid, set()) & affected or delayed.intersection(parents)):
            delayed.add(nid)
        if nid in suffix:
            (later if nid in delayed else first).append(nid)
    return [*fixed, *([first] if first else []), later]


def _restore_chain(store, prefix):
    """A replacement Step 3 may have dropped proofs. Restore editable baselines.

    Only change the source edge on reopened, unclaimed jobs. Prior attempt
    specifications remain in their frozen controller contexts. Explicit merge
    rebases have already removed the shared marker and stay untouched.
    """
    import json
    import time
    with store.transaction() as db:
        rows = {row["id"]: row for row in db.execute(
            "SELECT id,spec,state,attempt FROM jobs WHERE active=1 AND (id GLOB ? OR id='archive_precheck')",
            (prefix + "proof*",))}
        specs = {key: json.loads(row["spec"]) for key, row in rows.items()}
        restored = {}
        for key, spec in specs.items():
            options = spec["options"]
            if spec["role"] != "proofs" or not options.pop("shared_proof_base", False):
                continue
            base = options.pop("queue_after")
            require(base == options["base_job"] or base in specs and specs[base]["role"] == "proofs",
                    "Unknown proof predecessor while restoring the continuous writer.")
            options["base_job"] = restored[key] = base
            if base not in spec["dependencies"]:
                spec["dependencies"].append(base)
        changed = set(restored)
        for key, spec in specs.items():
            candidate = spec["options"].get("candidate_job")
            if candidate in restored:
                spec["options"]["base_job"] = restored[candidate]
                changed.add(key)
            if key == "archive_precheck":
                for writer, base in restored.items():
                    if writer in spec["dependencies"] and base not in spec["dependencies"]:
                        spec["dependencies"].append(base)
                        changed.add(key)
        require(all(rows[k]["state"] == "pending" and not rows[k]["attempt"] for k in changed),
                "Cannot switch an active or committed proof to an unchecked baseline.")
        db.executemany("UPDATE jobs SET spec=? WHERE id=?", [(canonical(specs[k]).decode(), k) for k in changed])
        db.execute("INSERT INTO events(at,kind,payload) VALUES(?,?,?)",
                   (time.time(), "proof_chain_restored", canonical({"prefix": prefix, "bases": restored}).decode()))
    return bool(restored)


def rebatch(store, plan, config, completed):
    """Move only unclaimed proof work, never a submitted review or proof.

    Called by the sole engine under its run lock. A resumed run uses the
    stored prefix, including interrupted generations and pending rework.
    """
    if config.get("execution_profile") != "prompt-paced" or config.get("execution_granularity") != "paper":
        return False
    prefix = "node/" + config.get("_node_namespace", plan["binding"][:16]) + "/"
    if not any(job.startswith(prefix + "statement_check:") for job in completed):
        return False
    rows = [row for row in store.jobs(with_results=False, manifest_summary=True) if row["id"].startswith(prefix)]
    writers = [row for row in rows if row["spec"]["role"] == "proofs"]
    if not writers:
        return False
    first = next(row["id"] for row in rows if row["spec"]["role"] == "statements")
    from .pending_repairs import author_holds
    if first in author_holds(rows):
        # A known whole-batch return would immediately undo this split.
        return False
    check = next(k for k in completed if k.startswith(prefix + "statement_check:"))
    shared = any(row["spec"]["options"].get("shared_proof_base") for row in writers)
    was_shared = shared
    if (isinstance(completed, dict) and all(row["state"] == "pending" and not row["attempt"] for row in writers)
            and (shared or config.get("author_mode") == "continuous")):
        from .proof_base import shared_base_ready

        bindings = config.get("component_bindings", {})
        shared = (all(bindings.get(k, k) == k for k in ("lean.audit", "nodes.merge", "nodes.aggregate"))
                  and shared_base_ready(plan, completed, first, check))
        if was_shared and not shared:
            return _restore_chain(store, prefix)
    by_base = {}
    for row in writers:
        options = row["spec"]["options"]
        by_base[options.get("queue_after", options["base_job"])] = row
    ordered = []
    while first in by_base:
        row = by_base.pop(first)
        ordered.append(row)
        first = row["id"]
    # A merge conflict may have required an explicit rebase. Preserve that schedule.
    if len(ordered) != len(writers):
        return False
    fixed = []
    for row in ordered:
        if row["state"] == "done":
            fixed.append(row["spec"]["options"]["target_nodes"])
        elif row["state"] != "pending" or row["attempt"]:
            return False
        else:
            break
    if (len(fixed) == len(writers)
            or any(row["state"] != "pending" or row["attempt"] for row in ordered[len(fixed):])):
        return False
    reviews = {}
    for row in rows:
        if row["spec"]["role"] == "statement_review":
            for nid in row["spec"]["options"]["target_nodes"]:
                reviews.setdefault(nid, []).append(row["id"])
    groups = ready_groups(plan, reviews, set(completed), fixed)
    if isinstance(completed, dict) and groups:
        checked = completed[check]["result"]["data"]
        groups = stable_groups(plan, groups, fixed, checked)
    if not groups or (was_shared == shared and groups == [row["spec"]["options"]["target_nodes"] for row in ordered]):
        return False
    from ..workflow import expand_sections
    jobs, gates = expand_sections(plan, config, proof_groups=groups, shared_proof_base=shared)
    return store.replace_proof_suffix(prefix, jobs, gates, groups, len(fixed))
