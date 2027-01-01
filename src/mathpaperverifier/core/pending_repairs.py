"""Avoid launching a proof against a batch already due back to its author.

A scheduling observation only. The normal return handler still joins all
peer judgments, computes the actual repair and revalidates retained checks.
"""
from collections import defaultdict, deque


def author_holds(rows):
    """Map an active producer to a concrete peer return on its checked input."""
    jobs = {j["id"]:j for j in rows}
    held = {}
    for reviewer in rows:
        if reviewer["state"]!="needs_revision":
            continue
        spec=reviewer["spec"]
        opts=spec.get("options",{})
        outcome=reviewer.get("result") or {}
        if (spec.get("role")!="statement_review" or spec.get("stage")!=3
                or not opts.get("review_partition") or opts.get("early_statement_section")
                or not opts.get("target_nodes")
                or outcome.get("outcome")!="needs_revision" or outcome.get("retry_self")
                or outcome.get("rework_category") not in {"proof","statement",None}):
            continue
        check=opts.get("input_aliases",{}).get("interface_checks")
        source=jobs.get(check)
        if (not source or source["state"]!="done" or source["spec"].get("stage")!=3
                or check not in spec["dependencies"]):
            continue
        key=source["spec"].get("options",{}).get("project_job")
        job=jobs.get(key)
        if (job and job["state"]=="done" and key in source["spec"]["dependencies"]
                and job["spec"].get("stage")==3 and job["spec"]["role"]=="statements"
                and job["spec"]["options"].get("paper_batch")
                and set(opts.get("target_nodes",())) <= set(job["spec"]["options"].get("target_nodes",()))):
            held[key]=reviewer["id"]
    return held


def proof_holds(rows):
    """Only future dependent model calls wait. Keep other reviewers and batches moving."""
    roots=author_holds(rows)
    if not roots:
        return {}
    graph=defaultdict(list)
    for row in rows:
        for key in row["spec"]["dependencies"]:
            graph[key].append(row["id"])
    queue=deque(roots)
    causes=dict(roots)
    while queue:
        key=queue.popleft()
        for child in graph[key]:
            if child not in causes:
                causes[child]=causes[key]
                queue.append(child)
    return {j["id"]:causes[j["id"]] for j in rows
            if j["state"]=="pending" and j["id"] in causes and j["spec"]["stage"]==4
            and j["spec"]["role"] in {"proofs","proof_review"}}



def dependency_flags(nodes, jobs, events, assessment=None, *, reopened=None, background=None, premises=()):
    """Derive temporary presentation flags from actual rework and merge receipts.

    Job generations enforce input integrity. A superseded merge alone is not
    a mathematical failure. No flag is ever an acceptance or review receipt.
    """
    from .proof_impact import prerequisites, reach
    by_id = {j["id"]: j for j in jobs}
    graph = prerequisites({"nodes": nodes, "premises": premises})
    context = {n["id"]: set(n.get("context_dependencies", ())) for n in nodes}
    pending, failed, retained = set(), set(), set()
    by_writer = defaultdict(list)
    for j in jobs:
        opts = j["spec"]["options"]
        if opts.get("candidate_job") and opts.get("phase"):
            by_writer[opts["candidate_job"],opts["phase"]].append(j)
    for entry in events:
        event = entry["payload"]
        task = by_id.get(event["target"])
        if not task or task["spec"]["role"] not in ("statements", "proofs"):
            continue
        previous = event.get("reopened", {}).get(task["id"], {}).get("generation")
        if previous is not None and task.get("generation", previous + 1) != previous + 1:
            # A later return in the same batch must not revive a closed issue.
            continue
        review = event.get("review") or {}
        impact = review.get("proof_impact") or {}
        roots = set(impact.get("roots") or review.get("mathematical_rework_nodes", ())) & graph.keys()
        if not roots:
            continue
        phase = "proof" if task["spec"]["role"] == "proofs" else "statement"
        roots.intersection_update(task["spec"]["options"].get("target_nodes") or roots)
        if not roots:
            continue
        merges = by_writer[task["id"], phase]
        # Closing the current integrated version clears the root. No timers.
        if merges and all(r["state"] == "done" for r in merges):
            continue
        if not merges and task["state"] == "done":
            continue
        pending.update(roots)
        for key, old in event.get("reopened", {}).items():
            if old["state"] == "done" and key in by_id:
                if (old.get("generation") is not None
                        and by_id[key].get("generation") != old["generation"] + 1):
                    continue
                if reopened is not None and old.get("attempt"):
                    reopened[key] = old
                opts = by_id[key]["spec"]["options"]
                if opts.get("phase") in {"statement","proof"} and opts.get("candidate_job"):
                    retained.update(opts.get("target_nodes", []))
        # Historical impact paths include reading context. Only an observed Lean
        # edge can promote an otherwise context-only link to a mathematical one.
        observed = {pair for path in (impact.get("lean_paths") or {}).values()
                    for pair in zip(path, path[1:])}
        for parent, child in observed:
            if parent in graph and child in graph:
                graph[child].add(parent)
        for key in impact.get("held_nodes", []):
            path = impact.get("paths", {}).get(key, [])
            if path and path[0] in roots and path[-1] == key:
                for parent, child in zip(path,path[1:]):
                    if (parent in graph and child in graph
                            and (parent not in context[child] or (parent, child) in observed)):
                        graph[child].add(parent)
    for item in (assessment or {}).get("nodes", []):
        if (item.get("closed") and item.get("confirmed_findings") and item["node"] in graph
                and (item.get("negative_components") or item.get("conclusion") == "refuted")):
            failed.add(item["node"])
    if background is not None:
        for key, refs in context.items():
            if related := (refs - graph[key]) & failed:
                background[key] = sorted(related)
    result = {}
    for status, roots in (("waiting", pending), ("blocked", failed)):
        for key, path in reach(graph,roots).items():
            if len(path) > 1 and key not in pending | failed:
                result[key] = {"status":status, "path":path, "prior_merge":key in retained}
    return result
