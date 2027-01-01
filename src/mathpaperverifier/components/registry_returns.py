"""Dispatch source repairs by owner. Patches are proposals, never review verdicts."""
from collections import defaultdict
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from ..runtime.usage import observed_usage
from .worker_tools import stage_tool, work_command
from ..core.contracts import Context, ContractError, Result, digest, digest_without, load_json, require, write_json
from ..core.policy import data, payload_path, unique
from ..core.schemas import SCHEMAS, TEXT, arr, obj, validate
from ..runtime.process import run_independent

FORMAT = "mpv-local-registry-edit/1"
NESTED = {"proof_steps", "clauses", "required_checks"}
EDITABLE = {"statement_dependencies", "proof_dependencies", "context_dependencies", "pdf_location", "proof_pdf_location",
            "source", "proof_source", "sources"}
FIELDS = EDITABLE | NESTED | {"premises", "references", "exclude_around_statement",
                             "add_reference", "citation_role", "extend_risk"}


def resolution_index(pending, inventory, applied):
    """Expose exact transactions, their choices and related issues without making mathematical choices."""
    from .registry_edits import premise_edit_diagnostics, repair_sites
    from ..core.registry_disputes import lane
    findings = [r["finding"] for r in pending]
    by_kind = defaultdict(list)
    for finding in findings:
        by_kind[lane(finding)].append(finding["id"])
    adopted = {r["finding"] for r in applied}
    bundles = [f["id"] for f in findings if f["id"] not in adopted and f.get("registry_edits")
               and f.get("source") and f.get("kind") == "inventory"]
    conflicts = {}
    same_use = defaultdict(list)
    for row in pending:
        finding = row["finding"]
        for group in row.get("conflicts", []):
            conflicts[digest(group)] = group
        if finding.get("step"):
            same_use[finding["node"], finding["step"]].append(finding["id"])
    return {"lanes":dict(by_kind), "available_bundles": bundles, "alternatives": list(conflicts.values()),
            "shared_edit_sites": repair_sites(pending),
            "origins_to_decide": [{k: v for k, v in d.items() if k not in {"reason", "submitted_origin"}}
                                  for d in premise_edit_diagnostics(inventory, findings)],
            "same_inference": [{"node": nid, "step": step, "findings": ids}
                               for (nid, step), ids in same_use.items() if len(ids) > 1]}


def cross_context(inventory, owners):
    """Locate potential return paths for the repair author. No edge is inferred."""
    nodes = unique(inventory["nodes"])
    for dependent in sorted(owners):
        item = nodes[dependent]
        fields = ("statement_dependencies","proof_dependencies","context_dependencies")
        for origin in sorted(set().union(*(set(item.get(k,[])) for k in fields)) & set(owners)):
            for location in nodes[origin].get("sources",[]):
                if location.get("role") != "context":
                    continue
                src,statement = location["span"],item["source"]
                if (src["file"] == statement["file"]
                        and statement["start_line"] <= src["start_line"] <= src["end_line"] <= statement["end_line"]):
                    yield {"origin":origin,"consuming_node":dependent,"context":src,
                           "existing_edges":[k for k in fields if origin in item.get(k,[])],
                           "local_checks":[g["id"] for g in item["required_checks"]
                                           if origin in g["allowed_dependencies"]]}


def groups(packet, inventory, width):
    """Never split the review of one node, one conflict or one shared source passage."""
    nodes = unique(inventory["nodes"])
    owners = {r["finding"]["id"]: r["finding"]["node"] for r in packet["pending"]}
    if not owners or width < 1 or len(owners) != len(packet["pending"]) or not set(owners.values()) <= nodes.keys():
        return []
    clusters = {owner: {owner} for owner in owners.values()}
    related = {}
    by_node = defaultdict(list)
    for row in packet["pending"]:
        finding = row["finding"]
        owner = finding["node"]
        by_node[owner].append(row)
        peers = [owners[key] for conflict in row.get("conflicts", [])
                 for key in conflict["findings"] if key in owners]
        source = finding.get("source")
        if source:
            peers.append(related.setdefault(digest(source), owner))
        for other in peers:
            merged = clusters[owner] | clusters[other]
            for name in merged:
                clusters[name] = merged
    for connection in cross_context(inventory,clusters):
        merged = clusters[connection["origin"]] | clusters[connection["consuming_node"]]
        for name in merged:
            clusters[name] = merged
    blocks = sorted({tuple(sorted(b)) for b in clusters.values()})
    def cost(block):
        return sum(len(by_node[n]) for n in block)
    # Small repairs should normally stay with one author.
    buckets = [[] for _ in range(min(width, len(blocks), (len(owners) + 2) // 3))]
    for block in sorted(blocks, key=cost, reverse=True):
        min(buckets, key=cost).extend(block)
    return [sorted(bucket) for bucket in sorted(buckets, key=cost, reverse=True) if bucket]


def assignment(packet, inventory, owners, *, scope_checks=(), view=None):
    from .source_exclusions import options
    pending = [r for r in packet["pending"] if r["finding"]["node"] in owners]
    ids = [r["finding"]["id"] for r in pending]
    owned = [n for n in inventory["nodes"] if n["id"] in owners]
    affected = {(r["finding"]["node"],r["finding"]["step"]) for r in pending if r["finding"].get("step")}
    origins = {e["premise"]["id"] for r in pending for e in r["finding"].get("registry_edits") or []
               if e["operation"] == "register_premise"}
    local = {}
    for n in owned:
        steps = n["proof_steps"]
        relevant = [step for step in steps if (n["id"],step["id"]) in affected]
        origins.update(pid for step in relevant for pid in step["premises"])
        local[n["id"]] = {"label": n["label"], "section": n["section"], "step_order": [s["id"] for s in steps],
                          "consuming_steps": relevant, "statement_dependencies": n["statement_dependencies"],
                          "proof_dependencies": n["proof_dependencies"], "context_dependencies":n["context_dependencies"],
                          **packet["local_records"].get(n["id"], {})}
    out = {"base_sha256": packet["base_sha256"], "review_attempt": packet["review_attempt"],
           "review_manifest": packet["review_manifest"], "whole_scope_open": packet["whole_scope_open"],
           "owners": owners, "pending": pending, "local": local, "scope_checks": list(scope_checks),
           "already_applied": [r for r in packet["applied_operations_on_open_findings"] if r["finding"] in ids],
           "premises": [p for p in inventory["premises"] if p["node"] in owners and p["id"] in origins],
           "references": {str(i): r for i, r in enumerate(inventory.get("references", []), 1) if r["node"] in owners}}
    if choices := options(inventory, pending, view):
        out["exclusions"] = choices
    from .repair_links import background_options
    if sites := background_options(inventory,view,[r["finding"] for r in pending]):
        out["shared_attributions"] = sites
    if links := list(cross_context(inventory,owners)):
        out["cross_context"] = links
    out["resolutions"] = resolution_index(pending, inventory, out["already_applied"])
    return {**out, "assignment_sha256": digest(out)}


def schema(job):
    keys = [r["finding"]["id"] for r in job["pending"]]
    fields = FIELDS if job.get("exclusions") else FIELDS - {"exclude_around_statement"}
    form = obj({"schema": {"const": FORMAT}, "assignment_sha256": {"const": job["assignment_sha256"]},
                    "decisions": arr(obj({"finding": {"enum": keys}, "reason": TEXT})),
                    "introductions": arr(obj({"finding": {"enum": keys}, "premise": TEXT,
                                               "step": {"type": ["string", "null"]}})),
                    "scope_note": TEXT if job["scope_checks"] else {"const": None},
                    "updates": arr(obj({"node": {"enum": job["owners"]}, "field": {"enum": sorted(fields)},
                                        "key": {"type": ["string", "null"]}, "value": {}}))})
    options = job["resolutions"]["available_bundles"]
    form["properties"]["apply_findings"] = ({**arr({"enum": options}), "uniqueItems": True}
                                              if options else {"const": []})
    return form


def request(work, spec, job):
    from .repair_author import USAGE, index_rows
    # The full-inventory preflight cannot validate a scoped patch. The
    # controller applies it to the complete join before independent review.
    spec.pop("source_preflight", None)
    keys = [r["finding"]["id"] for r in job["pending"]]
    stage_tool(work, "source", "patch")
    write_json(work / "repair-map.json", index_rows(job))
    write_json(work / "source-repairs.json", job)
    write_json(work / "patch-template.json", {"schema": FORMAT, "assignment_sha256": job["assignment_sha256"],
               "decisions": [{"finding": k, "reason": ""} for k in keys],
               "scope_note": "" if job["scope_checks"] else None, "updates": [], "introductions": [],
               "apply_findings": []})
    spec.update(previous_attempts=[], local_repairs="source-repairs.json", patch_template="patch-template.json",
                patch_helper=USAGE, repair_index="repair-map.json",
                patch_preflight=work_command(work, "preflight-source-repair"),
                instructions=(
                    "Use only this fresh manuscript, the current run's candidates and public sources. "
                    "Do not use paper-specific work from earlier runs or conversations. Read source-repairs.json "
                    "and the indicated original passages via source-index.json. Reconcile every listed concern. "
                    "Other authors edit disjoint owners on the same base. The complete candidate in inventory_rework_basis "
                    "is available for all dependencies and cross-checks. Preserve any applied edits unless they conflict. "
                    "Use patch-template.json. Give one reason per finding. Submit only updates for your owners. "
                    "Group by resolutions.lanes. For citation address the exact attribution or use, preserve "
                    "the separate source objection for independent citation review. Never fix the cited paper. "
                    "For inference check existing Lean links before adding goals. A formula alone is not a proof. "
                    "Each update has node, field, key, value. Use null key for a single node field and its full new value. "
                    "For proof_steps, required_checks, clauses or premises use a record ID as key and supply the entire "
                    "replacement or new record. For an existing reference use its original 1-based string index. "
                    "If a corrected span now includes a new TeX cross-reference, use Patch.reference for each "
                    "occurrence. Preflight lists all missing IDs and exact lines. Keep other owners intact. "
                    "Use Patch.relate for context_dependencies as well as statement and proof dependencies. "
                    "Inspect cross_context when present. A context passage can refer back to a consumer. Check the "
                    "actual introduction and use on both sides, especially allowed_dependencies on the named local "
                    "checks. Repair both owners together. No cyclic path or silent removal of a necessary edge is valid. "
                    "Patch.citation_role can correct one assigned citation role at an objected use or step. "
                    "At a challenged background use you may also clear the step binding to credit the whole "
                    "item. Keep background, pass step=None plus reason and direction only. Retain its local check. "
                    "Read the source, state the reason, and preserve a proof_step Lean obligation when attributing "
                    "a previously operative citation. All role changes require renewed independent review. Preserve IDs. "
                    "Where the cited input is only a separately registered definition or construction inside the "
                    "printed statement, set label_owner to the printed parent ID and resolved_node to the part ID. "
                    "Keep the exact TeX command and target. The part must be its parent's statement dependency, "
                    "and an explicit input to the consumer. Preserve any independent use of the full result. "
                    "For a proof invoking a fact via a numbered earlier section, retain the section label as "
                    "target, role proof, resolved_node the actual fact within it, no label_owner or local fields. "
                    "Register the proof dependency and consuming earlier_result or definition premise at that site. "
                    "For proof uses bind the part in a premise of the exact consuming step. "
                    "A premise's step identifies its introduction. Use null for a fact independently available, or the ID "
                    "of an earlier introducing step. Bind its use in proof_steps[].premises. Keep source spans exact. "
                    "Use Patch.classify to change just the named clause roles and synchronize the two edge lists. "
                    "Keep actual proof inputs and check permissions separate. "
                    "For a mapped step adding a premise, use explicit patch edits and Patch.bind with its exact goals "
                    "and purpose. Keep the other input_uses. Do not apply a bundle lacking the new mapping. "
                    "For a corrected register_premise, add {finding,premise,step} to introductions with both IDs "
                    "and the correct origin. Check all origins_to_decide in resolutions, including multiple facts at one use. "
                    "An introduction alone inserts only its exact proposed premise. To accept a complete reviewed edit bundle, "
                    "list its finding ID in apply_findings. The program applies all its operations together using your corrected "
                    "origins. Select at most one proposal per conflict. Explain the other observations individually, "
                    "including how any shared use is resolved. Use updates for custom edits. Preserve existing clause links "
                    "and already repaired records. For nonempty scope_checks, examine the coverage objections "
                    "against the full manuscript and explain in scope_note what the proposed edits must cover. "
                    "For changes outside this contract, return needs_revision with the necessary scope. "
                    "Use exact source spans or numbered pointers with file, lines and optional unique quote. "
                    "Before submitting, append the filename to patch_preflight. Fix diagnostics about your changes. "
                    "Use explicit edits when an apply_findings bundle cannot be validated. Do not edit unrelated "
                    "owners to satisfy a diagnostic. The controller validates the assembled candidate. The full graph including item coverage "
                    "will be independently reviewed again."))
    if job.get("shared_attributions"):
        spec["instructions"] += (
            " Inspect shared_attributions for printed background citations inside a disputed proof. "
            "When broadening the primary proof, assess each occurrence. Only for a genuine attribution "
            "call p.background(finding_number, occurrence, original_use, reason, direction=...) once for "
            "the new owner. This creates a distinct citation use for independent review. Preserve all "
            "operative uses and escalate uncertain readings or a new external result.")
    if job.get("resolutions", {}).get("shared_edit_sites"):
        spec["instructions"] += (" Read each resolutions.shared_edit_sites group together. Apply a common "
                                 "correction once, retaining separate decisions and reasons for every finding.")
    if job.get("exclusions"):
        spec["instructions"] += (
            " For an objection concerning an overlapping exclusion, inspect exclusions in source-repairs.json. "
            "Only if the registered statement should be carved from that exclusion, call "
            "p.carve(finding_number, original_1_based_string_key, [specific reason for each remaining part in order]). "
            "The program retains the rest of the exact text. Don't move that statement or carve the same exclusion twice. "
            "Any broader change requires a full scope revision.")
    from . import repair_reading
    if book := repair_reading.compact(job):
        write_json(work / repair_reading.FILE,book)
        spec["repair_reading"] = {"file":repair_reading.FILE,"sha256":digest(book)}
        spec["instructions"] = spec["instructions"].replace("Read source-repairs.json",
            "Read repair-reading.json (exact assignment, same_record N means record N starting at 1)")
        spec["instructions"] += (" source-repairs.json holds the expanded copy. "
                                 "Consult it only for targeted lookups, ambiguity or programmatic access.")
    return schema(job)


def combine(base, results, view, *, corrections=None):
    """Merge, retaining all original order and all untouched records."""
    authors = set()
    patches = []
    for job, result in results:
        result.validate()
        require(result.outcome == "complete" and result.session_id and not result.origin and not result.continuation
                and not result.additional_sessions,
                "A source repair requires an independent fresh author response.")
        require(result.session_id not in authors, "Multiple source authors shared a session.")
        authors.add(result.session_id)
        patches.append((job, result.data))
    return apply_proposals(base, patches, view, corrections=corrections)


def apply_proposals(base, patches, view, *, corrections=None):
    """Pure structural check shared by previews and the authenticated join."""
    candidate = deepcopy(base)
    nodes = unique(candidate["nodes"])
    claimed, covered, touched = set(), set(), set()
    partitions = {}
    added_links, role_changes = [], []
    risk_extensions = []
    proposals = []
    for job, out in patches:
        require(job["base_sha256"] == digest(base) and job["assignment_sha256"] ==
                digest_without(job, "assignment_sha256"), "Source assignment changed.")
        validate(out, schema(job))
        require(all(row["reason"].strip() for row in out["decisions"]) and
                (not job["scope_checks"] or out["scope_note"].strip()), "Explain each proposed resolution.")
        expected = {r["finding"]["id"] for r in job["pending"]}
        require(expected == unique(out["decisions"], "finding").keys() and not covered & expected and
                not claimed.intersection(job["owners"]), "Incomplete or overlapping source return.")
        covered.update(expected)
        claimed.update(job["owners"])
        findings = {r["finding"]["id"]: deepcopy(r["finding"]) for r in job["pending"]}
        selected = set(out.get("apply_findings", []))
        for group in job["resolutions"]["alternatives"]:
            require(len(selected.intersection(group["findings"])) <= 1, "Select at most one conflicting proposal.")
        for correction in out["introductions"]:
            finding = findings[correction["finding"]]
            matching = [e for e in finding.get("registry_edits") or []
                        if e["operation"] == "register_premise" and e["premise"]["id"] == correction["premise"]]
            require(len(matching) == 1, "Identify exactly one proposed premise at its consuming step.")
            edit = matching[0]
            edit["premise"]["step"] = correction["step"]
            token = (finding["node"], "premises", correction["premise"])
            require(token not in touched, "Duplicate premise edit.")
            touched.add(token)
            if finding["id"] not in selected:
                proposals.append({**finding, "registry_edits": [edit]})
        proposals.extend(f for k, f in findings.items() if k in selected)
        for patch in out["updates"]:
            owner, field, key, value = (patch[k] for k in ("node", "field", "key", "value"))
            require(owner in job["owners"] and field in FIELDS and owner in nodes, "Foreign source owner or field.")
            token = (owner, field, key)
            require(token not in touched, "Duplicate registry edit.")
            touched.add(token)
            if field in EDITABLE:
                require(key is None and field in nodes[owner], "Expected a single existing node field.")
                nodes[owner][field] = deepcopy(value)
            elif field == "add_reference":
                added_links.append((owner,key,value,findings))
            elif field == "citation_role":
                role_changes.append((owner,key,value,findings))
            elif field == "extend_risk":
                risk_extensions.append((owner,key,value,findings))
            elif field == "exclude_around_statement":
                from .source_exclusions import select
                require(key not in partitions, "Two edits target the same exclusion.")
                partitions[key] = (owner, select(job, base, owner, key, value, view))
            elif field == "references":
                require(key in job["references"] and job["references"][key]["node"] == owner
                        and isinstance(value, dict) and value.get("node") == owner, "Wrong reference owner.")
                old = candidate["references"][int(key) - 1]
                require(old == job["references"][key] and all(old[k] == value.get(k) for k in ("command", "source", "target")),
                        "A local repair cannot move a reference occurrence.")
                candidate["references"][int(key) - 1] = deepcopy(value)
            else:
                require(key and isinstance(value, dict) and value.get("id") == key, "Preserve exact source record IDs.")
                rows = candidate["premises"] if field == "premises" else nodes[owner][field]
                current = unique(rows).get(key)
                if field == "premises":
                    require(value.get("node") == owner and (not current or current["node"] == owner),
                            "A premise has another owner.")
                if current is None:
                    rows.append(deepcopy(value))
                else:
                    rows[rows.index(current)] = deepcopy(value)
    if partitions:
        original = unique(base["nodes"])
        for key,(owner,parts) in sorted(partitions.items(), key=lambda r: int(r[0])):
            require(nodes[owner]["source"] == original[owner]["source"], "Cannot move a carved statement.")
            candidate["excluded"][int(key)-1] = parts[0]
            candidate["excluded"].extend(parts[1:])
    # One sibling may attach a new reference while another supplies an
    # exact excerpt with stale offsets. Resolve the same unique quotations
    # as in individual preflight *before* any whole-registry occurrence scan.
    from ..core.source_locators import normalize
    adjusted = normalize(candidate, view)
    if corrections is not None:
        corrections.extend(adjusted)
    from .repair_links import bind_added_references, rebind_citations
    rebind_citations(base,candidate,role_changes,view)
    bind_added_references(base,candidate,added_links,view)
    validate(candidate, SCHEMAS["inventory"])
    if proposals:
        from .registry_edits import suggested_inventory, validate_edited_dependencies
        candidate, applied, pending = suggested_inventory(candidate, proposals, view, unique(base["nodes"]),
                                                          unique(base["premises"]), base["references"])
        require(not pending and len(applied) == len(proposals),
                "Incomplete reviewed edits. " + (pending[0]["reason"] if pending else ""))
        validate_edited_dependencies(candidate, applied, unique(base["nodes"]),
                                     lambda value: validate(value, SCHEMAS["inventory"]))
    if risk_extensions:
        from .repair_links import extend_risk
        nodes = unique(candidate["nodes"])
        for owner,key,value,findings in risk_extensions:
            extend_risk(nodes[owner], key, value, findings, view)
        validate(candidate, SCHEMAS["inventory"])
    validate_repaired_bindings(base, candidate, view=view, citations={key for _,key,_,_ in role_changes})
    require(digest(candidate) != digest(base), "No registry change. Reconcile the remaining review findings.")
    return candidate


def validate_repaired_bindings(base, candidate, *, view=None, citations=()):
    """A scoped replacement may not undo bound checks or bypass introduction checks."""
    from .registry_edits import require_premise_origin
    old = unique(base["nodes"])
    prior, facts = unique(base["premises"]), unique(candidate["premises"])
    for node in candidate["nodes"]:
        owner = node["id"]
        clauses = unique(node["clauses"])
        for clause in old[owner]["clauses"]:
            if "roles" in clause:
                require("roles" in clauses.get(clause["id"],{}),
                        "A scoped edit removed the dependency roles of " + clause["id"])
            if clause["check"]:
                require(clauses[clause["id"]]["check"] == clause["check"],
                        "Changing an existing component link requires reconciliation: " + clause["id"])
        previous = unique(old[owner]["proof_steps"])
        earlier = set()
        for step in node["proof_steps"]:
            prev = previous.get(step["id"], {})
            if "input_uses" in prev:
                require("input_uses" in step, "A scoped edit removed the object map at " + step["id"])
            previous_uses = prev.get("premises", [])
            for pid in step["premises"]:
                require(pid in facts, "Missing repaired premise: " + pid)
                if pid not in previous_uses or facts[pid] != prior.get(pid):
                    require(facts[pid]["node"] == owner, "A local premise has another owner.")
                    if facts[pid]["kind"] == "external" and citations and view is not None:
                        from .repair_links import checked_external_origin
                        checked_external_origin(candidate,facts[pid],owner,step["id"],citations,view)
                        continue
                    require_premise_origin(facts[pid], owner, step["id"], earlier)
            earlier.add(step["id"])


def prepare(task, context):
    from .registry_edits import PENDING_EDITS, pending_packet, checked_revision, locator_only_scope, repair_chain
    from .inventory_delta import previous_inventory
    path = context.work / PENDING_EDITS
    if (not path.is_file() or context.config.get("author_mode") != "continuous"
            or context.config.get("author_continuation") or not task.options.get("source_partition_count")
            or repair_chain(task.id, context)[1]):
        return None
    base = previous_inventory(context.run, context.inputs["intake"])
    checked = checked_revision(task.id, context, base)
    preview = context.work / "registry-edit-preview.json"
    require(checked and checked[0] == load_json(preview), "Source edits changed before dispatch.")
    evidence, review = checked
    objections = scope_objections(review)
    packet = pending_packet(evidence, review, bool(objections))
    require(packet == load_json(path), "Review findings changed before dispatch.")
    inventory = evidence["candidate"]
    width = min(task.options["source_partition_count"], max(1, context.config["process_workers"] - 2))
    # Do not fan out one native session per two simple repair decisions.
    # Keep conflicts and common consumers together under the original grouping.
    count = len(packet["pending"])
    width = min(width, max(1, (count + 5) // 6))
    view = payload_path(context.inputs, "intake", data(context.inputs, "intake")["view"])
    plans = assignments(packet, inventory, width, objections, view=view)
    from .lean_registry import FILE, filtered
    if (context.work/FILE).is_file():
        proposals = load_json(context.work/FILE)
        require(proposals["inventory_sha256"] == digest(inventory), "Different registry draft.")
        for plan in plans:
            plan["lean_registry"] = filtered(proposals, set(plan["owners"]))
            plan["assignment_sha256"] = digest_without(plan, "assignment_sha256")
    if not plans:
        return None
    return inventory, plans, {"sha256": digest(inventory), "path": str(preview), "record_key": "candidate",
                              "attempt": base["attempt"], "locator_only_scope": locator_only_scope(review["data"], base["data"])}


def scope_objections(review):
    return [r for r in review["data"].get("checks", []) if r["decision"] not in {"consistent", "valid"}
            and (r["item"] == "task_scope" or r["item"].startswith("census-section:"))]


def assignments(packet, inventory, width, objections, *, view=None):
    batches = groups(packet, inventory, width)
    return [assignment(packet, inventory, b, scope_checks=objections if i == len(batches) - 1 else (), view=view)
            for i, b in enumerate(batches)]


PATCH_ERRORS = (ContractError, KeyError, TypeError, IndexError)


def checked_retry_hint(context, folder, evidence, locks):
    """Reconstruct a self-return against the same verified preview, as advice only.

    returned_authors already checked the manifest, frozen edition, assignment
    and identities. A worker's assertion about its own preflight is insufficient.
    Re-run the current delta decoder, source checks and scope guards here.
    """
    from ..core.files import inside
    from ..core.source_transport import SourcePointers
    from .inventory_delta import decode, schema

    result = load_json(inside(folder, "component-result.json"))
    if result["outcome"] != "needs_revision" or result["synthetic"] is not False:
        return None
    base, candidate = evidence["candidate"], result["data"]
    validate(candidate, SCHEMAS["inventory"])
    if candidate == base:
        return None
    delta = recovery_delta(base, candidate)
    intake = data(context.inputs, "intake")
    view = payload_path(context.inputs, "intake", intake["view"])
    pointers = SourcePointers(view, list(intake["source_view"]), intake["cross_reference_candidates"])
    basis = {"data":base, "sha256":digest(base), "locator_only_scope":locks}
    draft = decode(delta, schema(SCHEMAS["inventory"], basis["sha256"]), basis, pointers, [])
    # Decode can share unedited records with the original. Never normalize
    # them in place, and never silently reuse an altered proposal.
    checked = check_repaired_candidate(deepcopy(draft), base, basis, None, context)
    require(checked == candidate, "The previous draft no longer reproduces under this source policy.")
    return {"kind":"returned_inventory", "delta":delta, "candidate_sha256":digest(checked),
            "unresolved":[r["finding"] for r in evidence["pending"]]}


def offer_recovery(context, returns, evidence, *, locks=None):
    """An exact retry can use partial work as advice. Never adopt a failed return."""
    from ..core.files import inside
    from .inventory_delta import decode, schema
    from ..core.source_transport import SourcePointers
    base = evidence["candidate"]
    for review in returns:
        folder = Path(review["artifact"])
        try:
            preview = load_json(inside(folder, "registry-edit-preview.json"))
            if any(preview[k] != evidence[k] for k in ("review_attempt", "review_manifest", "base_sha256", "candidate")):
                continue
            if locks is not None and (folder / "component-result.json").is_file():
                try:
                    hint = checked_retry_hint(context, folder, evidence, locks)
                except (KeyError, TypeError, IndexError, OSError, ValueError) as error:
                    context.emit("source_return_hint_deferred", {"reason":str(error)[:200]})
                    hint = None
                if hint:
                    write_json(context.work / "registry-retry-hint.json", {
                        "source_attempt":folder.name, "source_manifest":review["manifest_sha256"],
                        "proposal_only":True, "independent_review_required":True, **hint})
                    context.emit("source_return_reoffered", {"source_attempt":folder.name,
                                 "proposed_rows":len(hint["delta"]["edits"]), "unresolved":len(hint["unresolved"])})
                    return
            if not (folder / "registry-join.json").is_file():
                continue
            joined = load_json(inside(folder, "registry-join.json"))
            saved = joined.get("recovery")
            if not saved or not joined.get("fallback"):
                continue
            basis = joined["basis"]
            delta = load_json(inside(folder, "registry-recovery-delta.json"))
            require(digest(delta) == saved["delta_sha256"] and saved["proposal_only"] is True
                    and digest(base) == basis["sha256"] == delta["base_sha256"], "Changed partial source proposal.")
            intake = data(context.inputs, "intake")
            view = payload_path(context.inputs, "intake", intake["view"])
            ptr = SourcePointers(view, list(intake["source_view"]), intake["cross_reference_candidates"])
            proposal = decode(delta, schema(SCHEMAS["inventory"], digest(base)), {**basis, "data": base}, ptr, [])
            require(digest(proposal) == saved["candidate_sha256"], "The partial merge no longer matches its receipt.")
            # Only a hint file, separate from the current run's author response.
            write_json(context.work / "registry-retry-hint.json", {
                "source_attempt": folder.name, "source_manifest": review["manifest_sha256"],
                "proposal_only": True, "independent_review_required": True,
                "unresolved": saved["unresolved_groups"], "delta": delta})
            context.emit("source_return_reoffered", {"source_attempt": folder.name,
                         "recovered": len(saved["recovered_groups"]), "unresolved": len(saved["unresolved_groups"])})
            return
        except (KeyError, TypeError, IndexError, OSError, ValueError) as error:
            context.emit("source_return_hint_deferred", {"reason": str(error)[:200]})


def recovery_delta(base, candidate):
    """Represent a checked partial join as an ordinary delta against the same preview."""
    edits = []
    for name, rows in base.items():
        require(len(candidate[name]) >= len(rows), "Scoped edits may not erase inventory records.")
        for i, item in enumerate(candidate[name]):
            if i >= len(rows) or item != rows[i]:
                edits.append({"field": name, "row": i + 1 if i < len(rows) else None, "record": item})
    return {"base_sha256": digest(base), "edits": edits}


def salvage(base, pairs, view, checked_join):
    """Recover compatible sibling proposals only. No fallback grants a clearance."""
    if len(pairs) < 2:
        return None
    usable, unresolved = [], []
    for job, result in pairs:
        try:
            combine(base, [(job, result)], view)
        except PATCH_ERRORS as error:
            unresolved.append({"assignment": job["assignment_sha256"], "reason": str(error)[:300],
                               "findings": [r["finding"]["id"] for r in job["pending"]]})
        else:
            usable.append((job, result))
    # A joint conflict between valid individual edits needs a human or agent
    # choice. Never let ordering determine the winning group.
    if not usable or not unresolved:
        return None
    try:
        candidate = checked_join(usable)
        delta = recovery_delta(base, candidate)
    except PATCH_ERRORS:
        return None
    return {"proposal_only": True, "unresolved_groups": unresolved,
            "recovered_groups": [job["assignment_sha256"] for job, _ in usable],
            "candidate_sha256": digest(candidate), "delta_sha256": digest(delta)}, delta


def check_repaired_candidate(candidate, base, basis, task, context):
    from .source import InventoryChecks, derive_proof_edges, derive_clause_checks, inventory_pdf_anchors
    from ..core.source_locators import normalize
    from ..core.source import derive_local_reference_targets, normalize_nonlocal_reference_links, normalize_bibliographic_targets
    from .inventory_delta import check_locator_scope, check_proof_tail
    intake = data(context.inputs, "intake")
    view = payload_path(context.inputs, "intake", intake["view"])
    normalize(candidate, view)
    check_locator_scope(candidate, basis["locator_only_scope"], view)
    check_proof_tail(candidate,base,view)
    from .repair_links import require_coverage
    require_coverage(candidate,view,intake["cross_reference_candidates"])
    derive_clause_checks(candidate)
    derive_proof_edges(candidate)
    for fn in (derive_local_reference_targets, normalize_nonlocal_reference_links, normalize_bibliographic_targets):
        fn(candidate, view, intake["cross_reference_candidates"])
    inventory_pdf_anchors(candidate, context.inputs, update=True)
    require(candidate != base, "No effective source revision after normalization.")
    possible = {**context.inputs, "inventory": {"result": {"data": candidate}}}
    InventoryChecks().execute(task, replace(context, inputs=possible))
    return candidate


def preview_repair(work, filename):
    """One worker's exact proposal. No session, review or publication is created."""
    from ..core.files import inside
    from ..core.source_transport import SourcePointers
    request = load_json(inside(work, "request.json"))
    job = load_json(inside(work, "source-repairs.json"))
    basis = request["inventory_rework_basis"]
    base = load_json(Path(basis["path"]))[basis["record_key"]]
    require(basis["sha256"] == digest(base) == job["base_sha256"], "Source repair refers to a stale inventory.")
    index = load_json(inside(work, "source-index.json"))
    row = request["inputs"]["intake"]
    result = load_json(inside(Path(row["artifact"]), "component-result.json"))
    intake = result["data"]
    view = inside(Path(row["artifact"]), intake["view"])
    ptr = SourcePointers(view, [f["source"] for f in index["files"]], intake["cross_reference_candidates"])
    patch = load_json(inside(work, filename))
    validate(patch, schema(job))
    corrections = []
    try:
        candidate = apply_proposals(base, [(job, ptr.expand(patch))], view, corrections=corrections)
        context = Context(work, work, "", request, {"intake": {**row, "result": result}},
                          lambda: False, lambda *_: None)
        check_repaired_candidate(candidate, base, basis, None, context)
    except (TypeError, IndexError) as error:
        raise ContractError(f"Malformed local source change: {error}") from error
    return {"ok": True, "publication": False, "independent_review_required": True,
            **({"source_corrections":corrections} if corrections else {}),
            "owners": job["owners"], "decisions": len(patch["decisions"]), "candidate_sha256": digest(candidate)}


def question_template(base, pairs, view, check):
    """Offer a checked draft containing unfinished siblings only to a fresh author."""
    pending, patches, producers = [], [], set()
    for job,result in pairs:
        result.validate()
        if (result.outcome not in {"complete","needs_revision"} or not result.session_id or result.synthetic
                or result.origin or result.continuation or result.additional_sessions or result.retry_self
                or result.session_id in producers or not result.data):
            return None
        producers.add(result.session_id)
        if result.outcome != "complete":
            if not result.message.strip():
                return None
            pending.append({"assignment":job["assignment_sha256"],"objection":result.message,
                            "owners":job["owners"],"proposal_sha256":digest(result.data)})
        patches.append((job,result.data))
    if not pending:
        return None
    try:
        proposal = check(apply_proposals(base,patches,view))
        delta = recovery_delta(base,proposal)
    except PATCH_ERRORS:
        return None
    return {"proposal_only":True,"approval":False,"open_questions":pending,
            "candidate_sha256":digest(proposal),"delta_sha256":digest(delta)},delta


def execute(task, context, worker):
    from .inventory_assembly import combined_usage
    prepared = prepare(task, context)
    if prepared is None:
        return worker(task, context)
    base, plans, basis = prepared
    def run(number, plan, cancelled):
        root = context.work / f"local-edit-{number:02}"
        root.mkdir()
        child = replace(context, work=root, cancelled=cancelled)
        try:
            result = worker(task, child, local_edit=(basis, plan))
            require(load_json(root / "source-repairs.json") == plan, "Source repair assignment changed on disk.")
            from . import repair_reading
            if book := repair_reading.compact(plan):
                from ..core.files import inside
                require(load_json(inside(root,repair_reading.FILE))==book,
                        "Local assignment differs from the full repair plan.")
            return result, None
        except (ValueError, OSError, KeyError, TypeError, IndexError) as err:
            obs = observed_usage(root)
            return Result({}, outcome="blocked", session_id=obs.get("session_id"), usage=obs.get("usage", {})), str(err)[:400]
    context.emit("source_return_dispatched", {"groups": len(plans), "owners": [p["owners"] for p in plans],
                 "pending": sum(len(p["pending"]) for p in plans)})
    outcomes = run_independent(tuple(lambda cancelled, i=i,p=p:run(i,p,cancelled)
                                    for i,p in enumerate(plans,1)), context.cancelled)
    results = [r for r,_ in outcomes]
    require(not any(r.synthetic for r in results), "Synthetic returns cannot author a real registry.")
    ids = [r.session_id for r in results if r.session_id]
    require(len(ids) == len(set(ids)), "Source repair sessions must be distinct.")
    usage = [r.usage for r in results]
    receipt = {"basis": basis, "assignments": [{"owners": p["owners"], "assignment_sha256": p["assignment_sha256"],
               "session": r.session_id, "outcome": r.outcome, "reason": error or r.message, "response_sha256": digest(r.data)}
              for p, (r,error) in zip(plans,outcomes,strict=True)]}
    intake = data(context.inputs, "intake")
    view = payload_path(context.inputs, "intake", intake["view"])
    pairs = list(zip(plans, results, strict=True))

    def checked_join(submissions):
        corrections = []
        proposed = combine(base, submissions, view, corrections=corrections)
        if submissions is pairs and corrections:
            receipt["source_corrections"] = corrections
        return check_repaired_candidate(proposed, base, basis, task, context)

    try:
        candidate = checked_join(pairs)
    except PATCH_ERRORS as error:
        receipt.update(fallback=True, review_required=True, reason=str(error)[:500])
        if questions := question_template(base,pairs,view,lambda proposed:
                                         check_repaired_candidate(proposed,base,basis,task,context)):
            receipt["questions"], draft = questions
            write_json(context.work / "registry-questions-delta.json",draft)
            context.emit("source_questions_ready", {"groups":len(pairs),"approval":False,
                         "unresolved":len(receipt["questions"]["open_questions"])})
        if recovery := salvage(base, pairs, view, checked_join):
            receipt["recovery"], delta = recovery
            write_json(context.work / "registry-recovery-delta.json", delta)
            context.emit("source_return_recovered", {"groups": len(receipt["recovery"]["recovered_groups"]),
                                                      "unresolved": len(receipt["recovery"]["unresolved_groups"])})
        write_json(context.work / "registry-join.json", receipt)
        context.emit("source_return_joined", {"groups": len(plans), "fallback": True, "reason": str(error)[:300]})
        joined = worker(task, context)
        require(joined.session_id and joined.session_id not in ids, "Source reconciliation needs a fresh author.")
        return replace(joined, additional_sessions=ids, usage=combined_usage([*usage, joined.usage]))
    receipt.update(fallback=False, candidate_sha256=digest(candidate), review_required=True)
    write_json(context.work / "registry-join.json", receipt)
    context.emit("source_return_joined", {"groups": len(plans), "fallback": False})
    return Result(candidate, session_id=ids[0], additional_sessions=ids[1:], usage=combined_usage(usage))
