"""Check scoped proof evidence and carry a reviewed branch into Step 5."""
from pathlib import PurePosixPath

import research as records
from verification_evidence import (
    FrozenSources, array, declaration_offsets, dictionary, review_evidence, source_evidence, text,
)
from verification_impact import NON_PROOF, differences, fingerprint, names
from verification_interface import (
    CANDIDATE, PROOF, RECORD_KINDS, actual_audit, artifact, audit_binding, audit_key, check_audit_rules,
    check_prerequisites, graph_record, imported_names, inspected_names, mathematical_source_scope, readiness,
    save_record, signature_row,
)
from verification_task import read_task

MAP_SCHEMA = "pmr-verifier-proof-map/1"
BRANCH, PREFLIGHT, MERGE, HANDOFF = "proof-branch", "proof-preflight", "proof-merge", "proof-step5"
ORIGINAL_DECISIONS = {"valid", "minor_completion", "gap", "invalid", "unresolved"}


def save(run, state, kind, session, value, *, claims=()):
    return save_record(run, state, kind, session, value, {"graph": value["graph"], "node": value["nodes"]},
                       claims=claims)


def branch_assignments(state, stages, nodes):
    assignments = {}
    for nid in sorted(nodes):
        stage = stages.get(nid, {})
        proof, statement = stage.get("proof"), stage.get("statement", {})
        records.require(proof is not None and statement.get("state") == "accepted",
                        f"{nid}: assignment requires an accepted frozen interface.")
        missing = [item for item in proof["missing"] if item["dimension"] != "proof" or item["node"] not in nodes]
        records.require(not missing, f"{nid}: missing external prerequisites: {missing}")
        prerequisites = []
        for aid in proof["prerequisites"]:
            record = state["artifacts"][aid]
            if record["kind"] != PROOF or record["metadata"]["node"] not in nodes:
                prerequisites.append(aid)
        assignments[nid] = {"approval": statement["assessment"], "prerequisites": prerequisites}
    return assignments


def freeze_branch(run, state, args):
    graph, _ = graph_record(run, state, args.graph, args.graph_review)
    nodes = names(args.node, "Branch nodes")
    owned = names(args.allow_file, "Branch files")
    records.require(all(records.manifest_path(path) for path in owned),
                    "Use exact project-relative --allow-file paths.")
    stages = readiness(state, args.graph, graph)["nodes"]
    assignments = branch_assignments(state, stages, nodes)
    binding = audit_binding(args.project, args.catalogue, args.audit)
    context = actual_audit(run, state, binding)
    check_prerequisites(run, state, {aid for item in assignments.values() for aid in item["prerequisites"]}, context)
    value = {"graph": args.graph, "graph_review": args.graph_review, "nodes": sorted(nodes),
             "baseline": binding, "baseline_sha256": context["project_sha256"],
             "allowed_files": sorted(owned), "assignments": assignments}
    return save(run, state, BRANCH, args.session, value)


def check_branch_assignment(run, state, branch_id, graph_id, graph_review, nodes, stages):
    branch = artifact(run, state, branch_id, BRANCH)
    assigned = set(branch["nodes"])
    records.require((graph_id, graph_review) == (branch["graph"], branch["graph_review"]) and nodes <= assigned,
                    "This proof does not use the branch's reviewed graph and assigned nodes.")
    records.require(branch_assignments(state, stages, assigned) == branch["assignments"],
                    "The branch's accepted interfaces or external prerequisites changed. Freeze a new baseline.")
    return branch


def project_files(state, project):
    files = state["artifacts"][project]["files"]
    records.require(any(path.endswith(".lean") for path in files), "Choose a frozen Lean project checkpoint.")
    return files


def proof_map(run, state, subject):
    mapping = artifact(run, state, subject, "checkpoint")
    records.require(mapping.get("schema_version") == MAP_SCHEMA, f"Use {MAP_SCHEMA} for the proof map.")
    dictionary(mapping.get("proofs"), "Mapped proofs")
    return mapping


def rebind_span(sources, baseline, project, previous, current, span):
    """Relocate a fragment only inside an unchanged compiler-bounded declaration."""
    file = span["file"]
    originals, _, old_digest = sources.file(file, baseline)
    current_bytes, _, new_digest = sources.file(file, project)
    records.require(previous.get("source_file") == current.get("source_file") == file
                    and previous.get("source_sha256") == old_digest and current.get("source_sha256") == new_digest,
                    "The reviewed Lean declaration changed source binding.")
    start, end = declaration_offsets(originals, previous.get("source_range"))
    lower, upper = declaration_offsets(current_bytes, current.get("source_range"))
    records.require(originals[start:end] == current_bytes[lower:upper],
                    f"{current['lean_name']}: reviewed declaration source changed.")
    offset = lower - start
    return {**span, "artifact": project, "file_sha256": new_digest,
            "start": span["start"] + offset, "end": span["end"] + offset}


def scoped_report(run, state, graph, mapping, selected, declarations, binding, rows):
    """Reuse the frozen source ledger and accept only Lean-side annotations."""
    source = graph["source_registry"]
    proofs, uses = {}, {}
    project, current = mapping["project_artifact"], binding["project_artifact"]
    current_files = state["artifacts"][current]["files"]
    previous_rows = None
    sources = FrozenSources(run, state)
    for nid in sorted(selected):
        entry = dictionary(mapping["proofs"][nid], f"{nid} proof mapping")
        original = source["proofs"].get(nid)
        records.require(original is not None, f"{nid}: register the original proof or its absence in Step 2.")
        steps = dictionary(entry.get("steps"), f"{nid} steps")
        original_steps = original.get("steps", {})
        records.require(steps.keys() == original_steps.keys(), f"{nid}: map exactly the frozen proof step IDs.")
        annotated = {}
        for sid, item in original_steps.items():
            fragments = []
            for fragment in array(steps[sid], f"{nid}/{sid} Lean fragments"):
                fragment = dictionary(fragment, "Lean fragment")
                span = dictionary(fragment.get("source"), "Lean fragment source")
                records.require(span.get("artifact") in {None, project},
                                f"{nid}/{sid}: Lean span belongs to a different proof map project.")
                rebound = {**span, "artifact": current}
                if current != project and current_files.get(span.get("file"), {}).get("sha256") != span["file_sha256"]:
                    if previous_rows is None:
                        previous_rows = actual_audit(run, state, mapping)["rows"]
                    name = fragment["name"]
                    rebound = rebind_span(sources, project, current, previous_rows[name], rows[name], span)
                fragments.append({**fragment, "source": rebound})
            annotated[sid] = {**item, "lean": fragments}
        proofs[nid] = {**original, "steps": annotated}
        in_scope = {uid: use for uid, use in source["uses"].items() if use["node"] == nid and use["role"] == "proof"}
        mapped_uses = dictionary(entry.get("uses", {}), f"{nid} Lean citation uses")
        records.require(mapped_uses.keys() == in_scope.keys(), f"{nid}: map exactly the frozen proof citation uses.")
        for uid, use in in_scope.items():
            annotation = dictionary(mapped_uses[uid], "Lean citation annotation")
            from verification_manuscript import enabled as manuscript_policy
            fields = {"lean", "bridges"} | ({"applicability"} if manuscript_policy(state) else set())
            records.require("lean" in annotation and annotation.keys() <= fields,
                            f"{uid}: supply the Lean disposition, applicability evidence and optional bridges.")
            uses[uid] = {**use, **annotation}
    return {**graph, **binding,
            "nodes": [{**node, "lean_declarations": declarations.get(node["id"], [])} for node in graph["nodes"]],
            "source_registry": {**source, "proofs": proofs, "uses": uses}}


def compiled_scope(context, declarations, evidence):
    """Pin actual proof, type and helper bodies even when dependency names stay unchanged."""
    rows, metadata = context["rows"], context["metadata"]
    pending = set(declarations)
    for use in evidence["uses"].values():
        if use.get("declaration"):
            pending.add(use["declaration"])
        pending.update(use.get("bridges", []))
    closure = {}
    while pending:
        name = pending.pop()
        row = rows[name]
        signature = signature_row(row, include_proof=True)
        signature["axioms"] = sorted(row["axioms"])
        signature["body_dependencies"] = sorted(row["body_dependencies"])
        signature["body_type_dependencies"] = sorted(row["body_type_dependencies"])
        signature["module_sha256"] = row.get("module_sha256")
        closure[name] = fingerprint(signature)
        dependencies = set(row["type_dependencies"]) | set(row["body_dependencies"]) | set(row["body_type_dependencies"])
        pending.update((dependencies & rows.keys()) - closure.keys())
    return {"declarations": dict(sorted(closure.items())), "imports": metadata["imported"],
            "environment": {key: value for key, value in metadata.items() if key != "imported"}}


def stage_declarations(run, state, stages):
    declarations = {}
    for nid, stage in stages.items():
        if stage.get("proof", {}).get("state") in {"complete", "refuted"}:
            receipt = stage["proof"]["receipt"]
            declarations[nid] = list(artifact(run, state, receipt, PROOF)["proofs"])
        elif "proof" not in stage and stage["statement"]["state"] == "accepted":
            candidate = stage["statement"]["candidate"]
            declarations[nid] = artifact(run, state, candidate, CANDIDATE)["declarations"]
    return declarations


def reviewed_declarations(run, state, graph_id, graph, subject):
    """Recover the comparison labels available when the immutable preflight was saved."""
    earlier = set()
    for event in state["events"]:
        aid = event["details"].get("artifact")
        if aid == subject and event["action"] == PREFLIGHT + "_saved":
            break
        if aid:
            earlier.add(aid)
    else:
        raise ValueError(f"{subject}: the proof preflight has no matching freeze event.")
    artifacts = {aid: row for aid, row in state["artifacts"].items()
                 if row["kind"] not in RECORD_KINDS or aid in earlier}
    stages = readiness({**state, "artifacts": artifacts}, graph_id, graph)["nodes"]
    return stage_declarations(run, state, stages)


def proof_scope(run, state, graph, mapping, selected, stages, binding, context, branch_id,
                *, comparison=None):
    declarations = stage_declarations(run, state, stages) if comparison is None else comparison
    receipts = {}
    for nid in sorted(selected):
        entry = dictionary(mapping["proofs"][nid], f"{nid} proof mapping")
        stage = stages.get(nid, {}).get("proof", {})
        records.require(stage.get("state") in {"complete", "refuted"} and stage["receipt"] == entry.get("receipt"),
                        f"{nid}: use the current interface-check --stage complete receipt.")
        receipts[nid] = entry["receipt"]
        receipt = artifact(run, state, entry["receipt"], PROOF)
        records.require(declarations.get(nid) == list(receipt["proofs"]),
                        f"{nid}: the current proof targets differ from the reviewed targets.")
        records.require(receipt.get("branch") == branch_id,
                        f"{nid}: preflight must use the branch recorded at proof take, or omit it for a direct proof.")
    check_prerequisites(run, state, receipts.values(), context)
    report = scoped_report(run, state, graph, mapping, selected, declarations, binding, context["rows"])
    evidence = source_evidence(run, state, report, context["rows"], proof_ids=selected)
    roots = {name for nid in selected for name in declarations[nid]}
    compiled = compiled_scope(context, roots, evidence)
    result = {"proof_receipts": receipts, "source_evidence": evidence, "compiled_scope": compiled}
    refuted = sorted(nid for nid in selected if stages[nid]["proof"]["state"] == "refuted")
    if refuted:
        result["refuted"] = refuted
    return result


def preflight(run, state, subject, selected=(), branch_id=None, *, reviewed=None):
    mapping = proof_map(run, state, subject)
    nodes = names(list(selected), "Proof nodes") if selected else set(mapping["proofs"])
    records.require(nodes and nodes <= mapping["proofs"].keys(), "Select at least one node from the frozen proof map.")
    graph_id, graph_review = mapping["graph"], mapping["graph_review"]
    graph, _ = graph_record(run, state, graph_id, graph_review)
    stages = readiness(state, graph_id, graph)["nodes"]
    project = mapping["project_artifact"]
    binding = audit_binding(project, mapping["declaration_catalog_artifact"],
                            mapping["project_commands"]["lean-dependency-audit"])
    delta = []
    if branch_id:
        branch = check_branch_assignment(run, state, branch_id, graph_id, graph_review, nodes, stages)
        before, after = project_files(state, branch["baseline"]["project_artifact"]), project_files(state, project)
        delta = differences(before, after)
        outside = sorted(set(delta) - set(branch["allowed_files"]))
        records.require(not outside, "Branch changed files outside its assignment: " + ", ".join(outside))
    context = actual_audit(run, state, binding)
    comparison = reviewed_declarations(run, state, graph_id, graph, reviewed) if reviewed else None
    scope = proof_scope(run, state, graph, mapping, nodes, stages, binding, context, branch_id,
                        comparison=comparison)
    evidence = scope["source_evidence"]
    return {"ok": evidence["status"] == "valid", "map": subject, "graph": graph_id, "graph_review": graph_review,
            "nodes": sorted(nodes), "branch": branch_id, "changed_files": delta,
            "audit": binding, **scope}


def review_artifacts(packet):
    audit = packet["audit"]
    values = [packet["map"], packet["graph"], packet["graph_review"],
              audit["project_artifact"], audit["declaration_catalog_artifact"],
              *packet["proof_receipts"].values()]
    if packet["branch"]:
        values.append(packet["branch"])
    return sorted(set(values))


def checked_proof_review(run, state, subject, packet, review_id):
    review = records.checked_review(run, state, subject, review_id)
    record = state["artifacts"][review_id]
    evidence_hashes = {aid: state["artifacts"][aid]["sha256"] for aid in review_artifacts(packet)}
    records.require(evidence_hashes.items() <= record["metadata"]["evidence_hashes"].items(),
                    "Independent review omits a bound project, graph, proof map or receipt. Use review-packet.")
    check_proof_review_independence(run, state, packet, review_id)
    originals = dictionary(review.get("original_proofs"), "Original proof judgments")
    records.require(originals.keys() == set(packet["nodes"]), "Review original proof correctness for exactly the selected nodes.")
    source = packet["source_evidence"]
    normalized = {}
    for nid, item in originals.items():
        item = dictionary(item, f"{nid} original proof")
        decision = item.get("decision")
        records.require(decision in ORIGINAL_DECISIONS | {"not_in_manuscript"},
                        f"{nid}: invalid original proof judgment.")
        proof = source["proofs"][nid]
        records.require(decision != "not_in_manuscript" or proof["status"] != "written",
                        f"{nid}: the graph registers a written original proof.")
        records.require(proof["status"] != "unavailable" or decision in {"not_in_manuscript", "unresolved"},
                        f"{nid}: the original proof is unavailable.")
        steps = dictionary(item.get("steps"), f"{nid} original steps")
        records.require(steps.keys() == proof["steps"].keys(), f"{nid}: review each frozen original proof step.")
        checked = {}
        for sid, step in steps.items():
            step = dictionary(step, f"{nid}/{sid} original step")
            records.require(step.get("decision") in ORIGINAL_DECISIONS, f"{nid}/{sid}: invalid original step judgment.")
            checked[sid] = {"decision": step["decision"], "reason": text(step.get("reason"), f"{nid}/{sid} reason")}
        if decision in {"valid", "minor_completion"}:
            allowed = {"valid"} if decision == "valid" else {"valid", "minor_completion"}
            records.require(all(step["decision"] in allowed for step in checked.values()),
                            f"{nid}: the original proof judgment conflicts with a step judgment.")
        normalized[nid] = {"decision": decision, "reason": text(item.get("reason"), f"{nid} original proof reason"),
                           "steps": checked}
    route_review = dictionary(review.get("source_evidence_review"), "Independent proof route review")
    routes = dictionary(route_review.get("proofs"), "Reviewed proof routes")
    records.require(routes.keys() == set(packet["nodes"]), "Review the route of exactly the selected nodes.")
    semantic = review_evidence(source, review)
    routes = semantic["proofs"]
    records.require(not semantic["diagnostics"] and routes.keys() == set(packet["nodes"]),
                    "Review exactly the current step, citation and dependency evidence: "
                    + "; ".join(semantic["diagnostics"] + semantic["route_blockers"]))
    for nid, route in routes.items():
        allowed = {"faithful", "different_valid_route", "not_in_manuscript"}
        if nid in packet.get("refuted", []):
            allowed = {"not_in_manuscript"} if source["proofs"][nid]["status"] != "written" else {"failed"}
            records.require(normalized[nid]["decision"] in {"invalid", "not_in_manuscript"},
                            f"{nid}: the original proof verdict conflicts with the verified refutation.")
        records.require(route["decision"] in allowed,
                        f"{nid}: independent route review is unresolved: {route['reason']}")
    return {"original_proofs": normalized, "source_evidence_review": semantic}


def check_proof_review_independence(run, state, packet, review_id):
    authors = {packet["map"], packet["audit"]["project_artifact"]}
    for aid in packet["proof_receipts"].values():
        authors.update((aid, artifact(run, state, aid, PROOF)["take"]))
    reviewer = state["artifacts"][review_id]["producer_session_id"]
    records.require(all(state["artifacts"][aid]["producer_session_id"] != reviewer for aid in authors),
                    "The proof author or map author cannot review this proof.")


def scope_fingerprint(evidence, *, relocated=False, compare_dependency_roles=True):
    """Keep exact span bytes and coordinates while allowing a new snapshot ID."""
    value = {key: item for key, item in evidence.items() if key not in {"sha256", "proofs"}}
    if not compare_dependency_roles:
        value.pop("dependency_roles", None)
    ignored = {"artifact", "path"}
    if relocated:
        ignored.update(("file_sha256", "start", "end", "line"))
    value["proofs"] = proofs = {}
    for nid, proof in evidence["proofs"].items():
        proofs[nid] = {**proof, "steps": {
            sid: {**step, "lean": [
                {**fragment, "source": {key: data for key, data in fragment["source"].items()
                                        if key not in ignored}}
                for fragment in step["lean"]]} for sid, step in proof["steps"].items()}}
    return fingerprint(value)


def check_scope(before, after, *, compare_dependency_roles=True):
    left, right = before["compiled_scope"], after["compiled_scope"]
    changes = differences(left["declarations"], right["declarations"])
    records.require(not changes, "Reviewed Lean types, proof or helper bodies/dependencies changed: " + ", ".join(changes))
    records.require(left["environment"] == right["environment"] and left["imports"].items() <= right["imports"].items(),
                    "Reviewed toolchain, audit representation or imports changed.")
    options = {"relocated": True, "compare_dependency_roles": compare_dependency_roles}
    records.require(scope_fingerprint(before["source_evidence"], **options)
                    == scope_fingerprint(after["source_evidence"], **options),
                    "Reviewed excerpts or dependency comparisons changed. Refresh the proof map and independent review.")


def merge_manifest(state, packet, target, branch):
    baseline = project_files(state, branch["baseline"]["project_artifact"])
    proposed = project_files(state, packet["audit"]["project_artifact"])
    files = project_files(state, target).copy()
    conflicts = [path for path in packet["changed_files"]
                 if files.get(path) not in (baseline.get(path), proposed.get(path))]
    records.require(not conflicts, "Integration target changed assigned files: " + ", ".join(conflicts))
    for path in packet["changed_files"]:
        if path in proposed:
            files[path] = proposed[path]
        else:
            files.pop(path, None)
    conflicts = [path for path in sorted(files)
                 if any(parent.as_posix() in files for parent in PurePosixPath(path).parents)]
    records.require(not conflicts, "Integration target has file/directory collisions: " + ", ".join(conflicts))
    return files


def rebind_handoff(run, state, args, previous_id):
    """Preserve an independent review when its mathematical and compiled scope is identical."""
    earlier = artifact(run, state, previous_id, HANDOFF)
    basis_id = earlier.get("review_preflight", earlier["preflight"])
    prior = artifact(run, state, earlier["preflight"], PREFLIGHT)
    packet = artifact(run, state, args.subject, PREFLIGHT)
    records.require(args.subject != earlier["preflight"] and packet["nodes"] == prior["nodes"]
                    and not packet["branch"] and not prior["branch"]
                    and packet.get("refuted", []) == prior.get("refuted", []),
                    "Use a new direct preflight for exactly the earlier reviewed proof nodes and outcomes.")
    current = preflight(run, state, packet["map"], packet["nodes"], reviewed=args.subject)
    records.require(current == packet and current["ok"], "The current preflight is stale or incomplete.")
    old = graph_record(run, state, prior["graph"], prior["graph_review"])
    new = graph_record(run, state, packet["graph"], packet["graph_review"])
    for node in packet["nodes"]:
        records.require(mathematical_source_scope(run, state, *old, node, "proof")
                        == mathematical_source_scope(run, state, *new, node, "proof"),
                        f"{node}: the original proof or a source prerequisite changed.")
    # Transitive source dependencies of the selected proofs were checked above.
    # The global table may also contain nodes unrelated to the review.
    check_scope(prior, current, compare_dependency_roles=False)
    review = earlier["review"]
    basis = artifact(run, state, basis_id, PREFLIGHT)
    decisions = checked_proof_review(run, state, basis_id, basis, review)
    check_proof_review_independence(run, state, current, review)
    value = {"graph": packet["graph"], "nodes": packet["nodes"], "preflight": args.subject, "review": review,
             "merge": None, "audit": current["audit"], "proof_receipts": current["proof_receipts"],
             "source_evidence_sha256": current["source_evidence"]["sha256"], "decisions": decisions,
             "stage": "rebind", "previous_handoff": previous_id, "review_preflight": basis_id}
    return save(run, state, HANDOFF, args.session, value, claims=getattr(args, "claim", ()))


def handoff(run, state, args):
    previous = getattr(args, "previous", None)
    if args.stage == "rebind":
        records.require(previous and not (args.review or args.target or args.project or args.catalogue or args.audit),
                        "Use --subject PREFLIGHT --previous HANDOFF for rebind.")
        return rebind_handoff(run, state, args, previous)
    records.require(not previous, "Use --previous only with a reviewed proof rebind.")
    if args.stage == "after":
        records.require(args.project and args.catalogue and args.audit and not (args.review or args.target),
                        "Use --subject MERGE --project MERGED --catalogue CATALOGUE --audit AUDIT for after.")
        merge = artifact(run, state, args.subject, MERGE)
        subject, review_id = merge["preflight"], merge["review"]
        packet = artifact(run, state, subject, PREFLIGHT)
        fresh = False
        for event in reversed(state["events"]):
            if event["action"] == MERGE + "_saved" and event["details"]["artifact"] == args.subject:
                break
            if event["action"] == "command_finished" and event["details"]["id"] == args.audit:
                fresh = True
        records.require(fresh, "Record a fresh Lean dependency audit after the before-merge receipt.")
        changed = differences(merge["expected_files"], project_files(state, args.project))
        records.require(not changed, "Merged project differs from the checked merge plan: " + ", ".join(changed))
        binding = audit_binding(args.project, args.catalogue, args.audit)
        graph, _ = graph_record(run, state, packet["graph"], packet["graph_review"])
        mapping = proof_map(run, state, packet["map"])
        stages = readiness(state, packet["graph"], graph)["nodes"]
        context = actual_audit(run, state, binding)
        comparison = reviewed_declarations(run, state, packet["graph"], graph, subject)
        current = proof_scope(run, state, graph, mapping, set(packet["nodes"]), stages, binding, context,
                              packet["branch"], comparison=comparison)
        check_scope(packet, current)
        decisions = merge["decisions"]
    else:
        records.require(args.review and not (args.project or args.catalogue or args.audit)
                        and bool(args.target) == (args.stage == "before"),
                        "Use --subject PREFLIGHT --review REVIEW, with --target TARGET for before.")
        subject, review_id = args.subject, args.review
        packet = artifact(run, state, subject, PREFLIGHT)
        current = preflight(run, state, packet["map"], packet["nodes"], packet["branch"], reviewed=subject)
        records.require(current == packet and current["ok"], "The reviewed preflight is stale or incomplete.")
        decisions = checked_proof_review(run, state, subject, packet, review_id)
        binding = packet["audit"]
        records.require(bool(packet["branch"]) == (args.stage == "before"),
                        "Use before and after for a branch, or direct for an unbranched proof.")
        if args.stage == "before":
            branch = artifact(run, state, packet["branch"], BRANCH)
            records.require(branch["nodes"] == packet["nodes"], "Before merge, preflight all assigned branch nodes.")
            files = merge_manifest(state, packet, args.target, branch)
            value = {"graph": packet["graph"], "nodes": packet["nodes"], "preflight": subject, "review": review_id,
                     "target": args.target, "target_sha256": state["artifacts"][args.target]["sha256"],
                     "expected_files": files, "decisions": decisions}
            return save(run, state, MERGE, args.session, value, claims=getattr(args, "claim", ()))
    value = {"graph": packet["graph"], "nodes": packet["nodes"], "preflight": subject, "review": review_id,
             "merge": args.subject if args.stage == "after" else None, "audit": binding,
             "proof_receipts": current["proof_receipts"], "source_evidence_sha256": current["source_evidence"]["sha256"],
             "decisions": decisions, "stage": args.stage}
    return save(run, state, HANDOFF, args.session, value, claims=getattr(args, "claim", ()))


def final_proof_evidence(run, state, report, *, context=None):
    expected = {node["id"] for node in report["nodes"] if node["kind"] not in NON_PROOF | {"definition"}}
    checked, blockers, paper, covered = [], [], [], set()
    try:
        task = read_task(run, state) or {}
        required = set(task.get("required_proof_ids", [])) or expected
        ids = names(report.get("proof_handoff_artifacts", []), "Proof handoff artifacts")
        if not required and not ids:
            return [], [], []
        records.require(ids, "Step 5 needs proof_handoff_artifacts from proof-handoff.")
        if context is None:
            context = actual_audit(run, state, report)
        else:
            check_audit_rules(state, context)
        inspections = {audit_key(report): imported_names(context)}
        graph_id = report["source_graph_artifact"]
        original = records.artifact_json(run, state, graph_id, unique_keys=True)
        stages = readiness(state, graph_id, original)["nodes"]
        for aid in sorted(ids):
            result = artifact(run, state, aid, HANDOFF)
            nodes = set(result["nodes"])
            records.require(result["graph"] == graph_id and nodes <= expected and not (nodes & covered),
                            f"{aid}: needs the current graph and a unique subset of the final proof nodes.")
            packet = artifact(run, state, result["preflight"], PREFLIGHT)
            mapping = proof_map(run, state, packet["map"])
            # The integrated catalogue can inspect imports needed by other branches.
            # Recheck this receipt against the same inspection boundary as its review.
            reviewed = inspected_names(run, state, packet["audit"], inspections)
            scoped_rows = {name: row for name, row in context["rows"].items()
                           if "module_sha256" not in row or name in reviewed}
            scoped = {**context, "rows": scoped_rows}
            comparison = reviewed_declarations(run, state, graph_id, original, result["preflight"])
            current = proof_scope(run, state, original, mapping, nodes, stages, report, scoped, packet["branch"],
                                  comparison=comparison)
            check_scope(packet, current)
            report_nodes = {node["id"]: node for node in report["nodes"]}
            records.require(all(set(report_nodes[nid].get("lean_declarations", [])) == set(comparison[nid])
                                for nid in nodes), f"{aid}: the final proof targets differ from the reviewed targets.")
            # Other stages can add source labels to unchanged compiled dependencies.
            # Recompute this review with the labels it actually considered.
            reviewed_report = {**report, "nodes": [
                {**node, "lean_declarations": comparison.get(node["id"], [])} for node in report["nodes"]
            ]}
            submitted = source_evidence(run, state, reviewed_report, scoped_rows, proof_ids=nodes)
            records.require(scope_fingerprint(submitted) == scope_fingerprint(current["source_evidence"]),
                            f"{aid}: final proof registry differs from the reviewed proof evidence.")
            covered.update(nodes)
            checked.append({"artifact": aid, "nodes": sorted(nodes), "review": result["review"],
                            "merge": result["merge"], "decisions": result["decisions"]})
            review = result["decisions"]["source_evidence_review"]
            paper.extend(review["paper_blockers"])
            blockers.extend(review["formalization_blockers"])
            for nid, verdict in result["decisions"]["original_proofs"].items():
                if verdict["decision"] not in {"valid", "minor_completion"}:
                    paper.append(f"{nid}: Step 4 original proof review: {verdict['decision']}. {verdict['reason']}")
        records.require(required <= covered, "Missing Step 4 proof handoffs: " + ", ".join(sorted(required - covered)))
    except (ValueError, KeyError, OSError, TypeError) as error:
        blockers.append(f"Step 4 proof evidence: {error}")
    return blockers, paper, checked


def add_cli(sub):
    from verification_workflow import add_claim_option

    branch = sub.add_parser(BRANCH, help="Freeze an audited baseline and owned files for a proof branch")
    branch.add_argument("run")
    for option in ("graph", "graph-review", "project", "catalogue", "audit"):
        branch.add_argument("--" + option, required=True)
    branch.add_argument("--node", action="append", required=True)
    branch.add_argument("--allow-file", action="append", required=True)
    branch.add_argument("--session")
    check = sub.add_parser(PREFLIGHT, help="Verify scoped source/Lean proof bindings and show dependency paths")
    check.add_argument("run")
    check.add_argument("--subject", required=True)
    check.add_argument("--node", action="append")
    check.add_argument("--branch")
    check.add_argument("--save", action="store_true")
    check.add_argument("--session")
    merge = sub.add_parser("proof-handoff", help="Recheck an independent proof review before and after branch integration")
    merge.add_argument("run")
    merge.add_argument("--stage", choices=("direct", "before", "after", "rebind"), required=True)
    merge.add_argument("--subject", required=True)
    for option in ("review", "target", "project", "catalogue", "audit", "session", "previous"):
        merge.add_argument("--" + option)
    add_claim_option(merge)


def run_cli(args):
    if args.action == PREFLIGHT and not args.save:
        run, state = records.state_of(args.run)
        return preflight(run, state, args.subject, args.node, args.branch)
    with records.locked(args.run):
        run, state = records.state_of(args.run)
        if args.action == BRANCH:
            return freeze_branch(run, state, args)
        if args.action == PREFLIGHT:
            packet = preflight(run, state, args.subject, args.node, args.branch)
            return save(run, state, PREFLIGHT, args.session, packet) if packet["ok"] else packet
        return handoff(run, state, args)
