"""Join submitted peer diagnoses before revising one compiled author batch."""
from dataclasses import replace
from pathlib import Path

from ..core.contracts import Result, RevisionRequired, digest, load_json, require
from ..core.review_findings import positive_decisions

ROLES = {"statement_review", "proof_review"}
TERMINAL = {"done", "needs_revision", "blocked", "failed"}
PRIORITY = {"inventory": 0, "statement": 1, "proof": 2, "citation": 3, "literature": 4, "backtranslation": 5}


def reading_owner(task):
    """Only the independent round-trip reviewer can ask for a fresh blind reading."""
    options = task.options
    source = options.get("input_aliases", {}).get("backtranslation")
    if (task.stage == 3 and task.role == "statement_review" and options.get("review_partition")
            and options.get("statement_review_part") == "round_trip" and options.get("node")
            and not options.get("early_statement_section") and source and source in task.dependencies):
        return source
    return None


def check_reading_return(task, result):
    """Validate the scope of the diagnosis, leaving its truth to the reviewer."""
    data = result.data
    require(reading_owner(task) and result.outcome == "needs_revision" and not result.retry_self
            and result.session_id and data.get("verdict") == "needs_revision" and data.get("findings"),
            "A reading-only revision requires an independent round-trip diagnosis.")
    affected = {x["node"] for x in data["findings"]}
    bad = {x["item"] for x in data["checks"] if x["decision"] not in {"consistent", "valid"}}
    require(affected == bad and affected <= set(task.options["target_nodes"])
            and all(x["kind"] == "statement" and x["claim"].strip() for x in data["findings"])
            and all(x["aspect"] == "round_trip" and x["reason"].strip() for x in data["checks"]),
            "Identify every disputed reading and the exact checked Lean statement before requesting a new translation.")


def groups(tasks):
    return [tuple(task.options["review_jobs"]) for task in tasks.values()
            if task.options.get("review_jobs")]


def deferred(task, result):
    return task.role in ROLES and task.options.get("review_partition") and not result.retry_self


def proof_context_routing(task, error, work, store):
    """A branch can repair a premise context only through an upstream owner of that node."""
    if task.role or task.stage != 4 or not task.options.get("node") or not isinstance(error, RevisionRequired) or error.category != "proof":
        return None
    path = error.details.get("unbound_source_premises")
    if path not in {"unbound-source-premises.json", "post-merge/unbound-source-premises.json"} or not (work / path).is_file():
        return None
    receipt = load_json(work / path)
    nodes = {row["node"] for row in receipt["blocking_uses"]}
    if receipt["phase"] != "proof" or not nodes or nodes != {row["node"] for row in error.details.get("findings", [])}:
        return None
    scope = set(task.options.get("target_nodes", [task.options["node"]]))
    jobs = {row["id"]: row["spec"] for row in store.jobs(with_results=False, manifest_summary=True)}
    ancestors, pending_jobs = set(), list(task.dependencies)
    while pending_jobs:
        jid = pending_jobs.pop()
        if jid not in ancestors:
            if jid not in jobs:
                return None  # An incomplete job graph cannot prove that an owner is unreachable.
            ancestors.add(jid)
            pending_jobs.extend(jobs[jid]["dependencies"])
    owners = {nid: [] for nid in nodes}
    for jid, spec in jobs.items():
        if spec["role"] == "proofs" and spec["options"].get("node"):
            assigned = spec["options"].get("target_nodes", [spec["options"]["node"]])
            for nid in nodes.intersection(assigned):
                owners[nid].append(jid)
    repairable = {nid for nid, names in owners.items() if ancestors.intersection(names)}
    return {"repairable_nodes": sorted(repairable), "unreachable_nodes": sorted(nodes - repairable),
            "owner_jobs": owners, "check": task.id, "current_nodes": sorted(scope), "receipt": path}


def receipt(run, row):
    return {"task": row["id"], "artifact": str(run / row["artifact"]),
            "manifest": row["artifact_manifest"], "result": row["result"]}


def affected_nodes(task, result, store=None):
    from ..core.review_owners import check_owners, checklist_owners
    target = set(task.options.get("target_nodes", [])) - {row["node"] for row in result.reused_items if row.get("scope") != "written_checks"}
    affected = {row["node"] for row in result.data.get("findings", [])}
    affected.update(row["node"] for row in result.data.get("missing_proof_repair_records", []))
    clear = positive_decisions(task.role)
    index = None
    for check in result.data.get("checks", []):
        if check["decision"] in clear:
            continue
        matches = check_owners(check, target, index or {})
        if len(matches) > 1 and store is not None and index is None:
            saved = store.completed(only={"inventory"}, manifest_summary=True).get("inventory")
            index = checklist_owners(saved["result"]["data"]) if saved else {}
            matches = check_owners(check, target, index)
        if not matches:
            return affected | target
        affected.update(matches)
    return affected or target


def pending(run: Path, store, rows, tasks):
    current = {row["id"]: row for row in rows}
    for members in groups(tasks):
        if any(current[key]["state"] not in TERMINAL for key in members):
            continue
        adverse = {key for key in members if current[key]["state"] == "needs_revision"}
        if not adverse:
            continue
        saved = store.jobs(only=adverse)
        submitted = [(tasks[row["id"]], Result(**row["result"]), receipt(run, row)) for row in saved]
        submitted = [entry for entry in submitted if deferred(entry[0], entry[1])]
        if not submitted:
            continue
        def category(entry):
            task, result, _ = entry
            return result.rework_category or ("statement" if task.stage == 3 else "proof")
        if all(category(entry) == "backtranslation" for entry in submitted):
            # Each branch owns a separate blind reader. Its descendants are
            # invalidated automatically. Do not reset the Lean author or
            # quietly clear the findings on a different reading.
            for peer, result, record in submitted:
                disputed = sorted(affected_nodes(peer, result, store))
                record["peer_reviews"] = [{"task": peer.id, "artifact": record["artifact"],
                                           "manifest_sha256": record["manifest"]["sha256"]}]
                record["mathematical_rework_nodes_by_category"] = {"backtranslation": disputed}
                record["mathematical_rework_nodes"] = disputed
                yield peer, result, record
            continue
        task, lead, review = min(submitted, key=lambda entry: PRIORITY[category(entry)])
        findings = []
        for peer, result, _ in submitted:
            for ordinal, finding in enumerate(result.data.get("findings", []), 1):
                findings.append({**finding, "id": f"{peer.id}/{ordinal}/{finding['id']}"})
        def suggestion(result):
            if result.rework_category == "backtranslation":
                return "Reading discrepancy only. The controller will request a fresh blind reading. Do not change Lean to fit it. "
            return ""
        reason = "\n".join(f"{peer.id}: {suggestion(result)}{result.message or result.data.get('reason', 'Revision required.')}"
                           for peer, result, _ in submitted)
        review["peer_reviews"] = [
            {"task": row["task"], "artifact": row["artifact"], "manifest_sha256": row["manifest"]["sha256"]}
            for _, _, row in submitted
        ]
        affected = {}
        for peer, result, record in submitted:
            affected.setdefault(category((peer, result, record)), set()).update(affected_nodes(peer, result, store))
        review["mathematical_rework_nodes_by_category"] = {key: sorted(nodes) for key, nodes in affected.items()}
        review["mathematical_rework_nodes"] = sorted(set().union(*affected.values()))
        combined = replace(lead, message=reason, data={**lead.data, "findings": findings})
        yield task, combined, review


def prior_proof_conflicts(task, result, review):
    """Return the exact previously frozen proofs rejected by a built-in merge.

    The current batch passed its postflight before the comparison with
    earlier windows. This is a rebase of the submitting author, not an
    objection to every member of that author's independent review.
    """
    from ..core.files import inside, file_binding
    if (task.capability != "nodes.merge" or task.role is not None or task.stage != 4
            or task.options.get("phase") != "proof" or not task.options.get("previous_merge")
            or not task.options.get("target_nodes") or result.outcome != "needs_revision"
            or result.rework_category != "proof" or result.data.get("merge_conflict") is not True
            or not result.data.get("integration_changes_sha256")
            or result.data.get("findings") or not review or review.get("task") != task.id):
        return []
    try:
        name = "integration-differences.json"
        manifest = review["manifest"]
        path = inside(Path(review["artifact"]), name)
        if (digest(manifest["files"]) != manifest["sha256"]
                or file_binding(path)["sha256"] != manifest["files"][name]["sha256"]):
            return []
        report = load_json(path)
        changes = report["changes"]
        if (report.get("phase") != "proof" or not changes or not isinstance(changes, list)
                or digest(changes) != result.data["integration_changes_sha256"]):
            return []
        nodes = set()
        for row in changes:
            node = row["node"]
            if (row["decision"] != "reject" or not row["frozen_changes"]
                    or row["frozen_changes"] != row["changed_fields"]
                    or not set(row["frozen_changes"]) <= {"proof", "proof_code"}
                    or not isinstance(node, str) or not node or node in nodes
                    or node in task.options["target_nodes"]):
                return []
            nodes.add(node)
        return sorted(nodes)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def rework_feedback(events, job):
    """Send each exact revision instruction once, retaining all ledger events."""
    seen = set()
    feedback = []
    for event in reversed(events):
        value = event["payload"]
        if job not in value["affected"]:
            continue
        saved = value.get("review")
        review = None
        if saved:
            review = {"task": saved["task"], "artifact": saved["artifact"], "manifest_sha256": saved["manifest"]["sha256"],
                      "peer_reviews": saved.get("peer_reviews", []),
                      **({"proof_impact":saved["proof_impact"]} if saved.get("proof_impact") else {}),
                      "mathematical_rework_nodes": saved.get("mathematical_rework_nodes", []),
                      **({"prior_proof_conflicts": saved["prior_proof_conflicts"]}
                         if saved.get("prior_proof_conflicts") else {}),
                      **({"mathematical_rework_nodes_by_category": saved["mathematical_rework_nodes_by_category"]}
                         if "mathematical_rework_nodes_by_category" in saved else {}),
                      **({"census_conflict_sessions":saved["census_conflict_sessions"]}
                         if saved.get("census_conflict_sessions") else {}),
                      "source_census_recheck": saved.get("source_census_recheck")}
        instruction = {"target": value["target"], "reason": value["reason"], "review": review}
        key = digest(instruction)
        if key not in seen:
            feedback.append({"event": event["seq"], **instruction})
            seen.add(key)
    return list(reversed(feedback))


def revision_assignments(prior):
    """Separate logistics from the mathematical diagnosis. Never infer a category from prose."""
    actions = {"statement": "check_statement_and_hypotheses",
               "backtranslation": "new_blind_reading_preserve_lean",
               "proof": "check_original_steps_route_and_certificates",
               "citation": "check_exact_use", "inventory": "repair_source_registry",
               "literature": "review_original_documents"}
    assignments = {}
    for change in prior:
        review = change.get("review") or {}
        for category, nodes in (review.get("mathematical_rework_nodes_by_category") or {}).items():
            for node in nodes:
                key = (category,node)
                row = assignments.setdefault(key,dict(node=node, category=category,
                    action=actions.get(category,"inspect_return"), evidence=[]))
                ref = {"event":change.get("event"), "task":review.get("task"),
                       "review_sha256":review.get("manifest_sha256")}
                if ref not in row["evidence"]:
                    row["evidence"].append(ref)
    return list(assignments.values())
