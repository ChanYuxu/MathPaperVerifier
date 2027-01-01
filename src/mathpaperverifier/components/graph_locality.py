"""Mechanical navigation and conservative locality of reviewed Step 2 repairs.

The comparison hints have no effect on the verdict. A prior objection can be
localized only from structured fields, a checked edit and the same source view.
"""
from collections import defaultdict


def proof_locations(nodes):
    """Group substantial detached proofs with their actual written argument.

    Positions only influence workload assignment. They never assert an
    identification, a dependency or a coverage match between two inventories.
    """
    result = {}
    for node in nodes:
        src, proof = node["source"], node.get("proof_source")
        steps = node.get("proof_steps", ())
        if (not proof or len(steps) < 3 or
                (src["file"] == proof["file"] and
                 proof["start_line"] <= src["end_line"] + 1 and
                 src["start_line"] <= proof["end_line"] + 1)):
            continue
        positions = sorted(p["start_line"] for step in steps if (p := step.get("source"))
                           and p["file"] == proof["file"]
                           and proof["start_line"] <= p["start_line"] <= p["end_line"] <= proof["end_line"])
        if len(positions) * 2 > len(steps):
            result[node["id"]] = (proof["file"], positions[len(positions)//2])
    return result


def comparison_hints(inventory, checked, selected, crossrefs):
    """Flag differences between owners of ONE physical occurrence, not a target."""
    from .source_attention import indirect_permissions
    from .inventory_first_pass import inference_attention
    hints = []
    occurrences = defaultdict(list)
    for row in checked["cross_references"]:
        candidate = row["candidate"]
        if not {"start_offset", "end_offset", "target", "source"} <= candidate.keys():
            continue
        key = (candidate["source"]["file"], candidate["start_offset"], candidate["end_offset"], candidate["target"])
        occurrences[key].append(row)
    assigned = {(row["node"], row["candidate"]["id"]) for row in crossrefs}
    for group in occurrences.values():
        if len(group) < 2 or not any(row["node"] in selected or
                                    (row["node"], row["candidate"]["id"]) in assigned for row in group):
            continue
        readings = [{"node": row["node"], "role": row["resolution"].get("role"),
                     **({"label_owner": row["resolution"]["label_owner"]} if row["resolution"].get("label_owner") else {}),
                     "resolved_node": row["resolution"].get("resolved_node")} for row in group]
        if len({(row["role"], row["resolved_node"]) for row in readings}) > 1:
            hints.append({"compare": "same_occurrence_different_readings", "source": group[0]["candidate"]["source"],
                          "readings": readings})
    origins = defaultdict(list)
    for premise in inventory.get("premises", []):
        origins[premise["id"]].append(premise)
    for node in inventory["nodes"]:
        if node["id"] not in selected:
            continue
        for clause in node.get("clauses", []):
            if clause.get("check") or not clause.get("source"):
                continue
            candidates = [goal["id"] for goal in node.get("required_checks", [])
                          if goal.get("kind") == "statement_clause" and goal.get("source") == clause["source"]]
            if candidates:
                hints.append({"compare": "unbound_clause_same_span", "node": node["id"], "component": clause["id"],
                              "source": clause["source"], "candidate_checks": candidates})
        if paths := indirect_permissions(node, origins):
            hints.append({"compare": "indirect_permissions", "node": node["id"], "paths": paths})
        if node.get("proof_steps"):
            checks = defaultdict(list)
            for goal in node.get("required_checks", []):
                checks[goal.get("step")].append(goal["id"])
            reasons = {row["step"]: row for row in inference_attention(node, checks, origins)}
            unlinked = []
            for step in node["proof_steps"]:
                key = step["id"]
                if checks.get(key):
                    continue
                related = [u["id"] for u in inventory.get("citation_uses", [])
                           if u["node"] == node["id"] and u.get("step") == key and u["role"] == "proof"]
                unlinked.append({"step":key, "operative_uses":related,
                                 **{k:v for k,v in reasons.get(key,{}).items() if k in {"compare", "consumers"}}})
            if unlinked:
                hints.append({"compare":"steps_without_explicit_local_check", "node":node["id"],
                              "inspect":unlinked})
    return hints


def separate_goal(finding, old, new):
    """Identify an actually added obligation, never infer a match from nearby text."""
    owner = finding["node"]
    edits = finding.get("registry_edits") or []
    if (owner not in new.nodes or len(edits) != 1 or edits[0]["operation"] != "register_check"
            or finding.get("kind") != "inventory" or finding.get("component")
            or finding.get("certificate") or finding.get("use") or finding.get("contribution")):
        return None
    prior, current = old.nodes[owner], new.nodes[owner]
    if any(prior.get(k) != current.get(k) for k in set(prior) | set(current)
           if k not in {"required_checks", "pdf_location", "proof_pdf_location"}):
        return None
    goal = {k: v for k, v in edits[0].items() if k != "operation"}
    goal["source"] = finding["source"]
    registered = {g["id"]: g for g in current["required_checks"]}
    if any(g["id"] == goal["id"] or g != registered.get(g["id"]) for g in prior["required_checks"]):
        return None
    if registered.get(goal["id"]) == goal and goal["step"] == finding.get("step"):
        return goal["id"]
    return None


def repaired_objection(finding, old, new, checks):
    """Prove locality, never correctness. Reopen the repair and both owner facets.

    The fallback requires an exact structured review target. Missing fields,
    wider edits to a clause or an unchanged reference keep the whole-owner
    veto. Free text is never parsed.
    """
    source, nid = finding.get("source"), finding["node"]
    if (not source or not old.view or not new.view or old.edition != new.edition
            or finding.get("kind") != "inventory" or nid not in new.nodes
            or any(finding.get(k) for k in ("pdf_locator_parts", "use", "contribution"))):
        return None
    if edits := finding.get("registry_edits"):
        # A proof edge attached to a numbered statement clause can occur
        # outside the proof enclosure. Demand both explicit operations and
        # verify the exact old and new check and dependency sets.
        cert = finding.get("certificate")
        if (len(edits) != 2 or not cert or finding.get("scope") != "source" or finding.get("step")
                or finding.get("component") or checks.get((nid, "dependencies"), {}).get("decision") not in {"gap", "different"}):
            return None
        edge = next((e for e in edits if e["operation"] == "add_dependency" and e.get("role") == "proof"), {})
        extension = next((e for e in edits if e["operation"] == "extend_check_dependencies" and e.get("id") == cert), {})
        target = edge.get("target")
        if not target or extension.get("add") != [target]:
            return None
        prior, after = old.nodes[nid], new.nodes[nid]
        if (target in prior["proof_dependencies"] or target not in after["proof_dependencies"]
                or target not in new.nodes or prior["clauses"] != after["clauses"]):
            return None
        goal = next((row for row in prior["required_checks"] if row["id"] == cert), None)
        amended = next((row for row in after["required_checks"] if row["id"] == cert), None)
        if (not goal or not amended or goal["kind"] != "statement_clause" or goal.get("step")
                or extension.get("previous_dependencies") != goal["allowed_dependencies"]
                or target in goal["allowed_dependencies"]
                or set(amended["allowed_dependencies"]) != set(goal["allowed_dependencies"]) | {target}
                or {**goal, "allowed_dependencies": amended["allowed_dependencies"]} != amended):
            return None
        file, start, end = old.exact_passage(goal["source"])
        own, left, right = old.exact_passage(source)
        if file != own or not start <= left < right <= end:
            return None
        return {"source": goal["source"], "facets": {"goal", "proof"}, "reopened_check": cert}
    if finding.get("scope") == "proof_step" and finding.get("step"):
        if (any(finding.get(k) for k in ("component","certificate"))
                or checks.get((nid,"dependencies"),{}).get("decision") not in {"gap","different"}):
            return None
        # Reopen both owner facets and all intersecting uses. Never infer a
        # mathematical correction from an unchanged label or similar prose.
        previous, current = old.nodes[nid], new.nodes[nid]
        if ({**previous,"proof_steps":current["proof_steps"]} != current
                or len(previous["proof_steps"]) != len(current["proof_steps"])):
            return None
        pairs = [(a,b) for a,b in zip(previous["proof_steps"],current["proof_steps"],strict=True) if a != b]
        if len(pairs) != 1:
            return None
        a,b = pairs[0]
        if (a["id"] == b["id"] == finding["step"] and
                old.exact_passage(a["source"]) == old.exact_passage(source)
                == new.exact_passage(b["source"]) == new.exact_passage(source)):
            return {"source":source, "facets":{"proof","goal"}}
        return None
    if finding.get("scope") == "component" and finding.get("component") and finding.get("certificate"):
        previous = old.nodes[nid]
        goal_id, cid = finding["certificate"], finding["component"]
        if checks.get((nid, "inventory"), {}).get("decision") not in {"gap", "different"}:
            return None
        candidates = [row for row in previous["required_checks"] if row["id"] == goal_id
                      and row["kind"] == "statement_clause" and row["source"] == source and row.get("step") == finding.get("step")]
        clauses = [row for row in previous["clauses"] if row["id"] == cid and row["source"] == source and row["check"] is None]
        if len(clauses) != 1 or len(candidates) != 1 or any(row["check"] == goal_id for row in previous["clauses"]):
            return None
        amended = [{**row, "check": goal_id} if row["id"] == cid else row for row in previous["clauses"]]
        if {**previous, "clauses": amended} != new.nodes[nid]:
            return None
        old.exact_passage(source)
        new.exact_passage(source)
        return {"source": source, "facets": {"goal", "proof"}, "reopened_check": goal_id}
    if finding.get("scope") != "source" or any(finding.get(k) for k in ("component", "certificate", "step")):
        return None
    refs = [ref for ref in old.by_node[nid] if ref["candidate"]["source"] == source]
    if len(refs) != 1:
        return None
    ref = refs[0]
    key = nid + "/" + ref["candidate"]["id"]
    current = new.references.get(key)
    if (checks.get((key, "dependency_role"), {}).get("decision") not in {"gap", "different"}
            or not current or current["candidate"] != ref["candidate"] or current["node"] != nid
            or current["resolution"].get("role") == ref["resolution"].get("role")):
        return None
    exact = (source["file"], ref["candidate"].get("start_offset"), ref["candidate"].get("end_offset"))
    if old.exact_passage(source) != exact or new.exact_passage(source) != exact:
        return None
    return {"source": source, "facets": {"proof", "goal"}}


def review_load(rows, inventory, *, by_id=None):
    """Scheduling units only. Bound the influence of one large indivisible node.

    Every decision has base cost one. Count the manuscript-wide pass
    separately from a local item. For an unusually large owner retain
    a bounded contribution from the remaining inference records.
    """
    units = len(rows)
    if by_id is None:
        by_id = {node["id"]: node for node in inventory["nodes"]}
    if ("task_scope", "coverage") in rows:
        # One judgment checks the whole inventory and all its exclusions.
        # Without this term the first section also receives a full local load.
        units += min(48, (len(by_id)+1)//2 +
                     sum(len(inventory.get(k, ())) for k in ("sections", "scope_resolution", "excluded"))//3)
    for nid in {item for item, aspect in rows if aspect in {"inventory", "dependencies"}}:
        if node := by_id.get(nid):
            detail = sum(len(node.get(field, [])) for field in ("clauses", "proof_steps", "required_checks"))
            units += min(8, (detail + 2) // 3) + min(8, max(0, detail-24)//4)
    return units


def balanced_scopes(clusters, inventory, limit):
    """Minimum peak estimated load among contiguous, indivisible source groups."""
    ordered = [clusters[k] for k in sorted(clusters)]
    by_id = {node["id"]: node for node in inventory["nodes"]}
    loads = [review_load(rows, inventory, by_id=by_id) for rows in ordered]

    def partition(cap):
        groups, current, cost = [], set(), 0
        for index, (rows, units) in enumerate(zip(ordered, loads)):
            # When spare workers remain, leave one atomic group per worker.
            if current and (cost + units > cap or len(ordered) - index == limit - len(groups) - 1):
                groups.append(current)
                current, cost = set(), 0
            current.update(rows)
            cost += units
        return groups + [current]

    lo, hi = max(loads), sum(loads)
    while lo < hi:
        middle = (lo + hi) // 2
        if len(partition(middle)) > limit:
            lo = middle + 1
        else:
            hi = middle
    return partition(lo)


def source_review_scopes(clusters, inventory, limit, *, revision, reader_only=None):
    """Keep each physical reference and its census rows with one reader.

    A reader whose proposed correction is applied becomes a contributor.
    Separating dense reference work from the owner edits keeps unrelated
    readers independent. Any reader can still object or submit a correction.
    """
    expected = set().union(*clusters.values())
    load = review_load(expected, inventory)
    if revision:
        # Avoid launching many near-empty readers on small late revisions.
        # Include the size of the node records, not just the checklist.
        limit = min(limit, max(1, (load + 55) // 56))
    if limit < 3:
        return balanced_scopes(clusters, inventory, limit)
    refs, rest = {}, {}
    for position, rows in clusters.items():
        roles = {key for key in rows if key[1] == "dependency_role"}
        if roles:
            refs[position] = roles
        if rows - roles:
            rest[position] = rows - roles
    count = sum(map(len, refs.values()))
    if count < 24 or len(expected) - count < 24:
        return balanced_scopes(clusters, inventory, limit)
    # Keep the larger owner, premise and proof records on enough workers.
    # One independent reader can often cover both sides of a reference.
    ref_width = min(len(refs), limit - 1, max(1, round(limit * count / load),
                                            min(limit // 3, (count + 91) // 92)))
    owner_width = min(len(rest), limit - ref_width)
    ref_width = min(len(refs), limit - owner_width)
    split = (balanced_scopes(rest, inventory, owner_width)
             + balanced_scopes(refs, inventory, ref_width))
    # Separating a passage from its references prevents an editing reviewer
    # invalidating other readers' judgments. When everyone is already on a
    # findings-only assignment this just sends the passage to two readers.
    if reader_only and refs.keys() & rest.keys():
        together = balanced_scopes(clusters, inventory, min(limit,len(clusters)))
        peak = lambda plan: max(review_load(batch,inventory) for batch in plan)
        if (len(together) >= len(split) and all(map(reader_only,together))
                and peak(together) <= peak(split)):
            return together
    return split
