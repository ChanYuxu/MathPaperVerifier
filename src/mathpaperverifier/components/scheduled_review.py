"""Independent review of ready evidence, followed by the fixed whole-report gate."""
from dataclasses import replace
import json

from ..core.contracts import ComponentInfo, ContractError, Result, canonical, digest, load_json, require, write_json, index_by_id
from ..core.files import file_sha256
from ..core.policy import (data, final_citation_requirements, final_correspondence_requirements, final_literature_requirements,
                           payload_path, review_requirements, validate_candidate)
from ..core.review_findings import POSITIVES as POSITIVE_DECISIONS
from ..core.proof_impact import review_graph
from ..core.review_reuse import sessions
from ..core.store import Store
from ..workflow import FINAL_REVIEW_INPUTS, final_part_id, terminal_parts
from .final_delta import (
    assignments, citation_basis, citation_rechecks, closures, contribution_rechecks, correspondence_keys,
    history_rechecks, history_trace,
)
from .final_dependency_review import share_dependency_groups
from .final_review import merge_results, run_workers

PACKET = "review-evidence.json"
RECEIPT = "checks/review-basis.json"
DOCUMENT_REWORK = {"literature": "literature", "citation_sources": "citation", "citation_application": "citation"}


def rows_for(part, inputs, split_correspondence=False):
    if part == "literature":
        return final_literature_requirements(data(inputs, "literature"))
    inventory = data(inputs, "inventory")
    citations = final_citation_requirements(inventory)
    if part == "correspondence":
        return final_correspondence_requirements((row["id"] for row in inventory["nodes"]), data(inputs, "citation_checks"))
    if part == "report":
        report = review_requirements("final_review", inputs) - citations - final_literature_requirements(data(inputs, "literature"))
        if not split_correspondence:
            return report
        return report - rows_for("correspondence", inputs)
    uses = index_by_id(data(inputs, "citations")["uses"])
    background = {row["id"] for row in inventory["citation_uses"]
                  if row["role"] == uses[row["id"]]["decision"] == "background"}
    early = {(item, aspect) for item, aspect in citations if item in background or aspect == "citation_source"}
    return early if part == "citation_sources" else citations - early


def blank_review():
    return {"verdict": "passed", "matches": [], "checks": [], "findings": [],
            "proof_assessments": [], "repair_decisions": [], "interface_revision_decisions": [],
            "reason": "The controller found no remaining rows in this review scope."}


def document_ref(inputs, key, document):
    if document is None:
        return None
    path = payload_path(inputs, key, document)
    return {"path": str(path), **inputs[key]["manifest"]["files"][document]}


def without_paths(value):
    """Artifact locations may move on retry; the exact referenced bytes may not."""
    if isinstance(value, (tuple, list)):
        return [without_paths(item) for item in value]
    if isinstance(value, dict):
        return {k: without_paths(v) for k, v in value.items()
                if k != "path" or not {"sha256", "bytes"} <= value.keys()}
    return value


def node_evidence(check, nid, steps):
    packet = check.get("lean_packet", {})
    binding = check.get("node_bindings", {}).get(nid)
    if binding:
        # The environment is hash-bound in node_bindings, also for detached
        # representations. The browser keeps the complete actual Lean file.
        binding = {key: value for key, value in binding.items() if key != "environment"} | {
            "environment_sha256": digest(binding.get("environment"))}
    return {"binding": binding, "type_and_definition": packet.get("nodes", {}).get(nid),
            "goals": {key: packet.get("local_goals", {}).get(key) for key in (binding or {}).get("local_goals", {})},
            "locations": [row for row in check.get("mappings", []) if row["node"] == nid],
            "steps": [row for row in check.get("proof_steps", []) if row["node"] == nid],
            "step_bindings": [row for row in check.get("proof_step_bindings", []) if row["node"] == nid],
            "dependencies": check.get("source_dependency_comparison", {}).get(nid, {}),
            "step_dependencies": {step: check.get("step_dependency_comparison", {}).get(step, {}) for step in steps}}


def contribution_sources(inputs, claim):
    """A novelty decision follows its own manuscript claim and all shared primary evidence."""
    record = data(inputs, "literature")
    key = claim["id"]
    searches = [row for row in record["searches"] if not row.get("claims") or key in row["claims"]]
    sources = {p["id"]:{field:document_ref(inputs, "literature", p[field]["file"])
                        for field in ("date_source","statement_source","proof_source") if p.get(field)}
               for p in claim.get("priors",[])}
    bridges = {}
    for comparison in record.get("comparisons", []):
        if comparison["target_claim"] == key:
            bridges[comparison["id"]] = {
                "record":comparison,
                "files":{field:document_ref(inputs,"literature",comparison[field]["file"])
                         for field in ("prior_source","proof_source","publication_source")},
                "checked":data(inputs,"historical_checks")["comparisons"][comparison["id"]]}
    return {"searches":searches,"primary_files":sources,"historical_bridges":bridges}


def evidence_units(part, inputs, split_correspondence=False):
    """The same evidence defines dispatch, coverage and invalidation."""
    expected = rows_for(part, inputs, split_correspondence)
    inventory = data(inputs, "inventory")
    nodes = index_by_id(inventory["nodes"])
    units = {}
    owners = {}

    def set_unit(item, key, evidence, node_ids=(), *, aspect=None):
        require((item, aspect) not in owners, f"Ambiguous final review assignment for {item}/{aspect}.")
        # A problem part and a mathematical node may legitimately have the
        # same printed ID. Keep their recorded IDs and bindings separate.
        while key in units:
            key = f"{aspect}:{key}"
        owners[item, aspect] = key
        units[key] = {"evidence": evidence, "nodes": sorted(set(node_ids)), "rows": []}

    if part == "literature":
        findings = data(inputs, "literature")
        claims = index_by_id(inventory["contributions"])
        for claim in findings["claims"]:
            author = claims[claim["id"]]
            for prior in claim["priors"]:
                key = claim["id"] + "/" + prior["id"]
                files = {name: document_ref(inputs, "literature", prior[name]["file"]) for name in
                         ("statement_source", "proof_source", "date_source") if prior.get(name)}
                set_unit(key, key, {"prior": prior, "author_claim": author, "files": files}, author["nodes"])
        isolated = data(inputs, "historical_checks")["comparisons"]
        for row in findings["comparisons"]:
            files = {name: document_ref(inputs, "literature", row[name]["file"]) for name in
                     ("prior_source", "proof_source", "publication_source")}
            set_unit(row["id"], row["id"], {"comparison": row, "files": files, "isolated_check": isolated[row["id"]]},
                     claims[row["target_claim"]]["nodes"])
    elif part.startswith("citation_"):
        records = index_by_id(data(inputs, "citations")["uses"])
        sources = index_by_id(inventory.get("external_results", []))
        check = data(inputs, "citation_checks") if part == "citation_application" else data(inputs, "proof_checks")
        use_basis = citation_basis(inventory, data(inputs, "citations"), check) if part == "citation_application" else None
        for use in inventory["citation_uses"]:
            if not any(item == use["id"] for item, _ in expected):
                continue
            nid = use["node"]
            steps = [nid + "/" + item["id"] for item in nodes[nid]["proof_steps"]]
            current = records[use["id"]]
            reference = document_ref(inputs, "citations", current["source_file"])
            values = {"occurrence": use, "external_result": sources[use["external"]],
                      "assessment": current, "document": reference, "owner_source": nodes[nid]}
            if part == "citation_application":
                values["actual_lean"] = node_evidence(check, nid, steps)
                values["certificates"] = [row for row in check["checked_certificates"]
                                          if row["id"].startswith("use:" + use["id"] + ":")]
                declarations = check.get("signature", {}).get("declarations", {})
                names = {row[key] for row in values["certificates"] for key in ("goal", "proof")}
                if current.get("result_declaration"):
                    names.add(current["result_declaration"])
                values["declarations"] = {name: declarations.get(name) for name in sorted(names)}
                values["application_binding"] = use_basis(use)
            set_unit(use["id"], use["id"], values, [nid])
    else:
        checked = data(inputs, "citation_checks")
        proofs = data(inputs, "proof_review")
        assessments = {row["node"]: row for row in proofs["proof_assessments"]}
        for nid, node in nodes.items():
            steps = [nid + "/" + row["id"] for row in node["proof_steps"]]
            prior = assessments.get(nid)
            findings = [row for row in proofs["findings"] if row["node"] == nid]
            prompt = "Resolve the original finding or adverse route with current evidence." if findings or prior and (
                prior["original_proof"] != "valid" or prior["route"] not in {"faithful", "conventional_completion"}) else (
                "Verify source, current Lean, and the scope of the earlier judgment together.")
            evidence = {"original": node, "lean": node_evidence(checked, nid, steps),
                        "proof_review": prior, "prior_findings": findings, "review_focus": prompt}
            set_unit(nid, nid, evidence, [nid], aspect="final")
            for dep in checked.get("source_dependency_comparison", {}).get(nid, {}):
                key = (nid + "/" + dep, "final_dependency_difference")
                require(key not in owners, f"Ambiguous final dependency ID: {key[0]}")
                owners[key] = nid
            for step in steps:
                for dep in checked.get("step_dependency_comparison", {}).get(step, {}):
                    key = (step + "/" + dep, "final_step_dependency_difference")
                    require(key not in owners, f"Ambiguous final step dependency ID: {key[0]}")
                    owners[key] = nid
        if part != "correspondence":
            literature = data(inputs, "literature")
            literature_by_id = index_by_id(literature["claims"])
            for claim in inventory["contributions"]:
                key = claim["id"]
                assessment = literature_by_id[key]
                set_unit(key, key, {"author_claim": claim, "assessment": assessment,
                                    **contribution_sources(inputs, assessment),
                                    "related_nodes": [units[nid]["evidence"] for nid in claim["nodes"]]}, claim["nodes"],
                         aspect="contribution")
            problem_review = index_by_id(literature.get("problem_reviews", []))
            for problem in inventory["problems"]:
                for row in problem["parts"]:
                    key = problem["id"] + "/" + row["id"]
                    set_unit(key, key, {"problem": problem, "part": row, "assessment": problem_review.get(problem["id"]),
                                        "related_nodes": [units[nid]["evidence"] for nid in row["nodes"]]}, row["nodes"],
                             aspect="problem_scope")
            for row in data(inputs, "report_draft")["interface_revisions"]:
                set_unit(row["id"], row["id"], row, [row["node"]], aspect="interface_revision")

    for item, aspect in sorted(expected):
        owner = owners.get((item, aspect), owners.get((item, None)))
        require(owner in units, f"Final review item has no bound evidence: {item}/{aspect}")
        units[owner]["rows"].append([item, aspect])
    return {key: value for key, value in units.items() if value["rows"]}


def plan_for(task, context):
    part = task.options["final_part"]
    units = evidence_units(part, context.inputs, task.options.get("split_correspondence", False))
    scope = {key: context.config.get(key) for key in ("scope", "revision_scope", "targets", "proof_route", "proof_route_nodes", "check_novelty")}
    source = data(context.inputs, "intake")["files"]
    keys = {key: digest({"source": source, "scope": scope, "part": part, "unit": without_paths(value)})
            for key, value in units.items()}
    if part == "correspondence":
        keys = correspondence_keys(context.inputs, keys)
    return part, units, keys


def worker_units(units):
    """Give repeated source material a single address in the role packet."""
    shared = {}

    def link(label, value):
        key = label + "/" + digest(value)
        shared.setdefault(key, value)
        return {"shared_evidence": key}

    trimmed = {}
    for key, unit in units.items():
        evidence = dict(unit["evidence"])
        if "related_nodes" in evidence:
            references = []
            for node in evidence["related_nodes"]:
                nid = node["original"]["id"]
                references.append({"unit": nid} if nid in units else link("node/" + nid, node))
            evidence["related_nodes"] = references
        for kind in ("owner_source", "prior", "author_claim"):
            if kind in evidence:
                value = evidence[kind]
                evidence[kind] = link(kind + "/" + value["id"], value)
        trimmed[key] = {**unit, "evidence": evidence}
    return trimmed, shared


def local_history_dispute(dispute, prior_id, basis, units, keys, review):
    """Only a fully located dispute about the immediate, unchanged return is local."""
    if (dispute.get("action") != "adjudicate" or dispute.get("attempt") != prior_id
            or not dispute.get("issues") or dispute.get("linked_citation_return")
            or not dispute.get("inputs") or dispute["inputs"] != dispute.get("current_inputs")
            or not basis.get("localized_document_rework") or basis.get("bindings") != keys
            or review.get("verdict") != "needs_revision"):
        return False
    affected = history_rechecks(units, review, POSITIVE_DECISIONS)
    if not affected or affected == units.keys() or sorted(affected) != basis.get("history_rechecks"):
        return False
    for issue in dispute["issues"]:
        target = issue["target"]
        if len(target) == 2:
            if target[0] not in affected or tuple(target) not in map(tuple, units[target[0]]["rows"]):
                return False
        elif len(target) == 7 and target[0] == "literature" and target[2] == "contribution":
            component = target[3] or ""
            key = component.removeprefix("prior:")
            if (not component.startswith("prior:") or key not in affected or target[1] not in units[key]["nodes"]
                    or target[6] != units[key]["evidence"].get("author_claim", {}).get("id")):
                return False
        else:
            return False
    return True


def retained_rows(task, context, units, keys, *, synthetic):
    """Only committed, positive, exact-binding judgments from this run can rebind."""
    checks, origins, reviewed_units = {}, {}, set()
    part = task.options["final_part"]
    dispute = context.config.get("adjudication")
    if dispute and part != "literature":
        return {}, {}
    forbidden = set().union(*(sessions(record["result"]) for record in context.inputs.values()))
    for prior in reversed(Store(context.run).attempts(only=task.id)):
        if prior["state"] == "running" or prior["id"] == context.attempt:
            continue
        if prior["state"] not in {"done", "needs_revision"} or not prior["artifact"] or not prior["result"]:
            break
        result = prior["result"]
        review = result["data"]
        if result["synthetic"] != synthetic or review.get("verdict") not in {"passed", "completed_with_findings", "needs_revision"}:
            break
        root = context.run / prior["artifact"]
        manifest = json.loads(prior["artifact_manifest"])
        if RECEIPT not in manifest["files"]:
            break
        require(file_sha256(root / RECEIPT) == manifest["files"][RECEIPT]["sha256"], "Previous review basis changed.")
        require(file_sha256(root / "component-result.json") == manifest["files"]["component-result.json"]["sha256"]
                and load_json(root / "component-result.json") == result, "Previous review candidate changed.")
        basis = load_json(root / RECEIPT)
        require(basis["part"] == part, "Previous review scope changed.")
        if dispute and not local_history_dispute(dispute, prior["id"], basis, units, keys, review):
            break
        if prior["state"] == "needs_revision" and not (basis.get("localized_document_rework") is True or
                part == "report" and basis.get("localized_claim_rework") is True or
                part == "correspondence" and basis.get("localized_correspondence_rework") is True):
            break
        old = {(row["item"], row["aspect"]): row for row in review["checks"]}
        affected = {row["node"] for row in review["findings"]}
        if part == "report":
            reviewed_units.update(basis.get("contribution_rechecks",[]))
            if prior["state"]=="needs_revision":
                # Even a clean contribution row cannot substitute for whole-report inspection.
                reviewed_units.update(key for key,unit in units.items() if
                                      not all(aspect=="contribution" for _,aspect in unit["rows"]))
        if part == "literature" and "history_rechecks" in basis:
            # Binding-specific objections persist even if a later candidate
            # reverts to the bytes of a formerly approved version.
            reviewed_units.update(basis["history_rechecks"])
            affected.clear()
        if part.startswith("citation_") and "citation_rechecks" in basis:
            reviewed_units.update(basis["citation_rechecks"])
            affected.clear()
        if part == "correspondence":
            rejected = {pair for pair, row in old.items() if row["decision"] not in POSITIVE_DECISIONS}
            affected.update(nid for nid, unit in units.items() if rejected.intersection(map(tuple, unit["rows"])))
            graph = review_graph(data(context.inputs, "inventory"), data(context.inputs, "citation_checks"))
            affected = {nid for nid, deps in closures(graph)
                        if deps.intersection(affected)}
        participants = sessions(result) - forbidden
        for key, unit in units.items():
            if key in reviewed_units or basis["bindings"].get(key) != keys[key]:
                continue
            # An older positive decision cannot supersede a newer exact objection.
            reviewed_units.add(key)
            if affected.intersection(unit["nodes"]):
                continue
            # Interface classifications carry their own reviewed decision record.
            pairs = list(map(tuple, unit["rows"]))
            if any(pair[1] == "interface_revision" or pair not in old or
                   old[pair]["decision"] not in POSITIVE_DECISIONS for pair in pairs):
                continue
            if dispute and any(old[pair]["decision"] not in {"consistent", "valid"}
                               or not old[pair].get("reason", "").strip() for pair in pairs):
                continue
            source = basis["producers"].get(key)
            if source and source.get("session_id") in participants and source.get("attempt"):
                checks.update({pair: old[pair] for pair in pairs})
                origins[key] = source
        if dispute or len(reviewed_units) == len(units):
            break
    return checks, origins


def fresh_dispute_result(task, context, result):
    """Verify the complete merge, then isolate the adjudicator's own judgments."""
    require(task.role == "final_review" and task.options.get("final_part") == "literature",
            "Only an exact prior-work dispute can retain unrelated readings.")
    _, units, keys = plan_for(task, context)
    retained, origins = retained_rows(task, context, units, keys, synthetic=result.synthetic)
    expected = [{"node": key, **source} for key, source in origins.items()]
    require(retained and result.reused_items == expected
            and result.session_id != context.config["adjudication"]["session"]
            and all(result.session_id != row["session_id"] for row in expected),
            "Unverified prior-work provenance or repeated adjudicator.")
    validate_part(task, result, context)
    checks = {(r["item"], r["aspect"]): r for r in result.data["checks"]}
    require(all(checks.get(pair) == row for pair, row in retained.items()),
            "A retained historical judgment changed during adjudication.")
    rows = [row for key, unit in units.items() if key not in origins for row in unit["rows"]]
    fresh = replace(result, reused_items=[], data={**result.data, "checks": [
        row for pair, row in checks.items() if pair not in retained]})
    validate_part(task, fresh, context, rows)
    return fresh


def requests_document_rework(part, result):
    return (part in DOCUMENT_REWORK and result.outcome == "needs_revision" and not result.retry_self
            and result.rework_category == DOCUMENT_REWORK[part] and result.session_id
            and result.data.get("verdict") == "needs_revision")


def local_candidate(part, result):
    return (requests_document_rework(part, result) or
            part == "report" and result.outcome == "needs_revision" and not result.retry_self
            and result.rework_category == "literature" and result.session_id
            and result.data.get("verdict") == "needs_revision" or
            part == "correspondence" and result.outcome == "needs_revision" and not result.retry_self
            and result.rework_category in {"proof", "statement"} and result.session_id
            and result.data.get("verdict") == "needs_revision")


def review_shards(task, context, worker, packet, needed, groups):
    from .review_reading import check_reading_index, reading_index
    require(set().union(*groups.values()) == set(needed) and sum(map(len, groups.values())) == len(needed),
            "Final review assignments overlap or omit units.")
    scopes = {name: {tuple(pair) for key in keys for pair in needed[key]["rows"]} for name, keys in groups.items()}
    require(sum(map(len, scopes.values())) == len(set().union(*scopes.values())),
            "Final review assignments overlap on a check.")
    part = packet["part"]

    def dispatch(parent, local, name, rows):
        selected, shared = worker_units({key: needed[key] for key in sorted(groups[name])})
        view = {**packet, "units": selected, "shared_evidence": shared}
        write_json(local.work / PACKET, view)
        files = reading_index(local.work, view)
        options = {**parent.options, "final_assignment": name, "assigned_final_rows": [list(row) for row in sorted(rows)]}
        subtask = replace(parent, options=options)
        value = worker(subtask, local)
        require(load_json(local.work / PACKET) == view, "A reviewer changed the dispatched evidence.")
        check_reading_index(local.work, files)
        require(not (value.synthetic or value.origin or value.reused_items or value.additional_sessions or value.continuation),
                "A native final reviewer must provide only its own fresh judgments.")
        if value.outcome == "complete" or local_candidate(part, value):
            try:
                validate_part(subtask, value, local, rows)
            except ContractError as error:
                return replace(value, data={"controller_error": str(error), "candidate": value.data},
                               outcome="needs_revision", retry_self=True, message=str(error))
        return value

    with share_dependency_groups(context, scopes):
        from .partition_retry import complete
        original = run_workers(task, context, scopes, dispatch, "final-delta")
        results, identities, usage, chosen = complete(task, context, scopes, dispatch, run_workers, original)
    sources = {}
    for name, (directory, sid) in chosen.items():
        sources.update({key: sid for key in groups[name]})
        confirmations = context.work / "review-workers" / directory / "checks/final-dependency-confirmations.json"
        if confirmations.is_file():
            record = load_json(confirmations)
            require(record["reviewer_session"] == sid, "A dependency confirmation belongs to another session.")
            write_json(context.work / f"checks/final-dependency-confirmations-{name}.json", record)
    adverse = [value for value in results if value.outcome != "complete"]
    if adverse and all(local_candidate(part, value) for value in adverse) and len({v.rework_category for v in adverse}) == 1:
        # A complete set of judgments can include a localized request to revise.
        # Keep the adverse disposition and every individual objection intact.
        payload = merge_results([replace(value, outcome="complete") for value in results]).data
        merged = replace(adverse[0], data=payload)
    else:
        merged = merge_results(results)
        if adverse and local_candidate(part, merged):
            # Partial or conflicting requests cannot attest to the complete scope.
            return replace(merged, session_id=identities[0], additional_sessions=identities[1:], usage=usage), {}
    return replace(merged, session_id=identities[0], additional_sessions=identities[1:], usage=usage), sources


def execute_part(task, context, worker, *, synthetic):
    part, units, keys = plan_for(task, context)
    adjudicating = bool(context.config.get("adjudication"))
    reused, origins = retained_rows(task, context, units, keys, synthetic=synthetic) if units else ({}, {})
    needed = {key: unit for key, unit in units.items() if key not in origins}
    fresh = [row for unit in needed.values() for row in unit["rows"]]
    trimmed, shared = worker_units(needed)
    packet = {"part": part, "units": trimmed, "shared_evidence": shared, "retained_count": len(reused),
              "source": {"directory": str(payload_path(context.inputs, "intake", data(context.inputs, "intake")["view"]))}}
    if part == "report":
        draft = data(context.inputs, "report_draft")
        packet["report"] = {"html": document_ref(context.inputs, "report_draft", draft["report"]),
                            "full_data": document_ref(context.inputs, "report_draft", draft["evidence"]),
                            "display_check": draft["display_check"],
                            "required": ["scope and verdicts", "source and Lean links", "citations and novelty",
                                         "original proof and repairs", "replay and delivery evidence"]}
        if "reader-links.json" in context.inputs["report_draft"]["manifest"].get("files", {}):
            packet["report"]["links"] = document_ref(context.inputs, "report_draft", "reader-links.json")
        packet["lean_project"] = str(payload_path(context.inputs, "citations", data(context.inputs, "citations")["project"]))
    elif part in {"citation_application", "correspondence"}:
        packet["lean_project"] = str(payload_path(context.inputs, "citations", data(context.inputs, "citations")["project"]))
        if part == "correspondence":
            packet["compiled_basis_sha256"] = context.inputs["citation_checks"]["manifest"]["sha256"]
    write_json(context.work / PACKET, packet)
    from .review_reading import check_reading_index, reading_index
    reading_files = reading_index(context.work, packet)
    context.emit("review_part_dispatched", {"part": part, "fresh_rows": len(fresh), "retained_rows": len(reused),
                                          "packet_bytes": len(canonical(packet))})
    localized_rework = False
    producers = {}
    if fresh or part == "report":
        dispatched = replace(task, options={**task.options, "assigned_final_rows": fresh})
        if adjudicating and reused:
            dispatched.options["localized_adjudication"] = True
        groups = (assignments(part, needed, context.config)
                  if not synthetic and not adjudicating and context.config.get("supports_review_shards", False) and task.options.get("split_correspondence") else {})
        if groups:
            result, producers = review_shards(dispatched, context, worker, packet, needed, groups)
        else:
            result = worker(dispatched, context)
            producers = dict.fromkeys(needed, result.session_id)
        require(load_json(context.work / PACKET) == packet, "A reviewer changed the dispatched evidence.")
        check_reading_index(context.work, reading_files)
        require(result.origin is None and not result.reused_items and not result.continuation, "A reviewer cannot supply inherited scope evidence.")
        if result.outcome != "complete" and (not local_candidate(part, result) or not producers):
            return result
        try:
            validate_part(dispatched, result, context, fresh)
        except ContractError as error:
            return replace(result, data={"controller_error": str(error), "candidate": result.data},
                           outcome="needs_revision", retry_self=True, message=str(error))
        localized_rework = bool(local_candidate(part, result) and
                               any(row["decision"] not in POSITIVE_DECISIONS for row in result.data["checks"]))
        if result.outcome != "complete" and not localized_rework:
            return result
    else:
        result = Result(blank_review(), synthetic=synthetic, origin={"kind": "retained_review", "part": part,
                        "session_id": next(iter(origins.values()))["session_id"] if origins else None,
                        "records": list(origins.values())})
    result.data["checks"].extend(reused.values())
    result.data["checks"].sort(key=lambda row: (row["item"], row["aspect"]))
    result.reused_items = [{"node": key, **origin} for key, origin in origins.items()]
    producers = {**origins, **{key: {"attempt": context.attempt, "session_id": sid} for key, sid in producers.items()}}
    history = {}
    if part.startswith("citation_"):
        history["citation_rechecks"] = sorted(citation_rechecks(units, result.data, POSITIVE_DECISIONS, part))
    if part == "literature":
        rechecks = sorted(history_rechecks(units, result.data, POSITIVE_DECISIONS))
        history = {"history_rechecks": rechecks,
                   "history_scope": history_trace(units, result.data, POSITIVE_DECISIONS, set(rechecks)),
                   "history_source": context.inputs["literature"]["manifest"]["sha256"]}
        if rechecks:
            context.emit("history_recheck_scope", {"works": rechecks, "units": len(units)})
    if part == "report":
        affected = contribution_rechecks(units, result.data, POSITIVE_DECISIONS)
        history.update(contribution_rechecks=sorted(affected),
                       localized_claim_rework=bool(localized_rework and affected and len(affected)<len(units)))
    write_json(context.work / RECEIPT, {"part": part, "bindings": keys, "producers": producers, **history,
                                       "localized_document_rework": localized_rework and part in DOCUMENT_REWORK,
                                       "localized_correspondence_rework": localized_rework and part == "correspondence",
                                       "reviewed_report": context.inputs["report_draft"]["manifest"]["sha256"]
                                       if part == "report" else None})
    return result


def validate_part(task, result, context, requested=None):
    part = task.options["final_part"]
    full_scope = rows_for(part, context.inputs, task.options.get("split_correspondence", False))
    expected = full_scope if requested is None else set(map(tuple, requested))
    # Empty role scopes have no model judgment, no session, and nothing to attest.
    if not expected and part != "report" and not full_scope:
        require(result.data == blank_review(), "An empty review scope cannot contain judgments.")
        return
    revisions = {item for item, aspect in expected if aspect == "interface_revision"}
    validate_candidate(task, result, context, review_rows=expected, interface_ids=revisions)
    # validate_candidate checks the exact assigned citation and prior owners.
    if part == "literature":
        assigned = {name for name, aspect in expected if aspect == "prior_statement"}
        for finding in result.data["findings"]:
            component = finding.get("component") or ""
            if component.startswith("prior:"):
                require(component[6:] in assigned, "A historical finding must identify an assigned prior record.")


class FinalReviewAggregate:
    info = ComponentInfo("review.final.aggregate", "3", ("review.final.aggregate",))

    def execute(self, task, context):
        ordinary = {name: context.inputs[name] for name in FINAL_REVIEW_INPUTS}
        roster, results = {}, {}
        used_sessions = set().union(*(sessions(item["result"]) for item in ordinary.values()))
        split = task.options.get("split_correspondence", False)
        for part, dependencies in terminal_parts(split).items():
            key = final_part_id(part)
            saved = context.inputs[key]
            basis = load_json(payload_path(context.inputs, key, RECEIPT))
            result = Result(**saved["result"])
            part_inputs = {name: ordinary[name] for name in dependencies}
            local = replace(context, inputs=part_inputs)
            scope_task = replace(task, role="final_review", options={"final_part": part, "split_correspondence": split})
            validate_part(scope_task, result, local)
            _, units, bindings = plan_for(scope_task, local)
            require(basis["part"] == part and basis["bindings"] == bindings,
                    "A review partition belongs to a different mathematical snapshot.")
            observed = sessions(saved["result"])
            producers = basis["producers"]
            inherited = {row["node"]: {"attempt": row["attempt"], "session_id": row["session_id"]}
                         for row in result.reused_items}
            require(len(inherited) == len(result.reused_items)
                    and set(producers) == set(units) and set(inherited) <= set(units)
                    and all(producer.get("session_id") in observed and producer.get("attempt")
                            and (producer == inherited[node] if node in inherited else
                                 producer["attempt"] == saved["attempt"] and
                                 producer["session_id"] in {result.session_id, *result.additional_sessions})
                            for node, producer in producers.items()),
                    "Final review rows lack exact independent reviewer provenance.")
            require(not used_sessions.intersection(observed), "Independent final scopes share a reviewer identity.")
            used_sessions.update(observed)
            roster[part] = {"attempt": saved["attempt"], "sha256": saved["manifest"]["sha256"],
                            "sessions": sorted(observed), "judgments": len(result.data["checks"]),
                            "retained_rows": sum(len(units[id]["rows"]) for id in {row["node"] for row in result.reused_items})}
            if part == "report":
                require(basis["reviewed_report"] == ordinary["report_draft"]["manifest"]["sha256"],
                        "A report review partition points to a different fixed report.")
                require(result.session_id, "The current report has no fresh whole-report review.")
            results[part] = result
        combined = merge_results([results["report"], *(r for name, r in results.items() if name != "report")])
        require(combined.outcome == "complete", "A final review scope is incomplete.")
        validate_candidate(replace(task, role="final_review"), combined, replace(context, inputs=ordinary))
        require(combined.outcome == "complete", "A final review judgment remains open.")
        write_json(context.work / "checks/final-review-roster.json", roster)
        return Result(combined.data, synthetic=any(row.synthetic for row in results.values()))
