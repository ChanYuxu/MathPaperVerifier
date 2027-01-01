"""Compiler feedback for provisional section writers, without a publication path."""
from ..core.contracts import digest, index_by_id, load_json, write_json
from ..core.files import inside, read_json_at
from ..core.obligations import mandatory_goals
from .author_dependencies import NonPropositionTarget, read_dependencies
from .lean import (construction_witness_used, local_dependency_errors, proof_step_location_problem,
                   proof_step_owners)
from .preflight import (
    compiled_goal_errors, conflicting_witnesses, local_context_records, separate_step_advice,
    shared_target_advice, universe_advice,
)


def share_choices(work, plan, candidate):
    """Exchange selected names only after a validated return, never review credit."""
    from .author_index import _selection, catalogue
    names = catalogue(inside(work,"project"))
    scope = {n["id"] for n in plan["nodes"]}
    entries = {}
    for key,choice in candidate["index"]["nodes"].items():
        proof = _selection(choice)[1]
        if key in scope and proof and len(found := names.get(proof,()))==1:
            entries[key] = {"proof":proof, "file":found[0]["file"], "code":digest(found[0]["code"])}
    if not entries:
        return
    # Only peers of this exact joint Lean/source snapshot can see these
    # names. Keep them out of every draft and all acceptance artifacts.
    path = inside(work.parent,".runtime/diagnostics/"+digest(plan["basis"])+"/"+digest(plan)+".json",
                  exists=False)
    write_json(path, {"basis":plan["basis"],"entries":entries,"advisory_only":True})


def peer_warnings(work,plan,inventory,mappings,checks,rows,errors):
    """Compare local certificates against current choices in returned sibling scopes.

    This cannot authorize a path or change the acceptance decision. An
    earlier lead marker is insufficient: another writer can remap that item.
    """
    if "basis" not in plan or plan["basis"].get("inventory_sha256") != digest(inventory):
        return []
    from .author_index import catalogue
    root = inside(work.parent,".runtime/diagnostics/"+digest(plan["basis"]),exists=False)
    if not root.is_dir():
        return []
    assigned = {x["id"] for x in plan["nodes"]}
    known = {n["id"] for n in inventory["nodes"]} - assigned - mappings.keys()
    names = catalogue(inside(work,"project"))
    foreign, seen = {}, set()
    for path in sorted(root.glob("*.json")):
        if path.name==digest(plan)+".json":
            continue
        report = read_json_at(root, path.name)
        if report.get("advisory_only") is not True or report.get("basis")!=plan["basis"]:
            continue
        for nid,entry in report["entries"].items():
            if nid not in known:
                continue
            if nid in seen:
                foreign.pop(nid,None)
                continue
            seen.add(nid)
            name = entry["proof"]
            if (len(found := names.get(name,()))!=1 or rows.get(name,{}).get("source_file") != entry["file"]
                    or found[0]["file"]!=entry["file"] or digest(found[0]["code"])!=entry["code"]):
                continue
            foreign[nid] = {"proof":name,"status":"proposed"}
    if not foreign:
        return []
    reported = {x.get("check") for x in errors}
    return [row for row in local_dependency_errors(inventory, checks, {**foreign,**mappings},rows)
            if row["check"] not in reported and any(n in foreign for n in row["unavailable_nodes"])]


def inspect(work, inventory, value, plan, *, cancelled=lambda: False, lead_paths=None):
    """Check only the proposed bindings. The full graph is checked again after joining."""
    project = inside(work, "project")
    mappings = {r["node"]: r for r in value["mappings"]}
    if conflicts := conflicting_witnesses(value["mappings"]):
        return {"ok": False, "compiled": False, "advisory_only": True, "errors": conflicts,
                "source_scope_advisories": universe_advice(project, value)}
    goals = index_by_id(value["local_goals"])
    requirements = mandatory_goals(inventory, mappings)
    active = {key: requirements[key] for key in goals}
    errors, premise_checks, _ = local_context_records(
        inventory, requirements, index_by_id(value["local_contexts"]))
    assignments = index_by_id(plan["nodes"])
    local = {**inventory, "nodes": [n for n in inventory["nodes"] if n["id"] in mappings]}
    names = {m[f] for m in mappings.values() for f in ("statement", "proof", "construction") if m.get(f)}
    names.update(g["goal"] for g in goals.values())
    names.update(n for step in value["proof_steps"] for n in step["declarations"])
    checks = [*value["local_checks"], *premise_checks]
    for nid, row in mappings.items():
        if row["proof"]:
            checks.append({"id": nid, "goal": row["statement"], "proof": row["proof"], "outcome": "proved"})
    allowed = {nid for g in active.values() for nid in g.get("allowed_dependencies", [])}
    permitted = {mappings[n]["proof"] for n in mappings.keys() & allowed if mappings[n].get("proof")}
    modules = sorted({r["file"][:-5].replace("/", ".") for r in mappings.values()})
    details = {}
    try:
        rows, receipt, elapsed, mismatches = read_dependencies(
            project, modules, names, work, 300, certificates=checks, permitted_proofs=permitted, feedback=details,
            cancelled=cancelled)
    except NonPropositionTarget as exc:
        return {"ok": False, "compiled": False, "non_proposition_targets": sorted(exc.names),
                "advisory_only": True, "process_evidence": exc.evidence}
    if lead_paths is not None:
        # Already paid for by the controller's baseline extraction. Include
        # compiler-generated auxiliaries so a shared helper is not a blind spot.
        lead_paths.update({name: [d for d in row["dependencies"] if d in rows and rows[d].get("source_file")]
                           for name, row in rows.items() if row.get("source_file")})
    errors.extend(mismatches)
    errors.extend(compiled_goal_errors(local, mappings, goals, active, rows))
    errors.extend(local_dependency_errors(local, value["local_checks"], mappings, rows))
    for nid, mapping in mappings.items():
        assignment = assignments[nid]
        if mapping["construction"] and not construction_witness_used(rows, mapping):
            errors.append({"node": nid, "unused_construction": mapping["construction"]})
        if mapping["proof"] and assignment["proof_file"]:
            actual = rows.get(mapping["proof"], {}).get("source_file")
            if actual != assignment["proof_file"]:
                errors.append({"node": nid, "proof_location": actual, "expected": assignment["proof_file"]})
    for step in value["proof_steps"]:
        absent, owners = proof_step_owners(rows, mappings[step["node"]], step)
        if absent or not owners:
            errors.append(proof_step_location_problem(rows, step, absent, owners))
    report = {"compiled": True, "ok": not errors, "advisory_only": True, "types": len(checks),
              "source_scope_advisories": universe_advice(project, value),
              "extraction_seconds": elapsed, "receipt": receipt, "feedback": details, "errors": errors}
    try:
        if warnings := peer_warnings(work,plan,inventory,mappings,value["local_checks"],rows,errors):
            report["compare_before_join"] = warnings
    except (OSError,ValueError,KeyError,TypeError) as error:
        report["peer_comparison_unavailable"] = str(error)[:200]
    from .principal_claims import compare, open_clauses
    if pending := open_clauses(active, goals, {c["id"] for c in value["local_checks"]}, mappings):
        report["open_clause_targets"] = pending
    if focus := compare(local, mappings, rows):
        report["principal_claim_focus"] = focus
    if repeated := shared_target_advice(active,goals,mappings,rows):
        report["shared_targets_outside_proof"] = repeated
    if separate := separate_step_advice(inventory, active, value["local_checks"], mappings, rows,
                                       bindings=value.get("proof_steps", [])):
        report["separate_step_calculations"] = separate
    write_json(work / "section-preflight.json", report)
    return {**report, "errors": errors[:15], "total_errors": len(errors), "full_details": "section-preflight.json"}


def advise(context, root, inventory, captured, plans, cancelled):
    """Check the author's source markers once, on the controller's own build.

    Each branch can ask for its own list of concrete diagnostics. It need not
    wait for this work. Acceptance never reads a diagnostic from this path.
    """
    from .author_index import expand
    if not captured.get("nodes"):
        return
    work = root / ".runtime" / "initial"
    value, _ = expand(captured, work, inventory)
    merged = {"nodes": [n for plan in plans for n in plan["nodes"]]}
    paths = {}
    summary = inspect(work, inventory, value, merged, cancelled=cancelled, lead_paths=paths)
    if not summary["compiled"] or cancelled():
        return
    issues = load_json(work / "section-preflight.json")["errors"]
    write_json(work / "lead-paths.json", {
        "advisory_only": True, "lean_sha256": plans[0]["basis"]["lean_sha256"],
        "declarations": paths, "selections": {m["node"]: m["proof"] for m in value["mappings"] if m["proof"]}})
    counts = []
    for plan in plans:
        nodes = {r["id"]: r["key"] for r in plan["nodes"]}
        goals = {r["id"]: r["key"] for r in plan["goals"]}
        steps = {(r["owner"], r["id"]): r["key"] for r in plan["steps"]}
        local = []
        for row in issues:
            alias = nodes.get(row.get("node"))
            key = goals.get(row.get("check")) or steps.get((alias, row.get("step"))) or alias
            if not key:
                continue
            local.append({"item": key, "detail": row})
        counts.append(len(local))
        write_json(work / ("hints-" + plan["basis_sha256"] + ".json"), {
            "basis_sha256": plan["basis_sha256"], "lead_only": True, "advisory_only": True, "warnings": local})
    context.emit("lead_marker_diagnostics", {"bindings": len(captured["nodes"]),
                 "errors": len(issues), "reported_per_branch": counts, "advisory_only": True})
