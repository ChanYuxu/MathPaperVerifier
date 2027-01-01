"""Controller-owned author continuations; reviewers always use fresh sessions."""
from .contracts import Task, digest, digest_without, require

AUTHOR_ROLES = {"inventory", "statements", "proofs"}


def author_key(task):
    if task.id == "working_draft":
        return "paper"
    if task.role not in AUTHOR_ROLES:
        return None
    if task.role == "inventory":
        return "paper" if task.options.get("whole_paper_author") else "source-inventory"
    options = task.options
    if options.get("paper_batch"):
        return "paper"
    if options.get("batch"):
        return "sections:" + digest(sorted(options["batch_sections"]))
    return "node:" + str(options.get("node", task.id))


def main_lean_writer(task):
    return task.id in {"primary_draft", "working_draft"} or (
        task.role in {"statements", "proofs"} and task.options.get("paper_batch", False))


def proof_return(result):
    """An explicit open proof permits one more drafting turn, never an approval."""
    source = result["data"]
    if (source.get("native_response_complete") is not False or source.get("draft_recovered")
            or not source.get("continuous") or not source.get("available") or not source.get("source_only")
            or source.get("acceptance_inherited") is not False or result.get("synthetic") or result.get("origin")
            or not result.get("session_id") or not source.get("files") or not source.get("project_sha256")
            or not source.get("intake_sha256") or not (source.get("guide") or "").strip()
            or (source.get("core_proofs") or {}).get("unresolved")
            or any(row.get("state") not in {"integrated","reclaimed"}
                   for row in (source.get("core_proofs") or {}).get("groups", []))):
        return False
    return source.get("open_proof_return") == proof_return_binding(source, result["session_id"])


def proof_return_binding(source, session):
    return {"session": session, "category": "proof",
            "basis": digest({k:source[k] for k in ("intake_sha256","files","project_sha256","guide")})}


def primary_draft_predecessor(task, spec, draft):
    source = draft["data"]
    refinement = task.id == "working_draft"
    follows_primary = task.role == "statements" or (
        task.role == "proofs" and task.options.get("rolling_author") and
        (source.get("working_statements") or source.get("continuous")))
    component = task.options.get("agent") if refinement else task.component
    return ((refinement or follows_primary and task.options.get("paper_batch"))
            and spec["id"] in ({"primary_draft"} if refinement else {"primary_draft", "working_draft"})
            and spec["options"].get("agent") == component
            and draft["session_id"] and not draft.get("synthetic") and not draft.get("origin")
            and source["available"] and source["files"] and (source.get("native_response_complete")
                or (refinement and task.options.get("resume_unfinished") and proof_return(draft)))
            and source["source_only"] and not source["acceptance_inherited"])


def continuation_plan(store, task, config, *, inputs=None):
    if not config.get("continuous_authors", False) or not author_key(task) or task.options.get("source_partition_count"):
        return None
    jobs = {row["id"]: row["spec"] for row in store.jobs(with_results=False, include_inactive=True)}
    attempts = store.attempts(with_results=False)
    draft = None
    draft_job = None
    if config.get("fresh_manuscript") and inputs and "intake" in inputs:
        origin = inputs.get("statements", {}).get("result", {}).get("origin") or {}
        for name in ("working_draft", "primary_draft"):
            row = inputs.get(name)
            if (not row or name not in jobs or row["result"]["data"]["intake_sha256"] != inputs["intake"]["manifest"]["sha256"]
                    or not primary_draft_predecessor(task, jobs[name], row["result"])):
                continue
            if task.role == "proofs" and (not origin.get("same_run_working_candidate") or origin.get("attempt") != row["attempt"]):
                continue
            draft, draft_job = row, name
            break
    inventory_fallback = None
    for index in range(len(attempts) - 1, -1, -1):
        row = attempts[index]
        meta = row.get("result") or {}
        if row["state"] not in {"done", "needs_revision"} or not meta.get("session_id") or meta.get("origin"):
            continue
        spec = jobs.get(row["job"])
        is_draft = bool(draft and row["job"] == draft_job and row["id"] == draft["attempt"]
                        and row["state"] == "done" and meta["session_id"] == draft["result"]["session_id"])
        if task.id == "working_draft" and not is_draft:
            continue
        if not is_draft and (not spec or spec["component"] != task.component or spec["role"] not in AUTHOR_ROLES):
            continue
        previous = Task(**{**spec, "dependencies": tuple(spec["dependencies"])})
        if not is_draft and author_key(previous) != author_key(task):
            continue
        if previous.role != task.role and previous.role == "inventory" and row["state"] != "done":
            continue  # Only a committed source candidate can seed a later formal author turn.
        # An actual committed attempt, never a user/worker-supplied session ID.
        totals = (meta.get("continuation") or {}).get("reported_totals", meta.get("usage", {}))
        if is_draft and any(draft["result"]["data"].get(k) for k in ("local_evidence","core_proofs")):
            # The native conversation has no tokens from independent coauthors.
            # Deduct only the lead's own observed total from its next turn.
            totals = draft["result"]["data"]["primary_usage"]
        # An unsuccessful resumed turn may still have reported actual totals.
        # Keep its interval in the ledger and do not count it a second time in
        # the next successful turn. Ownership still comes from this commit.
        for later in attempts[index + 1:]:
            observation = later.get("result") or {}
            continued = observation.get("continuation") or {}
            if observation.get("session_id") == meta["session_id"] and continued.get("reported_totals"):
                totals = continued["reported_totals"]
        plan = {"session_id": meta["session_id"], "previous_attempt": row["id"],
                "previous_job": row["job"], "author_key": author_key(task), "reported_totals_before": totals,
                "request_sha256": digest_without(config, "rework")}
        if draft and previous.role == "inventory":
            if inventory_fallback is None:
                inventory_fallback = plan
            continue
        if is_draft:
            plan.update(primary_draft_sha256=draft["manifest"]["sha256"],
                        primary_intake_sha256=draft["result"]["data"]["intake_sha256"])
        return plan
    return inventory_fallback


def validate_continuation(db, task, result):
    plan = result.continuation
    require(plan and author_key(task) and plan["author_key"] == author_key(task),
            "Only the same mathematical author can continue its session.")
    require(plan["session_id"] == result.session_id, "The runtime resumed a different author session.")
    row = db.execute("SELECT a.result_meta,a.state,j.spec FROM attempts a JOIN jobs j ON j.id=a.job WHERE a.id=? AND a.job=?",
                     (plan["previous_attempt"], plan["previous_job"])).fetchone()
    import json
    require(row and row["state"] in {"done", "needs_revision"}, "Author continuation lacks a committed predecessor.")
    meta, spec = json.loads(row["result_meta"]), json.loads(row["spec"])
    if plan.get("primary_draft_sha256"):
        from .store import decode_result

        source = db.execute("SELECT result,artifact_manifest FROM attempts WHERE id=?", (plan["previous_attempt"],)).fetchone()
        draft = decode_result(source["result"])
        require(row["state"] == "done" and meta["session_id"] == result.session_id
                and draft["session_id"] == result.session_id and primary_draft_predecessor(task, spec, draft)
                and json.loads(source["artifact_manifest"])["sha256"] == plan["primary_draft_sha256"]
                and draft["data"]["intake_sha256"] == plan["primary_intake_sha256"],
                "The continued draft author lacks the exact committed Lean and source bindings.")
        return
    previous = Task(**{**spec, "dependencies": tuple(spec["dependencies"])})
    require(meta.get("session_id") == result.session_id and not meta.get("origin")
            and spec["component"] == task.component and author_key(previous) == author_key(task),
            "An unrelated or inherited session cannot be resumed as this author.")
    require(previous.role != "inventory" or task.role == "inventory" or row["state"] == "done",
            "A formal author cannot continue an uncommitted source candidate.")


def observed_increment(current, previous):
    """Observe resumed token intervals once; unknown/reset counters stay unknown."""
    keys = set(current) | set(previous)
    if not keys or any(type(current.get(k)) is not int or type(previous.get(k)) is not int
                       or current[k] < previous[k] for k in keys):
        return {key: None for key in keys}, "unavailable-or-reset"
    return {key: current[key] - previous[key] for key in keys}, "observed-session-total-difference"
