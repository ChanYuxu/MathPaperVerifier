"""Restore compatible checked author work across different batch boundaries."""
from dataclasses import replace
from pathlib import Path
import shutil

from .contracts import ContractError, Result, digest, load_json, require, receipt_pointer
from .files import freeze_tree, inside, tree_manifest, verify_tree, file_sha256


def editable_repairs(candidate, inputs, project, files, targets, *, same_paper_draft=False):
    """Allow a previous local patch as draft text only on its exact revision.

    For the very same paper job, retain substantive additions as explicit
    draft repairs. Never carry a verdict, alternative route or changed goal.
    """
    from .dispositions import repair_certificates
    from .policy import data, payload_path

    try:
        for row in candidate["repairs"]:
            revised = row["revised_source"]["file"]
            same_addition = (same_paper_draft and row["kind"] == "substantive_completion"
                             and row["node"] in row["affected_nodes"] and set(row["affected_nodes"]) <= targets)
            if ((not same_addition and row["kind"] not in {"routine_completion", "local_repair"})
                    or row["node"] not in targets or row["translation_before"] is not None
                    or row["original_certificate"] is not None or row["original_goal"] != row["revised_goal"]
                    or revised not in files or not revised.endswith(".lean")):
                return False
        source = payload_path(inputs, "intake", data(inputs, "intake")["view"])
        # Validate actual source spans on both sides, the registered step,
        # its owner and the original statement. This does not compile or
        # endorse any of the certificates requested by the next audit.
        repair_certificates(candidate, data(inputs, "inventory"), source, project)
    except (ContractError, ValueError, TypeError, OSError, KeyError, IndexError, AttributeError):
        return False
    return True


def previous_feedback(prior, current):
    """Advisory only. A prefix already seen by this exact author draft stays in history."""
    past = prior.get("context", {})
    now = current.get("context", {})
    prefix, full = past.get("rework"), now.get("rework")
    if (not past.get("request_sha256") or past["request_sha256"] != now.get("request_sha256")
            or not isinstance(prefix, list) or not isinstance(full, list) or not prefix
            or len(prefix) >= len(full) or full[:len(prefix)] != prefix):
        return 0
    return len(prefix)


def continuation_candidate(task, context):
    """Restore the same author's exact, editable Lean and candidate files."""
    plan = context.config.get("author_continuation")
    if not plan or task.role not in {"statements", "proofs"}:
        return None
    returning = plan["previous_job"] != task.id
    if returning and not (task.role == "statements" and task.options.get("paper_batch")
                          and context.config.get("rework") and plan.get("author_key") == "paper"):
        return None
    from .store import Store

    store = Store(context.run)
    record = store.committed_attempt(plan["previous_attempt"])
    revision_candidate = record is None
    if revision_candidate:
        if returning:
            return None
        record = store.revision_submission(plan["previous_attempt"], task.id)
    if record is None:
        return None
    result = record["result"]
    expected = "needs_revision" if revision_candidate else "complete"
    if result["session_id"] != plan["session_id"] or result["origin"] or result["synthetic"] or result["outcome"] != expected:
        return None
    root = Path(record["artifact"])
    manifest = record["manifest"]
    require(digest(manifest["files"]) == manifest["sha256"], "The prior author artifact manifest changed.")
    source_context = root / "controller-context.json"
    require(file_sha256(source_context) == manifest["files"]["controller-context.json"]["sha256"],
            "The prior author assignment evidence changed.")
    prior = load_json(source_context)
    current = load_json(context.work / "controller-context.json")
    if returning:
        from .author_transfer import same_paper_return
        if not same_paper_return(prior, current, plan, result["data"]):
            return None
    else:
        if prior["task"] != current["task"] or prior.get("branch_base") != current.get("branch_base"):
            return None
        if any(prior["inputs"].get(key) != current["inputs"].get(key) for key in task.dependencies):
            return None
    candidate = result["data"]
    if revision_candidate:
        from .schemas import SCHEMAS, validate
        from ..components.preflight import author_candidate_schema

        frozen_result = inside(root, "component-result.json")
        require(file_sha256(frozen_result) == manifest["files"]["component-result.json"]["sha256"]
                and load_json(frozen_result) == result, "The archived author proposal changed.")
        try:
            validate(candidate, author_candidate_schema(SCHEMAS[task.role]))
        except ContractError:
            return None
    project = inside(root, candidate["project"])
    prefix = project.relative_to(root).as_posix() + "/"
    files = {name[len(prefix):]: value for name, value in manifest["files"].items() if name.startswith(prefix)}
    require(files, "A previous author draft has no bound Lean project.")
    verify_tree(project, {"files": files, "sha256": digest(files)})
    if returning and (base := current.get("branch_base")) and base["manifest"]["files"] != files:
        # A checked interface checkpoint may be the exact parent from which
        # this proof was written. Never replace another branch or a newer edit.
        parent = prior["inputs"].get("statements")
        bound = store.committed_attempt(parent["attempt"]) if parent else None
        if not bound or bound["manifest"]["sha256"] != parent["manifest_sha256"]:
            return None
        parent_files = {k[8:]:v for k,v in bound["manifest"]["files"].items() if k.startswith("project/")}
        if not parent_files or base["manifest"]["files"] != parent_files:
            return None
    if candidate["repairs"]:
        same_paper = (not returning and task.options.get("paper_batch") is True
                      and context.config.get("execution") == "external")
        if ((task.role != "proofs" and not same_paper) or revision_candidate
                or not {"intake", "inventory"} <= set(task.dependencies)):
            return None
        saved = inside(root, "component-result.json")
        require(file_sha256(saved) == manifest["files"]["component-result.json"]["sha256"]
                and load_json(saved) == result, "The previous local-repair candidate changed.")
        if not editable_repairs(candidate, context.inputs, project, files, set(task.options.get("target_nodes", [])),
                                same_paper_draft=same_paper):
            return None
    return {"attempt": record["attempt"], "project": project, "candidate": candidate, "source_sha256": digest(files),
            "artifact_sha256": manifest["sha256"], "unaccepted_candidate": revision_candidate,
            "previous_feedback": 0 if returning or revision_candidate else previous_feedback(prior, current),
            **({"proof_return": True} if returning else {})}


def bundle(task, context, prior, root):
    from .inheritance import _inherited_result
    targets = list(task.options.get("target_nodes", []))
    remaining, pieces, source_hash = set(targets), [], None
    scratch = context.work / "author-rebind"
    try:
        for key, saved in reversed(list(prior["records"].items())):
            spec = saved["spec"]
            if spec.get("role") != task.role or saved["result"]["outcome"] != "complete":
                continue
            selected = remaining & set(spec.get("options", {}).get("target_nodes", []))
            if not selected:
                continue
            work = scratch / str(len(pieces)); work.mkdir(parents=True, exist_ok=True)
            subtask = replace(task, options={**task.options, "target_nodes": sorted(selected), "node": sorted(selected)[0]})
            result = _inherited_result(subtask, replace(context, work=work), prior=prior, material_root=root, selected_record=key)
            if result is None:
                continue
            manifest = digest(tree_manifest(work / result.data["project"]))
            if source_hash is not None and manifest != source_hash:
                return None  # A union of incompatible code branches needs an author.
            source_hash = manifest
            pieces.append((result, work)); remaining -= selected
            if not remaining:
                break
        if remaining or not pieces:
            return None
        value = {"project": "project", "modules": sorted({module for result, _ in pieces for module in result.data["modules"]})}
        for field in ("mappings", "local_checks", "local_goals", "local_contexts", "proof_steps", "repairs"):
            value[field] = [row for result, _ in pieces for row in result.data[field]]
        origins = [result.origin for result, _ in pieces]
        shutil.move(str(pieces[0][1] / "project"), context.work / "project")
        return Result(value, synthetic=any(result.synthetic for result, _ in pieces),
                      origin={"kind": "inherited", "role": task.role, "session_id": origins[0]["session_id"],
                              "records": origins, "nodes": targets, "granularity_rebound": True,
                              "producer_sessions": sorted({sid for row in origins for sid in row.get("producer_sessions", [row.get("session_id")]) if sid})})
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _resolved_reading(change, task, context, store):
    """A fresh blind reading can clear only its own round-trip objection."""
    review = change.get("review") or {}
    reviewer, reader = review.get("task"), change.get("target")
    disputed = review.get("mathematical_rework_nodes")
    if (not disputed or not reader or not review.get("artifact") or reviewer not in task.options["local_statement_reviews"]
            or review.get("mathematical_rework_nodes_by_category") != {"backtranslation": disputed}
            or any(row["task"] != reviewer for row in review.get("peer_reviews", ()))):
        return False
    current = context.inputs.get(reviewer)
    if (not current or current["result"].get("outcome") != "complete"
            or current["result"]["data"].get("verdict") != "passed"
            or current["result"]["data"].get("findings")
            or current["attempt"] == Path(review["artifact"]).name):
        return False
    name = "controller-context.json"
    path = Path(current["artifact"]) / name
    if not path.is_file() or file_sha256(path) != current["manifest"]["files"].get(name, {}).get("sha256"):
        return False
    record = load_json(path)
    spec = record["task"]
    options = spec["options"]
    check = task.options["input_aliases"]["interface_checks"]
    readers = store.jobs(only={reader}, with_results=False, manifest_summary=True)
    if len(readers) != 1 or readers[0]["state"] != "done":
        return False
    saved = readers[0]
    compiled = context.inputs["interface_checks"]
    return (spec["id"] == reviewer and spec["role"] == "statement_review" and spec["stage"] == 3
            and saved["spec"]["role"] == "backtranslation" and check in saved["spec"]["dependencies"]
            and options.get("statement_review_part") == "round_trip"
            and options.get("input_aliases", {}).get("backtranslation") == reader
            and set(disputed) <= set(options["target_nodes"]) == set(saved["spec"]["options"]["target_nodes"])
            and {reader, check} <= set(spec["dependencies"])
            and record["inputs"].get(reader) == {"attempt": saved["attempt"],
                                                "manifest_sha256": saved["artifact_manifest"]["sha256"]}
            and record["inputs"].get(check) == receipt_pointer(compiled))


def statement_history_covered(task, context):
    """A repaired statement may already include a fresh, complete proof.

    Rework travels down the task graph, even to a first proof assignment.
    The statement author must have seen every mathematical request at its
    own Step 3 gates. A reading-only dispute needs a fresh round-trip pass.
    A proof reader can return a statement to the live writer. A single
    response may resubmit both parts, with fresh checks on each. All other
    proof, citation, final or unattributed objections need a separate turn.
    """
    history = context.config.get("rework")
    if not history:
        return True
    aliases = task.options.get("input_aliases", {})
    author = aliases.get("statements")
    check = aliases.get("interface_checks")
    if not (task.options.get("rolling_author") and author and check
            and task.options.get("local_statement_reviews")
            and context.inputs["interface_checks"]["result"]["data"].get("ok")):
        return False
    saved = context.inputs["statements"]
    name = "controller-context.json"
    path = Path(saved["artifact"]) / name
    if not path.is_file() or file_sha256(path) != saved["manifest"]["files"].get(name, {}).get("sha256"):
        return False
    original = load_json(path)
    from .store import Store
    store = Store(context.run)
    # Blind-only objections go to the reader. All mathematical revisions,
    # including a mixed reading/statement return, still require the author.
    history = [change for change in history if not _resolved_reading(change, task, context, store)]
    if (original["task"]["id"] != author or original["task"]["stage"] != 3
            or original["context"].get("rework") != history):
        return False
    if not history:
        return True
    jobs = set()
    explicit_proof_reply = False
    for change in history:
        review = change.get("review")
        if (change.get("target") != author or not review or not review.get("task")
                or set(review.get("mathematical_rework_nodes_by_category", {})) - {"statement", "backtranslation", "proof"}):
            return False
        explicit_proof_reply |= "proof" in review.get("mathematical_rework_nodes_by_category", {})
        jobs.add(review["task"])
        jobs.update(x["task"] for x in review.get("peer_reviews", ()))
    # Other partitions' Step 3 decisions can have been bundled with ours.
    # A current local pass is still mandatory for every assigned node below.
    rows = store.jobs(only=jobs, with_results=False)
    own = {row["id"] for row in rows if row["spec"]["stage"] == 3 and
           (row["id"] == check or row["spec"]["role"] == "statement_review"
            and check in row["spec"]["dependencies"])}
    if jobs == own and not explicit_proof_reply:
        return True
    specs = {row["id"]: row["spec"] for row in rows}
    if jobs != specs.keys() or any(specs[j]["stage"] != 4 for j in jobs-own):
        return False
    from .author_transfer import joint_return
    return joint_return(task, saved, history, specs, store=store)


def prepared_paper_proofs(task, context):
    """Carry a fully recorded same-run candidate into the ordinary proof checks."""
    base_job = task.options.get("base_job")
    if (task.role != "proofs" or not (task.options.get("batch") or task.options.get("paper_batch"))
            or base_job not in context.inputs or not statement_history_covered(task, context)):
        return None
    from .policy import data, payload_path

    statements = data(context.inputs, "statements")
    source = payload_path(context.inputs, "statements", statements["project"])
    if base_job != "statements" and context.inputs[base_job].get("artifact") != context.inputs["statements"]["artifact"]:
        # Earlier proof batches can have edited the shared Lean files. Carry a
        # prepared proof across that merge only on the same complete sources.
        base = data(context.inputs, base_job)
        if tree_manifest(payload_path(context.inputs, base_job, base["project"])) != tree_manifest(source):
            return None
    inventory = data(context.inputs, "inventory")
    checked = data(context.inputs, "interface_checks")
    assigned = set(task.options["target_nodes"])
    from .review_reuse import sessions
    producers = sorted(sessions(context.inputs["statements"]["result"]))
    reviews = task.options.get("local_statement_reviews") or ["statement_review"]
    if not producers or any(data(context.inputs, job)["verdict"] != "passed" for job in reviews):
        return None
    candidate = proof_payload(inventory, data(context.inputs, "node_plan"), statements, checked, assigned)
    if candidate is None:
        return None
    freeze_tree(source, context.work / "project")
    saved = context.inputs["statements"]
    context.emit("prepared_proof_candidate", {"base_job": base_job, "nodes": len(assigned),
                                               "original_steps": len(candidate["proof_steps"]),
                                               "local_certificates": len(candidate["local_checks"])})
    return Result(candidate, synthetic=saved["result"]["synthetic"],
                  origin={"kind": "inherited", "role": "proofs", "session_id": producers[0],
                          "producer_sessions": producers, "attempt": saved["attempt"],
                          "artifact_sha256": saved["manifest"]["sha256"], "same_run_prepared_proofs": True})


def proof_payload(inventory, plan, statements, checked, assigned):
    """Extract an exact candidate for checking, without granting a review or merge."""
    from .obligations import mandatory_goals
    from .schemas import SCHEMAS

    if statements["repairs"] or not checked.get("ok") or not assigned:
        return None
    nodes = {row["id"]: row for row in inventory["nodes"] if row["id"] in assigned}
    mappings = {row["node"]: row for row in checked["mappings"] if row["node"] in assigned}
    if nodes.keys() != assigned or mappings.keys() != assigned:
        return None
    for nid, node in nodes.items():
        item = mappings[nid]
        if node["kind"] == "definition":
            if item["status"] != "defined":
                return None
        else:
            if item["status"] != "proved" or not item["proof"]:
                return None
            section = plan.get("proof_destinations", {}).get(nid, node["proof_section"] or node["section"])
            if item["proof_file"] != plan["module_layout"][section]:
                return None
    steps = [row for row in statements["proof_steps"] if row["node"] in assigned]
    expected_steps = {(nid, step["id"]) for nid, node in nodes.items() if node["scope_role"] == "target" for step in node["proof_steps"]}
    if {(row["node"], row["step"]) for row in steps} != expected_steps or len(steps) != len(expected_steps):
        return None
    goals = mandatory_goals(inventory, assigned)
    local = {}
    for field in ("local_goals", "local_contexts", "local_checks"):
        local[field] = [row for row in statements[field] if row["id"] in goals]
        expected = set(goals) if field != "local_checks" else {
            key for key, row in goals.items() if row["kind"] not in {"citation_premise", "citation_consequence"}}
        if not expected <= {row["id"] for row in local[field]}:
            return None
    if any(row["outcome"] != "proved" for row in local["local_checks"]) or any(
            premise["mode"] not in {"original_hypothesis", "established"}
            for row in local["local_contexts"] for premise in row["premises"]):
        return None
    keys = SCHEMAS["proofs"]["properties"]["mappings"]["items"]["properties"]
    return {"project": "project", "modules": statements["modules"],
            "mappings": [{key: item[key] for key in keys} for item in mappings.values()],
            "proof_steps": steps, "repairs": [], **local}
