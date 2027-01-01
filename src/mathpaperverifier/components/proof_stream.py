"""Independent Step 4 windows on current, locally certified source slices."""
from collections import defaultdict

from ..core.contracts import digest, require
from ..core.policy import data
from ..core.readiness import material_impacts
from .section_clearance import SectionEvidence, blocked_nodes, load_graph_wave, row_positive, wave_rows


def proof_windows(inputs, outcomes, provenance, *, targets=None):
    """Statement readiness alone is insufficient for original proof review."""
    evidence = SectionEvidence(inputs)
    available, matches, findings = wave_rows(evidence, outcomes, provenance)
    evidence.matches = {iid: {k: row[k] for k in ("observed", "node", "checks")} for iid, row in matches.items()}
    required, denied, _, _, _ = blocked_nodes(evidence, available, matches, findings)
    denied.update(row["node"] for row in material_impacts(evidence.inventory))
    # Include proof-only locators, shared passages and uses, even if the same
    # objections did not prevent translating the statement.
    for finding in findings:
        denied.add(finding["node"])
        if span := finding.get("source"):
            denied.update(nid for nid, spans in evidence.node_spans.items() if any(
                evidence.review.intersects(span, item) for item in spans))
    for nid, node in evidence.nodes.items():
        required[nid].update(evidence.rows_by_node[nid])
        if node["proof_section"]:
            required[nid].update(key for key in evidence.rows_by_section[node["proof_section"]]
                                 if key[0].startswith("census-section:"))
        if any(not row_positive(key, available) for key in required[nid]):
            denied.add(nid)
    chosen = set(evidence.nodes) if targets is None else set(targets)
    from ..core.spine import proof_placement
    placement = proof_placement(evidence.inventory)
    require(chosen <= evidence.nodes.keys(), "Unknown proof scope.")
    windows = {}
    for nid in sorted(chosen):
        node = evidence.nodes[nid]
        if node["scope_role"] != "target" or node["kind"] == "definition":
            continue
        closure = evidence.closure(nid)
        if not closure & denied:
            windows[nid] = {"section": node["section"], "proof_section": placement.get(nid, node["proof_section"] or node["section"]),
                            "closure": sorted(closure), "rows": sorted(set().union(*(required[k] for k in closure))),
                            "fingerprint": evidence.node_fingerprint(nid)}
    return windows, available, evidence.layout


def approval(scope, targets):
    windows, available, layout = scope
    targets = sorted(targets)
    head = windows[targets[0]]
    sid, pid = head["section"], head["proof_section"]
    require(all((windows[k]["section"], windows[k]["proof_section"]) == (sid, pid) for k in targets),
            "A local proof batch must share its statement and proof files.")
    keys = sorted(set().union(*(windows[k]["rows"] for k in targets)))
    marks = {nid: windows[nid]["fingerprint"] for nid in targets}
    return {"schema": "mpv-proof-source-clearance/1", "section": sid, "proof_section": pid,
            "planned_files": {part: layout[part] for part in (sid, pid)}, "targets": targets,
            "closure": sorted(set().union(*(windows[k]["closure"] for k in targets))),
            "ready": True, "node_fingerprints": marks, "review_rows": [available[k] for k in keys],
            "fingerprint": digest([marks, [(k, available[k]["decision"]) for k in keys]])}


def source_windows(store, receipt, *, targets=None):
    from .section_statements import wave_inputs
    inputs = wave_inputs(store, receipt)
    outcomes, origin = load_graph_wave(receipt, inputs)
    return proof_windows(inputs, outcomes, origin, targets=targets)


def validate_approval(store, receipt, expected):
    targets = expected["targets"]
    scope = source_windows(store, receipt, targets=targets)
    require(targets and set(targets) == scope[0].keys() and approval(scope, targets) == expected,
            "Local proof prerequisites changed.")


def schedule(store, receipt, config, refs, active, sections, groups, keep, closed):
    """Join the statement queue without extending the global critical path."""
    from ..workflow import early_proof_tasks

    # A primary author finishing does not cancel proof work: the approved
    # statement branches can finish their audits and route reviews in the
    # background. The formal whole-paper branch has no dependency on them.
    if closed and not keep and not groups:
        return
    current = {nid: mark for row in sections if row["ready"]
               for nid, mark in row.get("statement_fingerprints", {}).items()}
    if not current:
        return
    owners = {}
    plans = [(prefix, active[prefix + "plan"]["spec"]["options"]["clearance"]) for prefix in keep]
    plans.extend((group[0].id.removesuffix("plan"), group[0].options["clearance"]) for group in groups)
    for prefix, plan in plans:
        for nid, mark in plan["statement_fingerprints"].items():
            if mark == current.get(nid):
                owners[nid] = prefix
    from .author_scope import ready_for_early_checks
    from .section_statements import wave_inputs

    inputs = wave_inputs(store, receipt)
    scope = proof_windows(inputs, *load_graph_wave(receipt, inputs))
    windows = scope[0]
    # Group only proofs which can actually be submitted. A valid statement
    # may still have a changed route, or depend on an author's disputed step.
    released = ready_for_early_checks(store, inputs, windows, proof_windows=windows)
    allowed = windows.keys() if released is None else released
    pending = defaultdict(list)
    covered = set()
    for key, row in active.items():
        options = row["spec"]["options"]
        if not key.endswith("/plan") or not options.get("early_proof"):
            continue
        prior = options["clearance"]
        targets = prior["targets"]
        if set(targets) <= allowed and approval(scope, targets)["fingerprint"] == prior["fingerprint"] and all(
                owners.get(nid) == branch for nid, branch in options["statement_owners"].items()):
            keep.append(key.removesuffix("plan"))
            covered.update(targets)
    for nid, item in windows.items():
        if nid in allowed and nid not in covered and set(item["closure"]) <= owners.keys():
            pending[owners[nid], item["proof_section"]].append(nid)
    for nodes in pending.values():
        clearance = approval(scope, nodes)
        owner_map = {nid: owners[nid] for nid in clearance["closure"]}
        groups.append(early_proof_tasks(clearance, refs, config, owner_map))
    store.event("early_proof_frontier", {"graph_attempt": receipt["attempt"], "eligible": sorted(windows),
                                        "held_for_author": sorted(windows.keys() - allowed),
                                        "scheduled": sorted(k for batch in pending.values() for k in batch),
                                        "retained": sorted(covered)})


def complete_candidate(task, context, candidate):
    """Never ask a second author to fill an incomplete speculative window."""
    from .author_scope import submitted_proofs
    targets = set(task.options["target_nodes"])
    inventory = data(context.inputs, "inventory")
    require(targets and targets == submitted_proofs(inventory, candidate)
            and all(row["status"] == "proved" and row["proof"] for row in candidate["mappings"])
            and all(row["outcome"] == "proved" for row in candidate["local_checks"])
            and all(item["mode"] in {"original_hypothesis", "established"}
                    for row in candidate["local_contexts"] for item in row["premises"]),
            "Waiting for complete, unmodified proofs, source steps, local checks and premises.")
    require(all(data(context.inputs, key)["verdict"] == "passed" for key in task.options["local_statement_reviews"]),
            "A prerequisite has an outstanding independent review.")
    approved = {row["node"]: row for row in data(context.inputs, "interface_checks")["mappings"]}
    require(all(row["node"] in approved and all(row[field] == approved[row["node"]][field]
                for field in ("statement", "construction")) for row in candidate["mappings"]),
            "A proof changed its source-facing interface.")


def reviewed_mappings(task, inputs):
    """Provide dependency diagnostics with checked names from sibling sections."""
    result = {}
    for nid, branch in task.options["statement_owners"].items():
        receipt = data(inputs, branch + "check")
        rows = [row for row in receipt["mappings"] if row["node"] == nid]
        require(receipt["ok"] and len(rows) == 1, "A reviewed dependency lacks a unique Lean declaration.")
        result[nid] = rows[0]
    return result
