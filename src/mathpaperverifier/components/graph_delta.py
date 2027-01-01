"""Upstream changes are fresh mathematical questions, even on identical local evidence."""
from collections import Counter, defaultdict
from copy import deepcopy
import json

from ..core.contracts import digest, digest_without, index_by_id, load_json, require
from ..core.schemas import TEXT, arr, obj, validate
from . import graph_witness, graph_consequences

PACKET = "graph-context-changes.json"
BRIEF = "graph-context-brief.jsonl"
RECEIPT = "checks/graph-context-confirmations.json"
POSITIVES = {"consistent", "valid"}
NUMBER = {"type":"integer","minimum":1}
CONFIRM = obj({"consequence":obj({"owner":TEXT, "path":NUMBER, "roots":arr(TEXT),
                                 "adverse":arr(NUMBER), "objections":arr(TEXT)}),
               "group": {"type": "integer", "minimum": 1}, "reason": TEXT,
               "rows": {"type": "array", "minItems": 1, "items": obj({
                   "id": {"type": "integer", "minimum": 1}, "decision": {"enum": sorted(POSITIVES)},
                   "witness": obj({"checks":arr(TEXT), "reason":TEXT}),
                   "local": obj({"objections":arr(TEXT),"reason":TEXT}),
                   "roles": obj({"references":arr(TEXT),"reason":TEXT})}, ["id","decision"])}}, ["group","reason","rows"])


def split_context(evidence, key, match, *, shared=None):
    """Expose common context for fresh decisions, retaining all scope fields."""
    raw = evidence.evidence_for(key, match)
    if not raw:
        return None
    paired = key[1] == "dependency_role" and key[0] in evidence.reference_occurrences
    rows = raw[1] if paired else [raw]
    local = [raw[0]] if paired else []
    contexts = []
    for row in rows:
        if not row or not row[-1] or "statements" not in row[-1]:
            return None
        other = {k:v for k,v in row[-1].items() if k != "statements"}
        if "scope" in other:
            other["scope"] = {k:v for k,v in other["scope"].items() if k != "excluded"}
        if shared is not None:
            # Keep material, problem and contribution changes explicit. A
            # changed use, selected check, clause, citation role, premise,
            # section or source location is still a new local reading.
            shared.append({k:other.pop(k) for k in ("materials","contributions","problems") if k in other})
        local.append([*row[:-1], other])
        contexts.append(index_by_id(row[-1]["statements"]))
    return evidence.exact_evidence(local), contexts, [r[-1].get("scope",{}).get("excluded") for r in rows]


def compare_item(old, new, key, match, *, separate_shared=False):
    eligible = separate_shared and (key[1]=="dependency_role" or key[1]=="coverage" and match
                  and match["node"] and match["checks"] and old.observations[match["observed"]]["kind"] in
                  {"node","step","clause"})
    left, right = ([], []) if eligible else (None, None)
    before = split_context(old, key, match, shared=left)
    after = split_context(new, key, match, shared=right)
    if not before or not after:
        return "unbound", []
    if before[0] != after[0] or len(before[1]) != len(after[1]):
        return "local", []
    differences = []
    if eligible:
        for index,(a,b) in enumerate(zip(left, right, strict=True)):
            if a.keys() != b.keys() or not all(isinstance(v,list) for v in [*a.values(),*b.values()]):
                return "local", []
            for field in sorted(a):
                if old.exact_evidence(a[field]) != new.exact_evidence(b[field]):
                    differences.append(dict(occurrence_index=index,node=None,kind="shared_registry",
                        before={field:a[field]},after={field:b[field]},changed_fields=[field]))
    # This is a *new reading* of each consumer. The complete original and
    # changed exclusions remain part of the full binding; they can never
    # pass via exact reuse. Section headings and the authorized scope still
    # use the ordinary full-review path on any change.
    for index,(a,b) in enumerate(zip(before[2], after[2], strict=True)):
        if old.exact_evidence(a) == new.exact_evidence(b):
            continue
        if not isinstance(a,list) or not isinstance(b,list):
            return "local", []
        differences.append({"occurrence_index":index, "node":None, "kind":"exclusions",
                            "before":{"excluded":a}, "after":{"excluded":b}, "changed_fields":["excluded"]})
    for index, (a, b) in enumerate(zip(before[1], after[1], strict=True)):
        for nid in sorted(a.keys() | b.keys()):
            if old.exact_evidence(a.get(nid)) == new.exact_evidence(b.get(nid)):
                continue
            fields = sorted(set(a.get(nid, {})) | set(b.get(nid, {})))
            differences.append({"occurrence_index": index, "node": nid, "before": a.get(nid), "after": b.get(nid),
                                "changed_fields": [f for f in fields if a.get(nid, {}).get(f) != b.get(nid, {}).get(f)]})
    return ("context" if differences else "unchanged"), differences


def resolution_key(finding):
    # The merge can give a PDF issue a stable controller ID. No other
    # field may differ when resolving its original reviewer identity.
    return digest_without(finding, "id")


def objection_scope(row, objections):
    """Identify a shared reason for *fresh* consideration. Never authorize reuse."""
    if (row["reason"] != "unchanged" or row["key"][1] != "dependency_role"
            or set(row["guards"]) not in ({"owner_objection"}, {"reference_objection"})):
        return []
    owners = [row["owner"]] if row["owner"] else row.get("reference_owners", [])
    issues = [finding for nid in dict.fromkeys(owners) for finding in objections.get(nid, [])]
    # No unlocated, unnamed or unbound issues in this shortened reading.
    if not issues or any(not all(f.get(k) for k in ("id", "source", "claim", "node")) for f in issues):
        return []
    return [{"id": f["id"], "node": f["node"], "finding_sha256": digest(f),
             "content_sha256": resolution_key(f)} for f in issues]


def compare_reviews(old, new, checks, matches, origins, owners, after_owners,
                    forbidden, current, retained, forced, prefix, local_findings, veto, *, objections=None,
                    section_rows=(), sections=None, handoff=(), separate_shared=False, challenges=None):
    rows, candidates, changes, contested = [], {}, {}, {}
    section_issues = {digest(f):f for issues in (sections or {}).values() for f in issues}
    section_refs = [{"id":f["id"],"node":f["node"],"finding_sha256":stamp,"content_sha256":resolution_key(f)}
                    for stamp,f in sorted(section_issues.items())] if all(
        all(f.get(k) for k in ("id","node","source","claim")) for f in section_issues.values()) else []
    for key in sorted(current):
        item, aspect = key
        node = owners.get(key)
        match = matches.get(item[7:]) if aspect == "coverage" and item.startswith("census:") else None
        row = {"key": list(key), "owner": node, "mode": "full"}
        if item in old.reference_occurrences:
            row["reference_owners"] = sorted({r["node"] for r in old.reference_occurrences[item]})
        rows.append(row)
        if key in retained:
            row.update(reason="exact", mode="retained")
            continue
        prior = checks.get(key)
        if not prior:
            row.update(reason="new")
            continue
        row["previous_decision"] = prior["decision"]
        if prior["decision"] not in POSITIVES:
            row.update(reason="nonpositive")
            continue
        origin = origins[key]
        reason, difference = compare_item(old, new, key, match, separate_shared=separate_shared)
        if any(r.get("kind")=="shared_registry" for r in difference):
            row["shared_registry_changed"] = True
        row["reason"] = reason
        row["guards"] = [label for label, applies in (
            ("reconciliation", key in forced), ("owner_changed", after_owners.get(key) != node),
            ("owner_objection", node in veto), ("located_objection", old.has_local_finding(key, node, match, local_findings)),
            ("reference_objection", any(r["node"] in veto for r in old.reference_occurrences.get(item, ()))),
            ("independence", not origin.get("session") or origin["session"] in forbidden)) if applies]
        issues = objection_scope(row, objections or {})
        # These previously positive rows have still been assigned for
        # independent review. Share only the explanation for the common
        # section objection, with an explicit fresh decision on every ID.
        guards = set(row["guards"])
        # An unchanged reference can have *both* a section and an owner
        # objection. Require the union, not two rounds or just one reason.
        extra = guards - {"reconciliation"}
        owner_issues = objection_scope({**row, "guards": sorted(extra)}, objections or {}) if extra else []
        # A section objection and a local objection used to discard the
        # independent baseline even with byte-identical local mathematics.
        # Show it only for a *fresh*, individually justified owner decision.
        owner_review = None
        if (not owner_issues and key in section_rows and "reconciliation" in guards
                and extra in ({"owner_objection"},{"reference_objection"})
                and aspect in {"inventory","dependencies","dependency_role","coverage"}
                and reason=="context" and section_refs
                and (aspect!="coverage" or match and old.observations[match["observed"]]["kind"]
                     in {"node","clause","step"})):
            targets = set(row.get("reference_owners",[])) or ({node} if node else set())
            if len(targets)==1:
                target = next(iter(targets))
                local = (objections or {}).get(target,[])
                if local and all(f.get("node")==target and f.get("id") and f.get("source")
                                 and f.get("claim") for f in local):
                    owner_issues = [dict(id=f["id"], node=target, finding_sha256=digest(f),
                                         content_sha256=resolution_key(f)) for f in local]
                    owner_review = target
        trace = None
        if (challenges and key in section_rows and section_refs and not owner_issues
                and "reconciliation" in guards and extra in ({"owner_objection"},{"reference_objection"})
                and reason in {"unchanged","context"} and challenges.findings
                and all(all(f.get(k) for k in ("node","id","source","claim")) for f in challenges.findings)):
            trace = challenges.propose(row, match, key, difference)
            if trace:
                owner_issues = [dict(id=f["id"],node=f["node"],finding_sha256=digest(f),
                                     content_sha256=resolution_key(f)) for f in challenges.findings
                                if key in handoff or f["node"] in trace["roots"]]
        section = (key in section_rows and "reconciliation" in guards and (not extra or owner_issues or trace)
                   and bool(section_refs) and reason in {"unchanged","context"} and item != "task_scope"
                   and not item.startswith("census-section:"))
        if section:
            issues = list({f["content_sha256"]:f for f in [*section_refs, *owner_issues]}.values())
        # A repaired upstream definition can put its users under an owner
        # veto. Keep the veto. Reopen the local decision individually and
        # read ALL adjudicated objections, including those upstream.
        reopened = (key in handoff and reason=="context" and guards in
                    ({"owner_objection"},{"reference_objection"})
                    and (aspect=="dependency_role" or match and match["node"]==node)
                    and (node or len(set(row.get("reference_owners",[])))==1))
        compare_only = (key in handoff and not guards and reason in {"unchanged","context"}) or reopened
        if compare_only:
            pending = [f for records in (objections or {}).values() for f in records]
            if not pending or any(not all(f.get(k) for k in ("id","node","source","claim")) for f in pending):
                continue
            issues = [{"id":f["id"],"node":f["node"],"finding_sha256":digest(f),
                       "content_sha256":resolution_key(f)} for f in pending]
            if reopened:
                owner_review = node or row["reference_owners"][0]
        if not difference and not issues:
            continue
        group = (digest({"sections":sorted(sections),"issues":issues,"context":difference}) if section else
                 digest({"objections": issues}) if issues else digest(difference))
        if compare_only:
            group = digest({"handoff":issues, "context":difference})
        if trace:
            guard_key = "paired_reference" if trace["family"][0]=="reference" else row["guards"]
            group = digest({"base":group,"trace":{k:v for k,v in trace.items() if k!="support"},
                            "decision":prior["decision"],"guards":guard_key,
                            "prior_mandate":key in handoff})
        row["change"] = group
        row["changed_statements"] = sorted({r["node"] for r in difference if r["node"] is not None})
        if any(r.get("kind") == "exclusions" for r in difference):
            row["exclusions_changed"] = True
            # A section complaint and a changed exclusion often describe the
            # very same edit. Give the independent reader both versions and
            # all objections once, still requiring a fresh answer per use.
            # Never carry a verdict, override another guard or infer coverage.
            local_scope_delta = (section and guards == {"reconciliation"}
                                 and not compare_only and not trace and issues
                                 and all(d.get("kind") == "exclusions" for d in difference))
            if row["guards"] and not local_scope_delta:
                continue
        if ((key in forced and not section) or after_owners.get(key) != node or "independence" in row["guards"]
                or "located_objection" in row["guards"] or not origin.get("attempt") or not origin.get("artifact_sha256")
                or not (prior.get("reason") or "").strip() or match and (not match["node"] or not (match["reason"] or "").strip())):
            continue
        if match and not set(match["checks"]) <= {c["id"] for c in new.nodes[match["node"]]["required_checks"]}:
            continue
        # The current reviewer must consider the objection together with the
        # actual before/after statements for every affected consumer.
        prior_binding = old.binding(key, match, census_prefix=prefix)
        current_binding = new.binding(key, match, census_prefix=prefix)
        if not prior_binding or not current_binding or (prior_binding == current_binding) != (not difference):
            continue
        if issues:
            contested[group] = issues
        changes[group] = difference
        row["mode"] = "objection_review" if issues else "context_review"
        if section:
            row["sections"] = sorted(sections)
        if trace:
            row["consequence"] = trace["owner"]
            row["challenge_roots"] = trace["roots"]
        witness = graph_witness.authorize(old,new,match) if match and not difference and not trace else None
        candidates[key] = {"change": group, "previous": prior, "previous_match": match,
                           **({"owner_review":owner_review} if (section or reopened) and owner_review else {}),
                           **({"witness_basis":witness} if witness else {}),
                           **({"consequence":trace, "prior_mandate":key in handoff} if trace else {}),
                           "origin": origin, "guards": row["guards"],
                           **({"sections":row["sections"]} if section else {}),
                           **({"handoff":True} if compare_only else {}),
                           "previous_binding": prior_binding, "current_binding": current_binding}
    return {"rows": rows, "candidates": candidates, "changes": changes, "contested": contested,
            "counts": dict(Counter(row["mode"] for row in rows))}


def assignment_diagnostics(inputs, prior, assigned, retained):
    """Describe a full reassignment after the controller's reuse decision.

    A veto can short-circuit evidence comparison. Never call two items
    unchanged just because their checklist IDs are the same.
    """
    from ..core.review_reuse import sessions
    forbidden = set().union(*(sessions(row["result"]) for row in inputs.values()))
    prior_checks = {}
    open_scope = []
    for record in prior.values():
        origins = {tuple(row["key"]): row["reviewer"]["session"] for row in record.get("retained_checks", [])}
        for check in record["candidate"].get("checks", []):
            item, aspect, decision = check["item"], check["aspect"], check["decision"]
            key = (item,aspect)
            prior_checks[key] = decision, origins.get(key,record.get("session"))
            if (aspect == "coverage" and (item == "task_scope" or item.startswith("census-section:"))
                    and decision not in POSITIVES):
                open_scope.append({"item":item,"decision":decision})
    rows = []
    for name, batch in sorted(assigned.items()):
        for key in sorted(batch):
            previous = prior_checks.get(key)
            guards = []
            if previous and (not previous[1] or previous[1] in forbidden):
                guards.append("independence")
            if previous and previous[0] not in POSITIVES:
                guards.append("prior_not_positive")
            if open_scope:
                guards.append("coverage_open")
            rows.append({"key":list(key), "scope":name, "mode":"full", "guards":guards,
                         "reason":"no_item_clearance" if previous else "new",
                         "previous_decision":previous[0] if previous else None})
    for name, record in sorted(retained.items()):
        rows.extend({"key":list(key), "scope":name, "mode":"retained", "reason":"exact_scope"}
                    for key in record["rows"])
    return {"counts":dict(Counter(r["mode"] for r in rows)), "rows":rows, "unresolved_scope_rows":open_scope,
            "comparison":"scope_only", "fresh_guards":dict(Counter(g for r in rows for g in r.get("guards", [])))}


def packet(analysis, index, manifests, *, findings=()):
    """Share exact statement deltas within one assignment, retaining each item."""
    candidates = analysis.get("candidates", {})
    shared = defaultdict(list)
    evidence = {}
    available = defaultdict(list)
    for finding in findings:
        available[resolution_key(finding)].append(finding)
    resolved = {}
    for change, items in analysis.get("contested", {}).items():
        if all(len(available[f["content_sha256"]]) == 1 for f in items):
            resolved[change] = [{**f, "id": row["id"], "finding_sha256": digest(row)}
                                for f in items for row in available[f["content_sha256"]]]
    for r in index["rows"]:
        key = (r["item"], r["aspect"])
        if choice := candidates.get(key):
            if choice["change"] in analysis.get("contested", {}) and choice["change"] not in resolved:
                continue  # Otherwise require the full, fresh decision.
            shared[choice["change"]].append({"id": r["id"], **{k: v for k, v in choice.items() if k != "change"}})
    if not shared:
        return None
    groups = []
    role_changes, traces = {}, {}
    for number, (change, rows) in enumerate(sorted(shared.items()), 1):
        for item in rows:
            if trace := item.get("consequence"):
                if trace.get("support"):
                    item["support"] = trace["support"]
                    trace = {k:v for k,v in trace.items() if k!="support"}
                require(traces.setdefault(number, trace)==trace, "Conflicting consequence evidence.")
                item["consequence"] = True
            if changes := item.pop("role_changes",None):
                for key,value in changes.items():
                    require(role_changes.setdefault(key,value)==value,"Conflicting census editions.")
                item["reopened_roles"] = sorted(changes)
        refs = []
        for entry in analysis["changes"][change]:
            record = {k: v for k, v in entry.items() if k != "occurrence_index"}
            token = digest(record)
            if token not in evidence:
                evidence[token] = {"id": len(evidence) + 1, **record}
            refs.append({"statement_change": evidence[token]["id"], "occurrence_index": entry["occurrence_index"]})
        group = {"group": number, "changes": refs, "items": rows}
        if rows[0].get("handoff"):
            group["handoff"] = True
        if rows[0].get("sections"):
            group["sections"] = rows[0]["sections"]
        if issues := resolved.get(change):
            group["objections"] = issues
        groups.append(group)
    routes = graph_consequences.pack(groups, traces)
    payload = {"schema": "mpv-graph-context-review/1", **routes, "inputs": manifests,
               "checklist_sha256": index["sha256"], "statement_changes": list(evidence.values()), "groups": groups}
    if any(g.get("objections") for g in groups):
        payload["prior_findings_sha256"] = digest(findings)
    if role_changes:
        payload["role_changes"] = role_changes
    return {**payload, "sha256": digest(payload)}


def validate_objections(work, packet):
    from ..core.files import inside
    if not any(g.get("objections") for g in packet["groups"]):
        return
    try:
        findings = load_json(inside(work, "prior-graph-findings.json"))
    except (OSError, ValueError):
        findings = None
    require(isinstance(findings, list) and digest(findings) == packet.get("prior_findings_sha256"),
            "Missing or changed prior objections for the assigned reference review.")
    indexed = {digest(f): f for f in findings}
    for group in packet["groups"]:
        for issue in group.get("objections", []):
            record = indexed.get(issue["finding_sha256"])
            require(record and (record["node"], record["id"]) == (issue["node"], issue["id"])
                    and resolution_key(record) == issue["content_sha256"],
                    "The assigned objection is absent from the bound review record.")


def write_brief(work, changes):
    """Keep source passages and judgments readable without repeating all provenance fields."""
    from .graph_brief import brief_value
    lines = [{"context_sha256": changes["sha256"], "checklist_sha256": changes["checklist_sha256"],
              "guide": "Changed fields only. A null side means absent from this context. Check every consumer and objection. "
                       "Items give [checklist ID, earlier decision, earlier reason, earlier match, cautions]. "
                       "Full statement snapshots, occurrence indices and provenance are in " + PACKET}]
    if changes.get("role_changes"):
        lines.append({"census_rereading":changes["role_changes"]})
    for entry in changes.get("adverse", []):
        lines.append({"adverse":entry["number"], **(entry.get("check") or
                     {"item":entry["item"], "aspect":entry["aspect"], "independent_read":True})})
    for path in changes.get("paths", []):
        lines.append({"path":path["number"], "owner":path["owner"], "roots":path["roots"],
                      "before":path["before"], "after":"same" if path["after"]==path["before"] else path["after"],
                      "adverse_ids":path["adverse"]})
    for entry in changes["statement_changes"]:
        def fields(side):
            statement = entry[side]
            if statement is None:
                return None
            return {k: brief_value(statement.get(k)) for k in entry["changed_fields"]}
        lines.append({"change": entry["id"], "node": entry["node"], "before": fields("before"), "after": fields("after"),
                      **({"kind":entry["kind"]} if entry.get("kind") else {})})
    for group in changes["groups"]:
        alternatives = []
        for item in group["items"]:
            if other := item.get("alternative"):
                match, check = other["match"], other["check"]
                alternatives.append([item["id"], {**match,"reason":graph_witness.reading_reason(check,match)},
                                     check["reason"]])
        lines.append({"group": group["group"], "changes": group["changes"],
                      **({"consequence":group["consequence"], "ids":[r["id"] for r in group["items"]],
                          "prior_mandate":group["items"][0]["prior_mandate"],
                          "separate_support":[[i["id"],i["support"]] for i in group["items"] if i.get("support")]}
                         if group.get("consequence") else {}),
                      **({"reopened_roles":[[q["id"],q["reopened_roles"]] for q in group["items"]
                                             if q.get("reopened_roles")]}
                         if any(q.get("reopened_roles") for q in group["items"]) else {}),
                      **({"local_reviews":[[q["id"],q["owner_review"]] for q in group["items"]
                                            if q.get("owner_review")]}
                         if any(q.get("owner_review") for q in group["items"]) else {}),
                      **({"handoff":True} if group.get("handoff") else {}),
                      **({"sections": group["sections"]} if group.get("sections") else {}),
                      **({"objections": [[r["node"], r["id"]] for r in group["objections"]]} if group.get("objections") else {}),
                      **({"alternative_support": alternatives} if alternatives else {}),
                      "items": [[item["id"], item["previous"]["decision"], item["previous"]["reason"],
                                 item["previous_match"], item["guards"]] for item in group["items"]]})
    with (work / BRIEF).open("w", encoding="utf-8") as output:
        for line in lines:
            output.write(json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n")


def extend_schema(transport):
    extended = []
    for variant in transport["anyOf"]:
        if "checklist_sha256" in variant["properties"]:
            extended.append(obj({**variant["properties"], "context_sha256": TEXT, "context_reviews": arr(CONFIRM)},
                                [*variant["required"], "context_sha256", "context_reviews"]))
    return {"anyOf": [*transport["anyOf"], *extended]}


def expand(result, expected, index, *, inputs=None, evidence=None):
    """Only expressly re-decided IDs can retain a rationale on the new snapshot."""
    if "context_reviews" not in result:
        require("context_sha256" not in result, "Missing context review decisions.")
        return result, []
    require(expected and expected["sha256"] == digest_without(expected, "sha256")
            and expected["checklist_sha256"] == index["sha256"] == digest(index["rows"])
            and result.get("context_sha256") == expected["sha256"], "Changed graph review context.")
    groups = {g["group"]: g for g in expected["groups"]}
    keys = {row["id"]: (row["item"], row["aspect"]) for row in index["rows"]}
    value = deepcopy(result)
    value.pop("context_sha256")
    used = {(r["item"], r["aspect"]) for r in value["checks"]}
    observed = {m["observed"] for m in value["matches"]}
    ev = None
    receipts = value.pop("context_reviews")
    for review in receipts:
        validate(review, CONFIRM)
        group = groups.get(review["group"])
        require(group and review["reason"].strip(), "An explicit source-context reassessment needs evidence.")
        graph_consequences.validate_answer(review, group, expected)
        choices = index_by_id(group["items"])
        for decision in review["rows"]:
            key = keys.get(decision["id"])
            candidate = choices.get(decision["id"])
            require(key and candidate and key not in used, "Foreign or repeated context review ID.")
            prior = candidate["previous"]
            issues = group.get("objections")
            local = decision.get("local")
            owner = candidate.get("owner_review")
            roles = decision.get("roles")
            if requested := candidate.get("reopened_roles"):
                require(group.get("handoff") and group["changes"] and roles and roles["reason"].strip()
                        and roles["references"]==requested==sorted(expected.get("role_changes",{}))
                        and key[0] not in requested,
                        "Explicitly reassess each reopened role against its use and revised context.")
            else:
                require(roles is None,"Foreign census re-reading.")
            if owner:
                guards = set(candidate["guards"])
                section_guard = (group.get("sections") and "reconciliation" in guards
                                 and any(f["node"]==owner for f in issues or ()))
                repair_guard = group.get("handoff") and candidate.get("handoff") and "reconciliation" not in guards
                require((section_guard or repair_guard) and group["changes"] and issues
                        and guards-{"reconciliation"} in ({"owner_objection"},{"reference_objection"})
                        and local and local["reason"].strip()
                        and local["objections"] == [f["id"] for f in issues],
                        "A contested local judgment needs fresh evidence and every assigned objection in order.")
            else:
                require(local is None,"Unexpected local objection decision.")
            if subjects := group.get("sections"):
                require(issues and subjects == candidate.get("sections")
                        and (owner or (candidate.get("consequence") and group.get("consequence")
                                       and set(candidate["guards"]) in ({"reconciliation","owner_objection"},
                                                                        {"reconciliation","reference_objection"}))
                             or candidate["guards"] == ["reconciliation"] or (
                            key[1] == "dependency_role" and not group["changes"] and
                            set(candidate["guards"]) in ({"reconciliation","owner_objection"},
                                                         {"reconciliation","reference_objection"})))
                        and prior["decision"] in POSITIVES and key[0] != "task_scope"
                        and not key[0].startswith("census-section:") and all(
                            f["id"] and f["node"] and f["finding_sha256"] for f in issues)
                        and (candidate["previous_binding"] != candidate["current_binding"]) == bool(group["changes"]),
                        "A section reassessment needs the original objections and matching local evidence.")
            elif group.get("handoff"):
                require(issues and candidate.get("handoff") and (not candidate["guards"] or owner)
                        and key[0]!="task_scope" and not key[0].startswith("census-section:")
                        and all(f["id"] and f["node"] and f["finding_sha256"] for f in issues)
                        and (candidate["previous_binding"] != candidate["current_binding"]) == bool(group["changes"]),
                        "Incomplete independent comparison across adjudication.")
            elif issues:
                require(not group["changes"] and key[1] == "dependency_role"
                        and set(candidate["guards"]) in ({"owner_objection"}, {"reference_objection"})
                        and all(f["id"] and f["node"] and f["finding_sha256"] for f in issues)
                        and candidate["previous_binding"] == candidate["current_binding"],
                        "An objection reassessment requires the exact contested reference.")
            else:
                require(group["changes"] and candidate["previous_binding"] != candidate["current_binding"],
                        "An upstream reassessment requires a changed context.")
            require(key == (prior["item"], prior["aspect"]) and prior["decision"] == decision["decision"]
                    and candidate["previous_binding"] and candidate["current_binding"],
                    "Submit a changed judgment through the regular explicit form.")
            used.add(key)
            prefix = ("Objections reviewed (" + ", ".join(f["id"] for f in issues) + "): ") if issues else ""
            if cause := review.get("consequence"):
                prefix += ("Consumer " + cause["owner"] + " via " + ", ".join(cause["roots"]) + ". ")
            if subjects:
                prefix = "Sections reconsidered (" + ", ".join(subjects) + "). " + prefix
            if local:
                prefix += "Local assessment of " + owner + ": " + local["reason"].strip() + " "
            if roles:
                prefix += "Citation uses revisited (" + ", ".join(requested) + "): " + roles["reason"].strip() + " "
            if candidate.get("alternative"):
                require("witness" in decision, "Compare both selections and give an explicit witness or a full reading.")
            if "witness" in decision:
                from .graph_evidence import ReviewEvidence
                match = candidate["previous_match"]
                pair = candidate.get("context_pair")
                require(inputs and match and prior["decision"] in POSITIVES and candidate.get("witness_basis")
                        and (not group["changes"] or pair and group.get("handoff"))
                        and (subjects or group.get("handoff")) and key==("census:"+match["observed"],"coverage")
                        and match["observed"] not in observed, "An evidence-only vote needs the same bound observation.")
                if ev is None:
                    ev = ReviewEvidence(inputs)
                if pair:
                    other = candidate.get("alternative",{}).get("match")
                    changed = index_by_id(expected["statement_changes"])
                    entries = [dict({k:v for k,v in changed[r["statement_change"]].items() if k!="id"},
                                    occurrence_index=r["occurrence_index"]) for r in group["changes"]]
                    require(group.get("handoff") and entries and digest(entries)==pair["change_sha256"]
                            and pair["current"]==candidate["witness_basis"] and other
                            and graph_witness.basis(ev,other)==pair["alternate"]
                            and pair["alternate"]["claim"]==pair["current"]["claim"]
                            and pair["original"]["claim"]==pair["other"]["claim"],
                            "Reassess the changed context and both current selections.")
                chosen, trace = graph_witness.assess(ev, match, candidate["witness_basis"], decision["witness"])
                if evidence is not None:
                    evidence.append({"id":decision["id"], "reader":candidate["origin"], **trace,
                                     **({"alternative_sha256":digest(candidate["alternative"])}
                                        if candidate.get("alternative") else {})})
                observed.add(match["observed"])
                value["matches"].append(chosen)
                value["checks"].append({**prior, "reason":prefix + review["reason"].strip()})
                continue
            explanation = prefix + review["reason"].strip() + " Earlier item evidence: "
            value["checks"].append({**prior, "decision": decision["decision"], "reason": explanation + prior["reason"]})
            if match := candidate["previous_match"]:
                require(key == ("census:" + match["observed"], "coverage") and match["observed"] not in observed,
                        "Wrong or repeated source observation in context review.")
                observed.add(match["observed"])
                value["matches"].append({**match, "reason": explanation + match["reason"]})
    require(used == set(keys.values()) and len(value["checks"]) == len(used),
            "Decide every assigned graph row exactly once, including exceptions.")
    return value, receipts
