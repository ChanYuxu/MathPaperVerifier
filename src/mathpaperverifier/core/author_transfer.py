"""The writer may submit a corrected interface and its proof together.

Only transport is shared. Neither the paper verdict nor a check, repair or
review is derived from the answers here.
"""
from pathlib import Path

from .contracts import digest, load_json
from .files import inside, tree_manifest, verify_tree, file_sha256

RECEIPT = "joint-author-submission.json"


def requests(history):
    """A response belongs to one event and owner, never just to a name."""
    rows = []
    for change in history:
        review = change.get("review") or {}
        categories = review.get("mathematical_rework_nodes_by_category") or {}
        nodes = set(review.get("mathematical_rework_nodes") or ())
        nodes.update(n for ids in categories.values() for n in ids)
        for node in sorted(nodes) or [None]:
            rows.append({"key": "R" + str(len(rows)+1), "event": change.get("event"),
                         "node": node, "categories": sorted(k for k,v in categories.items() if node in v),
                         "task": review.get("task"), "review_sha256": review.get("manifest_sha256")})
    return rows


def revision_focus(plan, history):
    keys = {row["id"]:row["key"] for row in plan["nodes"]}
    questions = requests(history)
    groups = {}
    for item in questions:
        owner = keys.get(item["node"])
        if not owner:
            continue
        groups.setdefault(owner, []).append(item["key"])
    scope = {}
    for owner, refs in groups.items():
        goals = [g for g in plan["goals"] if g["owner"] == owner]
        scope[owner] = {"questions": refs, "goals": [g["key"] for g in goals],
                        "steps": [s["key"] for s in plan["steps"] if s["owner"] == owner],
                        "premises": sorted({p for g in goals for p in g["premises"]})}
    return {"basis_sha256": plan["basis_sha256"], "history_sha256": digest(history),
            "questions": questions, "nodes": scope,
            "unscoped": [q["key"] for q in questions if q["node"] not in keys],
            "approval": False}


def delta(before, after):
    """Exact registration changes. An unchanged row is not a semantic judgment."""
    result = {}
    for field, keys in (("mappings", ("node",)), ("proof_steps", ("node","step")),
                        ("local_goals", ("id",)), ("local_checks", ("id",)), ("local_contexts", ("id",))):
        def indexed(value):
            rows = value.get(field, [])
            out = {tuple(row[k] for k in keys):row for row in rows}
            return out if len(rows) == len(out) else None
        old, new = indexed(before), indexed(after)
        if old is None or new is None:
            result[field] = {"ambiguous": True}
            continue
        changed = sorted(k for k in old.keys() & new.keys() if old[k] != new[k])
        positions = [k for k in changed if field in {"mappings", "proof_steps"} and
                     all(old[k].get(f) == new[k].get(f) for f in (old[k].keys() | new[k].keys()) -
                         {"start_line", "end_line"})]
        result[field] = {"added": sorted(new.keys()-old.keys()), "removed": sorted(old.keys()-new.keys()),
                         "changed": changed, "coordinates_only": positions,
                         "identical": len(new.keys() & old.keys())-len(changed)}
    return result


def receipt(history, session, index, expanded, project):
    """Bind all original notices (including peers), edits and the expanded version."""
    rows = requests(history)
    reply = index.get("return_response") or {}
    answers = reply.get("answers") or {}
    if (not rows or not session or reply.get("history_sha256") != digest(history)
            or not isinstance(answers, dict) or answers.keys() != {q["key"] for q in rows}
            or any(not isinstance(s,str) or not s.strip() for s in answers.values())
            or expanded.get("repairs") or expanded.get("project") != "project"):
        return None
    return {"session": session, "history_sha256": digest(history), "index_sha256": digest(index),
            "candidate_sha256": digest(expanded), "project_sha256": digest(tree_manifest(project)),
            "responses": len(answers), "approval": False}


def _own_interface_return(task, saved, history, spec, store):
    """Recognize the same writer's last proof-to-statement correction.

    The writer must explicitly resubmit the entire candidate and answer every
    notice. A review or another producer's objection cannot use this path.
    """
    if not store or not history:
        return False
    change = history[-1]
    notice = change.get("review") or {}
    result = saved["result"]
    previous = result.get("continuation") or {}
    aid = previous.get("previous_attempt")
    if (not aid or previous.get("previous_job") != notice.get("task")
            or not change.get("event") or notice.get("peer_reviews")
            or notice.get("prior_proof_conflicts") or notice.get("proof_impact")
            or spec.get("role") != "proofs" or spec.get("stage") != 4
            or spec.get("id") != notice.get("task") or spec.get("component") != task.component
            or not task.options.get("rolling_author")):
        return False
    try:
        archived = store.revision_submission(aid, spec["id"])
        if (not archived or archived["manifest"]["sha256"] != notice["manifest_sha256"]
                or Path(archived["artifact"]) != Path(notice["artifact"])):
            return False
        root = Path(archived["artifact"])
        verify_tree(root, archived["manifest"])
        old = archived["result"]
        if (old != load_json(root/"component-result.json") or old.get("outcome") != "needs_revision"
                or old.get("rework_category") != "statement" or old.get("retry_self")
                or old.get("session_id") != result["session_id"] or old.get("origin") or old.get("synthetic")
                or old["data"]["repairs"] or old["data"]["project"] != "project"):
            return False
        before = load_json(root/"controller-context.json")
        path = inside(Path(saved["artifact"]), "controller-context.json")
        if file_sha256(path) != saved["manifest"]["files"][path.name]["sha256"]:
            return False
        after = load_json(path)
        writer = after["task"]
        owner = writer["id"]
        if (before["task"] != spec or writer["role"] != "statements" or writer["stage"] != 3
                or writer["component"] != task.component or not writer["options"].get("paper_batch")
                or before["context"]["rework"] != history[:-1] or after["context"]["rework"] != history
                or change["target"] != owner or not spec["options"].get("rolling_author")
                or not spec["options"].get("paper_batch")
                or any(opts["input_aliases"]["statements"] != owner for opts in (spec["options"], task.options))):
            return False
        old_inputs, new_inputs = before["inputs"], after["inputs"]
        common = old_inputs.keys() & new_inputs.keys()
        if (not {"intake","inventory","node_plan"} <= common or
                any(not old_inputs[k] or old_inputs[k] != new_inputs[k] for k in common)):
            return False
        old_scope = set(spec["options"]["target_nodes"])
        assigned = set(writer["options"]["target_nodes"])
        return bool(old_scope and old_scope <= assigned and set(task.options["target_nodes"]) <= assigned
                    and {m["node"] for m in old["data"]["mappings"]} == old_scope
                    and {m["node"] for m in result["data"]["mappings"]} == assigned)
    except (ValueError, OSError, TypeError, KeyError):
        return False


def joint_return(task, saved, history, reviews, *, store=None):
    """Only Step 4 statement objections in this exact proof window may take this path."""
    result = saved.get("result", {})
    if (result.get("outcome") != "complete" or result.get("synthetic") or result.get("origin")
            or not result.get("session_id") or not task.options.get("paper_batch")):
        return False
    assigned = set(task.options["target_nodes"])
    found = False
    proof_response = False
    for change in history:
        review = change["review"]
        peers = [review, *review.get("peer_reviews", [])]
        specs = [reviews[p["task"]] for p in peers]
        if all(s["stage"] == 3 for s in specs):
            categories = review.get("mathematical_rework_nodes_by_category") or {}
            if "proof" in categories:
                # Local certificate objections at Step 3 require the author's
                # explicit proof response, plus fresh independent review.
                scope = {n for group in categories.values() for n in group}
                if (not categories["proof"] or set(categories) - {"statement","proof","backtranslation"}
                        or scope != set(review.get("mathematical_rework_nodes") or ())
                        or not review.get("peer_reviews") or not change.get("event")
                        or not all(p.get("manifest_sha256") and p.get("artifact") for p in peers)
                        or not any(p["task"] == review["task"] and p["manifest_sha256"] == review["manifest_sha256"]
                                   for p in review["peer_reviews"])
                        or any(s.get("role") != "statement_review" for s in specs)
                        or not scope <= {n for s in specs for n in s["options"].get("target_nodes", ())}
                        or not scope <= {m["node"] for m in result["data"].get("mappings", [])}):
                    return False
                proof_response = True
            continue
        if (len(specs) == 1 and specs[0].get("role") == "proofs"):
            if (found or change is not history[-1]
                    or not _own_interface_return(task, saved, history, specs[0], store)):
                return False
            found = True
            continue
        nodes = set(review.get("mathematical_rework_nodes") or ())
        categories = review.get("mathematical_rework_nodes_by_category") or {}
        if (not change.get("event") or not nodes or not nodes <= assigned or set(categories) != {"statement"}
                or set(categories["statement"]) != nodes or review.get("prior_proof_conflicts")
                or review.get("proof_impact") or not review.get("peer_reviews")
                or any(not p.get("manifest_sha256") or not p.get("artifact") for p in peers)
                or not any(p["task"] == review["task"] and p["manifest_sha256"] == review["manifest_sha256"]
                           for p in review["peer_reviews"])):
            return False
        covered = set()
        for spec in specs:
            options = spec.get("options", {})
            if (spec["stage"] != 4 or spec["role"] != "proof_review" or task.id not in spec["dependencies"]
                    or options.get("input_aliases", {}).get("proofs") != task.id):
                return False
            covered.update(options.get("target_nodes", []))
        if not nodes <= covered:
            return False
        found = True
    if not (found or proof_response):
        return False
    root = Path(saved["artifact"])
    files = saved["manifest"]["files"]
    try:
        def read(name):
            path = inside(root, name)
            if file_sha256(path) != files[name]["sha256"]:
                raise ValueError("Stale author response.")
            return load_json(path)
        current = receipt(history, result["session_id"], read("candidate.json"), result["data"],
                          inside(root, "project"))
        return bool(current and read(RECEIPT) == current)
    except (ValueError, OSError, KeyError, TypeError):
        return False


def same_paper_return(prior, current, plan, candidate):
    """Restore a live author's whole proof draft only as editable Step 3 text."""
    previous, next_task = prior["task"], current["task"]
    prev, now = previous["options"], next_task["options"]
    old, new = prior["inputs"], current["inputs"]
    targets = set(now.get("target_nodes", ()))
    if (previous.get("role") != "proofs" or previous["id"] != plan["previous_job"]
            or previous["stage"] != 4 or next_task["stage"] != 3 or next_task.get("role") != "statements"
            or previous["component"] != next_task["component"] or not prev.get("paper_batch")
            or not now.get("paper_batch") or not targets or set(prev["target_nodes"]) != targets
            or not prev.get("rolling_author") or prev.get("input_aliases", {}).get("statements") != next_task["id"]
            or candidate["repairs"] or candidate["project"] != "project"
            or {m["node"] for m in candidate["mappings"]} != targets
            or prior.get("branch_base")):
        return False
    for key in ("intake", "inventory", "node_plan"):
        if not old.get(key) or old[key] != new.get(key):
            return False
    if any(old[k] != new[k] for k in old.keys() & new.keys()):
        return False
    # An unrelated reset or a rebuilt source branch is not a proof return.
    history = current["context"].get("rework") or []
    last = history[-1] if history else {}
    notice = last.get("review") or {}
    return (last.get("target") == next_task["id"] and bool(notice.get("task"))
            and last not in (prior["context"].get("rework") or [])
            and set(notice.get("mathematical_rework_nodes_by_category", {})) == {"statement"}
            and set(notice.get("mathematical_rework_nodes", ())) <= targets)


def delivery_gaps(inventory, candidate):
    """Separate missing registrations from evidence still owed by a proof author."""
    from .obligations import mandatory_goals, proof_targets, source_premises
    from .policy import unique
    goals = mandatory_goals(inventory)
    targets = proof_targets(inventory["nodes"])
    mapped = unique(candidate["mappings"], "node")
    checks = unique(candidate["local_checks"])
    contexts = unique(candidate["local_contexts"])
    steps = {(s["node"], s["step"]) for s in candidate["proof_steps"]}
    statements, proofs = {}, {}
    for n in inventory["nodes"]:
        nid = n["id"]
        m = mapped.get(nid, {})
        if not m.get("statement"):
            statements[nid] = ["statement"]
        if n["kind"] == "construction" and (not m.get("construction") or m["construction"] == m.get("statement")):
            statements.setdefault(nid, []).append("distinct construction witness")
        if nid not in targets:
            continue
        if n["kind"] != "definition" and not m.get("proof"):
            proofs[nid] = ["proof"]
        if n["scope_role"] == "target":
            for step in n["proof_steps"]:
                if (nid,step["id"]) not in steps:
                    proofs.setdefault(nid, []).append(["step", step["id"]])
    selected = unique(candidate["local_goals"])
    for gid,g in goals.items():
        nid = g["node"]
        if not selected.get(gid, {}).get("goal"):
            statements.setdefault(nid, []).append(["target",gid])
        if gid not in contexts:
            statements.setdefault(nid, []).append(["context",gid])
        if nid not in targets:
            continue
        if not checks.get(gid, {}).get("proof") and g["kind"] not in {"citation_premise", "citation_consequence"}:
            proofs.setdefault(nid, []).append(["certificate",gid])
        uses = unique(contexts.get(gid, {}).get("premises", []))
        for p in source_premises(inventory,g):
            item = uses.get(p["id"], {})
            if item.get("mode") != "original_hypothesis" and not (item.get("mode") == "established" and item.get("certificate")):
                proofs.setdefault(nid, []).append(["premise",gid,p["id"]])
    return {"statement": statements, "proof": proofs, "approval": False,
            "counts": {key: {"owners":len(items), "entries":sum(map(len,items.values()))}
                       for key,items in (("statement",statements),("proof",proofs))}}
