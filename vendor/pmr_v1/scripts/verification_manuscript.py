"""Bind per-use applicability, contribution comparisons and manuscript findings."""
from datetime import date
from collections import defaultdict, deque
import subprocess

from verification_evidence import AXIOMS, array, bind_declaration, check_proved, contains, dictionary, need, text
from verification_impact import NON_PROOF, fingerprint, names


def enabled(state):
    return ("verification_manuscript.py" in state.get("rules", {}).get("files", {})
            and not state.get("synthetic"))


def checked_proof(binding, rows, *, forbidden=(), boundary=None):
    name = bind_declaration(binding, rows)
    result = {"name": name, "type_sha256": binding["type_sha256"], "checked": False}
    if boundary is not None:
        supplied = array(boundary, "Dependency boundary")
        approved = {bind_declaration(item, rows): item["type_sha256"] for item in supplied}
        need(len(approved) == len(supplied) and name not in approved,
             "List each permitted dependency once, excluding the certificate itself.")
        result["dependency_boundary"] = dict(sorted(approved.items()))
    if rows is not None:
        row = rows[name]
        need(check_proved(row), f"{name}: an audited proof without unproved axioms is required.")
        forbidden = set(forbidden)
        if forbidden:
            seen, pending = {name}, [name]
            while pending:
                current = pending.pop()
                need(current not in forbidden,
                     f"{name}: the comparison uses the result that it is supposed to justify.")
                # The catalogue includes type and value dependencies, so
                # this follows a premise used in a helper type as well.
                dependencies = set(rows.get(current, {}).get("dependencies", [])) - seen
                seen.update(dependencies)
                pending.extend(sorted(dependencies))
        if boundary is not None:
            seen, pending = {name}, [(name,)]
            while pending:
                path = pending.pop()
                current = path[-1]
                if current in approved or current in AXIOMS:
                    continue
                need(current in rows, f"Dependency outside the audited boundary: {' -> '.join(path)}.")
                actual = rows[current]
                need(current == name or not actual.get("is_proof"),
                     f"Unapproved theorem in the dependency scope: {' -> '.join(path)}.")
                dependencies = set(actual["dependencies"]) - seen
                seen.update(dependencies)
                pending.extend((*path, dependency) for dependency in sorted(dependencies, reverse=True))
        result.update(checked=True, type=row["type"], module=row["module"],
                      file=row.get("source_file"), lines=row.get("source_range"))
    return result


def application(data, use, rows):
    entry = dictionary(data, "Citation applicability")
    premises = dictionary(entry.get("premises"), "Applicability premises")
    need(premises.keys() == {item["id"] for item in use["premises"]},
         "Applicability must address each cited premise exactly once.")
    matching = {}
    missing_sources = {item["id"] for item in use["premises"] if "missing" in item["evidence"]}
    for pid, item in sorted(premises.items()):
        item = dictionary(item, f"Premise {pid}")
        state = item.get("state")
        need(state in ("matched", "missing", "unresolved"), f"{pid}: invalid premise state.")
        row = {"state": state, "reason": text(item.get("reason"), f"{pid} basis")}
        need(state != "matched" or pid not in missing_sources or "lean" in item,
             f"{pid}: the source registry records a missing premise without a replacement certificate.")
        if "lean" in item:
            need(state == "matched", f"{pid}: a Lean witness requires a matched premise.")
            row["lean"] = checked_proof(item["lean"], rows)
        matching[pid] = row
    return {"instantiation": text(entry.get("instantiation"), "Instantiated parameters and direction"),
            "conclusion": text(entry.get("conclusion"), "Local inference and conclusion bridge"),
            "premises": matching}


def dated_source(value, sources):
    row = dictionary(value, "Dated publication evidence")
    value = text(row.get("date"), "Publication date")
    need(date.fromisoformat(value).isoformat() == value, "Use a publication date in YYYY-MM-DD form.")
    return {"date": value, "source": sources.span(row.get("source"))}


RELATIONS = {"same_statement", "special_case", "reduction", "strict_extension", "different_proof",
             "different_model", "partial_solution", "does_not_cover", "unresolved"}


def open_problem(value, sources, evidence, selected):
    row = dictionary(value, "Open problem")
    rid = text(row.get("result"), "Registered problem source")
    prior = evidence["results"].get(rid, {})
    need(prior.get("source"), "Bind the exact public problem source before claiming coverage.")
    parts = dictionary(row.get("parts"), "Public problem parts")
    need(parts, "Register the operative parts of the public problem.")
    recorded = {}
    for identifier, value in sorted(parts.items()):
        item = dictionary(value, "Public problem part")
        span = sources.span(item.get("source"))
        need(any(contains(outer, span) for outer in [prior["source"], *prior.get("additional_sources", [])]),
             f"{identifier}: the part is outside the registered problem source.")
        claimed = item.get("claimed")
        need(claimed in ("full", "partial", "none"), f"{identifier}: specify the author's claimed scope.")
        nodes = names(item.get("nodes", []), "Problem part results")
        need(nodes <= selected, f"{identifier}: results must belong to the author's contribution.")
        recorded[identifier] = {"source": span, "claimed": claimed, "nodes": sorted(nodes)}
    return {"result": rid, "version": prior["version"], "locator": prior["locator"], "parts": recorded}


def contribution(value, nodes, main, sources, evidence, rows):
    row = dictionary(value, "Contribution")
    selected = names(row.get("nodes"), "Main result IDs")
    need(selected and selected <= main, "Contributions must identify current main mathematical items.")
    claim = sources.span(row.get("claim"))
    need(claim["artifact"] is None, "Bind the contribution statement in the frozen manuscript.")
    kind = row.get("kind")
    need(kind in ("statement", "proof", "generalization", "construction", "counterexample",
                  "problem_solution", "exposition"), "Unknown type of contribution.")
    source_date = dated_source(row["manuscript_publication"], sources) if "manuscript_publication" in row else None
    scope = dictionary(row.get("search"), "Literature search")
    as_of = text(scope.get("as_of"), "Search date")
    need(date.fromisoformat(as_of).isoformat() == as_of, "Use a search date in YYYY-MM-DD form.")
    queries = [{"source": text(query["source"], "Search source"), "query": text(query["query"], "Search query")}
               for query in map(lambda value: dictionary(value, "Search entry"),
                                array(scope.get("queries"), "Search queries"))]
    need(queries or kind == "exposition", "Record at least one performed search or primary source traversal.")
    followups = [text(item, "Open search lead") for item in array(scope.get("followups", []), "Open search leads")]
    meta = {"as_of": as_of, "queries": queries, "limits": text(scope.get("limits"), "Limits of the search"),
            "followups": followups}
    forbidden = {name for nid in selected for name in nodes[nid].get("lean_declarations", [])}
    comparisons = {}
    for rid, candidate in sorted(dictionary(row.get("comparisons"), "Literature comparisons").items()):
        result = evidence["results"].get(rid)
        need(result is not None, f"{rid}: comparison does not cite a registered result.")
        candidate = dictionary(candidate, "Literature comparison")
        relation = candidate.get("relation")
        need(relation in RELATIONS, f"{rid}: invalid mathematical comparison relation.")
        need(relation == "unresolved" or result["source"], f"{rid}: comparison needs the exact result excerpt.")
        publication = dated_source(candidate["publication"], sources) if "publication" in candidate else None
        earlier = (publication["date"] < source_date["date"]) if publication and source_date else None
        prior_proof = candidate.get("prior_proof", "unresolved")
        need(prior_proof in ("stated_only", "proved", "unresolved"), f"{rid}: invalid old proof status.")
        proof_source = sources.span(candidate["proof_source"]) if "proof_source" in candidate else None
        if prior_proof == "proved":
            excerpts = [result["source"], *result.get("additional_sources", [])]
            need(proof_source and any(
                (span["artifact"], span["file"]) == (proof_source["artifact"], proof_source["file"])
                for span in excerpts if span
            ), f"{rid}: bind the old proof to the registered version or a registered supporting source.")
        bindings = array(candidate.get("lean", []), "Lean comparison proofs")
        comparisons[rid] = {"relation": relation, "reason": text(candidate.get("reason"), "Comparison argument"),
                            "publication": publication, "earlier": earlier, "prior_proof": prior_proof,
                            "proof_source": proof_source,
                            "lean": [checked_proof(binding, rows, forbidden=forbidden,
                                                   boundary=binding.get("dependency_boundary")) for binding in bindings]}
        from verification_historical import RELATIONS as ISOLATED, bound_receipt, enabled as history_enabled
        if history_enabled(sources.state) and relation in ISOLATED:
            current = comparisons[rid]
            current["history_required"] = True
            if candidate.get("history_artifact"):
                need(publication and publication["date"] <= as_of,
                     f"{rid}: the edition date falls outside the completed search.")
                current["history"] = bound_receipt(sources, candidate["history_artifact"], relation,
                                                   result, claim, publication, proof_source)
    result = {"nodes": sorted(selected), "claim": claim, "kind": kind, "search": meta,
              "manuscript_publication": source_date, "comparisons": comparisons}
    if "problem" in row:
        need(kind == "problem_solution", "A public problem record belongs to a problem solution claim.")
        result["problem"] = open_problem(row["problem"], sources, evidence, selected)
    return result


def finding(value, nodes, evidence, rows, negations):
    row = dictionary(value, "Manuscript finding")
    nid, kind = row.get("node"), row.get("kind")
    need(nid in evidence["statements"], "A finding requires an in-scope mathematical node.")
    base = {"node": nid, "kind": kind, "reason": text(row.get("reason"), "Finding and mathematical consequence")}
    if kind == "theorem":
        node = nodes[nid]
        need(node.get("formal_status") == "refuted" and node.get("refutation_interfaces"),
             "A theorem finding requires a checked Step 4 counterexample to the frozen statement.")
        return base | {"source": evidence["statements"][nid], "lean": node["lean_declarations"]}
    if kind == "proof_step":
        step = row.get("step")
        proof = evidence["proofs"].get(nid, {}).get("steps", {}).get(step)
        need(proof is not None, "A proof finding requires a frozen original inference step.")
        # A proof of the invalidity of this inference may use other independently proved facts.
        certificate = checked_proof(row.get("lean"), rows)
        goal = bind_declaration(row.get("goal"), rows)
        need(certificate["checked"] and (goal, certificate["name"]) in negations,
             "A proof-step finding requires a Lean proof of the negated local inference.")
        return base | {"step": step, "source": proof["source"], "certificate": certificate,
                       "goal": {"name": goal, "type_sha256": row["goal"]["type_sha256"]},
                       "local_claim": text(row.get("local_claim"), "Local premises and failed inference")}
    if kind == "citation":
        uid = row.get("use")
        use = evidence["uses"].get(uid)
        need(use and use["node"] == nid and evidence["results"][use["result"]]["source"],
             "A citation finding requires the exact cited result and use location.")
        issue = row.get("issue", "applicability")
        need(issue in ("attribution", "applicability"), "Invalid citation finding kind.")
        return base | {"use": uid, "issue": issue, "source": use["source"]}
    if kind == "contribution":
        cid, rid = row.get("contribution"), row.get("result")
        claim = evidence["contributions"].get(cid)
        need(claim and nid in claim["nodes"] and rid in claim["comparisons"],
             "A contribution finding requires a comparison tied to this author claim.")
        return base | {"contribution": cid, "result": rid, "source": claim["claim"]}
    raise ValueError("Unknown manuscript finding kind.")


def main_results(raw, sources, evidence, nodes):
    expected = {nid for nid, node in nodes.items() if node.get("is_main") is True and node["kind"] not in NON_PROOF}
    try:
        entries = dictionary(raw.get("main_results", {}), "Main result registry")
        need(entries.keys() == expected, "The main result registry must match the selected main mathematical items.")
        for nid, value in sorted(entries.items()):
            row = dictionary(value, "Main result")
            source = sources.span(row.get("source"))
            need(source["artifact"] is None and nid in evidence["statements"],
                 f"{nid}: associate the main result with the frozen source and statement.")
            evidence["main_results"][nid] = {"source": source, "reason": text(row.get("reason"), "Main result role")}
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        evidence["diagnostics"].append(str(error))
    evidence["main_nodes"] = sorted(evidence["main_results"])


def collect(raw, sources, evidence, nodes, rows, comparisons):
    negations = {(row["interface"], row["proof"]) for row in comparisons if row["equal"]}
    main = set(evidence["main_results"])
    for key, parse in (
        ("contributions", lambda value: contribution(value, nodes, main, sources, evidence, rows)),
        ("findings", lambda value: finding(value, nodes, evidence, rows, negations)),
    ):
        try:
            entries = dictionary(raw.get(key, {}), key)
            for identifier, value in sorted(entries.items()):
                try:
                    evidence[key][identifier] = parse(value)
                except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
                    evidence["diagnostics"].append(f"{key}/{identifier}: {error}")
        except ValueError as error:
            evidence["diagnostics"].append(str(error))
    registered = {nid for row in evidence["contributions"].values() for nid in row["nodes"]}
    evidence["unregistered_main_nodes"] = sorted(main - registered)


CONCLUSIONS = {
    "precedent": {"same_statement"},
    "reduction": {"reduction"},
    "extension": {"strict_extension"},
    "distinct_proof": {"different_proof"},
    "not_found": set(),
    "no_claim": set(),
    "unresolved": set(),
}


def review_manuscript(evidence, raw, result, decisions):
    def contribution_review(cid, entry):
        claim = evidence["contributions"][cid]

        def comparison_review(rid, item):
            row = claim["comparisons"][rid]
            if item["decision"] != "supported" or not row.get("history_required"):
                return {}
            history = row.get("history")
            need(history and row["prior_proof"] == "proved" and item.get("history_artifact") == history["artifact"],
                 f"{cid}/{rid}: bind the independent review to the isolated historical receipt.")
            need(row["earlier"] is not False, f"{cid}/{rid}: this result follows the dated manuscript.")
            roles = dictionary(item.get("roles"), "Historical comparison role review")
            need(roles.keys() == history["results"].keys(), f"{cid}/{rid}: review every isolated proof role.")
            return {"history_artifact": history["artifact"],
                    "prior_fidelity": text(item.get("prior_fidelity"), "Fidelity of the historical translation"),
                    "background": text(item.get("background"), "Why the approved background is admissible"),
                    "roles": {role: text(reason, role + " scope and meaning") for role, reason in roles.items()}}

        comparisons = decisions(entry.get("comparisons"), claim["comparisons"],
                                {"supported", "different", "unresolved"}, f"{cid} comparisons", detail=comparison_review)
        decision = entry["decision"]
        supporting = [row for rid, row in claim["comparisons"].items()
                      if comparisons.get(rid, {}).get("decision") == "supported"]
        need(all(not row.get("history_required") or (row.get("history") and row["prior_proof"] == "proved")
                 for row in supporting), f"{cid}: supported reductions and strict extensions need an isolated historical receipt.")
        if CONCLUSIONS[decision]:
            matching = [row for row in supporting if row["relation"] in CONCLUSIONS[decision]]
            if decision == "precedent":
                matching = [row for row in matching if row["earlier"] is True]
            if decision in ("extension", "distinct_proof"):
                matching = [row for row in matching if row["prior_proof"] == "proved"]
            need(matching, f"{cid}: the conclusion lacks a supported, correctly dated comparison.")
        if decision == "no_claim":
            need(claim["kind"] == "exposition", f"{cid}: an originality claim is registered.")
        if decision == "not_found":
            need(claim["search"]["queries"] and not claim["search"]["followups"]
                 and all(row["relation"] not in ("same_statement", "reduction") for row in supporting),
                 f"{cid}: the search still has open leads or supporting earlier coverage.")
        need(decision == "unresolved" or (len(comparisons) == len(claim["comparisons"])
             and all(item["decision"] != "unresolved" for item in comparisons.values())),
             f"{cid}: complete the review of the relevant prior results.")
        need(type(entry.get("claim_supported")) is bool or decision in ("unresolved", "not_found", "no_claim"),
             f"{cid}: assess the precise author claim separately from the relation between results.")
        result = {"comparisons": comparisons, "claim_supported": entry.get("claim_supported")}
        if claim.get("problem"):
            parts = claim["problem"]["parts"]
            reviewed = decisions(entry.get("problem_parts"), parts, {"solved", "partial", "open", "unresolved"},
                                 f"{cid} public problem parts")
            need(reviewed.keys() == parts.keys(), f"{cid}: review every registered part of the problem.")
            for pid, part in parts.items():
                state = reviewed[pid]["decision"]
                need(state not in ("solved", "partial") or part["nodes"],
                     f"{cid}/{pid}: a solution needs linked manuscript results.")
                if entry.get("claim_supported") is True:
                    need(part["claimed"] == "none" or state == "solved"
                         or (part["claimed"] == "partial" and state == "partial"),
                         f"{cid}/{pid}: the reviewed coverage does not support what was claimed.")
            result["problem_parts"] = reviewed
        return result

    result["contributions"] = decisions(raw.get("contributions", {}), evidence["contributions"],
                                       CONCLUSIONS, "Contributions", detail=contribution_review)

    def finding_review(fid, entry):
        finding = evidence["findings"][fid]
        if entry["decision"] == "confirmed":
            if finding["kind"] == "citation":
                use = result["uses"].get(finding["use"], {})
                supported = (use.get("attribution") == "incorrect" if finding["issue"] == "attribution"
                             else use.get("decision") == "not_applicable")
                need(supported, f"{fid}: the use review does not confirm this citation issue.")
            if finding["kind"] == "contribution":
                claim = result["contributions"].get(finding["contribution"], {})
                need(claim.get("claim_supported") is False
                     and claim.get("comparisons", {}).get(finding["result"], {}).get("decision") == "supported",
                     f"{fid}: the comparison review does not confirm a discrepancy with the author's claim.")
        return {}

    result["findings"] = decisions(raw.get("findings", {}), evidence["findings"],
                                  {"confirmed", "dismissed", "unresolved"}, "Findings", detail=finding_review)


def annotated_names(registry):
    """Declare requests to inspect relevant external Lean constants in Step 5."""
    for use in registry["uses"].values():
        for row in use.get("applicability", {}).get("premises", {}).values():
            if "lean" in row:
                yield row["lean"]["name"]
    for claim in registry.get("contributions", {}).values():
        for comparison in claim["comparisons"].values():
            for binding in comparison.get("lean", []):
                yield binding["name"]
                for dependency in binding.get("dependency_boundary", []):
                    yield dependency["name"]
    for finding in registry.get("findings", {}).values():
        if finding["kind"] == "proof_step":
            yield finding["goal"]["name"]
            yield finding["lean"]["name"]


def local_refutations(registry):
    return sorted({(finding["goal"]["name"], finding["lean"]["name"])
                   for finding in registry.get("findings", {}).values()
                   if finding["kind"] == "proof_step"})


def revision_content(value):
    """Ignore relocation when comparing a hash-bound excerpt."""
    if isinstance(value, list):
        return [revision_content(item) for item in value]
    if not isinstance(value, dict):
        return value
    if {"sha256", "file_sha256", "start", "end"} <= value.keys():
        return {"excerpt_sha256": value["sha256"]}
    return {key: revision_content(item) for key, item in value.items()}


def revision_inputs(evidence):
    results = evidence["results"]
    contract = evidence.get("contract", {})
    return {
        "main_results": {nid: fingerprint(revision_content(row)) for nid, row in evidence["main_results"].items()},
        "contributions": {cid: fingerprint(revision_content({"claim": row, "external_results": {
            rid: results[rid] for rid in row["comparisons"]}})) for cid, row in evidence["contributions"].items()},
        "findings": {fid: fingerprint(revision_content(row)) for fid, row in evidence["findings"].items()},
        **{field: {key: fingerprint(revision_content(row)) for key, row in evidence[field].items()}
           for field in ("repairs", "obligations") if field in evidence},
        **{field: {key: fingerprint(revision_content(row)) for key, row in contract.get(field, {}).items()}
           for field in ("parts", "interfaces", "issues", "missing", "risks") if contract.get(field)},
    }


def literature_snapshot(evidence, revision):
    results = evidence["results"]
    return {
        "citation": {uid: {"nodes": [row["node"]], "results": [row["result"]],
                           "sha256": fingerprint(revision_content({"use": row, "result": results[row["result"]]}))}
                     for uid, row in evidence["uses"].items()},
        "contribution": {cid: {"nodes": row["nodes"], "results": sorted(row["comparisons"]),
                               "sha256": revision["contributions"][cid]}
                         for cid, row in evidence["contributions"].items()},
    }


def literature_queue(before, after):
    queue = []
    for kind in ("citation", "contribution"):
        old, new = before.get(kind, {}), after.get(kind, {})
        for identifier in sorted(old.keys() | new.keys()):
            prior, current = old.get(identifier), new.get(identifier)
            if prior != current:
                queue.append({"kind": kind, "id": identifier,
                              "change": "added" if prior is None else "removed" if current is None else "modified",
                              "baseline": prior, "current": current})
    return queue


def revision_changes(before, after):
    changes = {}
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key, {}), after.get(key, {})
        changed = {identifier: "added" if identifier not in old else "removed" if identifier not in new else "modified"
                   for identifier in sorted(old.keys() | new.keys()) if old.get(identifier) != new.get(identifier)}
        if changed:
            changes[key] = changed
    return changes


def impacted_paths(evidence, focus):
    reverse = defaultdict(set)
    for nid, roles in evidence["dependency_roles"].items():
        for prerequisite in set(roles["statement"]) | set(roles["proof"]):
            reverse[prerequisite].add(nid)
    paths, queue = {focus: [focus]}, deque([focus])
    while queue:
        nid = queue.popleft()
        for dependent in sorted(reverse[nid] - paths.keys()):
            paths[dependent] = paths[nid] + [dependent]
            queue.append(dependent)
    del paths[focus]
    return paths


def audit_assessment(report, assessment, evidence, semantic, *, positive):
    """Resolve each required dimension before certifying a negative outcome."""
    contributions, findings = semantic.get("contributions", {}), semantic.get("findings", {})
    pending = []

    def gap(step, reason, *, node=None):
        pending.append({"step": step, "reason": reason} | ({"node": node} if node else {}))

    for nid in evidence.get("unregistered_main_nodes", []):
        gap(5, "Register the exact author claim and contribution comparison.", node=nid)
    for cid, claim in evidence.get("contributions", {}).items():
        verdict = contributions.get(cid, {})
        if verdict.get("decision", "unresolved") == "unresolved":
            gap(5, f"{cid}: the literature comparison remains open.", node=claim["nodes"][0])
        if any(row["decision"] == "unresolved" for row in verdict.get("problem_parts", {}).values()):
            gap(5, f"{cid}: the public problem comparison still has unresolved parts.", node=claim["nodes"][0])

    original_steps = {nid: value["steps"] for handoff in assessment.get("proof_handoffs", [])
                      for nid, value in handoff["decisions"]["original_proofs"].items()}
    original_decisions = {nid: value["decision"] for handoff in assessment.get("proof_handoffs", [])
                          for nid, value in handoff["decisions"]["original_proofs"].items()}
    nodes = {node["id"]: node for node in report["nodes"]}
    confirmed, uncovered = {}, {}
    for fid, finding in evidence.get("findings", {}).items():
        decision = findings.get(fid, {}).get("decision")
        nid, kind = finding["node"], finding["kind"]
        if decision == "confirmed" and assessment.get("step5"):
            if kind == "theorem":
                decision = "confirmed" if nid in assessment.get("refuted_nodes", []) else "unresolved"
            if kind == "proof_step":
                recorded = original_steps.get(nid, {}).get(finding["step"], {})
                if (recorded.get("decision") not in {"gap", "invalid"}
                        or nodes[nid].get("original_proof") not in {"major_gap", "invalid"}):
                    decision = "unresolved"
            if decision == "confirmed":
                confirmed[fid] = {"kind": kind, "node": nid, "reason": findings[fid]["reason"],
                                  "impact": impacted_paths(evidence, nid) if kind != "contribution" else {}}
        if fid not in confirmed and decision != "dismissed":
            uncovered[fid] = nid
            gap(5, f"{fid}: a current certificate and consistent independent judgment are required.", node=nid)

    def supports(nid, kinds, **fields):
        return any(item["node"] == nid and item["kind"] in kinds
                   and all(evidence["findings"][fid].get(key) == value for key, value in fields.items())
                   for fid, item in confirmed.items())

    for nid, node in nodes.items():
        if node["kind"] in NON_PROOF | {"definition"}:
            continue
        refuted = nid in assessment.get("refuted_nodes", [])
        if refuted and not supports(nid, {"theorem"}):
            gap(5, "Register and review the refutation of the original statement.", node=nid)
        route = semantic["proofs"].get(nid, {})
        original = node.get("original_proof")
        step4 = original_decisions.get(nid)
        issue = supports(nid, {"proof_step", "theorem"})
        if original in ("major_gap", "invalid") or step4 in ("gap", "invalid"):
            if not issue:
                gap(5, "Close the original proof defect with checked evidence.", node=nid)
        elif (original not in ("faithful", "minor_completion")
              and not refuted and (original != "unavailable" or route.get("decision") != "not_in_manuscript")):
            gap(5, "The assessment of the original proof remains open.", node=nid)
        selected = set(evidence.get("verification_task", {}).get("required_proof_ids", []))
        if evidence["proof_route_required"] and (not selected or nid in selected):
            if route.get("decision") != "faithful" and not issue:
                gap(4, "Resolve the required original proof route.", node=nid)
            if issue and (route.get("decision") not in ("failed", "different_valid_route", "not_in_manuscript")
                          or len(route.get("steps", {})) != len(evidence["proofs"].get(nid, {}).get("steps", {}))):
                gap(5, "Review the original inference steps and route against the finding.", node=nid)

    for uid, use in evidence["uses"].items():
        verdict = semantic["uses"].get(uid, {})
        nid = use["node"]
        if verdict.get("attribution") != "correct" and not supports(nid, {"citation"}, use=uid, issue="attribution"):
            gap(5, f"{uid}: review and resolve the citation attribution.", node=nid)
        if (use["role"] == "proof" and verdict.get("decision") != "applicable"
                and not supports(nid, {"citation"}, use=uid, issue="applicability")):
            gap(5, f"{uid}: review and resolve the cited premises at this use.", node=nid)
    for cid, verdict in contributions.items():
        if verdict.get("claim_supported") is False and not any(
            evidence["findings"][fid].get("contribution") == cid for fid in confirmed
        ):
            gap(5, f"{cid}: register the conflict between the manuscript claim and the prior evidence.")
    for finding in report.get("findings", []):
        if (finding.get("severity") in {"critical", "major", "high", "blocking"}
                and finding.get("status") != "resolved" and finding.get("id") not in confirmed):
            gap(5, "An unresolved major finding needs a verified disposition.")

    repairs = {}
    if "contract" in evidence:
        from verification_contract import blockers as contract_blockers
        for step, nid, reason in contract_blockers(evidence, semantic, confirmed, nodes):
            gap(step, reason, node=nid)
    if "obligations" in evidence or "repairs" in evidence:
        from verification_assurance import blockers, repair_conflicts
        for nid, reason in blockers(evidence, semantic, confirmed):
            gap(5, reason, node=nid)
        conflicts = list(repair_conflicts(evidence, semantic, nodes, original_steps))
        rejected = {nid for nid, _ in conflicts}
        for nid, reason in conflicts:
            gap(5, reason, node=nid)
        for rid, item in evidence.get("repairs", {}).items():
            nid = item["node"]
            verdict = semantic.get("repairs", {}).get(rid, {})
            verified = assessment.get("step5") and nid not in rejected and verdict.get("decision") == "verified"
            repairs[rid] = {"status": "verified" if verified else "pending",
                            "original_proof": nodes[nid].get("original_proof"),
                            "impact": impacted_paths(evidence, nid)}

    if evidence.get("diagnostics") or evidence.get("route_diagnostics") or semantic["diagnostics"]:
        gap(5, "Resolve the current source, proof-route or review binding diagnostics.")
    complete = (not pending and assessment["verification_policy"] == "strict" and assessment.get("step5")
                and assessment["final_review"]["status"] == "passed"
                and not assessment["formalization_blockers"] and not assessment["conditional_dependencies"])
    status = ("completed_with_findings" if complete and confirmed else
              "passed" if complete and positive else "interim")
    return {"status": status, "scope_complete": status != "interim", "confirmed_findings": confirmed,
            "open_findings": sorted(uncovered), "pending": pending} | ({"repairs": repairs} if repairs else {})
