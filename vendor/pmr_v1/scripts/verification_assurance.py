"""Version-bound local Lean obligations and manuscript repairs."""
import subprocess

from verification_evidence import array, bind_declaration, contains, declaration_offsets, dictionary, need, text, trace
from verification_manuscript import checked_proof


def enabled(state):
    return "verification_assurance.py" in state.get("rules", {}).get("files", {})


def entries(registry, field):
    return dictionary(registry.get(field, {}), field)


def request_rows(registry):
    for row in entries(registry, "obligations").values():
        yield dictionary(row, "Local obligation")
    for row in entries(registry, "repairs").values():
        repair = dictionary(row, "Repair")
        for field in ("claims", "steps", "additions"):
            for item in entries(repair, field).values():
                yield dictionary(item, "Repair certificate")


def requests(registry):
    inspected, comparisons, negations = set(), set(), set()
    for row in request_rows(registry):
        goal = bind_declaration(row.get("goal"), None)
        inspected.add(goal)
        inspected.update(bind_declaration(binding, None)
                         for binding in array(row.get("dependency_boundary", []), "Dependency boundary"))
        if "lean" in row:
            proof = bind_declaration(row["lean"], None)
            inspected.add(proof)
            pairs = negations if row.get("outcome") == "refuted" else comparisons
            pairs.add((goal, proof))
    return inspected, comparisons, negations


def certificate(row, rows, comparisons, negations, *, forbidden=(), positive_only=False):
    outcome = row.get("outcome", "proved" if "lean" in row else "pending")
    need(outcome in ({"pending", "proved"} if positive_only else {"pending", "proved", "refuted"}),
         "Invalid Lean obligation outcome.")
    need((outcome == "pending") == ("lean" not in row), "The outcome and Lean certificate disagree.")
    goal = bind_declaration(row.get("goal"), rows)
    result = {"goal": {"name": goal, "type_sha256": row["goal"]["type_sha256"]}, "status": "pending"}
    if outcome == "pending":
        return result
    proof = checked_proof(row["lean"], rows, forbidden=forbidden, boundary=row.get("dependency_boundary"))
    if rows is not None:
        pairs = negations if outcome == "refuted" else comparisons
        need((goal, proof["name"]) in pairs,
             f"{proof['name']}: Lean has not checked the exact {outcome} target {goal}.")
        result["status"] = outcome
    return result | {"lean": proof}


def obligation(row, sources, evidence, declarations, verify, _rows):
    kind = row.get("kind")
    nid = text(row.get("node"), "Obligation node")
    need(nid in evidence["statements"], "An obligation needs a mapped mathematical item.")
    result = {"node": nid, "kind": kind, "claim": text(row.get("claim"), "Local mathematical claim")}
    forbidden = declarations[nid]
    if kind == "proof_step":
        sid = text(row.get("step"), "Original inference step")
        step = evidence["proofs"].get(nid, {}).get("steps", {}).get(sid)
        need(step, "A local proof obligation needs an exact frozen original step.")
        result.update(step=sid, source=step["source"])
    elif kind in {"citation_premise", "citation_conclusion"}:
        uid = text(row.get("use"), "Citation use")
        use = evidence["uses"].get(uid)
        need(use and use["node"] == nid and use["role"] == "proof", "Select an operative use at this node.")
        result.update(use=uid, source=use["source"])
        if kind == "citation_premise":
            pid = text(row.get("premise"), "Instantiated premise")
            need(pid in use["applicability"]["premises"], "This premise is absent at the cited use.")
            result["premise"] = pid
        if use.get("declaration"):
            forbidden = [*forbidden, use["declaration"]]
    elif kind in {"statement_clause", "model_bridge", "representative_instance", "construction"}:
        source = sources.span(row.get("source"))
        need(any(contains(span, source) for span in evidence["statements"][nid]),
             "Bind the local check to a clause in the frozen statement.")
        result["source"] = source
        if "part" in row:
            need(kind in {"statement_clause", "construction"}, "An identified part needs a subclaim or construction.")
            result["part"] = text(row["part"], "Frozen statement part")
        if "risk" in row:
            need(kind in {"model_bridge", "representative_instance"}, "A bound model risk needs a bridge or instance.")
            result["risk"] = text(row["risk"], "Frozen model risk")
        if kind in {"statement_clause", "construction"}:
            forbidden = ()
    else:
        raise ValueError("Unknown local obligation kind.")
    context = []
    for premise in array(row.get("context", []), "Local premises"):
        item = dictionary(premise, "Local premise")
        state = item.get("state")
        need(state in ("available", "pending"), "Local premise state must be available or pending.")
        context.append({"claim": text(item.get("claim"), "Premise claim"), "state": state,
                        "source": sources.span(item.get("source"))})
    required = row.get("required", True)
    need(type(required) is bool, "An obligation's required flag must be boolean.")
    return result | verify(row, forbidden=forbidden) | {"context": context, "required": required}


REPAIR_KINDS = {"local_fix", "substantial_completion", "statement_revision"}
INTERFACE_KINDS = {"statement_clause", "model_bridge", "representative_instance", "construction"}


def repair(row, sources, evidence, declarations, verify, rows):
    kind = row.get("kind")
    nid = text(row.get("node"), "Repair node")
    need(kind in REPAIR_KINDS and nid in evidence["statements"], "A repair needs a valid kind and original statement.")
    original = declarations[nid]
    revised = sources.span(row.get("revised_source"))
    need(revised["artifact"] is not None, "Freeze the revised text in a separate checkpoint.")
    result = {"kind": kind, "node": nid, "original_statement": evidence["statements"][nid],
              "mapped_claims": sorted(original),
              "revised_source": revised, "reason": text(row.get("reason"), "Reason for the proposed revision")}
    steps = evidence["proofs"].get(nid, {}).get("steps", {})
    sid = row.get("step")
    if kind != "statement_revision" or sid is not None:
        need(isinstance(sid, str) and sid in steps, "Bind the repair to the exact original inference step.")
        result.update(step=sid, original_step=steps[sid]["source"])
    preceding_text = [steps[sid]["source"]] if sid else result["original_statement"]
    need(all(revised["sha256"] != span["sha256"] for span in preceding_text),
         "The revision excerpt is identical to the cited original.")

    for field in ("claims", "steps", "additions"):
        recorded = {}
        for key, entry in entries(row, field).items():
            item = dictionary(entry, "Repair certificate")
            checked = verify(item, forbidden=() if field == "claims" else original, positive_only=True)
            name = checked["goal"]["name"]
            if field == "claims":
                if kind == "statement_revision":
                    need(name not in original and checked.get("lean", {}).get("name") not in original,
                         "A revised statement needs its own Lean declarations.")
                else:
                    need(key == name and name in original,
                         "A proof repair must target the mapped declaration of the frozen statement.")
            elif field == "steps":
                need(key in steps, "A repaired step must identify a frozen original step.")
                checked["source"] = steps[key]["source"]
            else:
                checked["role"] = text(item.get("role"), "Mathematical role of the added lemma")
            recorded[key] = checked
        result[field] = recorded
    if rows is not None:
        claims = {item["lean"]["name"] for item in result["claims"].values() if item["status"] == "proved"}
        if claims:
            paths, _ = trace(claims, rows, set())
            for entry in (*result["steps"].values(), *result["additions"].values()):
                if entry["status"] == "proved":
                    name = entry["lean"]["name"]
                    need(name in claims or name in paths, f"{name} is outside the checked repair proof path.")
                    entry["proof_path"] = paths.get(name, [name])
    return result


def collect(raw, sources, evidence, declarations, rows, comparisons, negations, project):
    positive = {(row["interface"], row["proof"]) for row in comparisons if row["equal"]}
    negative = {(row["interface"], row["proof"]) for row in negations if row["equal"]}

    def declaration_source(name):
        actual = rows[name]
        file = actual.get("source_file")
        location = actual.get("source_range")
        if not (project and file and location):
            return None
        data, _, sha256 = sources.file(file, project)
        need(sha256 == actual["source_sha256"], "The Lean obligation has a stale source file.")
        start, end = declaration_offsets(data, location)
        span = sources.generate(file, artifact=project, offsets=(start, end))["span"]
        return sources.span(span)

    def verify(row, **options):
        result = certificate(row, rows, positive, negative, **options)
        if rows is not None:
            goal = result["goal"]["name"]
            if "lean" not in result or goal != result["lean"]["name"]:
                if source := declaration_source(goal):
                    result["goal_source"] = source
            if "lean" in result and (source := declaration_source(result["lean"]["name"])):
                result["lean"]["source"] = source
        return result

    for field, parse in (("obligations", obligation), ("repairs", repair)):
        if field not in raw:
            continue
        evidence[field] = {}
        try:
            items = entries(raw, field)
        except ValueError as error:
            evidence["diagnostics"].append(str(error))
            continue
        for identifier, item in sorted(items.items()):
            try:
                evidence[field][identifier] = parse(dictionary(item, field), sources, evidence, declarations,
                                                    verify, rows)
            except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
                evidence["diagnostics"].append(f"{field}/{identifier}: {error}")


def review(evidence, raw, result, decisions):
    if "obligations" in evidence:
        result["obligations"] = decisions(raw.get("obligations", {}), evidence["obligations"],
                                          {"consistent", "different", "unresolved"}, "Local obligations")
        for oid, item in evidence["obligations"].items():
            verdict = result["obligations"].get(oid, {})
            if (item["kind"] in {"citation_premise", "citation_conclusion"} and item["status"] == "refuted"
                    and verdict.get("decision") == "consistent"
                    and result["uses"].get(item["use"], {}).get("decision") == "applicable"):
                result["diagnostics"].append(f"{oid}: a checked local refutation conflicts with the citation review.")
            if item["required"] and (item["status"] != "proved" or verdict.get("decision") != "consistent"
                                     or any(row["state"] == "pending" for row in item["context"])):
                interface = item["kind"] in INTERFACE_KINDS
                target = "formalization_blockers" if interface else "paper_blockers"
                message = f"{item['node']}/{oid}: the required local obligation has not passed."
                result[target].append(message)
                if not interface and evidence["proof_route_required"]:
                    result["route_blockers"].append(message)
    if "repairs" not in evidence:
        return

    def repair_review(rid, entry):
        row = evidence["repairs"][rid]
        method = entry.get("method")
        need(method in ("preserved", "changed", "unresolved"), "Review the relation to the original method.")
        issue = entry.get("original_issue")
        if entry["decision"] == "verified":
            claims, steps, additions = (row[key] for key in ("claims", "steps", "additions"))
            need(claims and all(item["status"] == "proved" for group in (claims, steps, additions)
                                for item in group.values()), f"{rid}: complete the actual Lean repair checks.")
            if row["kind"] != "statement_revision":
                need(issue in ("gap", "invalid"), f"{rid}: identify the defect in the original step.")
                need(method == "preserved" and row["step"] in steps,
                     f"{rid}: verify the changed step and confirm the original method is retained.")
                need(set(claims) == set(row["mapped_claims"]), f"{rid}: verify every mapped original claim.")
            need(row["kind"] != "substantial_completion" or additions,
                 f"{rid}: bind the added mathematical lemmas and their roles.")
            need(method != "unresolved", f"{rid}: review the revised proof method.")
        return {"method": method, "original_issue": issue}

    result["repairs"] = decisions(raw.get("repairs", {}), evidence["repairs"], {"verified", "needs_work", "unresolved"},
                                  "Repairs", detail=repair_review)


def repair_conflicts(evidence, semantic, nodes, original_steps):
    for rid, row in evidence.get("repairs", {}).items():
        verdict = semantic.get("repairs", {}).get(rid, {})
        if verdict.get("decision") != "verified" or row["kind"] == "statement_revision":
            continue
        nid, sid = row["node"], row["step"]
        issue = verdict["original_issue"]
        original = nodes[nid].get("original_proof")
        step = original_steps.get(nid, {}).get(sid, {}).get("decision")
        if original not in {"major_gap", "invalid"} or step != issue:
            yield nid, f"{rid}: the repair classification disagrees with the reviewed original inference {sid}."


def blockers(evidence, semantic, confirmed):
    """Pending obligations do not get credit from an unrelated proof."""
    for oid, item in evidence.get("obligations", {}).items():
        verdict = semantic.get("obligations", {}).get(oid, {})
        if not item["required"]:
            continue
        if (item["status"] == "pending" or verdict.get("decision") != "consistent"
                or any(row["state"] == "pending" for row in item["context"])):
            yield item["node"], f"{oid}: the registered local obligation still needs evidence or review."
        elif item["status"] == "refuted" and not disposed_refutation(item, evidence, confirmed):
            yield item["node"], f"{oid}: disposition of the verified refutation is required."


def disposed_refutation(item, evidence, confirmed):
    for fid in confirmed:
        finding = evidence["findings"][fid]
        if finding["node"] != item["node"]:
            continue
        if (item["kind"] == "proof_step" and finding["kind"] == "proof_step"
                and finding["step"] == item["step"] and finding["goal"] == item["goal"]
                and finding["certificate"]["name"] == item["lean"]["name"]):
            return True
        if (item["kind"] in {"citation_premise", "citation_conclusion"} and finding["kind"] == "citation"
                and finding["use"] == item["use"] and finding["issue"] == "applicability"):
            return True
    return False
