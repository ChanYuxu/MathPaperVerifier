"""Terminate stagnant revision loops without assigning a mathematical verdict."""
from dataclasses import replace
import json

from .repair_progress import adjudication_request, census_progress, machine_progress
from .contracts import ContractError, digest, load_json, require, write_json
from .files import file_binding, inside
from .review_findings import POSITIVES, matches

RECORD = "revision-decision.json"
ANSWER = "adjudication.json"
REVIEWERS = {"edition_review", "graph_review", "statement_review", "proof_review", "final_review", "revision_review"}


def previous(store, task):
    """The committed receipt is authoritative, including after interruption."""
    with store.transaction(write=False) as db:
        row = db.execute("SELECT id,artifact,artifact_manifest,state FROM attempts WHERE job=? AND artifact IS NOT NULL "
                         "AND state IN ('done','needs_revision','blocked') ORDER BY rowid DESC LIMIT 1", (task.id,)).fetchone()
    if not row or row["state"] == "done":
        return {}
    files = json.loads(row["artifact_manifest"])["files"]
    if RECORD not in files:
        return {}
    file = inside(store.run / row["artifact"], RECORD)
    require(file_binding(file)["sha256"] == files[RECORD]["sha256"], "The recorded dispute history changed.")
    prior = load_json(file)
    require(prior["attempt"] == row["id"] and prior["job"] == task.id, "Wrong dispute history.")
    if row["state"] == "blocked" and task.id == "graph_review" and (store.run / "bindings.json").exists():
        # A transport recovery can only ADD a prior repair guard. Keep the hold and
        # all dispute IDs. A fresh, full independent adjudication is still required.
        saved = load_json(store.run / "bindings.json").get("adverse_graph_recovery")
        if saved and saved["attempt"] == row["id"]:
            epoch = load_json(inside(store.run, "adverse-graph-recovery.json"))
            require(prior.get("action") == "hold" and prior.get("adjudication_required")
                    and digest(epoch) == saved["sha256"] and epoch["attempt"] == row["id"]
                    and epoch["old_decision"] == digest(prior) and epoch["acceptance"] is False,
                    "Invalid adverse-only adjudication recovery.")
            groups = epoch["registry_repairs"]
            count = prior.get("adjudicated_repairs", 0)
            require(len(groups) == count+1 and groups[:-1] == prior.get("registry_repairs",[])
                    and groups[-1]["sites"], "The recovered registry guard lost an earlier site.")
            prior = dict(prior, registry_repairs=groups, adjudicated_repairs=len(groups))
    return prior


def historical_basis(packet, item, aspect):
    """An edited synopsis or renamed download is not a new primary source."""
    unit = packet.get("units", {}).get(item, {}).get("evidence", {})
    prior = unit.get("prior", unit.get("comparison", {}))
    if "shared_evidence" in prior:
        prior = packet.get("shared_evidence", {}).get(prior["shared_evidence"], {})
    selected = {"prior_publication": ("date_source", "publication_source"),
                "prior_statement": ("statement_source", "prior_source"),
                "prior_proof": ("statement_source", "proof_source")}.get(aspect, tuple(unit.get("files", {})))
    return {field: {"sha256": ref.get("sha256"), "locator": (prior.get(field) or {}).get("locator")}
            for field in selected if (ref := unit.get("files", {}).get(field))}


def issues(job, data, *, packet=None, evidence=None, category=None, message=""):
    """Group repeated objections by checked obligation, never by model-supplied issue IDs."""
    records = {}
    def add(target, basis, text):
        key = digest([job, target])
        record = records.setdefault(key, {"id": key, "target": target, "basis": digest(basis), "objections": []})
        if text and text not in record["objections"]:
            record["objections"].append(text)
    evidence = evidence or {}
    for check in data.get("checks", []):
        if not isinstance(check, dict) or check.get("decision") in POSITIVES or not check.get("item"):
            continue
        item, aspect = check["item"], check.get("aspect", "")
        basis = historical_basis(packet, item, aspect) if packet else None
        add([item, aspect], basis or evidence.get(item, evidence.get("*")), check.get("reason"))
    positioned = set()
    for error in data.get("repair_position_errors", []):
        if not isinstance(error,dict):
            continue
        node = error.get("node")
        positioned.add(node)
        add(["repair",node,error.get("step"),error.get("repair"),error.get("field")],
            evidence.get(node,evidence.get("*")),error.get("message"))
    for f in data.get("findings", []):
        if not isinstance(f, dict):
            continue
        node = f.get("node")
        if node in positioned and set(f)=={"node"}:
            continue
        target = [f.get(k) for k in ("kind","node","scope","component","step","use","contribution")]
        # A claim-wide objection must remain visible, even alongside specific negative checks.
        add(target, evidence.get(f.get("use") or node, evidence.get("*")), f.get("claim") or f.get("reason"))
    if not records and data.get("proof_context_routing"):
        for node in data["proof_context_routing"].get("repairable_nodes", []):
            add(["proof_context", node], evidence.get(node, evidence.get("*")), message)
    if not records:
        add([category or "return"], evidence.get("*"), data.get("controller_error") or message or data.get("reason"))
    return list(records.values())


def transition(current, last, *, review):
    old = {row["id"]:row for row in last.get("issues", [])}
    stagnant = False
    for row in current:
        previous_row = old.get(row["id"])
        repeated = bool(previous_row and previous_row["basis"] == row["basis"])
        row["consecutive"] = previous_row["consecutive"] + 1 if repeated else 1
        if previous_row:
            row["previous_basis"] = previous_row["basis"]
        row["change"] = "unchanged_basis" if repeated else "changed_basis" if previous_row else "new"
        stagnant |= repeated
    count = last.get("returns", 0) + 1
    # Bound churn even when an author keeps renaming items or changing locators.
    if review and (stagnant or count >= 4):
        return "adjudicate"
    if not review and (count >= 4 or any(r["consecutive"] >= 3 for r in current)):
        return "hold"
    return "revise"


def validate_answer(answer, prior, result, *, inputs=None):
    require(result.session_id and not result.origin and not result.continuation and not result.reused_items
            and not result.additional_sessions, "A dispute requires one fresh independent reviewer.")
    if linked := prior.get("linked_citation_return"):
        require(result.session_id not in linked["excluded_sessions"],
                "A repeated citation objection requires a new adjudicator.")
    validate_decisions(answer, prior, result.data, inputs=inputs)
    require(result.outcome == "complete", "Adjudication cannot substitute for full accepted review coverage.")


def validate_decisions(answer, prior, review, *, inputs=None):
    """Check the proposed decisions without anticipating the actual worker identity or outcome."""
    require(isinstance(answer, dict) and set(answer) == {"attempt", "decisions"}
            and answer["attempt"] == prior["attempt"] and isinstance(answer["decisions"], list),
            "Adjudication is not bound to the exact returned review.")
    expected = {row["id"]:row["target"] for row in prior["issues"]}
    checks = {(r["item"],r["aspect"]):r["decision"] for r in review.get("checks", [])}
    findings = review.get("findings", [])
    graph = None
    if prior.get("job") == "graph_review":
        from .graph_disputes import GraphSubjects
        require(inputs and "matches" in review, "Missing frozen graph evidence for adjudication.")
        graph = GraphSubjects(inputs, review)
    unbound = []
    for row in answer["decisions"]:
        require(isinstance(row, dict) and set(row) == {"id", "decision", "evidence", "reason", "effect"}
                and isinstance(row.get("id"),str) and row["id"] in expected
                and all(isinstance(row[k],str) and row[k].strip() for k in ("reason","effect","evidence"))
                and row["decision"] in ("resolved", "confirmed_finding", "unresolved"),
                "An adjudication decision lacks its unique issue, evidence, rationale or effect.")
        target = expected.pop(row["id"])
        require(row["decision"] != "unresolved", "An independently adjudicated issue remains unresolved.")
        adverse = row["decision"] == "confirmed_finding"
        if len(target)==2:
            item, aspect = target
            decision = checks.get((item,aspect))
            require(decision and decision not in {"unresolved", "not_applicable"} and (decision not in POSITIVES) == adverse,
                    "The adjudication and the current row disagree on the disputed obligation.")
            if graph is not None:
                matching = [f for f in findings if graph.covers(item, aspect, f)] if adverse else []
            elif aspect.startswith(("prior_", "citation")) or aspect == "original_step":
                matching = [f for f in findings if matches(item, aspect, f)]
                if aspect.startswith("prior_"):
                    require(adverse or not matching or any(key == item and value not in POSITIVES
                            for (key, _), value in checks.items()),
                            "An outstanding prior finding needs an adverse judgment on that prior.")
            else:
                matching = [f for f in findings if item==f.get("node") or
                            item.startswith(str(f.get("node"))+"/") and (not f.get("step") or f["step"] in item.split("/"))]
        else:
            fields = ("kind","node","scope","component","step","use","contribution")
            matching = [f for f in findings if all(f.get(k)==v for k,v in zip(fields,target) if v)]
            require(adverse or not matching, "An open finding cannot be adjudicated as resolved.")
        if row["decision"] == "confirmed_finding":
            if graph and not matching:
                unbound.append(graph.describe(*target) if len(target) == 2 else target)
                continue
            require(review.get("verdict") == "completed_with_findings" and matching,
                    "Adverse adjudication must survive in the normal review.")
    require(not unbound, "Adverse adjudication must survive in the normal review. "
            "Bind each issue to its registered owner and original passage: " + json.dumps(unbound))
    require(not expected and review.get("verdict") in {"passed", "completed_with_findings"},
            "Adjudication cannot substitute for full accepted review coverage.")


def bind_graph_returns(rows, inputs):
    """Use the evidence actually reviewed to distinguish a repeat from a changed dependency.

    This digest only controls escalation. It never grants reuse or clears a row.
    Missing evidence keeps the conservative original key and the hard return limit.
    """
    from ..components.graph_evidence import ReviewEvidence
    try:
        reader = ReviewEvidence(inputs)
        bindings = {}
        for row in rows:
            target = row["target"]
            if len(target) == 2:
                item, aspect = target
            elif len(target) == 7 and target[0] == "inventory":
                item, aspect = target[1], "dependencies"
            else:
                continue
            if aspect not in {"inventory", "dependencies", "dependency_role"}:
                continue
            if (item, aspect) not in bindings:
                evidence = reader.evidence_for((item, aspect))
                bindings[item, aspect] = digest(reader.exact_evidence(evidence)) if evidence else None
            if value := bindings[item, aspect]:
                row["basis"] = digest([reader.edition["intake"], value, row["basis"] if len(target) == 7 else None])
                row["basis_kind"] = "graph_evidence"
    except (KeyError, IndexError, TypeError, ValueError, OSError):
        # A partial/invalid response must still be returned. No positive evidence is generated.
        return


def dispute_brief(dispute):
    """Exclude routing history, never pending evidence, from the judge's reading."""
    return {k:v for k,v in dispute.items() if k not in {"review_sites","registry_repairs","fault_history","census_passages"}}


def conclude(task, context, result, last, inputs):
    """Called after normal validation. This function can only maintain or withhold clearance."""
    adjudicating = context.config.get("adjudication")
    file = context.work / RECORD
    require(not file.exists() and not file.is_symlink(), "The worker cannot publish decision records.")
    inventory_defect = (task.role == "graph_review" and result.outcome == "complete"
                        and result.data.get("verdict") == "completed_with_findings"
                        and any(f.get("kind") == "inventory" for f in result.data.get("findings", [])))
    def request_repair():
        return replace(result, outcome="needs_revision", retry_self=False, rework_category="inventory",
                       message="Correct the confirmed registry defects before freezing the source graph.",
                       data={**result.data, "verdict": "needs_revision"})
    submitted = result.outcome
    if inventory_defect and not adjudicating:
        result = request_repair()
    if not adjudicating and result.outcome != "needs_revision" and not last:
        return result
    record = {"job":task.id, "attempt":context.attempt, "inputs":inputs, "returns":last.get("returns",0),
              "previous_attempt":last.get("attempt"), "submitted":submitted, "category":result.rework_category,
              "session":result.session_id, "issues":[], "action":"closed" if result.outcome == "complete" else "hold"}
    for counter in ("census_preflights", "census_passages", "adjudicated_repairs", "registry_repairs", "review_sites", "fault_history", "pending_registry"):
        if counter in last:
            record[counter] = last[counter]
    if last:
        record["changed_inputs"] = sorted(key for key in set(inputs) | set(last["inputs"])
                                          if inputs.get(key) != last["inputs"].get(key))
        record["original_inputs"] = last.get("original_inputs",last["inputs"])
        record["response_inputs"] = {key:value for key,value in inputs.items() if
            key in {"inventory","statements","proofs","citations","literature","backtranslation"}
            or ("/proof:" in key or "/statement:" in key)}
        if result.outcome=="complete" and not adjudicating:
            record["closed_issue_ids"] = [r["id"] for r in last["issues"]]
    if adjudicating:
        record["issues"] = last["issues"]
        if last.get("linked_citation_return"):
            record["linked_citation_return"] = last["linked_citation_return"]
        record["action"] = "hold"
        record["adjudication_required"] = True
        try:
            require({**last, "current_inputs":inputs} == adjudicating, "Adjudication inputs changed.")
            require(load_json(inside(context.work, "dispute-request.json")) == adjudicating,
                    "The independent dispute assignment changed.")
            if (context.work / "dispute-brief.json").exists():
                require(load_json(inside(context.work, "dispute-brief.json")) == dispute_brief(adjudicating),
                        "The independent dispute brief changed.")
            # The controller's rejection envelope is not a second review. Keep
            # the actual cause and candidate without adjudicating invalid data.
            if result.outcome != "complete" and result.data.get("controller_error"):
                raise ContractError(result.data["controller_error"])
            response = inside(context.work, ANSWER)
            answer = load_json(response)
            fresh = result
            if result.reused_items:
                from ..components.scheduled_review import fresh_dispute_result
                fresh = fresh_dispute_result(task, context, result)
                record["retained_units"] = [row["node"] for row in result.reused_items]
                record["fresh_units"] = sorted({r["item"] for r in fresh.data["checks"]})
            validate_answer(answer, last, fresh, inputs=context.inputs)
            record["decisions"] = answer["decisions"]
            record.update(action="adjudicated", answer_sha256=file_binding(response)["sha256"], adjudication_required=False)
            if inventory_defect:
                from .registry_disputes import registry_route
                route = registry_route(last, context.inputs, result.data["findings"])
                record.update(route)
                if route.get("deferred_registry"):
                    held = set(route["deferred_registry"])
                    pending = {r["key"]:r for r in record.get("pending_registry", [])}
                    for finding in result.data["findings"]:
                        if digest(finding) in held:
                            key = digest([finding.get(k) for k in ("node","scope","component","step","use","source")])
                            pending[key] = dict(key=key, attempt=context.attempt, judge=result.session_id,
                                **{k:finding[k] for k in ("node","scope","component","step","use","source","claim") if finding.get(k)})
                    record["pending_registry"] = list(pending.values())
                if route["action"] == "revise":
                    result = request_repair()
        except (ContractError, OSError, ValueError, KeyError, TypeError) as error:
            record.pop("local_registry_hold", None)
            record.update(action="hold", adjudication_required=True, reason=str(error))
    elif result.outcome == "needs_revision":
        packet = None
        evidence = {"*": {k: v["manifest_sha256"] for k,v in inputs.items()}}
        if task.options.get("final_part"):
            from ..components.scheduled_review import PACKET, RECEIPT
            if (context.work / RECEIPT).is_file():
                evidence.update(load_json(context.work / RECEIPT)["bindings"])
            if task.options["final_part"] == "literature" and (context.work / PACKET).is_file():
                packet = load_json(context.work / PACKET)
        for name in ("inventory","interface_checks","proof_checks"):
            if name in context.inputs:
                data = context.inputs[name]["result"]["data"]
                for node in data.get("nodes", []):
                    if isinstance(node,dict) and "id" in node:
                        evidence[node["id"]] = digest(node)
                for key, value in data.get("node_bindings", {}).items():
                    evidence[key] = digest([evidence.get(key), value])
        rows = issues(task.id, result.data, packet=packet, evidence=evidence,
                      category=result.rework_category, message=result.message)
        review = task.role in REVIEWERS and not result.retry_self and bool(result.session_id) and bool(
            result.data.get("findings") or result.data.get("checks"))
        if review and task.role == "graph_review":
            bind_graph_returns(rows, context.inputs)
        if (task.role == "graph_review" and not result.session_id and not result.retry_self
                and set(result.data) == {"reason", "source_census_recheck"}):
            record.update(census_progress(last, result.data["source_census_recheck"]))
        else:
            record.update(issues=rows, returns=record["returns"]+1)
            if not task.role and not result.retry_self:
                record.update(machine_progress(rows, last))
            else:
                record.update(action=transition(rows, last, review=review))
            if review and task.role == "graph_review":
                from .registry_disputes import review_route
                record.update(review_route(last, context.inputs, result.data.get("findings", []), rows))
    if result.outcome == "complete" and record.get("pending_registry") and record["action"] != "hold":
        # Splitting a batch never closes its frozen negative findings. Require
        # independent current judgments on both the owner and its dependencies.
        checks = {(r["item"], r["aspect"]) for r in result.data.get("checks", [])
                  if r.get("decision") in {"consistent", "valid"} and r.get("reason", "").strip()}
        if all(result.session_id and row["judge"] not in {result.session_id, *result.additional_sessions} and
               {(row["node"], k) for k in ("inventory", "dependencies")} <= checks
               for row in record["pending_registry"]):
            record["rechecked_registry"] = record.pop("pending_registry")
        else:
            record.update(action="hold", reason="Missing independent resolution of deferred registry findings.")
    if record["action"]=="revise" and task.id=="citations":
        from .citation_disputes import remaining_source_questions
        if outstanding := remaining_source_questions(context,result,inputs):
            record.update(action="hold",source_questions=outstanding,
                          reason="The author still lacks the requested primary evidence. Supply the cited edition "
                                 "or start a manuscript revision. Open uses: "+
                                 ", ".join(sorted(outstanding["primary_documents"])))
    if record["action"] == "revise" and task.role=="final_review" and result.rework_category=="citation":
        from .citation_disputes import repeated
        if linked := repeated(task,context,result,inputs):
            record.update(action="adjudicate",linked_citation_return=linked)
    if record["action"] == "adjudicate":
        repeat = (record.get("trigger") == "same_obligation" if record.get("trigger") else
                  any(r.get("change") == "unchanged_basis" for r in record["issues"]))
        result = replace(result, retry_self=True, rework_category=None,
                         message=("Repeat objection. " if repeat else "Review checkpoint. ") +
                                 "Obtain a fresh adjudication on the same evidence.")
    if record["action"] == "hold":
        reason = record.get("reason") or result.message or "Unresolved obligation. Inspect the bound revision record."
        result = replace(result, outcome="blocked", retry_self=False, rework_category=None, message=reason)
    write_json(file, record)
    return result
