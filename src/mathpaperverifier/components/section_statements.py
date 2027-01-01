"""Dispatch Step 3 branches from checked, immutable source-review evidence."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.batches import paper_layout
from ..core.contracts import ContractError, Result, digest, load_json, require, write_json, index_by_id
from ..core.contracts import receipt_pointer as reference
from ..core.files import file_binding, freeze_tree, inside, snapshot_copy, tree_manifest, verify_tree, receipt_json
from ..core.obligations import mandatory_goals
from ..core.policy import data, validate_project_candidate
from ..core.store import Store
from ..workflow import early_statement_tasks
from .graph_review import OUTCOMES

SOURCE_INPUTS = ("intake", "inventory", "inventory_checks", "independent_inventory")
PREFIX = "early-statement/"


def bound_json(record, name):
    return receipt_json(record, name, "Changed early statement evidence: ")


def wave_inputs(store, receipt):
    context = bound_json(receipt, "controller-context.json")
    require(context["task"]["id"] == "graph_review", "Expected an actual Step 2 review wave.")
    result = {}
    for name in SOURCE_INPUTS:
        wanted = context["inputs"][name]
        record = store.committed_attempt(wanted["attempt"])
        require(record and reference(record) == wanted, "The graph wave lost one of its frozen inputs.")
        result[name] = record
    return result


def has_graph_evidence(receipt):
    if not receipt:
        return False
    files = receipt["manifest"]["files"]
    return OUTCOMES in files or ("adjudication.json" in files and
        receipt.get("result", {}).get("outcome") in {"needs_revision","blocked"})


def admitted_sections(store, receipt, *, rolling=False, targets=None):
    """The exact same admission function is used by dispatch and historical replay."""
    from .section_clearance import load_graph_wave, section_clearances

    if not has_graph_evidence(receipt) or receipt["result"]["synthetic"]:
        return []
    inputs = wave_inputs(store, receipt)
    layout = paper_layout(data(inputs, "inventory"))
    outcomes, provenance = load_graph_wave(receipt, inputs)
    return [{**row, "planned_files": {row["section"]: layout[row["section"]]}}
            for row in section_clearances(inputs, outcomes, provenance, rolling=rolling, targets=targets)]


def external_batch(sections, spine):
    """Bundle positive, prerequisite-closed slices. One writer, no provisional readers."""
    rows = [row for row in sections if row["ready"]]
    targets = sorted(n for row in rows for n in row["targets"])
    require(len(targets) == len(set(targets)) and set(targets) <= set(spine["nodes"]),
            "Duplicate or out-of-scope external draft target.")
    # Avoid a second writer turn for tiny deltas. A positive full graph
    # goes straight to the ordinary paper writer regardless of size.
    if len(targets) < 3 or 2 * len(targets) < len(spine["nodes"]):
        return None
    return {"schema": "mpv-external-spine-draft/1", "candidate_only": True,
            "section": "statement-spine", "targets": targets, "ready": True,
            "closure": sorted({k for r in rows for k in r["closure"]}),
            "fingerprint": digest([spine["topology"], [r["fingerprint"] for r in rows]]),
            "receipts": [r["review_sha256"] for r in rows],
            **{field: {k: v for r in rows for k, v in r[field].items()}
               for field in ("planned_files", "node_fingerprints", "statement_fingerprints")}}


def external_draft(store, receipt, wave):
    from ..core.spine import statement_spine
    spine = data(wave, "inventory_checks").get("statement_spine")
    if not spine:
        return None
    require(spine == statement_spine(data(wave, "inventory"), spine["roots"]),
            "External draft projection does not match the source inventory.")
    return external_batch(admitted_sections(store, receipt, rolling=True, targets=spine["nodes"]), spine)


def sync_external(store, config, attempt, result):
    """Overlap a single external mapping batch with Step 2 repairs, never a second paper."""
    if (config.get("execution_granularity") != "paper" or config.get("author_mode") != "staged"
            or min(config["workers"], config.get("process_workers", 1)) < 3):
        return
    jobs = {j["id"]: j for j in store.jobs(with_results=False, include_inactive=True,
                                          manifest_summary=True, prefix=PREFIX)
            if j["id"].startswith(PREFIX) and j["spec"]["options"].get("candidate_only")}
    if jobs:
        # Never replace a draft on every inventory edit. Once the graph
        # closes, discard unclaimed work. A running check can finish on
        # its pinned inputs and supply candidates through compiled_branches.
        if result.outcome == "complete":
            from .section_clearance import scope_fingerprints
            for key, job in jobs.items():
                if not key.endswith("/author") or not job.get("active", True):
                    continue
                prefix = key.removesuffix("author")
                if job["state"] == "pending":
                    store.update_early_statement_jobs([])
                elif job["state"] == "running" or (job["state"] == "done" and
                        jobs[prefix+"check"]["state"] in {"pending","running"}):
                    clearance = jobs[prefix+"plan"]["spec"]["options"]["clearance"]
                    current = store.completed(only=set(SOURCE_INPUTS) | {"graph_review"})
                    if current.get("graph_review",{}).get("attempt") != attempt:
                        continue
                    marks = scope_fingerprints(current, clearance["targets"], statement_only=True)
                    if not any(marks.get(k) == v for k,v in clearance["statement_fingerprints"].items()):
                        # Nothing here could even be offered as a suggestion.
                        # Invalidate the optional generation, not the graph.
                        if store.update_early_statement_jobs([]):
                            store.event("external_spine_retired", {"graph_attempt":attempt,
                                        "reason":"all_statement_bindings_changed"})
        return
    if result.outcome != "needs_revision":
        return
    receipt = store.revision_submission(attempt, "graph_review")
    if not has_graph_evidence(receipt):
        return
    wave = wave_inputs(store, receipt)
    batch = external_draft(store, receipt, wave)
    if batch:
        refs = {name: reference(row) for name, row in wave.items()}
        refs["graph_review"] = reference(receipt)
        group = early_statement_tasks(batch, refs, config)
        if store.update_early_statement_jobs([group]):
            store.event("external_spine_draft", {"graph_attempt": attempt, "candidate_only": True,
                        "targets": batch["targets"], "plan": group[0].id})


def continuing_groups(active, sections, *, final, ready_nodes=None):
    """Never reissue stable peers solely because another subsection item changed."""
    current = {nid: mark for row in sections if row["ready"]
               for nid, mark in row.get("statement_fingerprints", {}).items()}
    decisions = {tuple(item["key"]): item["decision"] for row in sections if row["ready"]
                 for item in row.get("review_rows", [])}
    covered, keep = set(), []
    for key, plan in active.items():
        if not key.endswith("/plan") or plan["spec"]["options"].get("early_proof"):
            continue
        prefix = key.removesuffix("plan")
        previous = plan["spec"]["options"]["clearance"]
        marks = previous.get("statement_fingerprints", {})
        same = {nid for nid, mark in marks.items() if current.get(nid) == mark}
        if not same:
            continue
        started = active[prefix + "author"]["state"] in {"running", "done"}
        if (not started and ready_nodes is not None and same & ready_nodes and same - ready_nodes):
            # An incomplete sibling must not hold a ready node in a single
            # unschedulable assignment. Never cancel authors already at work.
            continue
        confirmed = all(decisions.get(tuple(row["key"])) == row["decision"]
                        for row in previous.get("review_rows", []))
        # No new authors once the global graph is available. An already
        # compiled branch may finish reviews on its original snapshot. Only
        # matching individual nodes may supply later review evidence.
        if (same == marks.keys() and confirmed and (started or not final)
                or active[prefix + "check"]["state"] == "done"):
            keep.append(prefix)
            covered.update(same)
    return covered, keep


def waiting_author_wave(store):
    """Find a still live, unclaimed slice when the joined draft lands during rework.

    A revision clears the graph job's attempt. Only the latest published
    return can still own work, and a newer source snapshot takes precedence.
    This never reopens a graph, installs an inventory or supplies a judgment.
    """
    attempts = store.attempts(only="graph_review", with_results=False)
    if not attempts or attempts[-1]["state"] != "needs_revision":
        return None
    receipt = store.revision_submission(attempts[-1]["id"], "graph_review")
    if not has_graph_evidence(receipt) or receipt["result"]["synthetic"]:
        return None
    rows = index_by_id(store.jobs(with_results=False, manifest_summary=True))
    wanted = reference(receipt)
    active = [r for key,r in rows.items() if key.startswith(PREFIX) and key.endswith("/plan")
              and r["spec"]["options"].get("graph_wave") == wanted
              and len(r["spec"]["options"]["target_nodes"]) > 1
              and rows[key.removesuffix("plan")+("capture" if r["spec"]["options"].get("early_proof")
                                                 else "author")]["state"] == "pending"]
    if not active:
        return None
    inputs = wave_inputs(store, receipt)
    if any(rows[name]["state"] == "done" and rows[name]["attempt"] != record["attempt"]
           for name, record in inputs.items()):
        return None
    return receipt


def sync_wave(store, config, attempt, result):
    """Schedule positive slices and archive work whose source basis no longer clears."""
    if result.synthetic:
        return
    if config.get("execution") == "external" and config.get("execution_profile") != "prompt-paced":
        return sync_external(store, config, attempt, result)
    if config.get("execution_profile") != "prompt-paced":
        return
    receipt = (store.committed_attempt(attempt) if result.outcome == "complete"
               else store.held_graph(attempt) if result.outcome == "blocked"
               else store.revision_submission(attempt, "graph_review"))
    if not has_graph_evidence(receipt):
        require(result.outcome != "blocked", "No signed graph for local continuation.")
        return
    sections = admitted_sections(store, receipt, rolling=True)
    wave = wave_inputs(store, receipt)
    refs = {name: reference(row) for name, row in wave.items()}
    refs["graph_review"] = reference(receipt)
    active = {row["id"]: row for row in store.jobs(with_results=False)
              if row["id"].startswith(PREFIX)}
    # A positive global graph can arrive before the author has finished.
    # Keep processing settled sections until the full candidate can take over.
    closed = result.outcome == "complete"
    joined = False
    primary = None
    if config.get("author_mode") == "continuous":
        writers = index_by_id(store.jobs(only={"primary_draft", "working_draft"}, with_results=False))
        primary = writers.get("primary_draft")
        closed = closed and (not primary or primary["state"] == "done") and writers.get("working_draft", {}).get("state") != "running"
        # A finished author packet may still need a mathematical continuation.
        # A complete graph alone does not make its reopened local targets ready.
        # Use the immutable primary handoff only while a main writer can overlap.
        joined = bool(primary and closed and not any(
            row["state"] in {"running","done"} and row["spec"].get("role")=="statements"
            and not row["id"].startswith(PREFIX) for row in store.jobs(with_results=False)))
    subset = None
    if (not closed or joined) and config.get("author_mode") == "continuous" and sections:
        from .author_scope import joined_author, ready_for_early_checks
        offered = {n for row in sections if row["ready"] for n in row["targets"]}
        try:
            choices = ready_for_early_checks(store, wave, offered)
            if not choices and primary and primary["state"] == "running":
                from .local_offers import live_targets
                choices = live_targets(store, primary["attempt"], wave, offered)
            # Every statement may be ready while the lead must still rebind
            # changed proofs. Do not discard the entire local queue in that
            # case. An exact final packet goes straight to normal processing.
            pending_author = False
            if joined and choices and choices == offered:
                draft, held = joined_author(store)
                saved = draft["result"]["data"]
                binding = saved.get("working_statements") or {}
                pending_author = (held or saved.get("formal_author_required")
                                  or binding.get("inventory") != digest(data(wave, "inventory"))
                                  or not binding.get("complete"))
            if choices and (choices < offered or pending_author):
                subset = choices
        except (ContractError,KeyError,OSError,TypeError,ValueError) as error:
            store.event("joined_scope_deferred",{"reason":str(error)[:240]})
    covered, keep = continuing_groups(active, sections, final=closed, ready_nodes=subset)
    # Preserve immutable groups as more peers clear. Expand only the delta,
    # using a fresh clearance computed from the original complete judgments.
    if closed and joined and subset:
        # Keep only the independent subset. The ordinary author handles the
        # remainder, and each passive task rechecks its checkpoint and closure.
        remaining = subset-covered
        pending = admitted_sections(store,receipt,rolling=True,targets=remaining) if remaining else []
    elif (covered or subset is not None) and not closed:
        remaining = {node for row in sections for node in row["targets"]} - covered
        parts = (remaining & subset, remaining - subset) if subset is not None else (remaining,)
        pending = [row for batch in parts if batch
                   for row in admitted_sections(store,receipt,rolling=True,targets=batch)]
    else:
        pending = sections if not closed else []
    groups = [early_statement_tasks(row, refs, config) for row in pending if row["ready"]]
    if config.get("author_mode") == "continuous" and any(row.get("node_fingerprints") for row in sections):
        from .proof_stream import schedule
        combined, retained = list(groups), list(keep)
        try:
            schedule(store, receipt, config, refs, active, sections, combined, retained, closed)
            groups, keep = combined, retained
        except (ContractError, KeyError, OSError) as error:
            store.event("early_proof_deferred", {"graph_attempt": attempt, "reason": str(error)[:300]})
    changed = store.update_early_statement_jobs(groups, keep_prefixes=keep)
    if changed:
        store.event("early_statement_frontier", {"graph_attempt": attempt, "global_graph": result.outcome == "complete",
                    "joined_candidates": sorted(subset) if subset is not None else None,
                    "scheduled_groups": [{"plan": group[0].id, "targets": group[0].options["target_nodes"]}
                                         for group in groups if not group[0].options.get("early_proof")],
                    "sections": [{key: row[key] for key in ("section", "ready", "targets", "closure", "fingerprint")}
                                 for row in sections]})


def pinned_inputs(task, store):
    records = {}
    for name, wanted in task.options.get("pinned_inputs", {}).items():
        record = store.committed_attempt(wanted["attempt"])
        require(record and reference(record) == wanted, "Changed frozen input for an early statement task.")
        records[name] = record
    return records


def validate_clearance(store, task, inputs):
    """Recompute the local gate before a scope can issue a formal work receipt."""
    wanted = task.options["graph_wave"]
    receipt = (store.committed_attempt(wanted["attempt"]) or store.revision_submission(wanted["attempt"], "graph_review")
               or store.held_graph(wanted["attempt"]))
    require(receipt and reference(receipt) == wanted, "The local statement plan lost its graph receipt.")
    expected = task.options["clearance"]
    original = wave_inputs(store, receipt)
    if task.options.get("candidate_only"):
        require(receipt["result"]["outcome"] == "needs_revision"
                and expected == external_draft(store, receipt, original)
                and expected["targets"] == task.options["target_nodes"],
                "The external draft lost its exact signed source slices.")
    elif task.options.get("early_proof"):
        from .proof_stream import validate_approval
        validate_approval(store, receipt, expected)
    else:
        require(expected["ready"] and expected in admitted_sections(store, receipt, rolling=True, targets=expected["targets"]),
                "Local source clearance changed.")
    require(all(reference(inputs[name]) == reference(original[name]) for name in ("intake", "inventory", "inventory_checks")),
            "The local plan and review wave refer to different source.")
    return expected


def prepared_section_candidate(task, context):
    """Send a complete, exact local draft straight to the ordinary compiler."""
    if not task.options.get("early_statement_section"):
        return None
    from .working_statements import seed_working_mappings
    from ..core.schemas import SCHEMAS, validate

    for name in ("working_draft", "primary_draft"):
        draft = context.inputs.get(name)
        if draft and draft["result"]["data"].get("formal_author_required"):
            return None
        if (not draft or not draft["result"]["data"].get("native_response_complete")
                or (draft["result"]["data"].get("local_evidence") or {}).get("requires_author_confirmation")):
            continue
        template = {"project": "project", "modules": [], "mappings": [], "local_goals": [],
                    "local_checks": [], "local_contexts": [], "proof_steps": [], "repairs": []}
        with TemporaryDirectory(prefix=".early-statement-", dir=context.work) as staging:
            work = Path(staging)
            source = inside(Path(draft["artifact"]), "project")
            freeze_tree(source, work / "project")
            local = replace(context, work=work)
            handoff = seed_working_mappings(task, local, draft, template)
            if not handoff or any(handoff[key] for key in ("remaining", "missing_local_goals",
                                                           "missing_local_contexts", "statement_layout_repairs")):
                continue
            validate(template, SCHEMAS["statements"])
            validate_project_candidate(template, task, local)
            (work / "project").rename(context.work / "project")
        write_json(context.work / "early-statement-draft-adopted.json", handoff)
        context.emit("early_statement_draft_adopted", {"section": task.options["early_statement_section"],
                     "source_attempt": draft["attempt"], "nodes": len(handoff["nodes"])})
        session = draft["result"]["session_id"]
        from ..core.review_reuse import sessions
        return Result(template, origin={"kind": "inherited", "role": "statements", "session_id": session,
                                        "producer_sessions": sorted(sessions(draft["result"])), "attempt": draft["attempt"],
                                        "artifact_sha256": draft["manifest"]["sha256"], "same_run_working_candidate": True})
    return None


def compiled_branches(store, *, exact_scope=None):
    """Load only successful machine checks from an installed early branch."""
    jobs = [row for row in store.jobs(with_results=False, include_inactive=True,
                                      manifest_summary=True, prefix=PREFIX)
            if row["id"].startswith(PREFIX) and row["id"].endswith("/check") and row["state"] == "done"]
    for job in reversed(jobs):
        if exact_scope is not None and set(job["spec"]["options"]["target_nodes"]) != exact_scope:
            continue
        checked = store.committed_attempt(job["attempt"])
        if not checked or checked["result"]["synthetic"] or not checked["result"]["data"].get("ok"):
            continue
        context = bound_json(checked, "controller-context.json")
        author_key = context["task"]["options"]["project_job"]
        original = context["inputs"]
        author = store.committed_attempt(original[author_key]["attempt"])
        plan = store.committed_attempt(original["early_clearance"]["attempt"])
        require(author and plan and reference(author) == original[author_key]
                and reference(plan) == original["early_clearance"], "The early compiler inputs changed.")
        clearance = plan["result"]["data"]["early_clearance"]
        if "early-statement-base.json" in author["manifest"]["files"]:
            for record in (checked, author, plan):
                require(bound_json(record, "component-result.json") == record["result"],
                        "The early statement receipt changed.")
            yield checked, author, clearance


def accept_source_delta(project, incoming, base, candidate):
    """Stage a section only where all written files have an exact common basis."""
    actual = tree_manifest(project)
    if any(name.endswith(".lean") and name not in candidate for name in base):
        return None
    changed = {name for name in candidate if candidate[name] != base.get(name)}
    if not changed or any(not name.endswith(".lean") or Path(name).name == "lakefile.lean" for name in changed):
        return None
    if any(actual.get(name) not in (base.get(name), candidate[name]) for name in changed):
        return None
    from .draft_recovery import local_sources

    needed = set(local_sources(incoming, changed)) - changed
    needed |= {name for name in ("lean-toolchain", "lakefile.toml", "lakefile.lean", "lake-manifest.json") if name in candidate}
    # Check unchanged local dependencies and the Lake configuration. Whole
    # project compilation and exact Lean fingerprints still run after staging.
    if any(actual.get(name) != candidate.get(name) for name in needed):
        return None
    for name in sorted(changed):
        target = inside(project, name, exists=False)
        target.parent.mkdir(parents=True, exist_ok=True)
        if actual.get(name) != candidate[name]:
            snapshot_copy(inside(incoming, name), target)
    return sorted(changed)


def reusable_mappings(clearance, fingerprints, assigned, selected):
    """No file edits accompany these individual mapping seeds."""
    return {n for n in clearance["targets"] if n in assigned and n not in selected
            and n in fingerprints and fingerprints[n] == clearance["node_fingerprints"].get(n)}


def external_writer(task, config):
    return (config.get("execution") == "external" and task.role == "statements"
            and task.options.get("paper_batch") and not task.options.get("early_statement_section"))


def prepared_external_candidate(task, context, branch_base):
    """Only the submission is reusable. All downstream gates remain scheduled."""
    if (not external_writer(task, context.config) or not branch_base or context.config.get("rework")
            or task.options.get("base_job") or (context.work/"project").exists()):
        return None
    from ..core.review_reuse import sessions
    from .continuous import full_interfaces
    from .section_clearance import scope_pair

    store = Store(context.run)
    assigned = set(task.options["target_nodes"])
    for checked, author, clearance in compiled_branches(store, exact_scope=assigned):
        if not clearance.get("candidate_only") or set(clearance["targets"]) != assigned:
            continue
        answer = author["result"]
        if answer.get("synthetic") or not answer.get("session_id") or answer.get("outcome") != "complete":
            continue
        candidate = answer["data"]
        if candidate["project"] != "project" or candidate.get("repairs"):
            continue
        current = store.completed(only=set(SOURCE_INPUTS) | {"graph_review"})
        if not all(k in current and k in context.inputs and reference(current[k]) == reference(context.inputs[k])
                   for k in ("intake", "inventory", "graph_review")):
            return None
        full, stems = scope_pair(current, assigned)
        if (full != clearance["node_fingerprints"] or stems != clearance["statement_fingerprints"]
                or bound_json(author, "early-statement-base.json") != branch_base["manifest"]["files"]):
            continue
        compiled = checked["result"]["data"]["source_manifest"]
        # Edited Lean needs a human-readable handoff and ordinary author
        # reconciliation. Never implicitly promote a replacement proof.
        if compiled != branch_base["manifest"]["files"]:
            continue
        root = Path(author["artifact"])
        project = inside(root, "project")
        verify_tree(project, branch_base["manifest"])
        try:
            if not full_interfaces(task, replace(context, work=root), candidate):
                continue
        except ContractError as error:
            context.emit("external_submission_incompatible", {"source":reference(author), "reason":str(error)})
            continue
        freeze_tree(project, context.work/"project")
        verify_tree(context.work/"project", branch_base["manifest"])
        handoff = {"source":reference(author), "compiler":reference(checked),
                   "targets":sorted(assigned), "acceptance_inherited":False}
        write_json(context.work/"external-candidate-handoff.json",handoff)
        context.emit("external_submission_reused", handoff)
        return Result(candidate, origin={"kind":"inherited", "role":"statements",
                      "session_id":answer["session_id"], "producer_sessions":sorted(sessions(answer)),
                      "attempt":author["attempt"], "artifact_sha256":author["manifest"]["sha256"],
                      "same_run_working_candidate":True})
    return None


def external_contributors(store, task):
    """Keep all possible draft authors out of independent review, even on a partial import."""
    from ..core.review_reuse import sessions
    assigned = set(task.options["target_nodes"])
    contributors = set()
    for row in store.jobs(with_results=False, include_inactive=True, manifest_summary=True, prefix=PREFIX):
        if (row["id"].startswith(PREFIX) and row["id"].endswith("/author") and row["state"]=="done"
                and row["spec"]["options"].get("candidate_only")
                and assigned.intersection(row["spec"]["options"]["target_nodes"])):
            saved = store.committed_attempt(row["attempt"])
            require(saved, "A draft author receipt is missing.")
            contributors.update(sessions(saved["result"]))
    return contributors


def author_handoff(task, context, template):
    """Seed the final author with compatible early, actually compiled Lean."""
    from .section_clearance import scope_pair

    if task.options.get("early_statement_section") or not task.options.get("paper_batch"):
        return False
    store = Store(context.run)
    assigned = set(task.options["target_nodes"])
    marks = None
    project = inside(context.work, "project")
    selected, suggestions, staged = set(), [], []
    for checked, author, clearance in compiled_branches(store):
        nodes = set(clearance["targets"])
        if not (nodes & assigned) - selected:
            continue
        if marks is None:
            needed = set(SOURCE_INPUTS) | {"graph_review"}
            current = store.completed(only=needed)
            if not needed <= current.keys() or reference(current["inventory"]) != reference(context.inputs["inventory"]):
                return False
            marks = scope_pair(current, assigned)
        fingerprints, statement_fingerprints = marks
        matching = {nid for nid in nodes & assigned
                    if statement_fingerprints.get(nid) == clearance["statement_fingerprints"][nid]}
        if not matching - selected:
            continue
        raw = author["result"]["data"]
        incoming = inside(Path(author["artifact"]), raw["project"])
        compiled = checked["result"]["data"]["source_manifest"]
        base = bound_json(author, "early-statement-base.json")
        verify_tree(incoming, {"files": compiled, "sha256": digest(compiled)})
        evidence = {"section": clearance["section"], "nodes": sorted(nodes), "author": reference(author),
                    "check": reference(checked), "source_project": str(incoming)}
        exact = reusable_mappings(clearance, fingerprints, assigned, selected) & matching
        identical = clearance.get("candidate_only") and compiled == base == tree_manifest(project)
        if identical and exact:
            nodes = exact
            evidence["nodes"] = sorted(nodes)
        elif exact != nodes:
            suggestions.append({**evidence, "nodes": sorted(matching - selected),
                                "reason": "Only these source statements still match. Reconcile the corresponding Lean before adoption."})
            continue
        # External Lean may already compile byte-for-byte. Its mappings
        # are useful even when there is no source file to copy.
        paths = [] if identical else accept_source_delta(project, incoming, base, compiled)
        if paths is None:
            suggestions.append({**evidence, "reason": "Source fragments require reconciliation with the current working files."})
            continue
        selected.update(nodes)
        staged.append({**evidence, "files": paths})
        template["modules"] = sorted(set(template["modules"]) | set(raw["modules"]))
        goals = set(mandatory_goals(context.inputs["inventory"]["result"]["data"], nodes))
        for field in ("mappings", "proof_steps", "repairs", "local_goals", "local_checks", "local_contexts"):
            field_key = "node" if field in {"mappings", "proof_steps", "repairs"} else "id"
            owned = nodes if field_key == "node" else goals
            template[field] = [row for row in template[field] if row[field_key] not in owned]
            template[field].extend(row for row in raw[field] if row[field_key] in owned)
    if not staged and not suggestions:
        return False
    write = {"staged": staged, "requires_reconciliation": suggestions, "publication": False}
    write_json(context.work / "early-statement-handoff.json", write)
    context.emit("early_statements_staged", {"sections": len(staged), "nodes": len(selected), "manual": len(suggestions)})
    return bool(staged)
