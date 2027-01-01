"""Carry a primary author's mapped project forward when the frozen scope matches."""
from dataclasses import replace
from pathlib import Path

from ..core.contracts import ContractError, Result, Task, digest, load_json, require, write_json
from ..core.files import freeze_tree, inside, file_sha256, read_json_at
from ..core.obligations import mandatory_goals, proof_targets, source_premises
from ..core.policy import data, unique, validate_project_candidate
from ..core.schemas import SCHEMAS, validate
from ..core.store import Store
from .preflight import (
    author_candidate_schema, conflicting_witnesses, locate_author_declarations, populate_statement_contexts,
    statement_context_template,
)


def working_locations(value, project, sources):
    """Resolve exact lexical names from this controller's retained source bytes only."""
    from collections import defaultdict
    from .lean import source_display_tool

    by_name = defaultdict(list)
    reader = source_display_tool()
    for file, expected in sources.items():
        relative = Path(file)
        require(relative.suffix == ".lean" and not any(p.startswith(".") for p in relative.parts)
                and relative.name != "lakefile.lean", "Unexpected file in retained Lean source scope.")
        path = inside(project, file)
        require(file_sha256(path) == expected, "A retained Lean source changed: " + file)
        for name, rows in reader.lean_declarations(path.read_text(encoding="utf-8")).items():
            for row in rows:
                by_name[name].append({"file": file, "start_line": row["start_line"], "end_line": row["end_line"]})
    mappings, corrected, omitted = [], [], []
    for row in value["mappings"]:
        requested = row["file"]
        matches = by_name.get(row["statement"], [])
        if requested not in sources or len(matches) != 1:
            omitted.append({"node": row["node"], "declaration": row["statement"], "submitted_file": requested,
                            "reason": "unretained_file" if requested not in sources else
                                      "ambiguous_declaration" if matches else "missing_declaration",
                            "matches": matches})
            continue
        bound = matches[0]
        if requested != bound["file"] or ("start_line" in row and
                (row["start_line"], row["end_line"]) != (bound["start_line"], bound["end_line"])):
            corrected.append({"node": row["node"], "declaration": row["statement"], "submitted_file": requested,
                              **bound, "file_sha256": sources[bound["file"]]})
        mappings.append({**row, **bound})
    return mappings, {"corrected": corrected, "omitted": omitted}


def record_primary_candidate(context, *, retained_sources=None):
    path = context.work / "working-statements.json"
    if not path.is_file():
        return None
    proposal = load_json(path)
    require(isinstance(proposal, dict) and set(proposal) == {"inventory_sha256", "candidate"},
            "A working statement submission needs its exact source inventory and candidate.")
    checksum = proposal["inventory_sha256"]
    import re
    require(isinstance(checksum, str) and re.fullmatch("[0-9a-f]{64}", checksum), "Invalid working inventory digest.")
    basis = read_json_at(context.work, "working-source-obligations/" + checksum + ".json")
    saved = Store(context.run).committed_attempt(basis["inventory"]["attempt"])
    require(saved and saved["manifest"]["sha256"] == checksum, "Unbound working inventory.")
    provenance = load_json(Path(saved["artifact"]) / "controller-context.json")
    require(provenance["task"]["id"] == "inventory" and
            provenance["inputs"]["intake"]["manifest_sha256"] == context.inputs["intake"]["manifest"]["sha256"],
            "The working inventory does not belong to this manuscript.")
    from . import author_index
    inventory = saved["result"]["data"]
    value = proposal["candidate"]
    if isinstance(value, dict) and value.get("schema") == author_index.FORMAT:
        value, receipt = author_index.expand(value, context.work, inventory)
        write_json(context.work / "working-index-receipt.json", receipt)
        context.emit("author_index_expanded", receipt)
    validate(value, author_candidate_schema(SCHEMAS["statements"]))
    require(value["project"] == "project", "The primary author's registered project must be its own Lean worktree.")
    from ..core.lean_bindings import invalid_declaration_names
    require(not value["repairs"], "A primary candidate with repairs needs the full formal handoff.")
    require(not invalid_declaration_names(value), "The working candidate contains invalid Lean declaration names.")
    submitted = set(unique(value["mappings"], "node"))
    require(submitted and submitted <= {node["id"] for node in inventory["nodes"]},
            "A working candidate must map actual assigned manuscript items.")
    original_goals = mandatory_goals(inventory, submitted)
    # Draft authors may bind names ahead of the full premise registry.
    # A generated row can register an open obligation, never its certificate.
    if not value["local_contexts"] and original_goals:
        value = {**value, "local_contexts": statement_context_template(inventory, submitted)}
    for field in ("local_goals", "local_checks", "local_contexts"):
        require(set(unique(value[field])) <= original_goals.keys(), "A working candidate recorded an unassigned local goal.")
    require(all(row["node"] in submitted for row in value["proof_steps"]), "A working proof step has an unassigned owner.")
    feedback = None
    if retained_sources is None:
        value, _ = locate_author_declarations(value, context.work)
    else:
        mappings, feedback = working_locations(value, inside(context.work, "project"), retained_sources)
        write_json(context.work / "working-location-feedback.json", feedback)
        targets = {row["node"] for row in mappings}
        require(targets, "No working declaration has a unique retained source location; see working-location-feedback.json.")
        value = {**value, "mappings": mappings, "proof_steps": [row for row in value["proof_steps"] if row["node"] in targets]}
        for field in ("local_goals", "local_checks", "local_contexts"):
            value[field] = [row for row in value[field] if original_goals[row["id"]]["node"] in targets]
    validate(value, SCHEMAS["statements"])
    targets = {row["node"] for row in value["mappings"]}
    validate_project_candidate(value, Task("primary", "", 3, role="statements", options={"target_nodes": sorted(targets)}),
                               replace(context, inputs={**context.inputs, "inventory": saved}))
    goals = set(mandatory_goals(inventory, targets))
    complete = (targets == {node["id"] for node in inventory["nodes"]}
                and all({row["id"] for row in value[field]} == goals for field in ("local_goals", "local_contexts")))
    if complete and retained_sources is not None:
        from ..core.batches import paper_layout
        layout = paper_layout(inventory)
        expected = {row["id"]: layout[row["section"]] for row in inventory["nodes"]}
        complete = all(row["file"] == expected[row["node"]] for row in value["mappings"])
    write_json(context.work / "working-statements-checked.json", value)
    from .author_scope import submitted_proofs
    missing = sorted(proof_targets(inventory["nodes"]) - submitted_proofs(inventory, value))
    return {"inventory": digest(inventory), "source_attempt": saved["attempt"], "source_manifest": checksum,
            "candidate": "working-statements-checked.json", "complete": complete,
            "pending_proofs": missing,
            **({"location_feedback": "working-location-feedback.json"} if feedback is not None else {})}


def seed_working_mappings(task, context, saved, template):
    """Carry editable per-item records into the author; all formal checks still run."""
    from ..core.revision import impact
    from .draft_recovery import local_sources

    if not saved or template["mappings"]:
        return None
    result = saved["result"]
    draft = result["data"]
    binding = draft.get("working_statements") or {}
    if (not result.get("session_id") or result.get("synthetic") or result.get("origin") or not draft.get("source_only")
            or draft.get("acceptance_inherited") is not False or not binding.get("source_attempt")
            or draft.get("intake_sha256") != context.inputs["intake"]["manifest"]["sha256"]):
        return None
    original = Store(context.run).committed_attempt(binding["source_attempt"])
    require(original and original["manifest"]["sha256"] == binding["source_manifest"]
            and digest(original["result"]["data"]) == binding["inventory"], "The working inventory binding changed.")
    root = Path(saved["artifact"])
    files = saved["manifest"]["files"]
    packet = inside(root, binding["candidate"])
    require(file_sha256(packet) == files[binding["candidate"]]["sha256"], "The working mapping packet changed.")
    candidate = load_json(packet)
    inventory = data(context.inputs, "inventory")
    previous = original["result"]["data"]
    changes = impact(previous, inventory)
    eligible = set(task.options["target_nodes"]) - {row["node"] for row in changes["statement"]}
    changed_proofs = {row["node"] for row in changes["proof"]}
    old_project = inside(root, candidate["project"])
    project = inside(context.work, template["project"])
    exact = {}
    def unchanged(name):
        if name not in exact:
            path = inside(project, name, exists=False)
            sources = local_sources(old_project, [name])
            exact[name] = (path.is_file() and sources == local_sources(project, [name])
                           and all(file_sha256(inside(project, src)) == files.get("project/" + src, {}).get("sha256")
                                   for src in sources))
        return exact[name]

    if (task.options.get("paper_batch") and not task.options.get("early_statement_section")
            and context.config.get("author_mode") == "continuous" and draft.get("native_response_complete")):
        from .draft_rebase import offer
        try:
            offer(context.work, previous, inventory, changes, candidate, project, unchanged,
                  set(task.options["target_nodes"]))
        except (ValueError, OSError, KeyError, TypeError) as error:
            context.emit("reopened_bindings_unavailable", {"reason": str(error)[:300]})
    mappings = [row for row in candidate["mappings"] if row["node"] in eligible and unchanged(row["file"])]
    if not mappings:
        return None
    nodes = {row["node"] for row in mappings}
    template["mappings"] = [
        {**row, "proof": None, "status": "defined" if row["status"] == "defined" else "pending",
         "conditional_goal": None, "conditional_proof": None, "conditional_parameters": []}
        if row["node"] in changed_proofs else row for row in mappings]
    template["modules"] = [module for module in candidate["modules"]
                           if inside(project, module.replace(".", "/") + ".lean", exists=False).is_file()]
    proof_nodes = nodes - changed_proofs
    required = mandatory_goals(inventory, proof_nodes)
    previous_required = mandatory_goals(previous, proof_nodes)
    # A premise may be registered under another node. Matching the goal ID or
    # its owner's proof alone cannot bind a certificate to that premise.
    def same_context(iid, requirement):
        old = previous_required.get(iid)
        return (old == requirement and
                unique(source_premises(previous, old)) == unique(source_premises(inventory, requirement)))

    proof_goals = {iid for iid, req in required.items() if same_context(iid, req)}
    for field in ("local_goals", "local_checks"):
        template[field] = [row for row in candidate[field] if row["id"] in proof_goals]

    # A working certificate is only a proposal. Forward it only when both
    # named declarations and their local source dependencies survived staging.
    from functools import lru_cache
    from .lean import source_display_tool

    @lru_cache(maxsize=1)
    def certificate_files():
        index = {}
        for path in files:
            if not path.startswith("project/") or not path.endswith(".lean"):
                continue
            file = path[len("project/"):]
            if Path(file).name == "lakefile.lean" or any(part.startswith(".") for part in Path(file).parts):
                continue
            if not inside(project, file, exists=False).is_file() or not unchanged(file):
                continue
            text = inside(project, file).read_text(encoding="utf-8")
            for name, declarations in source_display_tool().lean_declarations(text).items():
                index[name] = index.get(name, 0) + len(declarations)
        from .author_index import catalogue
        current = catalogue(project)
        index = {key: count for key, count in index.items() if len(current.get(key, [])) == 1}
        return index

    def bound_certificate(cert):
        names = certificate_files()
        return all(names.get(cert[field]) == 1 for field in ("goal", "proof"))

    # A proof delta cannot supply checks, premise certificates, steps or an
    # approval. Only offer the exact, unique goal declaration names to Step 3
    # for a new statement check. The ordinary compiler, direct and
    # blind readers still bind those names afresh.
    refreshed, proposed = set(), []
    if (task.role == "statements" and not task.options.get("early_proof") and nodes & changed_proofs
            and (task.options.get("early_statement_section") or
                 (task.options.get("paper_batch") and context.config.get("author_mode") == "continuous"
                  and draft.get("native_response_complete")))):
        from .author_scope import stable_goal_selections, unchanged_local_targets
        reopened = nodes & changed_proofs
        if task.options.get("early_statement_section"):
            refreshed = unchanged_local_targets(previous, inventory, reopened)
            reopened_goals = mandatory_goals(inventory, refreshed)
        else:
            reopened_goals = stable_goal_selections(previous, inventory, reopened)
        proposed = [row for row in candidate["local_goals"]
                    if row["id"] in reopened_goals and certificate_files().get(row["goal"]) == 1]
        template["local_goals"].extend(proposed)

    contexts = [row for row in candidate["local_contexts"] if row["id"] in proof_goals]
    defaults = statement_context_template(inventory, task.options["target_nodes"])
    template["local_contexts"] = populate_statement_contexts(defaults, contexts, allow_certificate=bound_certificate)
    template["proof_steps"] = [row for row in candidate["proof_steps"] if row["node"] in proof_nodes and unchanged(row["file"])]
    from ..core.batches import paper_layout
    layout = paper_layout(inventory)
    expected_files = {row["id"]: layout[row["section"]] for row in inventory["nodes"]}
    all_goals = set(mandatory_goals(inventory, set(task.options["target_nodes"])))
    from .working_layout import relocation_plan

    plan = relocation_plan(project, template["mappings"], inventory, layout)
    if plan["groups"] or plan["unresolved"]:
        write_json(context.work / "author-layout-suggestions.json", plan)
    return {"source_attempt": saved["attempt"], "source_inventory": binding["source_attempt"], "nodes": sorted(nodes),
            **({"layout_suggestions": "author-layout-suggestions.json", "affected_file_pairs": len(plan["groups"])}
               if plan["groups"] or plan["unresolved"] else {}),
            "proof_evidence_reopened": sorted(nodes & changed_proofs),
            "statement_only_rechecks": sorted(refreshed),
            "target_names_only": sorted(row["id"] for row in proposed),
            "remaining": sorted(set(task.options["target_nodes"]) - nodes),
            "statement_layout_repairs": [{"node": row["node"], "actual_file": row["file"], "expected_file": expected_files[row["node"]]}
                                         for row in mappings if row["file"] != expected_files[row["node"]]],
            "missing_local_goals": sorted(all_goals - {row["id"] for row in template["local_goals"]}),
            "local_context_registration": {"source": "current_frozen_inventory", "goals": len(template["local_contexts"]),
                       "compilation_or_review_inherited": False,
                       "proposed_certificates": sum(p["mode"] == "established" for row in template["local_contexts"] for p in row["premises"]),
                       "open_premise_uses": sum(p["mode"] == "open" for row in template["local_contexts"] for p in row["premises"])},
            "changed_local_contexts": sorted(required.keys() - proof_goals),
            "missing_local_contexts": sorted(all_goals - {row["id"] for row in template["local_contexts"]}),
            **({"location_feedback": str(inside(root, binding["location_feedback"]))} if binding.get("location_feedback") else {}),
            "semantic_review_inherited": False}


def seed_continued_index(task, context):
    """Start a continuing draft with unchanged source selections, never a submission."""
    from . import author_index
    inventory = data(context.inputs, "inventory")
    assigned = [row["id"] for row in inventory["nodes"]]
    proxy = replace(task, options={**task.options, "target_nodes": assigned,
                    **({"paper_batch":True} if task.options.get("resume_unfinished") else {})})
    candidate = {"project": "project", "mappings": []}
    prior = context.inputs["primary_draft"]
    carried = seed_working_mappings(proxy, context, prior, candidate)
    def empty_offer():
        if task.options.get("resume_unfinished") and (context.work / "reopened-bindings.json").is_file():
            write_json(context.work / "continued-index.json", {
                "inventory_sha256":context.inputs["inventory"]["manifest"]["sha256"],"candidate":author_index.starter()})
    if not carried:
        if task.options.get("resume_unfinished"):
            from .late_registry import seed
            try:
                if captured := seed(context):
                    return captured
            except (OSError, KeyError, TypeError, ValueError) as error:
                context.emit("working_index_not_seeded", {"reason": str(error)[:280]})
        return empty_offer()
    try:
        proposal = author_index.continued_index(candidate)
        value, receipt = author_index.expand(proposal, context.work, inventory)
        require(unique(value["mappings"], "node") == unique(candidate["mappings"], "node"),
                "Carried declarations require explicit working bindings.")
    except ContractError as error:
        context.emit("working_index_not_seeded", {"reason": str(error)})
        return empty_offer()
    write_json(context.work / "continued-index.json", {
        "inventory_sha256": context.inputs["inventory"]["manifest"]["sha256"], "candidate": proposal})
    write_json(context.work / "continued-index-handoff.json", carried)
    context.emit("working_index_seeded", {**receipt, "source_attempt": prior["attempt"]})
    return {"template": "continued-index.json", "handoff": "continued-index-handoff.json",
            "nodes": len(proposal["nodes"]), "goals": len(proposal["goals"]), "acceptance_inherited": False}


def adopt_primary_candidate(task, context):
    if (task.role != "statements" or not task.options.get("paper_batch") or
            context.config.get("execution_profile") != "prompt-paced" or context.config.get("rework")):
        return None
    inventory = digest(data(context.inputs, "inventory"))
    later = context.inputs.get("working_draft")
    if later and later["result"]["data"].get("available") and later["result"]["data"].get("draft_continuation"):
        info = later["result"]["data"]
        if info.get("formal_author_required") or (info.get("working_statements") or {}).get("inventory") != inventory:
            return None
    saved = next((row for key in ("working_draft", "primary_draft")
                  if (row := context.inputs.get(key))
                  and (row["result"]["data"].get("working_statements") or {}).get("inventory") == inventory), None)
    if not saved:
        return None
    result = saved["result"]
    draft = result["data"]
    binding = draft.get("working_statements")
    if ((draft.get("local_evidence") or {}).get("requires_author_confirmation")
            or not binding or binding.get("complete", True) is not True or not result.get("session_id") or result.get("origin") or result.get("synthetic")
            or not draft["source_only"] or draft["acceptance_inherited"] or not draft["native_response_complete"]
            or draft["intake_sha256"] != context.inputs["intake"]["manifest"]["sha256"]
            or binding["inventory"] != inventory):
        return None
    root = Path(saved["artifact"])
    value = read_json_at(root, binding["candidate"])
    validate(value, SCHEMAS["statements"])
    require(value["project"] == "project" and not value["repairs"], "Invalid early statement project.")
    if conflicting_witnesses(value["mappings"]):
        return None
    freeze_tree(inside(root, "project"), context.work / "project")
    validate_project_candidate(value, task, context)
    context.emit("working_statements_adopted", {"source": saved["attempt"], "nodes": len(value["mappings"]),
                                                 "semantic_review_inherited": False})
    from ..core.review_reuse import sessions
    return Result(value, origin={"kind": "inherited", "role": "statements", "session_id": result["session_id"],
                                 "producer_sessions": sorted(sessions(result)),
                                 "attempt": saved["attempt"],
                                 "artifact_sha256": saved["manifest"]["sha256"], "same_run_working_candidate": True})
