"""Program-derived obligatory local checks, shared by translation and audit."""

from .contracts import digest, require

RISK_CHECK_KINDS = {"model": "model_bridge", "construction": "construction",
                    "boundary": "representative_instance", "vacuity": "representative_instance"}
PASSAGE_REVIEW = "proof_passage_uses"


def inference_plan(inventory):
    """Freeze the whole obligation set before reading, without deciding semantics."""
    entries = []
    premises = {p["id"]: p for p in inventory.get("premises", [])}
    for node in inventory["nodes"]:
        if node.get("scope_role") != "target":
            continue
        local = {}
        for goal in node.get("required_checks", []):
            if goal.get("step") and goal["kind"] != "statement_clause":
                local.setdefault(goal["step"], []).append(goal)
        for step in node["proof_steps"]:
            key = [node["id"], step["id"]]
            goals = sorted(local.get(step["id"], []), key=lambda g:g["id"])
            binding = digest([key, step, [premises.get(p) for p in step.get("premises", [])], goals])
            entries.append(dict(node=key[0], step=key[1], binding=binding,
                                checks=[g["id"] for g in goals],
                                mode="local_and_mapped" if goals else "mapping_requires_review"))
    return {"entries":entries, "sha256":digest(entries)}


def grouped_inferences(plan, assigned):
    """One independent dependency reading covers a frozen group of steps."""
    groups = {}
    for entry in plan.get("entries", []):
        if not entry["checks"] and (entry["node"], "dependencies") in assigned:
            groups.setdefault(entry["node"], []).append(entry["step"])
    return groups


def inference_receipt(plan, checks):
    """Link all uncovered steps to the actual independent response, without parsing mathematics."""
    decisions = {(r["item"], r["aspect"]):r for r in checks}
    expected = {(r["node"], "dependencies") for r in plan["entries"]}
    groups = grouped_inferences(plan, expected)
    rows = []
    for owner, steps in groups.items():
        row = decisions.get((owner, "dependencies"))
        require(row and row.get("reason", "").strip() and row["decision"] not in {"not_applicable","unresolved"},
                "Independent inference review missing for " + owner)
        rows.append(dict(node=owner, steps=steps, review_sha256=digest(row),
                         decision=row["decision"], reason=row["reason"]))
    return dict(plan_sha256=plan["sha256"], groups=rows)


def inference_gaps(plan, inventory, graph, checked, proof):
    """Cross-check the frozen plan against existing independent and Lean receipts.

    A decision is evidence of review, not a positive mathematical verdict.
    Negative decisions still go through the ordinary findings and repair gates.
    """
    if plan != inference_plan(inventory):
        return ["changed inference plan"]
    dependencies = {r["item"] for r in graph["checks"] if r["aspect"] == "dependencies"}
    reviewed = {r["item"] for r in proof["checks"] if r["aspect"] == "original_step"}
    bindings = checked.get("proof_step_bindings", [])
    mapped = {(r["node"],r["step"]) for r in bindings if r.get("source_sha256") and r.get("owner")
              and all(r.get("mapping", {}).get(k) == r[k] for k in ("node","step"))}
    expected = {(r["node"],r["step"]) for r in plan["entries"]}
    problems = [list(key) for key in sorted(expected) if key not in mapped or key[0] not in dependencies
                or "/".join(key) not in reviewed]
    if mapped - expected or len(bindings) != len(mapped):
        problems.append("unexpected, duplicate or invalid inference binding")
    return problems


def proof_passages(inventory, root):
    """Index each exact frozen proof passage once and preserve all of its uses."""
    from .source import span_binding

    passages = {}
    owners = {}
    for node in inventory["nodes"]:
        for step in node["proof_steps"]:
            span = step["source"]
            source = {**span_binding(span, root), "excerpt": span["excerpt"]}
            passage_id = "proof-passage:" + digest({key: source[key] for key in
                                                   ("file", "source_sha256", "start_offset", "end_offset")})
            row = passages.setdefault(passage_id, {"id": passage_id, "source": source, "readings": {}, "uses": []})
            reading = {"claim": step["claim"], "premises": sorted(set(step["premises"]))}
            if "input_uses" in step:
                reading["input_uses"] = step["input_uses"]
            reading_id = digest(reading)
            row["readings"][reading_id] = reading
            use = {"node": node["id"], "step": step["id"], "reading": reading_id}
            row["uses"].append(use)
            # The closest enclosing local proof owns the location. Neither this
            # ranking nor equality of a physical passage identifies its inference.
            enclosing = [part for part in (node["proof_source"], node["source"]) if part and
                         part["file"] == span["file"] and
                         part["start_line"] <= span["start_line"] <= span["end_line"] <= part["end_line"]]
            width = min((part["end_line"] - part["start_line"] for part in enclosing), default=float("inf"))
            rank = (width, node["ordinal"], node["id"], step["id"])
            if passage_id not in owners or rank < owners[passage_id]:
                owners[passage_id] = rank
                row["owner"] = {"node": node["id"], "step": step["id"]}
                row["source"] = source
    return sorted(passages.values(), key=lambda row: (row["source"]["file"], row["source"]["start_line"],
                                                       row["source"]["end_line"], row["id"]))


def passage_review_rows(checked):
    """A shared location with different registered readings needs its own review."""
    return {row["id"]: row for row in checked.get("proof_passages", []) if len(row["readings"]) > 1}


def coincident_proof_passages(inventory, targets=None):
    """Identify shared source locations without asserting equivalent inferences."""
    groups = {}
    for node in inventory["nodes"]:
        for step in node["proof_steps"]:
            span = step["source"]
            offsets = span.get("offsets")
            position = (offsets["start"], offsets["end"]) if offsets else None
            key = (span["file"], span["start_line"], span["end_line"], span["excerpt"], position)
            groups.setdefault(key, []).append({"node": node["id"], "step": step["id"], "claim": step["claim"]})
    return [{"file": key[0], "start_line": key[1], "end_line": key[2], "offsets": key[4], "steps": steps}
            for key, steps in groups.items() if len({row["node"] for row in steps}) > 1
            and (targets is None or any(row["node"] in targets for row in steps))]


def node_local_checks(node):
    return [row for row in node.get("required_checks", [])
            if row["kind"] != "proof_step" or node["scope_role"] == "target"]


def proof_targets(nodes):
    """Definitions retain their type, but their mandatory local goals need proofs."""
    return {node["id"] for node in nodes if node["kind"] != "definition" or node_local_checks(node)}


def citation_goal_id(use, premise=None):
    return "use:" + use["id"] + (":conclusion" if premise is None else ":premise:" + premise)


def citation_checklist(inventory, goals):
    """Show the frozen Lean goals for each actual use of an external result."""
    return [
        {"use": use["id"], "node": use["node"], "external": use["external"], "source": use["source"],
         "context_ids": use["context"], "direction": use["direction"], "result": use["result"],
         "premises": [{"id": premise, "goal": goals.get(citation_goal_id(use, premise), {}).get("goal")}
                      for premise in use["premises"]],
         "conclusion_goal": goals.get(citation_goal_id(use), {}).get("goal")}
        for use in inventory["citation_uses"] if use["role"] == "proof"
    ]


def citation_certificates(inventory, submitted, goals):
    """Bind certificates to cited preconditions and the separate consequence."""
    from collections import Counter

    by_id = {row["id"]: row for row in submitted}
    checks, errors = [], []
    for use in inventory["citation_uses"]:
        if use["role"] != "proof":
            continue
        item = by_id.get(use["id"])
        premises = [] if item is None else item["premises"]
        supplied = Counter(row["id"] for row in premises)
        expected = set(use["premises"])
        conclusion = None if item is None else item["conclusion"]
        rows = [{**row, "id": citation_goal_id(use, row["id"])} for row in premises]
        if conclusion:
            rows.append({**conclusion, "id": citation_goal_id(use)})
        wrong_goals = [{"id": row["id"], "expected": goals[row["id"]]["goal"], "submitted": row["goal"]}
                       for row in rows if row["id"] in goals and row["goal"] != goals[row["id"]]["goal"]]
        # A proof of ¬P is good evidence for a finding, never for applying P.
        decision = (item or {}).get("decision")
        details = {
            "missing_premise_ids": sorted(expected - supplied.keys()),
            "unexpected_premise_ids": sorted(supplied.keys() - expected),
            "duplicate_premise_ids": sorted(key for key, count in supplied.items() if count > 1),
            "missing_conclusion": not conclusion,
            "changed_to_background": item is not None and item["decision"] == "background",
            "wrong_goals": wrong_goals,
            "nonpositive_evidence": [row["id"] for row in rows
                                     if decision == "applicable" and row.get("outcome") != "proved"],
            "rejected_without_refutation": decision == "not_applicable" and
                not any(row.get("outcome") == "refuted" for row in rows),
            "wrong_external": bool(item and "external" in item and item["external"] != use.get("external")),
        }
        if any(details.values()):
            errors.append({"field": "operative citation certificates", "use": use["id"], "node": use["node"],
                           "source": use["source"], "context_ids": use["context"], **details})
        else:
            checks.extend(rows)
    return checks, errors


def citation_evidence_conflicts(inventory, submitted, checked):
    """Reconcile occurrence, external result, goal, polarity and compiled certificate at acceptance."""
    bindings = {row["id"]: row for row in submitted}
    compiled = {row["id"]: row for row in checked}
    for use in inventory["citation_uses"]:
        key = use["id"]
        item = bindings.get(key)
        if item is None or item.get("external") != use.get("external"):
            yield key, "citation occurrence missing or bound to a different external result"
            continue
        if use["role"] != "proof":
            if item["decision"] not in {"background", "unresolved"}:
                yield key, "operative judgment needs a registered proof use"
            continue
        pairs, errors = citation_certificates({"citation_uses": [use]}, [item], {})
        if errors:
            yield key, "inconsistent citation application or refutation evidence"
        for pair in pairs:
            if any(compiled.get(pair["id"], {}).get(k) != pair[k] for k in ("goal", "proof", "outcome")):
                yield key, "compiled certificate differs from citation evidence for " + pair["id"]


def mandatory_goals(inventory, targets=None):
    nodes = {row["id"]: row for row in inventory["nodes"] if targets is None or row["id"] in targets}
    result = {row["id"]: {**row, "node": node["id"]} for node in nodes.values() for row in node_local_checks(node)}
    for use in inventory["citation_uses"]:
        if use["node"] not in nodes or use["role"] != "proof":
            continue
        for premise in use["premises"]:
            iid = citation_goal_id(use, premise)
            require(iid not in result, f"Ambiguous citation obligation {iid!r}. Rename the use or premise.")
            result[iid] = {"id": iid, "node": use["node"], "kind": "citation_premise", "step": use["step"],
                           "source": use["source"], "context_ids": use["context"], "claim": premise}
        iid = citation_goal_id(use)
        require(iid not in result, f"Ambiguous citation obligation {iid!r}. Rename the use or premise.")
        result[iid] = {"id": iid, "node": use["node"], "kind": "citation_consequence", "step": use["step"],
                       "source": use["source"], "context_ids": use["context"], "claim": use.get("result")}
    return result


def source_premises(inventory, requirement):
    node = next(row for row in inventory["nodes"] if row["id"] == requirement["node"])
    step = next((row for row in node["proof_steps"] if row["id"] == requirement.get("step")), None)
    ids = set(step["premises"] if step else []) | set(requirement.get("context_ids", []))
    return [row for row in inventory["premises"] if row["id"] in ids]
