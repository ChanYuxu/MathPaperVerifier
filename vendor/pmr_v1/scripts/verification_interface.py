"""Persist checked Lean interfaces, independent review and proof handoff receipts."""
from graphlib import TopologicalSorter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import research as records
from lean_environment_audit import PIN_FILES, restore_body_expr_repr, sha
from source_display import lean_declarations, lean_mask
from verification_evidence import AXIOMS, FrozenSources, check_proved, declaration_offsets
from verification_graph import source_dimensions, source_vertices
from verification_impact import NON_PROOF, fingerprint

CANDIDATE = "interface"
DECISION = "interface-assessment"
TAKE = "interface-take"
PROOF = "interface-proof"
RECORD_KINDS = {CANDIDATE, DECISION, TAKE, PROOF}
READABLE_TYPE_LIMIT = 16_000


def artifact(run, state, identifier, kind):
    entry = state["artifacts"].get(identifier)
    records.require(entry and entry["kind"] == kind, f"Expected a {kind} record: {identifier}.")
    return records.artifact_json(run, state, identifier, unique_keys=True)


def save_record(run, state, kind, producer, value, summary, *, claims=()):
    from verification_workflow import guard_receipt

    producer = records.session_id(producer)
    guarded = guard_receipt(run, state, kind, producer, value, claims)
    for aid, earlier in reversed(list(state["artifacts"].items())):
        metadata = earlier.get("metadata", {})
        if earlier["kind"] == kind and all(metadata.get(key) == summary.get(key) for key in ("graph", "node")):
            if not guarded and earlier["producer_session_id"] == producer and records.artifact_json(run, state, aid) == value:
                return {"id": aid, "sha256": earlier["sha256"], **value}
            break
    with TemporaryDirectory(prefix="pmr-interface-") as temporary:
        path = Path(temporary) / (kind + ".json")
        records.save(path, value)
        saved = records.add_artifact(run, state, path, producer, kind, summary)
    records.persist(run, state, kind + "_saved",
                    {"artifact": saved["id"], "sha256": saved["sha256"], **guarded})
    return {"id": saved["id"], "sha256": saved["sha256"], **value}


def graph_vertices(report):
    nodes = {node["id"]: node for node in report["nodes"] if node["kind"] not in NON_PROOF}
    dimensions = {
        "nodes": {nid: {"statement": {"kind": node["kind"]}} for nid, node in nodes.items()},
        "roles": {nid: {role: node[role + "_dependencies"] for role in ("statement", "proof")}
                  for nid, node in nodes.items()},
    }
    return source_vertices(dimensions)


def graph_record(run, state, graph_id, review_id):
    checked, report = records.frozen_source_graph(run, state, graph_id)
    records.require(checked["ok"], "Frozen graph has structural diagnostics. Run verify-graph.")
    review = records.checked_review(run, state, graph_id, review_id)
    from verification_contract import validate_graph_review
    from verification_inventory import validate_graph_review as validate_sections
    validate_graph_review(checked["source_evidence"], review)
    validate_sections(run, state, graph_id, report, checked["source_evidence"], review,
                      state["artifacts"][review_id]["producer_session_id"])
    return report, checked["source_evidence"]


def phase_records(state, graph_id):
    """Project the newest candidate and its own machine records per node."""
    by_node = {}
    for aid, item in state["artifacts"].items():
        kind, meta = item["kind"], item.get("metadata", {})
        if kind not in RECORD_KINDS or meta.get("graph") != graph_id:
            continue
        node = meta["node"]
        if kind == CANDIDATE:
            by_node[node] = {CANDIDATE: aid}
        elif node in by_node and meta["candidate"] == by_node[node][CANDIDATE]:
            by_node[node][kind] = aid
    return by_node


def readiness(state, graph_id, report):
    from verification_contract import enabled as contract_enabled, material_blockers

    vertices = graph_vertices(report)
    phases, available = phase_records(state, graph_id), {}
    material = material_blockers(report.get("source_registry", {})) if contract_enabled(state) else {}
    result = {"translation_ready": [], "proof_ready": [], "nodes": {}}
    for node, dimension in TopologicalSorter({v: sorted(deps) for v, deps in sorted(vertices.items())}).static_order():
        vertex = (node, dimension)
        saved = phases.get(node, {})
        current = result["nodes"].setdefault(node, {})
        missing = [{"node": nid, "dimension": role} for nid, role in sorted(vertices[vertex])
                   if (nid, role) not in available]
        for identifier in sorted(set(material.get(vertex, [])) |
                                 (set(material.get((node, "proof"), [])) if (node, "proof") not in vertices else set())):
            missing.append({"node": node, "dimension": dimension, "material": identifier})
        parents = sorted(available[dep] for dep in vertices[vertex] if dep in available)
        status = {"state": "blocked" if missing else "ready", "missing": missing, "prerequisites": parents}
        candidate_id, decision_id = saved.get(CANDIDATE), saved.get(DECISION)
        candidate = state["artifacts"].get(candidate_id, {}).get("metadata", {})
        decision = state["artifacts"].get(decision_id, {}).get("metadata", {})
        if dimension == "statement" and candidate_id:
            status.update(candidate=candidate_id, assessment=decision_id, project=candidate["project"])
            if not missing and candidate["prerequisites"] == parents:
                status["state"] = decision.get("status", "awaiting_review")
                if status["state"] == "accepted":
                    available[vertex] = decision_id
            else:
                status["state"] = "stale"
        if dimension == "proof" and not missing:
            for kind, phase in ((PROOF, "complete"), (TAKE, "in_progress")):
                aid = saved.get(kind)
                meta = state["artifacts"].get(aid, {}).get("metadata", {})
                if aid and meta["prerequisites"] == parents:
                    if meta.get("refutation"):
                        phase = "refuted"
                    status.update(state=phase, receipt=aid, project=meta["project"])
                    if phase == "complete":
                        available[vertex] = aid
                    break
        if status["state"] in {"ready", "stale", "needs_review"} and not missing:
            result["translation_ready" if dimension == "statement" else "proof_ready"].append(node)
        current[dimension] = status
    return result


def audit_binding(project, catalogue, audit):
    return {"project_artifact": project, "declaration_catalog_artifact": catalogue,
            "project_commands": {"lean-dependency-audit": audit}}


def actual_audit(run, state, binding):
    context = records.verified_catalogue(run, state, {**binding, "source_registry": {}})
    check_audit_rules(state, context)
    return context


def check_audit_rules(state, context):
    rules = state["rules"]["files"]
    for field, name in (("wrapper_sha256", "lean_environment_audit.py"),
                        ("template_sha256", "lean_environment_audit.lean.in")):
        digest = context["metadata"]["extractor_fingerprints"][field]
        records.require(digest in {sha((records.ROOT / "scripts" / name).read_bytes()),
                                   rules.get(name, {}).get("sha256")},
                        "The Lean audit must use the repository or frozen run extractor.")


def audit_key(binding):
    return (binding["project_artifact"], binding["declaration_catalog_artifact"],
            binding["project_commands"]["lean-dependency-audit"])


def inspected_names(run, state, binding, memo):
    """Retain only the verified imported names needed by other proof scopes."""
    key = audit_key(binding)
    if key not in memo:
        context = actual_audit(run, state, binding)
        memo[key] = imported_names(context)
    return memo[key]


def imported_names(context):
    return {name for name, row in context["rows"].items() if "module_sha256" in row}


def lean_mapping(rows, declarations):
    return {"lean_declarations": declarations,
            "lean_sources": {name: {"file": rows[name]["source_file"], "sha256": rows[name]["source_sha256"]}
                             for name in declarations if rows[name].get("source_file")},
            "expanded_type_fingerprints": {name: rows[name]["expanded_type_fingerprint"] for name in declarations}}


def signature_row(row, *, include_proof=False):
    body = None
    if include_proof or not row["is_proof"]:
        body = restore_body_expr_repr(row)
    return {
        "kind": row["kind"], "module": row["module"], "is_proof": row["is_proof"],
        "type_sha256": row["expanded_type_fingerprint"],
        "expression_sha256": fingerprint([row["type_expr_repr"], row["expanded_type_expr_repr"],
                                          row["level_parameters"]]),
        "body_sha256": None if body is None else sha(body.encode("utf-8")),
        "type_dependencies": sorted(row["type_dependencies"]),
        "definition_dependencies": sorted(set(row["body_dependencies"]) | set(row["body_type_dependencies"]))
        if not row["is_proof"] else [],
    }


def workbench_audit_view(context):
    """Retain the checked signatures used by the reader without large expression bodies."""
    rows, signatures, proof_signatures = {}, {}, {}
    fields = ("source_file", "source_sha256", "expanded_type_fingerprint", "unsafe", "partial", "axioms")
    for name, row in context["rows"].items():
        rows[name] = {field: row.get(field) for field in fields}
        interface = signature_row(row)
        signatures[name] = interface
        if check_proved(row):
            proof_signatures[name] = {**interface,
                                      "body_sha256": sha(restore_body_expr_repr(row).encode("utf-8"))}
    return {"rows": rows, "files": context["files"], "metadata": context["metadata"],
            "statement_negations": context["statement_negations"], "interface_signatures": signatures,
            "proof_signatures": proof_signatures}


def interface_signature(context, roots):
    rows = context["rows"]
    pending, declarations = set(roots), {}
    while pending:
        name = pending.pop()
        row = rows[name]
        records.require(not row["unsafe"] and not row["partial"] and set(row["axioms"]) <= AXIOMS,
                        f"{name}: the actual interface uses unsafe code, a placeholder or an unproved axiom.")
        signatures = context.get("interface_signatures")
        decl = signatures[name] if signatures is not None else signature_row(row)
        declarations[name] = decl
        dependencies = set(decl["type_dependencies"]) | set(decl["definition_dependencies"])
        pending.update((dependencies & rows.keys()) - declarations.keys())
    metadata = context["metadata"]
    records.require(metadata["imported"] is not None, "The audit must fingerprint the imported environment.")
    pins = {name: digest for name, digest in context["files"].items()
            if name.rsplit("/", 1)[-1] in PIN_FILES}
    return {"declarations": dict(sorted(declarations.items())), "pins": pins,
            "environment": {key: metadata[key] for key in metadata if key != "imported"},
            "imports": metadata["imported"]}


def check_signature(packet, context):
    frozen = packet["signature"]
    targets = packet["declarations"]
    missing = sorted(set(targets) - context["rows"].keys())
    records.require(not missing, "Frozen Lean declarations are missing: " + ", ".join(missing))
    current = interface_signature(context, targets)
    changed = sorted(name for name, row in frozen["declarations"].items()
                     if current["declarations"].get(name) != row)
    records.require(not changed, "Frozen Lean types or definition bodies changed: " + ", ".join(changed))
    records.require(frozen["pins"] == current["pins"] and frozen["environment"] == current["environment"],
                    "Frozen toolchain, project pins or audit representation changed.")
    changed = sorted(module for module, digest in frozen["imports"].items()
                     if module in current["imports"] and current["imports"][module] != digest)
    records.require(not changed, "Frozen Lean imports changed: " + ", ".join(changed))
    for name in current["declarations"].keys() - frozen["declarations"].keys():
        module = current["declarations"][name]["module"]
        records.require(module in frozen["imports"] and current["imports"].get(module) == frozen["imports"][module],
                        f"{name}: a new supporting declaration is outside the earlier pinned imports.")


def check_prerequisites(run, state, identifiers, context, *, verified=None):
    remaining, checked = list(identifiers), set()
    while remaining:
        aid = remaining.pop()
        if aid in checked or (verified is not None and aid in verified):
            continue
        checked.add(aid)
        record = state["artifacts"][aid]
        value = records.artifact_json(run, state, aid)
        if record["kind"] == PROOF:
            for name, signature in value["proofs"].items():
                row = context["rows"].get(name)
                signatures = context.get("proof_signatures")
                current = (signatures.get(name) if signatures is not None else
                           signature_row(row, include_proof=True) if row and check_proved(row) else None)
                records.require(current is not None and current == signature,
                                f"Proved prerequisite is missing or changed in the current audit: {name}.")
            if value.get("refutation"):
                check_refutation(value["refutation"], context)
        candidate = artifact(run, state, value["candidate"], CANDIDATE)
        check_signature(candidate, context)
        remaining.extend(value["prerequisites"])
    if verified is not None:
        verified.update(checked)


def check_refutation(pairs, context):
    checked = {(row["interface"], row["proof"]) for row in context["statement_negations"] if row["equal"]}
    for interface, proof in pairs.items():
        records.require((interface, proof) in checked,
                        f"{proof}: the current Lean audit does not confirm the negation of {interface}.")


def prepare(run, state, args, *, checked_graph=None, context=None, verified=None):
    graph, evidence = checked_graph or graph_record(run, state, args.graph, args.graph_review)
    phases = readiness(state, args.graph, graph)
    node = next((node for node in graph["nodes"] if node["id"] == args.node), None)
    records.require(node and args.node in phases["nodes"], "Choose a mathematical node in the reviewed graph.")
    stage = phases["nodes"][args.node]["statement"]
    records.require(not stage["missing"], "Missing statement prerequisites: " + str(stage["missing"]))
    declarations = args.declaration
    records.require(len(set(declarations)) == len(declarations), "Mapped declarations must be unique.")
    binding = audit_binding(args.project, args.catalogue, args.audit)
    context = context if context is not None else actual_audit(run, state, binding)
    rows = context["rows"]
    for name in declarations:
        row = rows.get(name)
        records.require(row and not row["private"], f"Missing public Lean declaration: {name}.")
        if node["kind"] == "definition":
            valid = not row["is_proof"] and row["kind"] in {"definition", "abbreviation", "inductive", "opaque"}
        else:
            valid = check_proved(row) or (row["returns_prop"] and row["kind"] in {"definition", "abbreviation"}
                                         and restore_body_expr_repr(row) is not None)
        records.require(valid, f"{name}: expected an actual definition, proposition specification or proved theorem.")
    check_prerequisites(run, state, stage["prerequisites"], context, verified=verified)
    signature = interface_signature(context, declarations)
    summary = {"graph": args.graph, "node": args.node, "project": args.project,
               "prerequisites": stage["prerequisites"], "mapping": lean_mapping(rows, declarations)}
    if previous := getattr(args, "rebind_previous", None):
        summary["rebind_previous"] = previous
    value = {**summary, "graph_review": args.graph_review, "source_kind": node["kind"],
             "graph_sha256": state["artifacts"][args.graph]["sha256"], "input_sha256": state["input"]["sha256"],
             "audit": binding, "declarations": declarations, "signature": signature,
             "source_spans": evidence["statements"][args.node]}
    return save_record(run, state, CANDIDATE, args.session, value, summary, claims=getattr(args, "claim", ()))


def lean_packet(run, state, subject, *, dependencies=(), expanded_types=(), context=None):
    candidate = artifact(run, state, subject, CANDIDATE)
    context = context if context is not None else actual_audit(run, state, candidate["audit"])
    project = state["artifacts"][candidate["project"]]
    signatures = candidate["signature"]["declarations"]
    requested = set(dependencies)
    expanded = set(expanded_types)
    records.require(len(requested) == len(dependencies) and requested <= signatures.keys(),
                    "Request each supporting declaration once from this frozen interface's Lean dependencies.")
    records.require(len(expanded) == len(expanded_types) and expanded <= signatures.keys(),
                    "Request each expanded type once from this frozen interface's Lean declarations.")
    visible = set(candidate["declarations"]) | requested | expanded
    for name in candidate["declarations"]:
        first_level = set(signatures[name]["type_dependencies"]) | set(signatures[name]["definition_dependencies"])
        for dep in first_level & signatures.keys():
            row = context["rows"][dep]
            if not row["is_proof"] and not row["private"] and row.get("source_file") in project["files"]:
                visible.add(dep)
    sources = FrozenSources(run, state)
    declarations = {}
    external = set()
    for name in sorted(visible):
        row = context["rows"][name]
        entry = {key: row[key] for key in ("kind", "module", "type_dependencies", "is_proof")}
        entry["type_sha256"] = signatures[name]["type_sha256"]
        if row.get("source_range") and row.get("source_file") in project["files"]:
            raw, _, digest = sources.file(row["source_file"], candidate["project"])
            records.require(digest == row["source_sha256"], "Frozen Lean source differs from the audit.")
            start, end = declaration_offsets(raw, row["source_range"])
            code = lean_mask(raw[start:end].decode("utf-8"), mask_strings=False).rstrip()
            if row["is_proof"]:
                parsed = [decl for group in lean_declarations(code).values() for decl in group]
                if len(parsed) == 1 and parsed[0]["proof"]:
                    entry["lean_statement"] = parsed[0]["statement"]
            else:
                entry["lean"] = code
        rendered = row["type"]
        if (len(rendered) <= READABLE_TYPE_LIMIT or name in expanded
                or not ("lean_statement" in entry or "lean" in entry)):
            entry["type"] = rendered
        else:
            entry["expanded_type_characters"] = len(rendered)
        if not row["is_proof"]:
            entry["body_sha256"] = signatures[name]["body_sha256"]
            external.update(signatures[name]["definition_dependencies"])
            if name in requested or "lean" not in entry:
                entry["body"] = restore_body_expr_repr(row)
        declarations[name] = entry
        external.update(row["type_dependencies"])
    pending = external - declarations.keys()
    return {"interface_id": subject, "interface_sha256": state["artifacts"][subject]["sha256"],
            "targets": candidate["declarations"], "declarations": declarations,
            "uninspected_dependencies": sorted(pending),
            "inspectable_dependencies": sorted(pending & signatures.keys())}


def checked_interface_review(run, state, subject, candidate, translation_id, review_id):
    translation = artifact(run, state, translation_id, "checkpoint")
    bound = state["artifacts"][subject]
    back = state["artifacts"][translation_id]
    review = state["artifacts"].get(review_id, {})
    meta = review.get("metadata", {})
    records.require(review.get("kind") == "review" and meta.get("subject_id") == subject
                    and meta.get("subject_sha256") == bound["sha256"]
                    and meta.get("input_sha256") == candidate["input_sha256"] == state["input"]["sha256"]
                    and meta.get("evidence_hashes", {}).get(translation_id) == back["sha256"],
                    "Review must bind this exact interface and back-translation.")
    authors = {bound["producer_session_id"], state["artifacts"][candidate["project"]]["producer_session_id"]}
    translator, reviewer = back["producer_session_id"], review["producer_session_id"]
    records.require(translator not in authors and reviewer not in authors | {translator},
                    "Use independent native sessions for back-translation and semantic review.")
    natural = translation.get("translations")
    records.require(translation.get("interface_sha256") == bound["sha256"] and isinstance(natural, dict)
                    and set(natural) == set(candidate["declarations"])
                    and all(isinstance(body, str) and body.strip() for body in natural.values()),
                    "Back-translation needs natural language for every frozen declaration and the exact interface digest.")
    returned = records.artifact_json(run, state, review_id, unique_keys=True)
    judgments = returned.get("interface_review", {})
    records.require(isinstance(judgments, dict), "Missing the structured interface_review.")
    accepted = meta["verdict"] == "passed"
    for field in ("direct", "round_trip"):
        row = judgments.get(field, {})
        records.require(isinstance(row, dict) and row.get("decision") in {"consistent", "different", "unresolved"}
                        and isinstance(row.get("reason"), str) and row["reason"].strip(),
                        f"Give an independent {field} decision and reason.")
        accepted = accepted and row["decision"] == "consistent"
    if accepted:
        records.checked_review(run, state, subject, review_id)
        items = returned.get("checked_items")
        records.require(isinstance(items, list) and all(isinstance(item, str) for item in items)
                        and set(candidate["declarations"]) <= set(items),
                        "Passing interface review must list every mapped declaration in checked_items.")
    return accepted, judgments


def assess(run, state, args, *, checked_graph=None, context=None, verified=None):
    candidate = artifact(run, state, args.subject, CANDIDATE)
    graph, evidence = checked_graph or graph_record(run, state, candidate["graph"], candidate["graph_review"])
    phase = readiness(state, candidate["graph"], graph)["nodes"][candidate["node"]]["statement"]
    records.require(phase.get("candidate") == args.subject and phase["state"] != "stale",
                    "The interface or its prerequisites have been superseded.")
    prior_review = getattr(args, "reuse_unchanged_review", False)
    subject = (state["artifacts"].get(args.review, {}).get("metadata", {}).get("subject_id")
               if prior_review else args.subject)
    original = artifact(run, state, subject, CANDIDATE) if prior_review else candidate
    accepted, judgments = checked_interface_review(run, state, subject, original, args.translation, args.review)
    summary = {"graph": candidate["graph"], "node": candidate["node"], "candidate": args.subject,
               "project": candidate["project"], "status": "accepted" if accepted else "needs_review",
               "prerequisites": candidate["prerequisites"],
               "review": args.review, "translation": args.translation,
               "direct": judgments["direct"]["decision"], "round_trip": judgments["round_trip"]["decision"]}
    value = {**summary, "judgments": judgments}
    if prior_review:
        records.require(accepted and subject != args.subject and phase["state"] == "awaiting_review"
                        and candidate["node"] == original["node"]
                        and candidate["input_sha256"] == original["input_sha256"],
                        "Use a complete passing review of an earlier candidate for this node and frozen intake.")
        old_graph = graph_record(run, state, original["graph"], original["graph_review"])
        scope = matching_statement_scope(run, state, candidate, original, (graph, evidence), old_graph)
        authors = {state["artifacts"][aid]["producer_session_id"] for aid in (args.subject, candidate["project"])}
        records.require(not authors & {state["artifacts"][aid]["producer_session_id"]
                                       for aid in (args.translation, args.review)},
                        "The current author cannot be the original reviewer or back-translator.")
        context = context if context is not None else actual_audit(run, state, candidate["audit"])
        check_signature(original, context)
        check_signature(candidate, context)
        check_prerequisites(run, state, candidate["prerequisites"], context, verified=verified)
        summary["review_subject"] = subject
        value.update(review_subject=subject, statement_scope_sha256=fingerprint(scope))
    return save_record(run, state, DECISION, args.session, value, summary, claims=getattr(args, "claim", ()))


def mathematical_source_scope(run, state, graph, evidence, node, dimension="statement"):
    """Bind a statement or proof and the mathematical premises it references."""
    dimensions = source_dimensions(run, state, graph, evidence)
    vertices = source_vertices(dimensions)
    pending, scope = [(node, dimension)], {}
    while pending:
        vertex = pending.pop()
        nid, role = vertex
        key = f"{role}:{nid}"
        if key in scope:
            continue
        dependencies = sorted(vertices[vertex])
        scope[key] = {
            "content": dimensions["nodes"][nid][role],
            "spans": (evidence["statements"][nid] if role == "statement"
                      else evidence["proofs"].get(nid, {}).get("spans", [])),
            "definition_number": dimensions["definition_numbers"].get(nid) if role == "statement" else None,
            "dependencies": dependencies,
        }
        pending.extend(dependencies)
    return scope


def matching_statement_scope(run, state, candidate, original, checked, previous):
    node = candidate["node"]
    scope = mathematical_source_scope(run, state, *checked, node)
    records.require(scope == mathematical_source_scope(run, state, *previous, node)
                    and candidate["source_spans"] == original["source_spans"],
                    "The statement source, checked clauses or a statement dependency changed.")
    records.require(original["declarations"] == candidate["declarations"],
                    "The mapped Lean interfaces changed.")
    return scope


def rebind_assessment(run, state, args, *, previous_graph=None, checked_graph=None, context=None,
                      earlier_status=None):
    """Carry an actual independent interface decision across a same-source graph revision."""
    candidate = artifact(run, state, args.subject, CANDIDATE)
    previous = artifact(run, state, args.previous, DECISION)
    original = artifact(run, state, previous["candidate"], CANDIDATE)
    node = candidate["node"]
    records.require(previous["status"] == "accepted" and original["node"] == node
                    and (original["graph"] != candidate["graph"] or
                         (earlier_status is not None and original["project"] != candidate["project"]))
                    and original["input_sha256"] == candidate["input_sha256"] == state["input"]["sha256"],
                    "Use an accepted interface for the same node and frozen intake on an earlier graph or project.")
    old_graph, old_evidence = previous_graph or graph_record(run, state, original["graph"], original["graph_review"])
    graph, evidence = checked_graph or graph_record(run, state, candidate["graph"], candidate["graph_review"])
    earlier = earlier_status or readiness(state, original["graph"], old_graph)["nodes"][node]["statement"]
    current = readiness(state, candidate["graph"], graph)["nodes"][node]["statement"]
    records.require(earlier["state"] == "accepted" and earlier.get("assessment") == args.previous
                    and current.get("candidate") == args.subject and current["state"] == "awaiting_review",
                    "Use the current accepted prior interface and a current candidate awaiting review.")
    scope = matching_statement_scope(run, state, candidate, original, (graph, evidence), (old_graph, old_evidence))
    context = context if context is not None else actual_audit(run, state, candidate["audit"])
    check_signature(original, context)
    check_signature(candidate, context)
    basis = artifact(run, state, previous.get("review_basis", args.previous), DECISION)
    records.checked_review(run, state, basis.get("review_subject", basis["candidate"]), basis["review"])
    authors = {state["artifacts"][aid]["producer_session_id"] for aid in (args.subject, candidate["project"])}
    records.require(not authors & {state["artifacts"][basis[key]]["producer_session_id"]
                                   for key in ("review", "translation")},
                    "The current author cannot be the original reviewer or back-translator.")
    summary = {key: previous[key] for key in ("review", "translation", "status", "direct", "round_trip")}
    summary.update(graph=candidate["graph"], node=node, project=candidate["project"],
                   candidate=args.subject, prerequisites=candidate["prerequisites"],
                   previous_assessment=args.previous)
    if "review_subject" in basis:
        summary["review_subject"] = basis["review_subject"]
    value = {**summary, "judgments": basis["judgments"], "statement_scope_sha256": fingerprint(scope),
             "review_basis": previous.get("review_basis", args.previous)}
    return save_record(run, state, DECISION, args.session, value, summary, claims=getattr(args, "claim", ()))


def rebind_ready_interfaces(run, state, args):
    """Refresh eligible interfaces with one validated catalogue in dependency order."""
    from verification_workflow import Workflow, job_id, selection

    previous = graph_record(run, state, args.previous_graph, args.previous_review)
    checked = graph_record(run, state, args.graph, args.graph_review)
    same_graph = args.previous_graph == args.graph
    records.require(not same_graph or args.previous_review == args.graph_review,
                    "Use the same independent graph review for a source-identical project revision.")
    chosen = selection(state)
    if chosen:
        records.require(chosen["graph"] == args.graph and Workflow(run, state).graph_review == args.graph_review,
                        "Select this independently reviewed current graph before rebinding interfaces.")
    prior = readiness(state, args.previous_graph, previous[0])["nodes"]
    if same_graph:
        for node, saved in phase_records(state, args.graph).items():
            candidate = state["artifacts"][saved[CANDIDATE]]["metadata"]
            decision_id = saved.get(DECISION) or candidate.get("rebind_previous")
            decision = state["artifacts"].get(decision_id, {}).get("metadata", {})
            if decision.get("status") == "accepted":
                prior[node]["statement"] = {"state": "accepted", "assessment": decision_id,
                                            "candidate": decision["candidate"]}
    binding = audit_binding(args.project, args.catalogue, args.audit)
    context = actual_audit(run, state, binding)
    vertices = graph_vertices(checked[0])
    order = TopologicalSorter({key: sorted(deps) for key, deps in sorted(vertices.items())}).static_order()
    results, verified = {}, set()

    def current_claim(stage, node, *, redo=False):
        if chosen is None:
            return []
        flow = Workflow(run, state)
        key = job_id(stage, node)
        claim = flow.claim(SimpleNamespace(job=key, version=flow.jobs[key]["version"],
                                           session=args.session, redo=redo, lease_seconds=900))
        return [claim["claim"]["id"]]

    for node, role in order:
        earlier = prior.get(node, {}).get("statement", {})
        if role != "statement" or earlier.get("state") != "accepted":
            continue
        stage = readiness(state, args.graph, checked[0])["nodes"][node]["statement"]
        if stage["state"] == "accepted" and (not same_graph or stage["project"] == args.project):
            results[node] = {"status": "already_accepted", "assessment": stage["assessment"]}
            continue
        try:
            records.require(not stage["missing"], f"Current statement prerequisites are pending: {stage['missing']}.")
            original = artifact(run, state, earlier["candidate"], CANDIDATE)
            records.require(original["graph_review"] == args.previous_review,
                            "Prior interface was frozen against a different graph review.")
            old_scope = mathematical_source_scope(run, state, *previous, node)
            records.require(old_scope == mathematical_source_scope(run, state, *checked, node),
                            "The statement source, checked clauses or a statement dependency changed.")
            check_signature(original, context)
            if stage["state"] in {"ready", "stale", "accepted"}:
                candidate = prepare(run, state, SimpleNamespace(
                    graph=args.graph, graph_review=args.graph_review, node=node, declaration=original["declarations"],
                    project=args.project, catalogue=args.catalogue, audit=args.audit, session=args.session,
                    rebind_previous=earlier["assessment"] if same_graph else None,
                    claim=current_claim("statement", node, redo=stage["state"] == "accepted")),
                    checked_graph=checked, context=context, verified=verified)
                subject = candidate["id"]
            else:
                subject = stage["candidate"]
                candidate = artifact(run, state, subject, CANDIDATE)
                records.require(stage["state"] == "awaiting_review" and candidate["audit"] == binding
                                and candidate["graph_review"] == args.graph_review,
                                "The current candidate requires a separate review or a different Lean catalogue.")
            decision = rebind_assessment(run, state, SimpleNamespace(
                subject=subject, previous=earlier["assessment"], session=args.session,
                claim=current_claim("statement-review", node)),
                previous_graph=previous, checked_graph=checked, context=context,
                earlier_status=earlier if same_graph else None)
            results[node] = {"status": "rebound", "assessment": decision["id"]}
        except ValueError as error:
            results[node] = {"status": "pending", "reason": str(error)}
    return {"graph": args.graph, "previous_graph": args.previous_graph, "nodes": results}


def proof_check(run, state, args, *, checked_graph=None, context=None, verified=None):
    approval = artifact(run, state, args.subject, DECISION)
    candidate = artifact(run, state, approval["candidate"], CANDIDATE)
    graph, _ = checked_graph or graph_record(run, state, candidate["graph"], candidate["graph_review"])
    stages = readiness(state, candidate["graph"], graph)["nodes"]
    node = stages[candidate["node"]]
    stage = node.get("proof")
    records.require(stage is not None, "Definitions go directly to Step 5 after interface acceptance.")
    records.require(node["statement"]["state"] == "accepted"
                    and node["statement"]["assessment"] == args.subject,
                    "The current frozen interface needs both independent semantic checks.")
    records.require(not stage["missing"], "Missing proof prerequisites: " + str(stage["missing"]))
    binding = audit_binding(args.project, args.catalogue, args.audit)
    context = context if context is not None else actual_audit(run, state, binding)
    check_signature(candidate, context)
    check_prerequisites(run, state, stage["prerequisites"], context, verified=verified)
    summary = {"graph": candidate["graph"], "node": candidate["node"], "candidate": approval["candidate"],
               "project": args.project, "prerequisites": stage["prerequisites"]}
    value = {**summary, "approval": args.subject, "audit": binding}
    refutations = getattr(args, "refutation", [])
    if args.stage == "take":
        records.require(not args.take and not args.proof and not refutations,
                        "Pass --take, --proof or --refutation only when completing a proof task.")
        if args.branch:
            from verification_proof import check_branch_assignment
            check_branch_assignment(run, state, args.branch, candidate["graph"],
                                    candidate["graph_review"], {candidate["node"]}, stages)
            value["branch"] = args.branch
        return save_record(run, state, TAKE, args.session, value, summary, claims=getattr(args, "claim", ()))
    records.require(not args.branch, "Set --branch at take; the complete receipt inherits it.")
    handoff = artifact(run, state, args.take, TAKE)
    records.require(handoff["approval"] == args.subject and handoff["prerequisites"] == stage["prerequisites"],
                    "Start from a take receipt matching the current interface and prerequisites.")
    from verification_manuscript import enabled as manuscript_policy
    records.require(not refutations or (manuscript_policy(state) and not args.proof),
                    "A refutation requires the current Verifier policy and a separate receipt from a proof.")
    proofs = refutations or args.proof
    targets = candidate["declarations"]
    records.require(len(proofs) == len(set(proofs)) == len(targets),
                    "Pass one actual --proof for each interface declaration, in the frozen order.")
    comparisons = {(row["interface"], row["proof"]) for row in context["statement_comparisons"]
                   if row["equal"] is True}
    pairs = dict(zip(targets, proofs))
    if refutations:
        check_refutation(pairs, context)
        value["refutation"] = pairs
        summary["refutation"] = True
    for name, proof in pairs.items():
        row = context["rows"].get(proof)
        records.require(row and check_proved(row), f"{proof}: no usable audited Lean proof.")
        records.require(refutations or name == proof or (name, proof) in comparisons,
                        f"{proof}: Lean did not confirm its actual target matches frozen {name}.")
    value.update(take=args.take, proofs={name: signature_row(context["rows"][name], include_proof=True)
                                        for name in proofs})
    if handoff.get("branch"):
        value["branch"] = handoff["branch"]
    return save_record(run, state, PROOF, args.session, value,
                       summary | {"mapping": lean_mapping(context["rows"], proofs)}, claims=getattr(args, "claim", ()))


def final_interface_evidence(run, state, report, *, context=None):
    """Require that final report mappings and the current environment still match Step 3/4."""
    graph_id = report.get("source_graph_artifact")
    if not isinstance(graph_id, str):
        return ["Missing source_graph_artifact for the checked interfaces."], []
    try:
        graph = records.artifact_json(run, state, graph_id, unique_keys=True)
        stages = readiness(state, graph_id, graph)["nodes"]
        if context is None:
            context = actual_audit(run, state, report)
        else:
            check_audit_rules(state, context)
        originals = {node["id"]: node for node in graph["nodes"]}
        statements = graph["source_registry"]["statements"]
        current_statements = report["source_registry"]["statements"]
    except (ValueError, KeyError, OSError, TypeError) as error:
        return [f"Cannot check the frozen interfaces in the final project: {error}"], []
    blockers, verified = [], []
    from verification_manuscript import enabled as manuscript_policy
    if (manuscript_policy(state)
            and graph["source_registry"].get("main_results", {}) != report["source_registry"].get("main_results", {})):
        blockers.append("The main result registry changed. Return to Step 2.")
    verified_prerequisites = set()
    for node in report["nodes"]:
        if node.get("kind") in NON_PROOF:
            continue
        nid = node["id"]
        try:
            original = originals[nid]
            for key in ("kind", "source_artifact", "source_sha256", "source_excerpt_sha256"):
                records.require(original.get(key) == node.get(key), "The source binding differs from the reviewed graph.")
            if manuscript_policy(state):
                records.require(bool(original.get("is_main")) == bool(node.get("is_main")),
                                "The main result designation changed. Return to Step 2.")
            for key in ("statement_dependencies", "proof_dependencies"):
                records.require(set(original[key]) == set(node[key]), "Typed dependencies changed. Return to Step 2.")
            records.require(statements[nid] == current_statements.get(nid), "The frozen statement spans changed.")
            phase = stages[nid]
            statement = phase["statement"]
            records.require(statement["state"] == "accepted", "Missing independent main-statement acceptance.")
            candidate = artifact(run, state, statement["candidate"], CANDIDATE)
            expected = set(candidate["declarations"])
            checked_id = statement["assessment"]
            if "proof" in phase:
                proof = phase["proof"]
                records.require(proof["state"] in {"complete", "refuted"}, "Missing verified Step 4 handoff or completion.")
                checked_id = proof["receipt"]
                receipt = artifact(run, state, checked_id, PROOF)
                expected = set(receipt["proofs"])
                if manuscript_policy(state):
                    records.require(node.get("refutation_interfaces") == receipt.get("refutation")
                                    and (node.get("formal_status") == "refuted") == bool(receipt.get("refutation")),
                                    "The report's proof disposition differs from its checked interface receipt.")
            records.require(expected == set(node.get("lean_declarations", [])),
                            "Report declarations differ from the checked interface or proof.")
            check_prerequisites(run, state, [checked_id], context, verified=verified_prerequisites)
            verified.append(nid)
        except (ValueError, KeyError, OSError, TypeError) as error:
            blockers.append(f"{nid}: {error}")
    return blockers, verified


def workbench_rebindings(run, state, graph_id, graph, report, stages, *, audit_reader=None):
    """Recheck immutable receipts against the selected draft catalogue."""
    project = report.get("project_artifact")
    if not project or report.get("source_graph_artifact") != graph_id:
        return {}
    old = {node["id"]: node for node in graph["nodes"]}
    registry = graph["source_registry"]
    current_registry = report.get("source_registry")
    if not isinstance(current_registry, dict) or not isinstance(current_registry.get("statements"), dict):
        return {}
    context = None
    result = {}
    verified_prerequisites = set()

    def original_proof(registry, node):
        proof = registry.get("proofs", {}).get(node, {})
        return {**proof, "steps": {
            key: {field: value for field, value in step.items() if field != "lean"}
            for key, step in proof.get("steps", {}).items()}}

    for node in report["nodes"]:
        nid = node["id"]
        stage = stages.get(nid, {})
        main, proof = stage.get("statement", {}), stage.get("proof", {})
        if (main.get("state") not in {"accepted", "needs_review", "awaiting_review"} or
                (main.get("project") == project and proof.get("project") in (None, project))):
            continue
        original = old.get(nid, {})
        if (any(original.get(key) != node.get(key) for key in
                ("kind", "source_artifact", "source_sha256", "source_excerpt_sha256")) or
                set(original.get("statement_dependencies", [])) != set(node.get("statement_dependencies", [])) or
                registry["statements"].get(nid) != current_registry["statements"].get(nid)):
            continue
        if context is None:
            try:
                context = (audit_reader or actual_audit)(run, state, report)
            except (OSError, ValueError, KeyError, TypeError):
                return {}
        try:
            candidate = artifact(run, state, main["candidate"], CANDIDATE)
            if main.get("assessment"):
                check_prerequisites(run, state, [main["assessment"]], context, verified=verified_prerequisites)
            else:
                check_signature(candidate, context)
                check_prerequisites(run, state, candidate["prerequisites"], context, verified=verified_prerequisites)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        declared = set(node.get("lean_declarations", []))
        proof_mapping = None
        if (proof.get("state") in {"complete", "refuted"} and
                set(original.get("proof_dependencies", [])) == set(node.get("proof_dependencies", [])) and
                original_proof(registry, nid) == original_proof(current_registry, nid)):
            try:
                receipt = artifact(run, state, proof["receipt"], PROOF)
                names = list(receipt["proofs"])
                if not declared or set(names) <= declared:
                    check_prerequisites(run, state, [proof["receipt"]], context, verified=verified_prerequisites)
                    proof_mapping = lean_mapping(context["rows"], names)
            except (OSError, ValueError, KeyError, TypeError):
                pass
        names = candidate["declarations"]
        if not declared or set(names) <= declared or proof_mapping:
            result[nid] = (lean_mapping(context["rows"], names), proof_mapping)
    return result


def workbench_interfaces(state, graph_id, graph, project_id=None, *, verified=(), draft=None, audit_reader=None):
    """Read the small, machine-written evidence index for the selected frozen graph."""
    phases = phase_records(state, graph_id)
    if not phases:
        return {}
    verified = set(verified)
    stages = readiness(state, graph_id, graph)["nodes"]
    rebound = (workbench_rebindings(draft[0], state, graph_id, graph, draft[1], stages, audit_reader=audit_reader)
               if draft else {})
    result = {}
    for node, stage in stages.items():
        main = stage["statement"]
        candidate = main.get("candidate")
        if not candidate:
            continue
        metadata = state["artifacts"][candidate]["metadata"]
        proof = stage.get("proof", {})
        decision = state["artifacts"].get(main.get("assessment"), {})
        proof_receipt = state["artifacts"].get(proof.get("receipt"), {})
        statement_mapping, proof_mapping = rebound.get(node, (None, None))
        project_matches = (not project_id or project_id in {main.get("project"), proof.get("project")}
                           or node in verified or statement_mapping is not None)
        proof_matches = (not project_id or proof.get("project") == project_id or node in verified
                         or proof_mapping is not None)
        binding = decision.get("metadata", {}) if main["state"] != "stale" and project_matches else {}
        row = {"statement": main["state"] if project_matches else "stale",
               "proof": proof.get("state") if proof_matches else None,
               "direct": binding.get("direct"), "round_trip": binding.get("round_trip")}
        if binding:
            if binding.get("previous_assessment"):
                row["previous_assessment"] = binding["previous_assessment"]
            for field in ("translation", "review"):
                item = state["artifacts"][binding[field]]
                row[field + "_path"] = item["path"] + "/" + next(iter(item["files"]))
        if project_matches:
            row["mapping"] = ((proof_mapping or proof_receipt.get("metadata", {}).get("mapping"))
                              if proof_matches else None) or statement_mapping or metadata["mapping"]
        result[node] = row
    return result


def add_cli(sub):
    from verification_workflow import add_claim_option

    for name, help_text in (
        ("interface-ready", "List translation and proof jobs from a reviewed frozen graph"),
        ("interface-prepare", "Freeze actual Lean interface and source evidence for independent review"),
        ("interface-backtranslate", "Print Lean-only evidence for an independent natural-language restatement"),
        ("interface-accept", "Record the direct and back-translation reviews for a frozen interface"),
        ("interface-rebind", "Reuse an identical independently reviewed interface on a revised source graph"),
        ("interface-rebind-ready", "Refresh unchanged interfaces in graph order with one checked Lean audit"),
        ("interface-check", "Check a frozen interface at proof handoff or completion"),
    ):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("run")
        if name in {"interface-ready", "interface-prepare", "interface-rebind-ready"}:
            parser.add_argument("--graph", required=True)
            parser.add_argument("--graph-review", required=True)
        else:
            parser.add_argument("--subject", required=True)
        if name in {"interface-prepare", "interface-check", "interface-rebind-ready"}:
            for option in ("project", "catalogue", "audit"):
                parser.add_argument("--" + option, required=True)
        if name in {"interface-prepare", "interface-check", "interface-accept", "interface-rebind"}:
            parser.add_argument("--session")
            add_claim_option(parser)
        if name == "interface-prepare":
            parser.add_argument("--node", required=True)
            parser.add_argument("--declaration", action="append", required=True)
        if name == "interface-backtranslate":
            parser.add_argument("--dependency", action="append", default=[],
                                help="Include a selected frozen dependency with its compiled body when available")
            parser.add_argument("--expanded-type", action="append", default=[],
                                help="Print the full compiled type of a selected frozen declaration")
        if name == "interface-accept":
            parser.add_argument("--translation", required=True)
            parser.add_argument("--review", required=True)
            parser.add_argument("--reuse-unchanged-review", action="store_true",
                                help="Carry a passing review of a superseded candidate over exact unchanged evidence")
        if name == "interface-rebind":
            parser.add_argument("--previous", required=True, help="Current accepted interface assessment on the prior graph")
        if name == "interface-rebind-ready":
            parser.add_argument("--previous-graph", required=True)
            parser.add_argument("--previous-review", required=True)
            parser.add_argument("--session")
        if name == "interface-check":
            parser.add_argument("--stage", required=True, choices=("take", "complete"))
            parser.add_argument("--take")
            parser.add_argument("--proof", action="append", default=[])
            parser.add_argument("--refutation", action="append", default=[],
                                help="Audited proofs of the negated interfaces, in frozen declaration order.")
            parser.add_argument("--branch", help="Proof branch baseline, assigned only at take")


def run_cli(args):
    if args.action in {"interface-ready", "interface-backtranslate"}:
        run, state = records.state_of(args.run)
        if args.action == "interface-backtranslate":
            return lean_packet(run, state, args.subject, dependencies=args.dependency, expanded_types=args.expanded_type)
        graph, _ = graph_record(run, state, args.graph, args.graph_review)
        return {"graph": args.graph, "graph_review": args.graph_review,
                "graph_sha256": state["artifacts"][args.graph]["sha256"],
                **readiness(state, args.graph, graph)}
    with records.locked(args.run):
        run, state = records.state_of(args.run)
        function = {"interface-prepare": prepare, "interface-accept": assess,
                    "interface-rebind": rebind_assessment, "interface-rebind-ready": rebind_ready_interfaces,
                    "interface-check": proof_check}[args.action]
        return function(run, state, args)
