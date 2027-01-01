"""A dispute has one new judge. Its complete evidence ledger can have many readers."""
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
import json

from ..core.contracts import digest, load_json, require, write_json
from ..core.files import inside, verify_tree, read_json_at
from ..core.policy import (graph_match_binding, review_requirements, validate_graph_matches,
                           validate_review_disposition)
from ..core.review_reuse import sessions
from ..core.schemas import SCHEMAS, validate
from ..core.store import Store
from . import graph_review as gr, graph_witness, graph_impact, graph_local
from .section_clearance import load_graph_wave, SectionEvidence, wave_rows
from .section_statements import reference, wave_inputs

PACKET = "graph-adjudication.json"
BRIEF = "graph-adjudication-brief.jsonl"
ANSWER = "graph-adjudication-decisions.json"
RECEIPT = "checks/graph-adjudication-receipt.json"
POSITIVE = {"consistent", "valid"}


def _origin_rows(store, origin, cache):
    """Follow a retained judgment back to a fresh worker, never to a relay."""
    attempt = origin["attempt"]
    if attempt not in cache:
        rec = store.revision_submission(attempt, "graph_review")
        require(rec and rec["manifest"]["sha256"] == origin["artifact_sha256"],
                "Missing original graph judgment.")
        root = Path(rec["artifact"])
        verify_tree(root, rec["manifest"])
        if gr.OUTCOMES in rec["manifest"]["files"]:
            records, _ = load_graph_wave(rec, wave_inputs(store, rec))
        else:
            from .graph_continuity import validated_adjudication
            records = validated_adjudication(store, attempt)
        cache[attempt] = (rec["manifest"]["sha256"], _signed(records))
    sha, rows = cache[attempt]
    require(sha == origin["artifact_sha256"], "Inconsistent original review manifest.")
    return rows


def _signed(records):
    rows = {}
    for name, saved in records.items():
        if name == "retained-by-item" or saved.get("retained_from"):
            continue
        inherited = {tuple(r["key"]) for r in saved.get("retained_checks", [])}
        candidate = saved["candidate"]
        matches = {m["observed"]: m for m in candidate["matches"]}
        for row in candidate["checks"]:
            key = row["item"], row["aspect"]
            if key not in inherited:
                rows[key] = (saved["session"], row, matches.get(key[0][7:]) if key[0].startswith("census:") else None)
    return rows


def plan(store, attempt, request, inputs):
    """Use only the request, the current inputs and the preceding sealed wave."""
    from .graph_sections import reopen_sections

    require(request["job"] == "graph_review" and request["attempt"] != attempt
            and request["current_inputs"] == {k:reference(v) for k,v in inputs.items()},
            "Adjudication input references changed.")
    if request["action"] != "adjudicate" or request.get("pending_registry"):
        return None
    parent = store.revision_submission(request["attempt"], "graph_review")
    if not parent or parent["result"]["synthetic"] or gr.OUTCOMES not in parent["manifest"]["files"]:
        return None
    root = Path(parent["artifact"])
    verify_tree(root, parent["manifest"])
    require(load_json(root/"revision-decision.json") == {k:v for k,v in request.items() if k!="current_inputs"},
            "Dispute assignment differs from the sealed parent.")
    if any(f in parent["manifest"]["files"] for f in (gr.INVALID_AGGREGATE, gr.NEW_OWNERS)):
        return None
    before = wave_inputs(store, parent)
    from .census_references import verified_reading
    changes = {k for k in before if reference(before[k]) != reference(inputs[k])}
    refreshed = ("independent_inventory" in changes and verified_reading(
        before["independent_inventory"], inputs["independent_inventory"], before["intake"]["manifest"]["sha256"]))
    # The source edition is immutable. Registry edits are compared item by
    # item, but changing the independent census requires its own lineage.
    if ("intake" in changes or ("independent_inventory" in changes and not refreshed and not
            gr.census_extension(before["independent_inventory"], inputs["independent_inventory"]))):
        return None
    require(request["inputs"] == {k:reference(v) for k,v in before.items()}, "Different disputed inputs.")
    for row in {r["attempt"]:r for r in [*before.values(), *inputs.values()]}.values():
        verify_tree(Path(row["artifact"]), row["manifest"])
        require(load_json(Path(row["artifact"])/"component-result.json") == row["result"]
                and not row["result"]["synthetic"], "Unverified graph input.")
    outcomes, origin = load_graph_wave(parent, before)
    old = SectionEvidence(before)
    available, matches, findings = wave_rows(old, outcomes, origin)
    analysis = {}
    from . import review_state
    old.review = review_state.Snapshot(before)
    current = review_state.Snapshot(inputs)
    review_state.load(({"id":parent["attempt"]}, Path(parent["artifact"]),parent["manifest"],outcomes),
                      before,old.review)
    carry = gr.retained_checks(before, inputs, outcomes, origin, analysis=analysis, section_guard=True,
                               snapshots=(old.review,current))
    if not analysis.get("rows") or analysis.get("cross_reader_gaps"):
        return None
    earlier = {origin["attempt"]:(origin["artifact_sha256"], _signed(outcomes))}
    expected = review_requirements("graph_review", inputs)
    owners = gr.check_owners(inputs, matches)
    complaints = {row["item"].removeprefix("census-section:"):s["candidate"]["findings"] for s in outcomes.values()
                  for row in s["candidate"]["checks"] if row["item"].startswith("census-section:")
                  and row["decision"] in {"gap", "different"}}
    # Include every exact disputed passage and the transitive source context.
    # Unknown locality can never authorize silent inheritance.
    closure = reopen_sections(old.review, current, complaints, available.keys() & expected,
                              gr.check_owners(before, matches), owners, matches, precise=True, objections=findings)
    targets = {tuple(issue["target"]) for issue in request["issues"]}
    disputed = {f["node"] for f in findings} | {t[1] for t in targets if len(t)==7}
    for target in targets:
        if len(target) == 2:
            if owner := owners.get(target):
                disputed.add(owner)
            disputed.update(r["node"] for r in current.reference_occurrences.get(target[0], []))
    blocked = set().union(*(sessions(r["result"]) for r in inputs.values()))
    forbidden = blocked | sessions(parent["result"]) | {r["reviewer"]["session"] for r in available.values()}
    prior_notes = defaultdict(list)
    for saved in outcomes.values():
        for note in saved["candidate"].get("research_notes", []):
            prior_notes[note["item"],note["aspect"]].append(note)
    items, groups, fresh = [], defaultdict(list), set(expected)
    for key in sorted(expected & available.keys()):
        item, aspect = key
        prior = available[key]
        if (key in targets or key == ("task_scope","coverage") or item.startswith("census-section:")
                or prior["decision"] not in POSITIVE or prior["reviewer"]["session"] in blocked):
            continue
        row = carry.get(key)
        if row is None:
            comparison = analysis["candidates"].get(key)
            if (not comparison or comparison["guards"] != ["reconciliation"]
                    or analysis["changes"][comparison["change"]] or not comparison["previous_binding"]
                    or comparison["previous_binding"] != comparison["current_binding"]):
                continue
            row = {"key":list(key), "node":owners.get(key), "binding":comparison["current_binding"],
                   "check":comparison["previous"], "match":comparison["previous_match"],
                   "reviewer":comparison["origin"]}
        node = row["node"]
        if not node and item in current.reference_occurrences:
            refs = {r["node"] for r in current.reference_occurrences[item]}
            if len(refs) == 1:
                node, = refs
                row = {**row, "node":node}
        if not node or node in disputed or not row["check"]["reason"].strip():
            continue
        require(row["reviewer"] == prior["reviewer"] and row["check"]["decision"] == prior["decision"]
                and _origin_rows(store, row["reviewer"], earlier).get(key) ==
                    (row["reviewer"]["session"], row["check"], row["match"]),
                "Inherited decision, reader or witness differs from the original.")
        # A changed witness allocation can invalidate a sibling even on the
        # same manuscript. Never silently assign a match to the new judge.
        stable = (not row["match"] and not row.get("owner_guard") and not row.get("coverage_guard")
                  and closure is not None and key not in closure)
        support = set()
        if stable:
            from .graph_delta import split_context
            basis = split_context(current, key, None)
            if basis:
                support = set().union(*(set(nodes) for nodes in basis[1]))
            if not support or support & disputed:
                stable = False
        number = len(items)+1
        fresh.remove(key)
        witness = graph_witness.authorize(old.review,current,row["match"])
        items.append({**row, "id":number, "mode":"retain" if stable else "impact",
                      **({"witness_basis":witness} if witness else {}),
                      "compare_after_repair":stable and key not in carry,
                      "research_notes":prior_notes[key], "support":sorted(support) if stable else []})
        if not stable:
            groups[node].append(number)
    # A contested theorem is always reviewed. Separate only signed, exactly
    # bound *occurrences* on the same frozen graph, behind a fresh impact gate.
    if closure is not None and changes <= {"independent_inventory"}:
        recorded = {(c["item"],c["aspect"]):c for outcome in outcomes.values()
                    for c in outcome["candidate"]["checks"]}
        choices = graph_local.candidates(old.review,current,findings,targets,owners,matches,
                                         expected & available.keys(),refreshed)
        for key, choice in choices.items():
            prior, node = available[key], choice["node"]
            if (key not in fresh or prior["decision"] not in POSITIVE or prior_notes[key]
                    or prior["reviewer"]["session"] in blocked
                    or not all((node,a) in fresh for a in graph_local.PARENTS)):
                continue
            sig = _origin_rows(store,prior["reviewer"],earlier).get(key)
            match = matches.get(key[0][7:]) if key[0].startswith("census:") else None
            if (not sig or sig[0]!=prior["reviewer"]["session"] or sig[1]["decision"]!=prior["decision"]
                    or sig[1]!=recorded[key] or not sig[1]["reason"].strip() or sig[2]!=match):
                continue
            number = len(items)+1
            witness = graph_witness.authorize(old.review,current,match)
            items.append(dict(choice,key=list(key),mode="local",id=number,reviewer=prior["reviewer"],
                              check=sig[1],match=match,research_notes=[],compare_after_repair=True,
                              support=sorted({node,*choice["path"]["upstream"]}),
                              **({"witness_basis":witness} if witness else {})))
            groups[node].append(number)
            fresh.remove(key)
    if not items or not fresh or old.census.get("census_kind")!="source-first/1":
        return None
    interfaces = graph_impact.link(items,old.review,current,closure,disputed,findings,request)
    local = graph_local.scopes(items,request,findings)
    body = {"local_scopes":local,"page_objections":graph_local.locator_register(current,findings) if local else {},
            "prior_goals":{i:m["checks"] for i,m in matches.items()} if local else {},
            "interfaces":interfaces,"attempt":attempt, "request_sha256":digest(request), "parent":origin,
            "owners":{k:v["node"] for k,v in matches.items()},
            "forbidden_sessions":sorted(forbidden), "fresh":[list(k) for k in sorted(fresh)],
            "items":items, "groups":[{"group":i,"node":k,"ids":ids}
                                    for i,(k,ids) in enumerate(sorted(groups.items()),1)]}
    return {**body, "sha256":digest(body)}


def brief(packet):
    """One line per argument, with the current comparison and witness IDs."""
    scopes = {s["node"]:s for s in packet.get("interfaces",[])}
    if packet.get("page_objections"):
        yield json.dumps({"prior_page_questions":list(packet["page_objections"])})+"\n"
    for local in packet.get("local_scopes",[]):
        yield json.dumps({"local":local["node"],"objections":local["objections"],"upstream":local["contested"],
                          "members":[[n,*packet["items"][n-1]["key"]] for n in local["members"]]},
                         ensure_ascii=False,separators=(",",":"))+"\n"
    for group in packet["groups"]:
        rows = []
        scope = scopes.get(group["node"])
        if scope and scope["anchors"]:
            yield json.dumps({"interface":group["node"],"cover":scope["anchors"],
                 "upstream":scope["challenges"],"group":group["group"],"linked":[[i, *packet["items"][i-1]["key"]]
                    for i in scope["members"]]},ensure_ascii=False,separators=(",",":"))+"\n"
        for n in group["ids"]:
            row = packet["items"][n-1]
            if row["mode"] in {"linked","local"}:
                continue
            witness = row["match"]
            rows.append([n, *row["key"], row["check"]["decision"], row["check"]["reason"],
                         [witness["node"], witness["checks"], graph_witness.reading_reason(row["check"], witness)]
                         if witness else None])
        if rows:
            yield json.dumps([group["group"], group["node"], rows], ensure_ascii=False, separators=(",",":"))+"\n"


def split_answers(packet, answer):
    """No implicit yes for an omitted group, individual, or certificate."""
    require(isinstance(answer, dict) and {"sha256","affirm","replace"} <= set(answer)
            and set(answer) <= {"sha256","affirm","replace","witnesses","covers","boundaries","pages"}
            and isinstance(answer.get("covers",[]),list)
            and isinstance(answer.get("witnesses",[]),list)
            and answer["sha256"]==packet["sha256"] and isinstance(answer["affirm"],list)
            and isinstance(answer["replace"],list), "Missing or stale graph impact answers.")
    items = {row["id"]:row for row in packet["items"]}
    groups = {g["group"]:set(g["ids"]) for g in packet["groups"]}
    confirmed, changed = graph_impact.scope_votes(packet,answer), {}
    for vote in answer["affirm"]:
        require(isinstance(vote,dict) and set(vote)=={"group","ids","reason"} and type(vote["group"]) is int
                and isinstance(vote["reason"],str) and vote["reason"].strip() and isinstance(vote["ids"],list)
                and vote["ids"], "Give the precise impact on each named member.")
        for n in vote["ids"]:
            require(type(n) is int and n in groups.get(vote["group"],set()) and n not in confirmed,
                    "Repeated or foreign member in the impact decision.")
            confirmed[n] = vote["reason"]
    for entry in answer["replace"]:
        require(isinstance(entry,dict) and set(entry)=={"id","decision","reason","match"}
                and type(entry["id"]) is int and entry["id"] in items
                and entry["id"] not in confirmed and entry["id"] not in changed
                and isinstance(entry["reason"],str) and entry["reason"].strip(), "Invalid or duplicate reassessment.")
        n, match = entry["id"], entry["match"]
        previous = items[n]["match"]
        require((previous is None and match is None) or
                (previous and isinstance(match,dict) and match.get("observed")==previous["observed"]
                 and isinstance(match.get("reason"),str) and match["reason"].strip()),
                "A reassessment must bind the very same observation, with an explicit witness or exclusion.")
        changed[n] = entry
    missing = [n for n,r in items.items() if r["mode"]=="impact" and n not in changed and n not in confirmed]
    require(not missing, "Missing named impact decisions for IDs " + str(missing))
    return confirmed, changed


def expand(packet, answer, partial, inputs, *, evidence=None):
    """Reassemble in memory. The ordinary full checklist and dispute gates still apply."""
    from .review_transport import preview_expanded

    validate(partial, SCHEMAS["graph_review"])
    fresh = set(map(tuple,packet["fresh"]))
    preview_expanded([(r["item"],r["aspect"]) for r in partial["checks"]], fresh)
    validate_graph_matches(partial["matches"], graph_match_binding(inputs, gr.observation_ids(fresh)))
    confirmed, changed = split_answers(packet, answer)
    selections = {}
    if answer.get("witnesses"):
        ev = gr.ReviewEvidence(inputs)
        for vote in answer["witnesses"]:
            require(isinstance(vote,dict) and set(vote)=={"id","checks","reason"}
                    and type(vote["id"]) is int and vote["id"] in confirmed and vote["id"] not in selections,
                    "A witness requires exactly one named impact confirmation on this item.")
            n = vote["id"]
            source = packet["items"][n-1]
            require(source["id"]==n and source["mode"] in {"impact","linked","local"} and source.get("witness_basis")
                    and source["check"]["decision"] in POSITIVE and source["match"]
                    and source["key"]==["census:"+source["match"]["observed"],"coverage"],
                    "Only a bound positive correspondence may use a witness vote.")
            selections[n], trace = graph_witness.assess(
                ev, source["match"], source["witness_basis"], {k:vote[k] for k in ("checks","reason")})
            if evidence is not None:
                evidence.append({"id":n,"reader":source["reviewer"],**trace})
    checks, matches = list(partial["checks"]), list(partial["matches"])
    notes = list(partial.get("research_notes",[]))
    require(all((r["item"],r["aspect"]) in fresh for r in notes), "Foreign research note.")
    kept, promoted = [], set()
    for prior in packet["items"]:
        n, (item,aspect) = prior["id"], prior["key"]
        check, match = prior["check"], prior["match"]
        if n in changed:
            vote = changed[n]
            check = dict(item=item, aspect=aspect, decision=vote["decision"], reason=vote["reason"])
            match = vote["match"]
            if check["decision"] not in POSITIVE:
                promoted.add(prior["node"])
        else:
            notes.extend(prior["research_notes"])
            if n in confirmed:
                if n in selections:
                    # The previous explanation may name superseded support.
                    # Retain it in the packet, not as the current rationale.
                    match = selections[n]
                    check = {**check, "reason":confirmed[n]}
                else:
                    check = {**check, "reason":check["reason"]+" Current impact: "+confirmed[n]}
            else:
                require(prior["mode"] in {"retain","linked","local"}, "Missing fresh decision.")
                kept.append(prior)
        checks.append(check)
        if match:
            matches.append(match)
    # An unexpected owner change or objection must never pass on a silent
    # approval. Require an individual decision on the new owner's interface.
    promoted.update(f["node"] for f in partial["findings"])
    changed_owners = set()
    for m in matches:
        old = packet["owners"].get(m["observed"])
        if old != m["node"]:
            changed_owners.update({old,m["node"]})
    promoted.update(changed_owners)
    mandatory = [r["id"] for r in packet["items"] if r["id"] not in changed and
                 ((r["mode"]=="retain" and ({r["node"]} | set(r["support"])) & promoted)
                  or (r["node"] in promoted and r["key"][1] in {"inventory","dependencies"}))]
    require(not mandatory, "New objection or owner. Reassess affected IDs individually: "+str(mandatory))
    reopened = graph_impact.required_rechecks(packet,partial,answer["replace"],answer.get("covers",[]),inputs)
    missing = sorted(reopened-changed.keys()-confirmed.keys())
    require(not missing, "Recheck affected IDs individually (reassess retained IDs, affirm or reassess linked IDs): "+str(missing))
    graph_local.verify(packet,answer,partial,inputs,kept)
    merged = {**partial,"checks":checks,"matches":matches}
    if notes:
        merged["research_notes"] = notes
    validate(merged, SCHEMAS["graph_review"])
    preview_expanded([(r["item"],r["aspect"]) for r in checks], review_requirements("graph_review",inputs))
    validate_graph_matches(matches, graph_match_binding(inputs))
    validate_review_disposition("graph_review",merged)
    return merged, kept


def certify(work, packet, partial, inputs, session):
    require(not any(f.get("registry_edits") for f in partial["findings"]),
            "A graph judge cannot write registry repairs.")
    require(session and session not in packet["forbidden_sessions"], "Graph judge is not independent.")
    require(read_json_at(work, PACKET) == packet
            and digest(read_json_at(work, "dispute-request.json")) == packet["request_sha256"]
            and inside(work,BRIEF).read_text(encoding="utf-8") == "".join(brief(packet)),
            "Changed graph adjudication assignment or evidence.")
    answer = read_json_at(work, ANSWER)
    evidence = []
    merged, kept = expand(packet, answer, partial, inputs, evidence=evidence)
    selected = sum(r["mode"]=="selection" for r in evidence)
    conditional = {i for s in packet.get("interfaces",[]) if s["anchors"] for i in s["members"]}
    linked = sum(r["id"] in conditional for r in kept)
    local = sum(r["mode"]=="local" for r in kept)
    counts = {"checks":len(merged["checks"]), "fresh":len(partial["checks"]), "retained":len(kept)-linked-local,
              "local":local, "page_reviews":len(answer.get("pages",[])), "boundaries":len(answer.get("boundaries",[])),
              "linked":linked, "interfaces":len(answer.get("covers",[])),
              "confirmed":sum(len(g["ids"]) for g in answer["affirm"])+len(answer.get("covers",[]))-selected,
              "reselected":selected, "reordered":sum(r["mode"]=="permutation" for r in evidence),
              "reassessed":len(answer["replace"])}
    require(sum(counts[k] for k in ("fresh","retained","linked","local","confirmed","reselected","reassessed"))==counts["checks"],
            "Inconsistent graph review accounting.")
    return merged, {"session":session,"witnesses":evidence,"packet_sha256":packet["sha256"],"answer_sha256":digest(answer),
                    "partial":partial, "merged_sha256":digest(merged),"retained_checks":kept,"counts":counts}


def recover(store, root, attempt, request, inputs, session, submitted):
    """Reproduce both dispatch and expansion before a later revision inherits anything."""
    packet = plan(store, attempt, request, inputs)
    require(packet, "No verified parent for this graph adjudication.")
    receipt = read_json_at(root, RECEIPT)
    merged, expected = certify(root, packet, receipt["partial"], inputs, session)
    require(expected == receipt and merged == submitted, "Adjudication receipt failed independent reconstruction.")
    return expected["retained_checks"]


GUIDE = """
Adjudicate the disputed graph independently. The ordinary checklist lists all fresh readings.
Completing the adjudication is separate from clearing the graph. If every dispute is decided and a registry
defect is confirmed, submit completed_with_findings and the complete adjudication. The controller will
require the appropriate inventory repair. Leave unresolved issues blocked.
Judge the entire scope, sections, exclusions, risks and premises against both inventories and the source.
Read graph-adjudication-brief.jsonl once per affected argument. Group lines are [group,node,rows].
For each local entry, the theorem itself is disputed and needs a full fresh reading.
Trace the listed objections, inference steps, premises, references and affected context through
the path of each named use in graph-adjudication.json. Check unregistered mathematical links.
Use r.locator for PDF-only findings. If a repeat finding lacks structured page metadata,
r.page_only(node, current_finding_id, reason) may bind it to a prior_page_question ONLY after
checking the identical physical pages, passage and original request. Never for a source correction.
This does not verify the locator. Report any mathematical concern separately.
Only if the listed unchanged uses are unaffected, call r.boundary(node, reason, upstream=[listed contested names]) AFTER recording
findings and exceptions. Inspect r.relocations() and check both old and new allocations.
Explain the separation and any contested upstream inputs. A PDF issue
must still be decided. If unsure, decide individually. Use r.reassess for new overlaps or owners.
An interface entry precedes grouped rows when the same change reaches signed local facts.
After entering findings and changed owners, inspect r.exposures(). It lists affected upstream owners
by cover ID. For EACH cover ID use r.cover(id, reason, upstream=[exact affected node names]) only
after checking the actual changes and their impact on that
statement or proof and every listed local use against all objections and your current findings.
Cite the actual changes in your reason and explain why each affected use is intact.
If the owner itself is implicated or replaced, decide affected members individually. This is a scoped impact decision,
not a vote on the individual facts. Their prior judgments and evidence remain in graph-adjudication.json.
Keep original witnesses unless wrong. Individually reassess exceptions, affected uses and any doubts.
A missing cover or changed parent requires explicit individual votes on the dependent IDs.
Use the group in graph-adjudication.json for individual affirmations. Do not affirm a cover ID twice.
Each ordinary row is [impact ID,item,aspect,previous decision,reason,witness or null]. These numbers are
separate from ordinary checklist IDs. Assess every named ID against the current evidence, all objections,
scope and other correspondence choices. Never assume a previous witness is correct. In your helper script
call r.affirm(group,[impact IDs],reason) only when the same explicit rationale applies to every listed ID
and the earlier decision remains correct. If only check order or selection changes on the identical
claim, ALSO call r.witness(impact_id,checks,why). Explain the current support and why the claim,
premises and proof route still hold. Never omit a mandatory goal. For a whole-node observation only,
[] may name the statement itself with an explicit justification. A change to the proof context, owner,
claim, truth judgment or any uncertainty requires an individual assessment. For these use
r.reassess(impact_id,decision,reason) or r.reassess(impact_id,decision,reason,node,checks,why)
for a census link (None,[] and why for exclusion). Look up any retained row by key in graph-adjudication.json
and reassess it too if affected. New owners and findings require individual decisions on affected
interfaces. Preserve all disagreements and exact evidence. Submit adjudication.json before r.save().
For confirmed findings return complete with verdict completed_with_findings, and include all defects.
Check unbound_graph_judgments from r.save() against their own source lines, including new issues outside
the dispute list. Distinguish a formula from a later use. Recheck the affected rows and preflight again.
Do not propose registry edits. The controller routes any repair to a separate author.
Read the full source as needed. If any material question remains unresolved, return blocked."""


def requested_inventory_repair(result):
    """A judge can finish the review while explicitly returning an inventory defect."""
    return (result.outcome == "needs_revision" and result.rework_category == "inventory"
            and not result.retry_self and result.data.get("verdict") == "completed_with_findings"
            and bool(result.data.get("findings"))
            and all(f.get("kind") == "inventory" and not f.get("registry_edits")
                    for f in result.data["findings"]))


def assembled_return(result, work, request, inputs):
    """Normalize the envelope only after validating the whole independent adverse decision.

    The normal dispute policy must then request a registry repair or hold it.
    In particular this cannot produce a passing review or a cleared graph.
    """
    if not requested_inventory_repair(result):
        return result
    from ..core.disputes import validate_answer
    require(not result.synthetic and not result.prior_producers and not result.additional_sessions
            and not result.origin and not result.continuation and not result.reused_items,
            "Only a fresh independent graph judge can return a completed adverse review.")
    observed = read_json_at(work, "response.json")
    require(observed["outcome"] == result.outcome and observed["rework_category"] == result.rework_category
            and request.get("job") == "graph_review" and request == read_json_at(work, "dispute-request.json"),
            "The original graph return or adjudication assignment changed.")
    complete = replace(result, outcome="complete", rework_category=None)
    complete.validate()
    validate(complete.data, SCHEMAS["graph_review"])
    validate_review_disposition("graph_review", complete.data, inputs=inputs)
    rows = [(c["item"], c["aspect"]) for c in complete.data["checks"]]
    require(len(rows) == len(set(rows)) and set(rows) == review_requirements("graph_review", inputs),
            "A returned graph still needs the complete adjudication checklist.")
    validate_graph_matches(complete.data["matches"], graph_match_binding(inputs))
    validate_answer(read_json_at(work, "adjudication.json"), request, complete, inputs=inputs)
    return complete


def execute(task, context, worker):
    from . import argument_review, graph_progress
    from .review_transport import ChecklistError, check_graph_closure, checklist

    request, work = context.config["adjudication"], context.work
    packet = plan(Store(context.run), context.attempt, request, context.inputs)
    if packet is None:
        context.emit("graph_adjudication_full", {"parent":request["attempt"]})
        return assembled_return(worker(task,context), work, request, context.inputs)
    rows = set(map(tuple,packet["fresh"]))
    write_json(work/PACKET, packet)
    (work/BRIEF).write_text("".join(brief(packet)), encoding="utf-8")
    index = checklist(rows)
    reading = graph_progress.reading_order(index, gr.reading_positions(context.inputs,rows,paced=True)[0], {})
    write_json(work/"source-round.json",reading)
    scope = "adjudication"
    arguments = argument_review.Arguments(context.inputs).packet(
        index,None,reading,scope=scope,attempt=context.attempt,prior=[],impact=None)
    write_json(work/argument_review.PACKET, arguments)
    active = [r for r in packet["items"] if r["mode"]=="impact"]
    context.emit("graph_adjudication_assigned", {"fresh":len(rows),"arguments":len(arguments["cards"]),
                 "impact_groups":len({r["node"] for r in active}), "impact":len(active),
                 "local":sum(len(s["members"]) for s in packet["local_scopes"]),
                 "linked":sum(len(s["members"]) for s in packet["interfaces"] if s["anchors"]),
                 "disjoint":sum(len(s["members"]) for s in packet["interfaces"] if not s["anchors"]),
                 "checks":len(rows)+len(packet["items"]), "issues":len(request["issues"])})
    scoped = replace(task, options={**task.options, "graph_review_scope":scope, "source_reader_only":True,
                     "assigned_graph_rows":sorted(rows), "assigned_census":gr.observation_ids(rows),
                     "argument_sha256":arguments["sha256"], "adjudication_scope_sha256":packet["sha256"],
                     "instructions":task.options.get("instructions","")+GUIDE})
    result = worker(scoped,context)
    argument_review.check_files(work, arguments)
    require(all(not (work/path).exists() and not (work/path).is_symlink()
                for path in (RECEIPT,gr.OUTCOMES)),
            "Only the controller can publish graph adjudication receipts.")
    if result.outcome != "complete" and not requested_inventory_repair(result):
        return replace(result, outcome="blocked", rework_category=None, retry_self=False)
    require(not result.synthetic and not result.prior_producers and not result.reused_items
            and not result.additional_sessions and not result.origin and not result.continuation,
            "Adjudication requires a fresh independent reader.")
    merged, receipt = certify(work, packet, result.data, context.inputs, result.session_id)
    try:
        check_graph_closure(merged, context.inputs)
    except ChecklistError as error:
        # Even a client that skipped preflight must not publish a receipt.
        return replace(result, outcome="blocked", rework_category=None, retry_self=False,
                       message=str(error), data={"controller_error": str(error), "candidate": merged,
                                                **error.diagnostics})
    submitted = assembled_return(replace(result, data=merged), work, request, context.inputs)
    write_json(work/RECEIPT, receipt)
    context.emit("graph_adjudication_assembled",receipt["counts"])
    return submitted
