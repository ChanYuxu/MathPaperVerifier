"""Only the controller can rebind old mathematical evidence to a new version."""
from copy import deepcopy
from pathlib import Path

from .contracts import MergeConflict, POLICY, Result, digest, digest_without, index_by_id, require
from .policy import data, payload_path
from .revision import effective_scope, impact, node_fingerprints, revision_items
from .schemas import SCHEMAS
from .environment import binding_value


def effective_session(result):
    return result.get("session_id") or (result.get("origin") or {}).get("session_id")


def checked_positions(project, mappings, snapshots):
    """Use a compiler locator only for the exact file that compiler inspected.

    A later proof branch can insert declarations before a frozen statement.
    Names/types alone do not authorize copying offsets from an older stem file.
    """
    from .files import file_binding, inside
    positions = {}
    for mapping in mappings:
        for snapshot in snapshots:
            if not snapshot:
                continue
            row = next((item for item in snapshot.get("mappings", []) if item["node"] == mapping["node"]), None)
            if not row or any(row[key] != mapping[key] for key in ("statement", "construction")):
                continue
            expected = snapshot.get("source_manifest", {}).get(row["file"], {}).get("sha256")
            path = inside(project, row["file"], exists=False)
            if expected and path.is_file() and file_binding(path)["sha256"] == expected:
                positions[mapping["node"]] = {key: row[key] for key in ("file", "start_line", "end_line")}
                break
        if mapping["node"] not in positions:
            return None
    return positions


def inherited_result(task, context):
    if request := context.config.get("review_request"):
        if request.get("pending_comparisons") and (task.role in {"literature","final_review"}
                or task.id in {"literature","historical_checks","final_review","final_review/literature"}):
            return None
        if request.get("related_citations") and (task.role=="final_review"
                or task.id in {"citation_sources","citations","citation_checks","final_review"}):
            return None
        targets = task.options.get("target_nodes") or [task.options.get("node")]
        if task.role in {"graph_review", "independent_inventory"} or (
            task.role in {"backtranslation","statement_review","proof_review","statements","proofs"}
            and (targets == [None] or request["node"] in targets)):
            return None
    if task.role in {"backtranslation", "statement_review", "proof_review"} and task.options.get("target_nodes"):
        alias = "proof_checks" if task.role == "proof_review" else "interface_checks"
        if alias in context.inputs and data(context.inputs, alias).get("review_inputs"):
            # Both whole-batch and partial inheritance use the same per-item gate:
            # a previous batch pass cannot bypass newer adverse evidence or a repair.
            return None
    node_roles = {"statements", "proofs", "backtranslation", "statement_review", "proof_review"}
    if task.role in node_roles and task.options.get("node"):
        from ..components.revision import reuse_sources
        for root, prior in reuse_sources(context.run):
            value = _inherited_result(task, context, prior=prior, material_root=root)
            if value is not None:
                return value
            if task.role in {"statements", "proofs"}:
                from .author_reuse import bundle
                value = bundle(task, context, prior, root)
                if value is not None:
                    return value
        return None
    return _inherited_result(task, context)


def _inherit_source(task, context, prior, material_root, policy):
    """Only import whole-paper records for the same source and scope."""
    role = task.role
    from .files import file_binding, tree_manifest
    if (tree_manifest(context.run / "inputs/manuscript") != prior["binding"]["source"]["files"]
            or effective_scope(context.config) != effective_scope(prior["request"])
            or any(context.config.get(key) != prior["request"].get(key) for key in
                   ("targets", "required_nodes", "proof_route", "proof_route_nodes", "entrypoint", "pdf", "check_novelty","source_mode","novelty_mode","review_request"))
            or any(event.get("target") == task.id for event in context.config.get("rework", []))):
        return None
    registry = prior.get("registry_records", {})
    registry_rules = prior.get("registry_controller", {}).get("files", {})
    use_registry = role in registry and all(registry_rules.get(name) == sha for name, sha in policy.items())
    saved = (prior.get("inventory_candidate") if role == "inventory" and prior.get("inventory_candidate") else
             registry[role] if use_registry else prior["records"].get(task.id))
    if not saved or saved["result"]["outcome"] != "complete":
        return None
    if role == "graph_review":
        expected = ({"inventory": prior["inventory_candidate"], "independent_inventory": registry["independent_inventory"]}
                    if use_registry and "independent_inventory" in registry else prior["records"])
        if any(key not in expected or data(context.inputs, key) != expected[key]["result"]["data"] for key in ("inventory", "independent_inventory")):
            return None
    old_result = saved["result"]
    if role == "citations":
        from .files import freeze_tree, inside, snapshot_copy, verify_tree
        materials = prior.get("citation_materials")
        records = prior["records"]
        candidate = old_result["data"]
        proof = data(context.inputs, "proofs")
        project = payload_path(context.inputs, "proofs", proof["project"])
        current_source = tree_manifest(project)
        checked = data(context.inputs, "proof_checks")
        if (not materials or not effective_session(old_result) or data(context.inputs, "inventory") != prior["inventory"]
                or any(records[name]["result"]["data"]["source_manifest"] != current_source for name in ("proof_checks", "citation_checks"))
                or checked["source_manifest"] != current_source
                or checked["proof_environment"] != records["citation_checks"]["result"]["data"]["proof_environment"]
                or any(proof[field] != records["proofs"]["result"]["data"][field]
                       for field in ("modules", "mappings", "local_goals", "local_checks", "local_contexts", "proof_steps", "repairs"))):
            return None
        source = inside(material_root, materials["root"])
        verify_tree(source, materials["manifest"])
        if any(saved["manifest"]["files"].get(name) != entry for name, entry in materials["manifest"]["files"].items()):
            return None
        freeze_tree(project, inside(context.work, candidate["project"], exists=False))
        for name in materials["manifest"]["files"]:
            target = inside(context.work, name, exists=False)
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                snapshot_copy(inside(source, name), target)
            else:
                require(file_binding(target)["sha256"] == materials["manifest"]["files"][name]["sha256"], "A reused citation collided with another artifact.")
    if role == "literature":
        if (data(context.inputs, "inventory") != prior["inventory"] or not prior.get("literature_materials")):
            return None
        import shutil
        from .files import inside
        source = material_root / prior["literature_materials"]
        reserved = {"controller-context.json", "component-result.json", "usage-observation.json", "request.json", "response.json", "candidate-schema.json", "response-schema.json", "AGENTS.md"}
        for relative in saved["manifest"]["files"]:
            if relative in reserved or relative.startswith("execution/"):
                continue
            target = inside(context.work, relative, exists=False)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(inside(source, relative), target)
    return Result(deepcopy(old_result["data"]), synthetic=old_result["synthetic"],
                  origin={"kind": "inherited", "baseline_sha256": digest(prior), "record": task.id,
                          "artifact_sha256": saved["manifest"]["sha256"], "attempt": saved["attempt"],
                          "session_id": effective_session(old_result), "role": role,
                          "record_namespace": "registry_records" if use_registry else "records",
                          "current_request_sha256": digest_without(context.config, "rework")})


def _inherited_result(task, context, *, prior=None, material_root=None, selected_record=None):
    role = task.role
    if role == "edition_review" and data(context.inputs, "intake").get("source_mode") == "tex":
        return Result({"pages": [], "reason": "The frozen TeX is authoritative. A reading copy has no edition-review verdict."},
                      origin={"kind": "no_obligations", "policy": POLICY})
    if role == "edition_review" and not data(context.inputs, "intake")["pdfs"]:
        return Result({"pages": [], "reason": "No PDF edition supplied; visual review remains unavailable, not passed."},
                      origin={"kind": "no_obligations", "policy": POLICY})
    if role == "revision_review" and not revision_items(data(context.inputs, "change_impact")):
        return Result({"plan_sha256": data(context.inputs, "change_impact")["sha256"], "decisions": [],
                       "reason": "The current impact plan selects no revision decisions."},
                      origin={"kind": "no_obligations", "policy": POLICY})
    if role == "literature" and not context.config["check_novelty"]:
        return Result({"searches": [], "comparisons": [], "claims": [{"id": row["id"], "decision": "outside_scope",
                      "reason": "Contribution/novelty analysis is outside the frozen authorized task.", "limits": "No literature judgment made.", "comparison": None,
                      "priors": [], "adequacy": "outside_scope"}
                     for row in data(context.inputs, "inventory")["contributions"]], "problem_reviews": []}, origin={"kind": "no_obligations", "policy": POLICY})
    initial_roles = {"edition_review", "inventory", "independent_inventory", "graph_review", "literature", "citations"}
    if role not in initial_roles and (role not in {"statements", "proofs", "backtranslation", "statement_review", "proof_review"} or not task.options.get("node")):
        return None
    from ..components.revision import baseline
    prior = prior if prior is not None else baseline(context.run)
    material_root = material_root or context.run / "inputs/baseline"
    if not prior or prior["policy"] != POLICY:
        return None
    # Compatibility is about fixed acceptance rules, not an Agent model/version.
    # A new tool may supply identical evidence; a changed policy requires review.
    from ..project import ROOT
    from .bindings import checked_policy_files
    policy = checked_policy_files(ROOT)
    mismatch = sorted(name for name, sha in policy.items() if prior["binding"]["controller"]["files"].get(name) != sha)
    if mismatch:
        context.emit("inheritance_ineligible", {"gate": "policy_files_changed", "files": mismatch, "role": role})
        return None
    if role in initial_roles:
        return _inherit_source(task, context, prior, material_root, policy)
    nid = task.options["node"]
    targets = set(task.options.get("target_nodes", [nid]))
    old_nodes = index_by_id(prior["inventory"]["nodes"])
    inventory = data(context.inputs, "inventory") if "inventory" in context.inputs else None
    if inventory is None:
        # Lean-only back-translation has no manuscript input. Compare only the
        # current compiler packet below; do not leak the paper into that role.
        source_equal = True
    else:
        nodes = index_by_id(inventory["nodes"])
        if not targets <= old_nodes.keys() or not targets <= nodes.keys():
            return None
        dimensions = (("statement", "proof") if role in {"proofs", "proof_review"} else
                      ("statement", "goal_sources") if role == "statement_review" else ("statement",))
        source_equal = all(node_fingerprints(nodes[item], inventory)[key] == node_fingerprints(old_nodes[item], prior["inventory"])[key]
                           for item in targets for key in dimensions)
    if not source_equal:
        return None
    if role != "backtranslation":
        from .store import Store
        from .source import source_context_changed
        unknown = not prior.get("source") or source_context_changed(material_root / prior["source"], prior["inventory"], context.run / "inputs/manuscript", inventory, prior["request"].get("pdf"), context.config["pdf"])
        current_plan = impact(prior["inventory"], inventory, source_unknown=unknown)
        affected = current_plan["statement"] + (current_plan["proof"] if role in {"proofs", "proof_review"} else [])
        if current_plan["source_unknown"] or any(row["node"] in targets for row in affected):
            return None
    forced = {nid for event in context.config.get("rework", []) for nid in (event.get("review") or {}).get("mathematical_rework_nodes", [])}
    if task.role in {"backtranslation", "statement_review", "proof_review"} and targets & forced:
        return None
    if any(event.get("target") == task.id for event in context.config.get("rework", [])):
        return None
    records = prior["records"]
    matches = ([(selected_record, records[selected_record])] if selected_record is not None else
               [(key, row) for key, row in records.items() if row["spec"]["role"] == role
               and row["spec"]["options"].get("node") == nid
               and bool(row["spec"]["options"].get("batch")) == bool(task.options.get("batch"))
               and set(row["spec"]["options"].get("target_nodes", [nid])) == targets])
    if not matches:
        return None
    key, saved = matches[-1]
    old_result = saved["result"]
    if old_result["outcome"] != "complete":
        return None
    value = deepcopy(old_result["data"])
    source_snapshot = None
    if role in {"statements", "proofs"}:
        if selected_record is not None:
            if saved["spec"]["role"] != role or not targets <= set(saved["spec"]["options"].get("target_nodes", [])):
                return None
            from .obligations import mandatory_goals
            goal_ids = set(mandatory_goals(inventory, targets))
            for field in ("mappings", "proof_steps", "repairs"):
                value[field] = [row for row in value[field] if row["node"] in targets]
            for field in ("local_checks", "local_goals", "local_contexts"):
                value[field] = [row for row in value[field] if row["id"] in goal_ids]
        if "node_plan" not in context.inputs:
            return None
        plan = current_plan
        if plan["source_unknown"] or any(row["node"] in targets for row in plan["statement"] + (plan["proof"] if role == "proofs" else [])):
            return None
        from ..components.nodes import base_reference
        reference, base = base_reference(task, context)
        if base is None:
            return None
        project = payload_path({"base": reference}, "base", base["project"])
        from ..components.lean import prepare_project
        from ..components.preflight import expected_files
        from .files import inside, tree_manifest, verify_tree
        final = records.get("citation_checks") or records.get("proof_checks") or records.get("interface_checks")
        if final is None and prior.get("project_record"):
            selected = records[prior["project_record"]]["result"]["data"]
            final = {"result": {"data": selected["audit"]}}
        available = {row["node"]: row for row in final["result"]["data"]["mappings"]} if final else {}
        author_check = next((row for row in records.values() if row["spec"]["options"].get("project_job") == key
                             and row["result"]["data"].get("ok")), final)
        checked = author_check["result"]["data"] if author_check else {}
        original_mappings = {row["node"]: row for row in checked.get("mappings", [])}
        if not targets <= original_mappings.keys() or any(original_mappings[row["node"]]["statement"] != row["statement"]
                                                 or original_mappings[row["node"]]["construction"] != row["construction"] for row in value["mappings"]):
            return None
        latest = final["result"]["data"].get("node_bindings", {}) if final else {}
        final_source = final["result"]["data"].get("source_manifest") if final else None
        original = checked.get("node_bindings", {})
        dimensions = ("statement", "statement_code", "local_goals", "environment") + (("proof", "proof_code") if role == "proofs" else ())
        phase = "proof" if role == "proofs" else "statement"
        layout = expected_files(data(context.inputs, "node_plan"), targets, phase)
        field = "proof_file" if phase == "proof" else "file"
        base_manifest = tree_manifest(project)
        present = base_manifest == final_source and targets <= available.keys() and targets <= latest.keys() and targets <= original.keys() and all(
            binding_value(latest[item], field) == binding_value(original[item], field) for item in targets for field in dimensions)
        present &= all(item in available and (available[item].get(field) == path
                       or phase == "proof" and available[item]["status"] == "conditional") for item, path in layout.items())
        if role == "proofs":
            certificates = {(row["goal"], row["proof"], row["outcome"]) for row in (final["result"]["data"] if final else {}).get("checked_certificates", [])}
            required = list(value["local_checks"]) + [premise["certificate"] for row in value["local_contexts"]
                        for premise in row["premises"] if premise.get("certificate")]
            present &= all((row["goal"], row["proof"], row["outcome"]) in certificates for row in required)
        material = next((row for row in prior.get("reuse_candidates", []) if row["attempt"] == saved["attempt"]), None)
        # An exact whole-paper restart may begin from the previous delivery.
        # Replay its checked statement branch when the delivery has subsequently
        # moved declarations: Step 4 can then rebase the saved proof branch on it.
        phase_snapshot = (role == "statements" and not present and material and not task.options.get("base_job")
                          and not context.config.get("lean_project") and targets == nodes.keys()
                          and base_manifest == final_source and checked.get("source_manifest") == material["source_manifest"]["files"]
                          and tree_manifest(context.run / "inputs/manuscript") == prior["binding"]["source"]["files"]
                          and all(original_mappings[nid].get("file") == path for nid, path in layout.items()))
        if phase_snapshot:
            snapshot = inside(material_root, material["project"])
            verify_tree(snapshot, material["source_manifest"])
            prepare_project(snapshot, context.work / "project", context.config)
            source_snapshot = "checked_statement_branch"
        elif not present:
            if not material or not material.get("base_project"):
                return None
            from .merge import merge_trees
            import shutil
            scratch = context.work / "inherited-branch"
            try:
                merge_trees(inside(material_root, material["base_project"]),
                            inside(material_root, material["project"]), project, scratch)
                prepare_project(scratch, context.work / "project", context.config)
            except MergeConflict:
                return None
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
        else:
            prepare_project(project, context.work / "project", context.config)
        value["project"] = "project"
        allowed = SCHEMAS[role]["properties"].keys()
        value = {field: value[field] for field in allowed}
        positions = checked_positions(context.work / "project", value["mappings"],
                                      [checked, final["result"]["data"] if final else None])
        if positions is None:
            import shutil
            shutil.rmtree(context.work / "project")
            return None
        for row in value["mappings"]:
            row.update(positions[row["node"]])
        if role == "proofs":
            value["proof_steps"] = [row for row in checked.get("proof_steps", []) if row["node"] in targets]
    else:
        check_key = "proof_checks" if role == "proof_review" else "interface_checks"
        old_alias = saved["spec"]["options"].get("input_aliases", {}).get(check_key)
        if old_alias not in records:
            return None
        previous_check = records[old_alias]["result"]["data"]
        current_check = data(context.inputs, check_key)
        from .fidelity import review_slice
        if any(review_slice(previous_check, item, role) != review_slice(current_check, item, role)
               for item in targets):
            return None
        previous = previous_check.get("node_bindings", {})
        current = current_check.get("node_bindings", {})
        if not targets <= previous.keys() or not targets <= current.keys():
            return None
        dimensions = ("statement", "statement_code", "local_goals", "environment") + (("proof", "proof_code") if role == "proof_review" else ())
        if any(binding_value(previous[item], field) != binding_value(current[item], field) for item in targets for field in dimensions):
            return None
        if role == "proof_review":
            def fragments(checked):
                return {(row["node"], row["step"]): {"owner": row["owner"], "source_sha256": row["source_sha256"],
                        "declarations": row["mapping"]["declarations"], "explanation": row["mapping"]["explanation"]}
                        for row in checked.get("proof_step_bindings", []) if row["node"] in targets}
            if fragments(previous_check) != fragments(current_check):
                return None
        if role == "proof_review" and value.get("repair_decisions"):
            # Repairs bind revised text and affected contexts in addition to a
            # theorem fingerprint; re-review them in the new manuscript edition.
            return None
    origin = {"kind": "inherited", "baseline_sha256": digest(prior), "record": key,
              "artifact_sha256": saved["manifest"]["sha256"], "attempt": saved["attempt"],
              "session_id": effective_session(old_result), "role": role, "node": nid, "nodes": sorted(targets),
              "current_request_sha256": digest_without(context.config, "rework")}
    from .review_reuse import sessions
    origin["producer_sessions"] = sorted(sessions(old_result))
    if source_snapshot:
        origin["source_snapshot"] = source_snapshot
    return Result(value, synthetic=old_result["synthetic"], origin=origin)
