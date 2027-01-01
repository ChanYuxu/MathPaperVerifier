"""Independent origin recovery and coverage obligations for a revised graph."""
from pathlib import Path

from ..core.contracts import digest, load_json, require, Result, digest_without, manifest_hashes
from ..core.files import verify_tree, file_sha256
from ..core.policy import review_requirements
from ..core.review_reuse import sessions
from ..core.store import Store

COVERAGE = ("task_scope", "coverage")
POSITIVE = {"consistent","valid"}


def validated_adjudication(store, attempt, *, local_hold=False):
    """Normalize one verified full adjudication. Do not treat a repair as clearance."""
    from ..core.disputes import validate_answer, adjudication_request
    from .section_statements import wave_inputs

    receipt = store.held_graph(attempt) if local_hold else store.revision_submission(attempt, "graph_review")
    if not receipt:
        return None
    root = Path(receipt["artifact"])
    verify_tree(root, receipt["manifest"])
    result = receipt["result"]
    require(load_json(root/"component-result.json") == result and not result["synthetic"]
            and result["outcome"] == ("blocked" if local_hold else "needs_revision")
            and result["rework_category"] == (None if local_hold else "inventory"),
            "Unbound or non-repair adjudication.")
    decision = load_json(root/"revision-decision.json")
    request = load_json(root/"dispute-request.json")
    answer = load_json(root/"adjudication.json")
    context = load_json(root/"controller-context.json")
    require(decision["attempt"] == attempt and decision["action"] == ("hold" if local_hold else "revise")
            and decision["previous_attempt"] == request["attempt"] and request["job"] == "graph_review"
            and decision.get("adjudicated_repairs") == request.get("adjudicated_repairs", 0) + int(not local_hold)
            and not decision.get("adjudication_required")
            and decision["decisions"] == answer["decisions"] and adjudication_request(request)
            and request["current_inputs"] == context["inputs"] and request["issues"] == decision["issues"],
            "Graph dispute was not concluded against the recorded inputs.")
    require(file_sha256(root/"adjudication.json") == decision["answer_sha256"],
            "Changed adjudication answer.")
    observed = load_json(root/"usage-observation.json")
    sid = result["session_id"]
    inputs = wave_inputs(store, receipt)
    require(observed["completed"] and not observed["synthetic"] and sid and decision["session"] == sid
            and observed["sessions"] == [sid] and sessions(result) == {sid}
            and all(sid not in sessions(r["result"]) for r in inputs.values()),
            "Adjudication must have an observed independent reader.")
    candidate = result["data"]
    # Validate the pre-routing review exactly as core.disputes.conclude did.
    # The archived needs_revision verdict and all findings remain in force.
    if local_hold or decision.get("registry_repairs") or decision.get("adjudicated_repairs", 0) > 1:
        from ..core.registry_disputes import registry_route
        route = registry_route(request, inputs, candidate["findings"])
        require(all(decision.get(k) == v for k,v in route.items())
                and (not local_hold or route.get("local_registry_hold")),
                "The adjudicated repair frontier changed.")
    require(candidate["verdict"] == ("completed_with_findings" if local_hold else "needs_revision")
            and candidate["findings"]
            and decision["submitted"] == "complete", "Missing underlying review.")
    validate_answer(answer, request, Result({**candidate,"verdict":"completed_with_findings"},
                                           session_id=sid), inputs=inputs)
    expected = review_requirements("graph_review", inputs)
    checks = candidate["checks"]
    require(len(checks) == len(expected) and {(x["item"],x["aspect"]) for x in checks} == expected,
            "Incomplete adjudicator checklist.")
    from . import graph_adjudication as ga
    provenance = {}
    if any(name in receipt["manifest"]["files"] for name in (ga.PACKET,ga.ANSWER,ga.RECEIPT)):
        retained = ga.recover(store, root, attempt, request, inputs, sid,
                              {**candidate,"verdict":"completed_with_findings"})
        provenance = {"retained_checks":retained}
    # A local projection always preserves the objections, never the full-paper gate.
    return {"adjudication":{**provenance,"session":sid,"candidate":{**candidate, "verdict":"needs_revision"},"outcome":"needs_revision",
                              "rows":sorted(expected),"parent":request["attempt"]}}


def earlier_approvals(run, before, prior, current):
    """A reviewer whose edits were adopted cannot sign the revision.

    Use only an older independent positive on the SAME evidence, still positive
    at adjudication. A changed answer or owner vetoes it. Different support can
    be compared but never inherited.
    The normal comparison with the repaired evidence must still succeed.
    """
    from .section_clearance import load_graph_wave, SectionEvidence, wave_rows
    from .section_statements import wave_inputs
    from .graph_review import retained_checks, INVALID_AGGREGATE, NEW_OWNERS, OUTCOMES
    from . import review_state

    verdict = prior.get("adjudication")
    if not verdict or not verdict.get("parent"):
        return {}
    forbidden = set().union(*(sessions(v["result"]) for v in current.values()))
    if verdict["session"] not in forbidden:
        return {}
    store = Store(run)
    rec = store.revision_submission(verdict["parent"],"graph_review")
    if not rec or OUTCOMES not in rec["manifest"]["files"] or any(
            k in rec["manifest"]["files"] for k in (INVALID_AGGREGATE, NEW_OWNERS)):
        return {}
    verify_tree(Path(rec["artifact"]),rec["manifest"])
    old = wave_inputs(store,rec)
    outcomes, origin = load_graph_wave(rec,old)
    # An intervening change, even one later reverted, cannot be skipped.
    evidence = review_state.Snapshot(before)
    older = review_state.Snapshot(old)
    revised = review_state.Snapshot(current)
    review_state.load(({"id":rec["attempt"]},Path(rec["artifact"]),rec["manifest"],outcomes),old,older)
    eligible = retained_checks(old,before,outcomes,origin,analysis={},section_guard=True,
                               snapshots=(older,evidence))
    # A fresh comparison may use a historical baseline even when its former
    # section never cleared. This NEVER licenses retention. Re-read the
    # adjudicated findings, the source and every individual dependency.
    prior_rows, prior_matches, _ = wave_rows(SectionEvidence(old),outcomes,origin)
    if older.edition["intake"] != evidence.edition["intake"]:
        return {}
    from .graph_review import census_extension, check_owners
    from .census_references import verified_reading, affected
    excluded = set()
    role_changes = {}
    if (older.edition != evidence.edition and not census_extension(
            old["independent_inventory"],before["independent_inventory"])):
        edits = verified_reading(old["independent_inventory"],before["independent_inventory"],
                                 older.edition["intake"])
        if not edits:
            return {}
        excluded = affected(edits,older,evidence,prior_rows.keys() & review_requirements("graph_review",before),
                            check_owners(old,prior_matches),check_owners(before,prior_matches))
        if not excluded:
            return {}
        for ref in sorted(edits):
            role_changes[ref] = {"before":older.observed_references[ref],
                                 "after":evidence.observed_references[ref]}
    for batch in outcomes.values():
        for check in batch["candidate"]["checks"]:
            k = (check["item"],check["aspect"])
            if k in eligible or check["decision"] not in POSITIVE:
                continue
            if k in excluded and (k[0] in role_changes or k[0]=="task_scope"
                                  or k[0].startswith("census-section:")):
                continue
            match = prior_matches.get(k[0].removeprefix("census:")) if k[0].startswith("census:") else None
            binding = older.binding(k,match,census_prefix=True)
            if binding and binding == evidence.binding(k,match,census_prefix=True):
                eligible[k] = {"key":list(k),"reviewer":prior_rows[k]["reviewer"],"match":match,
                               "check":check, "compare_only":True}
    latest = verdict["candidate"]
    recent = {(r["item"],r["aspect"]):r for r in latest["checks"]}
    matches = {r["observed"]:r for r in latest["matches"]}
    recovered = {}
    preserved = {tuple(r["key"]) for r in verdict.get("retained_checks",[])}
    for key,row in eligible.items():
        if key in preserved:
            continue
        if key in excluded:
            # Each secondary use of a re-read citation stays open. An older
            # independent reading is comparison material only, even if the
            # edited reference itself happened to keep the same role.
            from .graph_delta import compare_item
            previous_binding = older.binding(key,row["match"],census_prefix=True)
            if (key[0] in role_changes or key[1] not in {"coverage","dependency_role"}
                    or key[1]=="coverage" and not row.get("match")
                    or compare_item(evidence,revised,key,row["match"])[0]!="context"
                    or not previous_binding or previous_binding!=evidence.binding(key,row["match"],census_prefix=True)):
                continue
            row = {**row,"compare_only":True,"role_changes":role_changes}
        sid = row["reviewer"]["session"]
        if (key not in recent or sid in forbidden or sid==verdict["session"]
                or recent[key]["decision"]!=row["check"]["decision"]):
            continue
        match = row["match"]
        if match:
            new = matches.get(match["observed"])
            from .graph_witness import compare_readers, same_selection, comparison_after_context
            if not same_selection(match,new) or match["checks"] != new["checks"]:
                mode = compare_readers(older,evidence,revised,match,new)
                if mode is None:
                    comparison = comparison_after_context(older,evidence,revised,match,new)
                    if not comparison:
                        continue
                    row = {**row,"context_pair":comparison}
                    mode = "selection"
                row = {**row,"compare_only":True}
                if mode == "selection":
                    # The editor supplies comparison material only. A new
                    # independent reader must explicitly choose and explain.
                    row["alternative"] = {"session":verdict["session"], "match":new, "check":recent[key]}
        if evidence.binding(key,match,census_prefix=True) is None:
            continue
        recovered[key] = row
    return recovered


def impact_packet(carry, analysis, inputs):
    """The global coverage reviewer must independently audit every deferred ID."""
    group = [row for row in carry.values() if row.get("coverage_guard")]
    if not group:
        return None
    items = [{"id":i, "key":r["key"], "node":r["node"], "binding":r["binding"],
              "reviewer":r["reviewer"], "check":r["check"], "match":r["match"],
              **({"support_paths":r["support_paths"]} if r.get("support_paths") else {})}
             for i,r in enumerate(sorted(group,key=lambda v:v["key"]),1)]
    body = {"inputs":manifest_hashes(inputs),
            "sections":analysis.get("open_sections",[]),"items":items}
    return {**body,"sha256":digest(body)}


def validate_impact(packet, answer):
    require(packet["sha256"] == digest_without(packet, "sha256"),
            "Stale coverage-impact packet.")
    require(isinstance(answer,dict) and answer.get("sha256")==packet["sha256"]
            and isinstance(answer.get("confirmed"),list)
            and all(type(k) is int for k in answer["confirmed"])
            and sorted(answer["confirmed"])==[r["id"] for r in packet["items"]]
            and isinstance(answer.get("reason"),str) and answer["reason"].strip(),
            "Missing, duplicated or stale coverage-impact decisions. Re-read coverage-impact.json.")
    expected = {}
    for item in packet["items"]:
        for owner in {r[0] for r in item.get("support_paths", [])}:
            expected.setdefault(owner, []).append(item["id"])
    details = answer.get("paths", [])
    require(isinstance(details, list) and len(details) == len(expected),
            "Review every transferred path with its owner.")
    for row in details:
        require(isinstance(row, dict) and isinstance(row.get("owner"), str)
                and isinstance(row.get("ids"), list) and all(type(i) is int for i in row["ids"])
                and expected.pop(row["owner"], None) == sorted(row["ids"])
                and isinstance(row.get("effect"), str) and row["effect"].strip(),
                "Missing, duplicated or misassigned path comparison.")


def confirm_impact(packet, answer, result):
    """One explicit confirmation per key. A dissent must return for repair."""
    validate_impact(packet, answer)
    require(result.outcome=="complete" and not result.prior_producers
            and result.session_id and not result.synthetic and not result.origin
            and not result.continuation and not result.reused_items and not result.additional_sessions
            and result.session_id not in {r["reviewer"]["session"] for r in packet["items"]}
            and any((x["item"],x["aspect"])==COVERAGE and x["decision"] in POSITIVE
                    for x in result.data["checks"]),
            "Coverage impact requires an independent positive task-scope reading.")
