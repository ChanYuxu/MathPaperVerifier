"""Deterministic acceptance obligations. Semantic decisions remain review evidence."""
from pathlib import Path

from .contracts import POLICY, ContractError, Result, digest, require, write_json
from .files import inside
from .fidelity import DIFFERENCES, fidelity_status, interface_edges, needs_review
from .obligations import PASSAGE_REVIEW, RISK_CHECK_KINDS, passage_review_rows
from .review_findings import positive_decisions, uncovered
from .schemas import SCHEMAS, validate

AXIOMS = {"propext", "Classical.choice", "Quot.sound"}


def data(inputs, key):
    return inputs[key]["result"]["data"]


def payload_path(inputs, key, relative):
    return inside(Path(inputs[key]["artifact"]), relative)


def unique(rows, key="id"):
    values = [row[key] for row in rows]
    require(len(values) == len(set(values)), f"Duplicate {key} in candidate.")
    return {row[key]: row for row in rows}


def source_offsets(span, lines):
    """The same exact occurrence checks for cold and indexed source reads."""
    start, end = span["start_line"], span["end_line"]
    require(1 <= start <= end <= len(lines), "Source line range is invalid.")
    selected = "\n".join(lines[start-1:end])
    offsets = span.get("offsets")
    if offsets:
        require(0 <= offsets["start"] < offsets["end"] <= len(selected) and selected[offsets["start"]:offsets["end"]] == span["excerpt"], "Source offsets do not match frozen input.")
    else:
        from .source_locators import unique_position
        require(span["excerpt"].strip() and unique_position(selected, span["excerpt"]) is not None,
                "Source excerpt is absent or ambiguous; supply exact offsets.")
    if offsets:
        return offsets
    pos = selected.index(span["excerpt"])
    return {"start":pos, "end":pos+len(span["excerpt"])}


def source_span(span, source):
    import hashlib
    path = inside(source, span["file"])
    offsets = source_offsets(span,path.read_text(encoding="utf-8").splitlines())
    return {"file": span["file"], "start_line": span["start_line"], "end_line": span["end_line"],
            "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "excerpt_sha256": hashlib.sha256(span["excerpt"].encode()).hexdigest(),
            "offsets": offsets}


def validate_inventory_node_fields(node, sections, source):
    """Check source bindings and fields without assuming a complete graph."""
    source_span(node["source"], source)
    for row in node["sources"]:
        source_span(row["span"], source)
    if node["proof_source"]:
        source_span(node["proof_source"], source)
    for location in (node["pdf_location"], node["proof_pdf_location"]):
        if location:
            require((source / (location["file"] + ".pages") / f"{location['page']:04}.txt").is_file(), "PDF location has no rendered frozen page.")
            box = location["box"]
            require(box is None or len(box) == 4 and all(0 <= coordinate <= 1 for coordinate in box)
                    and box[0] < box[2] and box[1] < box[3], "Use a normalized nonempty PDF selection box.")
    require(node["section"] in sections and (node["proof_section"] is None or node["proof_section"] in sections), "A mathematical item has an unknown statement/proof subsection.")
    require(node["kind"] != "definition" or not node["proof_steps"], "Register substantive well-definedness/existence proofs as source-bound claim or construction nodes linked to the definition.")
    if node["origin"] == "prose":
        require(node["kind"] == "definition", node["id"] + ": origin=prose is reserved for definitions. "
                "Use origin=inline for an unnumbered claim or construction in the body, or numbered with its printed number.")
        require(node["supplement_number"], node["id"] + ": A prose definition needs a stable supplemental number.")
    require(node["origin"] != "numbered" or node["printed_number"], "A numbered item needs its actual printed number.")
    unique(node["proof_steps"])
    unique(node["required_checks"])
    for row in node["proof_steps"] + node["required_checks"]:
        source_span(row["source"], source)


def validate_inventory_node_obligations(node, source):
    """Check clauses, risks and local proof goals owned by a single item."""
    clauses, checks = unique(node["clauses"]), unique(node["required_checks"])
    require(clauses, "Every mathematical item needs an explicit claim/component census.")
    for clause in clauses.values():
        source_span(clause["source"], source)
        if "type_inputs" in clause:
            named = clause["type_inputs"]
            require(len(set(named)) == len(named) and set(named) <= set(node["statement_dependencies"]),
                    "A clause input needs its own distinct statement dependency.")
            require(clause["check"] in checks and checks[clause["check"]]["kind"] == "statement_clause"
                    and sum(c["check"] == clause["check"] for c in clauses.values()) == 1,
                    "A typed assertion needs its own statement check.")
        require(len(clauses) <= 1 or clause["check"] in checks, "Every component of a compound claim needs a local Lean obligation.")
    for risk in unique(node["risks"]).values():
        source_span(risk["source"], source)
        require(risk["checks"] and set(risk["checks"]) <= checks.keys(), "An identified risk cannot omit its mandatory local checks.")
        kinds = {checks[iid]["kind"] for iid in risk["checks"]}
        required_kind = RISK_CHECK_KINDS.get(risk["kind"])
        require(required_kind is None or required_kind in kinds, "The local check does not cover the identified risk kind. "
                f"{node['id']}/{risk['id']} needs {required_kind}, got {sorted(kinds)}.")
    for check in checks.values():
        require(check["step"] is None or check["step"] in unique(node["proof_steps"]), "A local obligation references an unknown inference.")
        require(node["id"] not in check["allowed_dependencies"], "A local obligation cannot permit its own whole conclusion.")
        require(check["kind"] != "proof_step" or check["step"] is not None, "A proof-step check needs the exact original inference ID.")


def missing_input_uses(inventory):
    """Return actionable locations for fresh, locally checked proof steps."""
    gaps = []
    for node in inventory["nodes"]:
        checks = {c["step"] for c in node["required_checks"] if c["step"] is not None}
        for s in node["proof_steps"]:
            if s["id"] in checks and s["premises"] and "input_uses" not in s:
                gaps.append({"node":node["id"], "step":s["id"], "premises":s["premises"]})
    return gaps


def validate_input_uses(node, premises, nodes=None):
    """Validate a first-reading map without inferring any mathematical judgment.

    Direct inputs are the author's *requested* Lean references, checked against
    existing permissions. The premise itself remains in the manuscript graph.
    """
    checks = {c["id"]: c for c in node["required_checks"]}
    earlier = {}
    for step in node["proof_steps"]:
        if "input_uses" in step:
            local = {k for k, c in checks.items() if c["step"] == step["id"]}
            ids = [u["premise"] for u in step["input_uses"]]
            prefix = f'{node["id"]}/{step["id"]}: '
            require(len(ids) == len(set(ids)) == len(step["premises"]) and set(ids) == set(step["premises"]),
                    prefix + "Map each actual premise once, with no omissions or extra inputs.")
            for use in step["input_uses"]:
                p = premises.get(use["premise"])
                require(p and p["node"] == node["id"], prefix + "Use a premise registered to this owner.")
                require(use["subject"].strip() and use["purpose"].strip(),
                        prefix + "Name the mathematical object and how this step uses it.")
                if p["kind"] == "earlier_result" and p["step"] is not None:
                    require(p["step"] in earlier, prefix + "A prior result must already be established in this proof.")
                targets = set(use["goals"])
                direct = set(use["direct"])
                require(targets and len(targets) == len(use["goals"]) and targets <= local,
                        prefix + "Choose distinct checks of this exact inference for " + p["id"])
                require(len(direct) == len(use["direct"]) and direct <= set(p["dependencies"]),
                        prefix + "A direct input must come from this premise: " + p["id"])
                through = set(use["through"])
                require(len(through) == len(use["through"]) and not through.intersection(p["dependencies"]),
                        prefix + "Indirect and direct premise inputs must be distinct.")
                if through and nodes is not None:
                    # Only one actual hop from this premise, never the owner's dependency closure.
                    via = {d for target in p["dependencies"] if target in nodes
                           for d in nodes[target]["statement_dependencies"]}
                    if p["kind"] == "earlier_result" and p["step"] in earlier:
                        via.update(d for k in earlier[p["step"]]["premises"] if k in premises
                                   for d in premises[k]["dependencies"])
                    require(node["id"] not in through and through <= via,
                            prefix + "No registered path through this premise: " + p["id"])
                for key in targets:
                    require(direct <= set(checks[key]["allowed_dependencies"]),
                            prefix + "A direct input is outside the original permissions of " + key)
        earlier[step["id"]] = step


def validate_inventory_node(node, nodes, premises, sections, source):
    validate_inventory_node_fields(node, sections, source)
    require(node["parent_item"] is None or node["parent_item"] in nodes and node["parent_item"] != node["id"], "Invalid parent of a split mathematical item.")
    require(set(node["context_dependencies"]) <= nodes.keys(), "Unknown reading/context dependency.")
    for role in ("statement_dependencies", "proof_dependencies", "context_dependencies"):
        require(len(node[role]) == len(set(node[role])) and set(node[role]) <= nodes.keys()
                and node["id"] not in node[role], "Invalid or unknown source dependency.")
    for step in node["proof_steps"]:
        require(set(step["premises"]) <= premises.keys(), "An original inference has an unregistered local premise.")
        required_dependencies = {dep for pid in step["premises"] for dep in premises[pid]["dependencies"]} - {node["id"]}
        require(required_dependencies <= set(node["statement_dependencies"] + node["proof_dependencies"]), "A local premise is absent from the source dependency graph.")
    validate_inventory_node_obligations(node, source)
    validate_input_uses(node, premises, nodes)
    from .dependency_roles import validate_roles
    validate_roles(node,nodes,premises)
    for check in node["required_checks"]:
        require(set(check["allowed_dependencies"]) <= nodes.keys(), "Local context permits an unknown source node.")


def citation_context_gaps(uses, premises):
    names = {row["id"] for row in premises}
    return [{"use": row["id"], "node": row["node"], "source": row["source"], "unknown_premises": missing}
            for row in uses if (missing := sorted(set(row["context"]) - names))]


def validate_inventory_citation(row, nodes, externals, source):
    require(row["node"] in nodes and len(row["premises"]) == len(set(row["premises"])), "Invalid citation use.")
    source_span(row["source"], source)
    require(row["external"] in externals, "A citation occurrence needs its shared external-result registry entry.")
    require(row["step"] is None or row["step"] in unique(nodes[row["node"]]["proof_steps"]),
            "Citation occurrence references an unknown original inference.")


def validate_inventory_premise(row, nodes, source):
    source_span(row["source"], source)
    require(row["node"] in nodes and set(row["dependencies"]) <= nodes.keys(), "A premise has an unknown source context.")
    if supporting := row.get("supporting_sources"):
        from .source import passage_identity

        locations = [passage_identity(span, source) for span in [row["source"], *(entry["source"] for entry in supporting)]]
        require(len(locations) == len(set(locations)), "A premise repeats an exact supporting source passage.")
        for support, at in zip(supporting,locations[1:],strict=True):
            if "producer" not in support:
                continue
            owner, step = support["producer"]["node"], support["producer"]["step"]
            require(row["kind"] == support["role"] == "earlier_result" and owner != row["node"]
                    and owner in row["dependencies"], "Construction supplied by an unrelated source.")
            producing = [s for s in nodes[owner]["proof_steps"] if s["id"] == step]
            require(len(producing) == 1 and passage_identity(producing[0]["source"],source) == at,
                    "The producing inference no longer supplies this exact passage.")


def validate_inventory_reference(row, nodes, citation_uses, source):
    source_span(row["source"], source)
    require(row["node"] in nodes and (row["resolved_node"] is None or row["resolved_node"] in nodes),
            "An original cross-reference has an unknown target.")
    require(row["use"] is None or row["use"] in citation_uses, "An original citation has no occurrence record.")
    if "label_owner" in row:
        from .source import embedded_reference
        embedded_reference(row, nodes, source)


def dependency_cycles(nodes, *, local_only=False):
    """Yield a closed path for every back edge in the source dependency graph.

    Regional previews may omit unassigned items and unresolved aliases.
    The complete inventory must resolve every dependency first.
    """
    def parents(nid):
        row = nodes[nid]
        return iter(sorted(set(row["statement_dependencies"] +
                               row["proof_dependencies"] + row["context_dependencies"])))

    visited = set()
    for start in nodes:
        if start in visited:
            continue
        active, path = {start: 0}, [start]
        stack = [parents(start)]
        while stack:
            try:
                parent = next(stack[-1])
            except StopIteration:
                done = path.pop()
                active.pop(done)
                visited.add(done)
                stack.pop()
                continue
            if parent in active:
                yield path[active[parent]:] + [parent]
            elif parent not in nodes:
                require(local_only, "Invalid or unknown source dependency.")
            elif parent not in visited:
                active[parent] = len(path)
                path.append(parent)
                stack.append(parents(parent))


def review_keys(pairs, field, *, reserved=()):
    """Allow slashes in either ID only when the flattened review key is unambiguous."""
    seen = {item: "comparison" for item in reserved}
    for pair in pairs:
        key = "/".join(pair)
        if key in seen:
            raise ContractError(f"Ambiguous {field} review ID {key!r} for {seen[key]} and {pair}. "
                                "Use distinct IDs before submitting the assignment.")
        seen[key] = pair
        yield key


def paired_ids(parents, field, *, reserved=()):
    pairs = ((parent["id"], child["id"]) for parent in parents for child in parent[field])
    return review_keys(pairs, field, reserved=reserved)


def validate_inventory(value, source):
    nodes = unique(value["nodes"])
    require(nodes, "The mathematical inventory is empty.")
    unique([row for node in nodes.values() for row in node["required_checks"]])
    premises = unique(value["premises"])
    sections = unique(value["sections"])
    require(len({row["ordinal"] for row in sections.values()}) == len(sections), "Subsection order cannot be duplicated.")
    for row in sections.values():
        source_span(row["source"], source)
    for node in nodes.values():
        validate_inventory_node(node, nodes, premises, sections, source)
    list(paired_ids(nodes.values(), "proof_steps"))
    list(paired_ids(value["problems"], "parts"))
    supplements = [node["supplement_number"] for node in nodes.values() if node["supplement_number"]]
    ordinals = [node["ordinal"] for node in nodes.values()]
    require(len(supplements) == len(set(supplements)), "Supplemental definition numbers cannot be duplicated.")
    check_ids = [row["id"] for node in nodes.values() for row in node["required_checks"]]
    require(len(check_ids) == len(set(check_ids)), "Local obligation IDs must be unique across the whole inventory.")
    require(all(not iid.startswith(("node:", "use:", "repair:", "repair-original:", "conditional:", "context:", "distinct:")) for iid in check_ids),
            "Local obligation IDs cannot use controller-reserved prefixes.")
    require(len(ordinals) == len(set(ordinals)), "Paper-order ordinals must be unique.")
    if cycle := next(dependency_cycles(nodes), None):
        raise ContractError("The source dependency graph contains a cycle: " +
                            " -> ".join(cycle) +
                            ". Check the exact statement, proof and context bindings along this path.")
    externals = unique(value["external_results"])
    for row in externals.values():
        if row["source"]:
            source_span(row["source"], source)
    if gaps := citation_context_gaps(value["citation_uses"], premises.values()):
        first = gaps[0]
        raise ContractError("Citation application has an unregistered available-context premise. " +
                            first["use"] + ": " + ", ".join(first["unknown_premises"]))
    citation_uses = unique(value["citation_uses"])
    for row in citation_uses.values():
        validate_inventory_citation(row, nodes, externals, source)
    require(nodes.keys().isdisjoint("external:" + uid for uid in citation_uses),
            "A manuscript node ID conflicts with an external citation mapping.")
    from .obligations import mandatory_goals
    goals = mandatory_goals(value)
    list(review_keys(((g["node"], g["id"]) for g in goals.values()), "local_goal"))
    for row in unique(value["contributions"]).values():
        require(row["nodes"] and set(row["nodes"]) <= nodes.keys(), "Contribution has unmapped nodes.")
        source_span(row["source"], source)
        require(set(row["problems"]) <= unique(value["problems"]).keys(), "A contribution references an unknown open problem.")
    for row in unique(value["problems"]).values():
        if row["source"]:
            source_span(row["source"], source)
        for part in unique(row["parts"]).values():
            require(set(part["nodes"]) <= nodes.keys(), "An open-problem part has an unknown manuscript target.")
    mains = {nid for nid, node in nodes.items() if node["main_result"]}
    require(mains <= {nid for row in value["contributions"] for nid in row["nodes"]}, "Main results need contribution records.")
    for row in value["excluded"]:
        source_span(row["source"], source)
    for row in unique(value["materials"]).values():
        require(set(row["nodes"]) <= nodes.keys(), "Missing-material impact references an unknown node.")
        if row["source"]:
            source_span(row["source"], source)
    for row in premises.values():
        validate_inventory_premise(row, nodes, source)
    for row in value["references"]:
        validate_inventory_reference(row, nodes, citation_uses, source)
    for row in unique(value["scope_resolution"], "request").values():
        require(row["nodes"] and set(row["nodes"]) <= nodes.keys(), "Requested scope has missing or unknown targets.")
    return nodes


def census_units(inventory):
    units = {}

    def register(key, owner, kind, mandatory=False):
        require(key not in units, f"Ambiguous independent census ID {key!r}. "
                "Use distinct node and observation IDs before review.")
        units[key] = {"node": owner, "kind": kind, "mandatory": mandatory}

    for node in inventory["nodes"]:
        register(node["id"], node["id"], "node")
        for kind, rows in (("clause", node["clauses"]), ("risk", node["risks"]), ("step", node["proof_steps"])):
            for row in rows:
                register(node["id"] + "/" + kind + ":" + row["id"], node["id"], kind,
                         kind == "risk" or kind == "clause" and len(rows) > 1)
    return units


def graph_match_binding(inputs, observations=None):
    census = census_units(data(inputs, "independent_inventory"))
    assigned = census.keys() if observations is None else set(observations)
    require(assigned <= census.keys(), "The review plan contains an unknown source-first observation.")
    return {"observations": {iid: census[iid] for iid in sorted(assigned)}, "whole": observations is None,
            "checks_by_node": {node["id"]: sorted(unique(node["required_checks"]))
                               for node in data(inputs, "inventory")["nodes"]}}


def unknown_graph_owners(findings, nodes):
    """The same owner rule applies to returns and to final submissions."""
    return [{"id": finding.get("id"), "node": finding.get("node")} for finding in findings
            if finding.get("node") not in nodes]


def validate_graph_matches(matches, binding):
    mappings = unique(matches, "observed")
    census = binding["observations"]
    require(mappings.keys() == census.keys(),
            "Map every assigned source-first observation or give an explicit exclusion reason.")
    checks_by_node = binding["checks_by_node"]
    accounted = {row["node"] for row in mappings.values() if row["node"] is not None}
    require(accounted <= checks_by_node.keys() and (not binding["whole"] or accounted == checks_by_node.keys()),
            "Graph/census correspondence contains unknown items or is incomplete.")
    used_checks, coverage_errors = {}, []
    for iid, observation in census.items():
        match = mappings[iid]
        owner = match["node"]
        require(isinstance(match["checks"],list) and all(isinstance(k,str) and k.strip() for k in match["checks"])
                and len(match["checks"]) == len(set(match["checks"])),
                "A source observation cannot repeat or invent a local check ID.")
        if owner is None:
            require(not match["checks"], "An exclusion cannot claim an owner's local checks.")
            continue
        unregistered = sorted(set(match["checks"]) - set(checks_by_node[owner]))
        if unregistered:
            coverage_errors.append(f"{iid} → {owner} has checks owned elsewhere or absent: {', '.join(unregistered)}")
        if observation["mandatory"]:
            if not match["checks"]:
                coverage_errors.append(f"{iid} → {owner}: no exact registered local check")
            if observation["kind"] == "clause":
                previous = used_checks.setdefault(observation["node"], {})
                for check in match["checks"]:
                    if check in previous:
                        coverage_errors.append(f"{iid} and {previous[check]} reuse {check}")
                    else:
                        previous[check] = iid
    require(not coverage_errors, "Census matching uses an unregistered local obligation or fails the requirement for distinct compound/risk checks.\n"
            + "\n".join(coverage_errors))


def final_citation_requirements(inventory):
    from .source_access import CITATION_ASPECTS
    return {(use["id"], aspect) for use in inventory["citation_uses"] for aspect in CITATION_ASPECTS}


def final_literature_requirements(literature):
    keys = paired_ids(literature["claims"], "priors", reserved=unique(literature["comparisons"]))
    return ({(row["id"], aspect) for row in literature["comparisons"]
             for aspect in ("historical_statement", "historical_proof", "historical_background", "publication_date")}
            | {(key, aspect) for key in keys
               for aspect in ("prior_statement", "prior_proof", "prior_publication")})


def contribution_kinds(inventory, literature, final_review=None):
    """Review a registry label without changing the source theorem or author claim."""
    kinds = {row["id"]: row["kind"] for row in inventory["contributions"]}
    confirmed = {row["item"] for row in (final_review or {}).get("checks", [])
                 if row["aspect"] == "contribution" and row["decision"] == "consistent"}
    pending = []
    for row in literature["claims"]:
        if correction := row.get("kind_correction"):
            claim = row["id"]
            require(kinds.get(claim) == correction["registered_kind"], "Contribution kind correction has a stale or unknown source claim.")
            require(correction["registered_kind"] != correction["reviewed_kind"], "A contribution kind correction must change the registered label.")
            if claim in confirmed:
                kinds[claim] = correction["reviewed_kind"]
            else:
                pending.append(claim)
    return kinds, pending


def selected_interface_packet(checked, targets=None):
    packet = checked["lean_packet"]
    if targets is None:
        return packet
    require(set(targets) <= packet["nodes"].keys(), "A review scope is not covered by the checked interfaces.")
    goals = {iid for nid in targets for iid in checked["node_bindings"][nid]["local_goals"]}
    require(goals <= packet["local_goals"].keys(), "A review scope is missing frozen local goals.")
    return {**packet, "nodes": {nid: packet["nodes"][nid] for nid in targets},
            "local_goals": {iid: row for iid, row in packet["local_goals"].items() if iid in goals}}


def written_proof_requirements(nodes):
    targets = [node for node in nodes if node["scope_role"] == "target"]
    return ({(node["id"], "original_proof") for node in targets if node["kind"] != "definition"}
            | {(item, "original_step") for item in paired_ids(targets, "proof_steps")})


def difference_requirements(checked, *, final=False, owners=None, steps=None):
    result = set()
    for field, aspect, scope in (("source_dependency_comparison", "dependency_difference", owners),
                                 ("step_dependency_comparison", "step_dependency_difference", steps)):
        if final:
            aspect = "final_" + aspect
        pairs = ((owner, dep) for owner, edges in checked.get(field, {}).items()
                 if scope is None or owner in scope for dep, edge in edges.items() if needs_review(edge))
        result.update((key, aspect) for key in review_keys(pairs, aspect))
    return result


def final_correspondence_requirements(nodes, checked):
    return ({(nid, "final") for nid in nodes}
            | difference_requirements(checked, final=True))


def review_requirements(role, inputs, targets=None, *, statement_part=None):
    inventory = data(inputs, "inventory")
    nodes = {node["id"]: node for node in inventory["nodes"]}
    if targets is not None:
        nodes = {nid: node for nid, node in nodes.items() if nid in targets}
    if role == "graph_review":
        independent = data(inputs, "independent_inventory")
        result = {(nid, "inventory") for nid in nodes} | {("task_scope", "coverage")}
        result |= {(nid, "dependencies") for nid in nodes}
        result |= {("census:" + iid, "coverage") for iid in census_units(independent)}
        if independent.get("census_kind") == "source-first/1":
            result |= {("census-section:" + section["id"], "coverage") for section in independent["sections"]}
            result |= {("census-reference:" + str(i), "dependency_role") for i, _ in enumerate(independent["references"], 1)}
        pairs = ((row["node"], row["candidate"]["id"])
                 for row in data(inputs, "inventory_checks").get("cross_references", []))
        result |= {(key, "dependency_role") for key in review_keys(pairs, "dependency_role")}
        result |= {(item, PASSAGE_REVIEW) for item in passage_review_rows(data(inputs, "inventory_checks"))}
        return result
    if role == "statement_review":
        from .obligations import mandatory_goals
        require(statement_part in {None, "direct", "round_trip"}, "Unknown statement review part.")
        round_trip = {(nid, "round_trip") for nid in nodes}
        if statement_part == "round_trip":
            return round_trip
        direct = ({(nid, aspect) for nid in nodes for aspect in ("direct", "model", "quantifiers", "construction", "scope", "clauses", "nonvacuity")}
                  | {(row["node"] + "/" + row["id"], aspect) for row in mandatory_goals(inventory, nodes).values()
                     for aspect in ("local_goal", "context_availability")})
        if "interface_checks" in inputs:
            pairs = ((nid, dep) for nid in nodes
                     for dep, edge in interface_edges(data(inputs, "interface_checks"), nid).items()
                     if edge["issues"] and not edge["deferred"])
            direct |= {(key, "statement_dependency_difference")
                       for key in review_keys(pairs, "statement_dependency_difference")}
        return direct if statement_part == "direct" else direct | round_trip
    if role == "proof_review":
        from .obligations import node_local_checks
        result = written_proof_requirements(nodes.values())
        result |= {(nid, "proof_route") for nid, node in nodes.items() if node["kind"] != "definition" and node["scope_role"] == "target"}
        result |= {(nid + "/" + goal["id"], "local_goal") for nid, node in nodes.items() if node["kind"] == "definition"
                   for goal in node_local_checks(node)}
        result |= {(row["id"], aspect) for row in data(inputs, "proofs")["repairs"] if row["node"] in nodes
                   for aspect in ("repair_kind", "repair_coverage", "repair_semantics", "repair_route")}
        owned_steps = {nid + "/" + row["id"] for nid, node in nodes.items() for row in node["proof_steps"]}
        result |= difference_requirements(data(inputs, "proof_checks"), owners=nodes, steps=owned_steps)
        return result
    if role == "written_proof_review":
        return written_proof_requirements(nodes.values())
    return (final_correspondence_requirements(nodes, data(inputs, "citation_checks"))
            | final_citation_requirements(inventory)
            | {(row["id"], "contribution") for row in inventory["contributions"]}
            | final_literature_requirements(data(inputs, "literature"))
            | {(item, "problem_scope") for item in paired_ids(inventory["problems"], "parts")}
            | {(row["id"], "interface_revision") for row in data(inputs, "report_draft")["interface_revisions"]})


def validate_project_candidate(value, task, context):
    """Validate the same structural contract before and after submission."""
    from .lean_bindings import invalid_declaration_names

    invalid = invalid_declaration_names(value)
    require(not invalid, "Use named Lean declarations for these exact fields: " +
            ", ".join(row["item"] + " (" + row["field"] + ")" for row in invalid))
    inputs, role, targets = context.inputs, task.role, task.options.get("target_nodes")
    inventory = data(inputs, "inventory")
    mappings = unique(value["mappings"], "node")
    selected = [node for node in inventory["nodes"] if targets is None or node["id"] in targets]
    expected_nodes = {node["id"] for node in selected}
    missing, unassigned = expected_nodes - mappings.keys(), mappings.keys() - expected_nodes
    require(not missing and not unassigned, f"Incorrect mapping coverage. Missing: {sorted(missing)}. Unassigned: {sorted(unassigned)}.")
    project = inside(context.work, value["project"])
    require(project.is_dir() and (project / "lean-toolchain").is_file(), "Return a real pinned Lean project.")
    require(value["modules"] and len(value["modules"]) == len(set(value["modules"])), "List actual project modules.")
    for row in mappings.values():
        lines = inside(project, row["file"]).read_text().splitlines()
        require(1 <= row["start_line"] <= row["end_line"] <= len(lines), "Invalid preliminary Lean declaration range.")
        require(row["statement"].split(".")[-1] in "\n".join(lines[row["start_line"]-1:row["end_line"]]),
                "The named Lean declaration is absent from its candidate range. "
                f"{row['node']} needs {row['statement']} in {row['file']} at lines {row['start_line']}–{row['end_line']}.")
        # Identifier occurrence is not a manuscript quote. A name such as
        # f also occurs in `def`; the compiler later binds its exact range.
    unique(value["local_checks"])
    unique(value["local_goals"])
    unique(value["repairs"])
    if role != "statements":
        expected = {(node["id"], step["id"]) for node in selected if node["scope_role"] == "target" for step in node["proof_steps"]}
        actual = [(row["node"], row["step"]) for row in value["proof_steps"]]
        require(len(actual) == len(set(actual)) and set(actual) == expected,
                f"Incorrect original inference coverage. Missing: {sorted(expected - set(actual))}. Unassigned: {sorted(set(actual) - expected)}.")
        for row in value["proof_steps"]:
            path = inside(project, row["file"])
            require(1 <= row["start_line"] <= row["end_line"] <= len(path.read_text().splitlines()), "Invalid Lean proof-step range.")
    if role == "citations":
        require(set(unique(value["uses"])) == {row["id"] for row in inventory["citation_uses"]}, "Review every citation occurrence separately.")
        from .source_access import check_choices, check_source
        originals = unique(inventory["citation_uses"])
        check_choices(value["uses"], inventory["citation_uses"], root=context.work)
        for row in value["uses"]:
            use = originals[row["id"]]
            require(row["external"] == use["external"], "The external result for a registered occurrence changed.")
            require(use["role"] == "proof" or row["decision"] in {"background", "unresolved"},
                    "Register an operative citation on the source graph before applying it.")
            check_source(row, context.work)


def validate_review_disposition(role, value, inputs=None, *, owners=None):
    """Check the consistency of stated closure with the explicit review rows."""
    if role == "graph_review" and value.get("research_notes"):
        from .schemas import validate_research_notes
        validate_research_notes(value)
    if value["verdict"] in {"passed", "completed_with_findings"}:
        if role == "final_review" and (owners or {}).get("citation_context"):
            from .source_access import citation_review_issues
            context = owners["citation_context"]
            assigned = {(row["item"], row["aspect"]) for row in value["checks"]}
            issues = citation_review_issues(context["uses"], context["sources"], value["checks"], assigned=assigned)
            if errors := [key + ": " + message for key, _, message in issues]:
                raise ContractError(" ".join(errors))
        for row in value["checks"]:
            if row["aspect"] in {"prior_statement", "prior_publication"}:
                require(row["decision"] not in {"not_applicable", "unresolved"},
                        "A prior's statement and publication need explicit judgments.")
            if row["aspect"] in DIFFERENCES:
                require(row["decision"] not in {"not_applicable", "unresolved"} and row.get("reason", "").strip(),
                        "Each source/Lean dependency difference needs a specific judgment and reason.")
                if value["verdict"] == "passed":
                    require(row["decision"] in {"consistent", "valid"},
                            "An unexplained or changed dependency cannot pass as source-faithful.")
    if role == "graph_review" and value["verdict"] in {"passed", "completed_with_findings"}:
        require(all(row["decision"] in {"consistent", "valid"} for row in value["checks"]
                    if row["aspect"] == PASSAGE_REVIEW),
                "A shared proof passage needs confirmed readings and uses before the graph can freeze.")
    if value["verdict"] == "needs_revision":
        return "needs_revision"
    elif value["verdict"] == "blocked":
        return "blocked"
    require(all(row["decision"] != "not_applicable" for row in value["checks"]
                if row["aspect"] in {"inventory", "dependencies", "coverage", "direct", "round_trip", "local_goal", "context_availability", "original_proof", "proof_route", "original_step", "final", "contribution", "citation"}),
            "A mandatory mathematical review cannot be marked not applicable.")
    if value["verdict"] == "passed":
        allowed = positive_decisions(role)
        require(not value["findings"] and all(row["decision"] in allowed
                for row in value["checks"]), "A passing review contains unresolved or adverse judgments.")
    elif value["verdict"] == "completed_with_findings":
        require(value["findings"], "Closure with findings needs registered findings and exact evidence.")
        require(all(row["decision"] != "unresolved" for row in value["checks"]),
                "Unresolved judgments cannot close with findings.")
        missing = list(uncovered(role, value, inputs, citation_context=(owners or {}).get("citation_context")))
        require(not missing, "Missing matching findings for adverse judgments: " + str(missing))


def finding_owners(inventory, literature, expected, *, citations=False, submitted=None):
    """Only expose the owners in this exact assignment. No reviewer judgments."""
    nodes = {row["id"]: row["nodes"] for row in inventory.get("contributions", [])}
    priors = {}
    for claim in literature.get("claims", []):
        for prior in claim["priors"]:
            key = claim["id"] + "/" + prior["id"]
            if (key, "prior_statement") in expected:
                priors.setdefault(key, {})[claim["id"]] = nodes.get(claim["id"], [])
    result = {"priors": priors}
    assigned = {item for item, aspect in expected if aspect == "citation" or aspect.startswith("citation_")}
    if citations or assigned:
        result["citations"] = {row["id"]: row["node"] for row in inventory.get("citation_uses", [])
                               if row["id"] in assigned}
    if assigned and submitted is not None:
        # Only the assigned structural facts are needed by the local preflight.
        result["citation_context"] = {
            "uses": [{k: row[k] for k in ("id", "node", "role", "premises") if k in row}
                     for row in inventory["citation_uses"] if row["id"] in assigned],
            "sources": [{"id": row["id"], "source_status": row.get("source_status"),
                         "edition_access": {"selected": (row.get("edition_access") or {}).get("selected")}}
                        for row in submitted if row["id"] in assigned]}
    return result


def finding_errors(findings, owners):
    errors = []
    for row in findings:
        component = row.get("component") or ""
        if component.startswith("prior:"):
            claims = owners["priors"].get(component[6:], {})
            if (row.get("scope") != "contribution" or row.get("kind") != "literature"
                    or row.get("node") not in claims.get(row.get("contribution"), [])):
                errors.append({"finding": row.get("id"), "component": component, "owners": claims,
                               "error": "A historical finding must name its assigned prior, contribution and registered owner."})
        if (row.get("scope") == "citation" or row.get("kind") == "citation" and row.get("use") is not None) and "citations" in owners:
            use = row.get("use")
            if use not in owners["citations"] or owners["citations"][use] != row.get("node"):
                errors.append({"finding": row.get("id"), "use": use, "owner": owners["citations"].get(use),
                               "error": "Citation findings must identify their assigned occurrence and owner."})
    return errors


def validate_interface_decisions(value, revisions):
    require(set(unique(value["interface_revision_decisions"])) == revisions,
            "Review every actual definition/statement revision before classifying it.")
    require(value["verdict"] not in {"passed", "completed_with_findings"} or all(
        row["classification"] != "unresolved" for row in value["interface_revision_decisions"]),
        "An interface revision's mathematical classification remains unresolved.")


def validate_candidate(task, result: Result, context, *, review_rows=None, interface_ids=None, census_observations=None):
    value, inputs, role = result.data, context.inputs, task.role
    validate(value, SCHEMAS[role])
    require(result.session_id or result.origin, "A mathematical candidate needs its actual producing session or program-validated inheritance.")
    targets = task.options.get("target_nodes")
    actual_session = result.session_id or (result.origin or {}).get("session_id")
    if role in {"inventory", "independent_inventory"}:
        intake = data(inputs, "intake")
        source = payload_path(inputs, "intake", intake["view"])
        if role == "independent_inventory" and value.get("census_kind") == "source-first/1":
            from .census import validate as validate_census
            validate_census(value, source, intake, context.config)
        else:
            validate_inventory(value, source)
            if role == "independent_inventory":
                census_units(value)
            if role == "inventory" and context.config.get("fresh_manuscript") and not result.synthetic:
                from .dependency_roles import missing_roles
                absent = missing_roles(value)
                require(not absent, "Missing dependency roles in the joined inventory: " + str(absent[:3]))
                gaps = missing_input_uses(value)
                require(not gaps, "Missing object uses in the joined inventory: " + str(gaps[:3]))
    elif role == "backtranslation":
        packet = selected_interface_packet(data(inputs, "interface_checks"),
                                           targets if task.options.get("review_partition") else None)
        require(actual_session != data(inputs, "interface_checks")["producer_session"], "Back-translation must be independent of formalization.")
        require(set(unique(value["translations"], "node")) == set(packet["nodes"]), "Translate every frozen interface once.")
        for row in value["translations"]:
            require(row["statement"] == packet["nodes"][row["node"]]["statement"], "Back-translation targets a different interface.")
            require(row["natural_language"].strip(), "Empty interface back-translation.")
        require(set(unique(value["local_translations"])) == set(packet["local_goals"]), "Translate every frozen local obligation separately.")
        for row in value["local_translations"]:
            require(row["goal"] == packet["local_goals"][row["id"]]["goal"], "Back-translation changed a local goal binding.")
            require(row["natural_language"].strip(), "Empty local goal back-translation.")
    elif role in {"statements", "proofs", "citations"}:
        validate_project_candidate(value, task, context)
        if role == "citations":
            from .obligations import citation_certificates

            goals = unique(value["local_goals"])
            if "proof_checks" in inputs:
                goals.update(data(inputs, "proof_checks")["local_bindings"])
            _, errors = citation_certificates(data(inputs, "inventory"), value["uses"], goals)
            if errors:
                path = "citation-certificate-bindings.json"
                write_json(context.work / path, errors)
                raise ContractError("Operative citation certificate bindings failed for " +
                                    ", ".join(row["use"] for row in errors) + ". See " + path + ".")
    elif role in {"graph_review", "statement_review", "proof_review", "final_review"}:
        inventory = data(inputs, "inventory")
        actual = [(row["item"], row["aspect"]) for row in value["checks"]]
        expected = review_requirements(role, inputs, targets, statement_part=task.options.get("statement_review_part")) if review_rows is None else set(review_rows)
        require(len(actual) == len(set(actual)) and set(actual) == expected,
                "Independent review does not cover its exact required items and aspects.")
        owners = None
        if role == "final_review":
            from .source_access import CITATION_ASPECTS
            owners = finding_owners(inventory, data(inputs, "literature") if "literature" in inputs else {}, expected,
                                    submitted=data(inputs, "citations")["uses"] if any(a in CITATION_ASPECTS for _, a in expected) else None,
                                    citations=(task.options.get("final_part") or "").startswith("citation_"))
            errors = finding_errors(value["findings"], owners)
            if errors:
                raise ContractError(errors[0]["error"])
        forbidden = {row["result"].get("session_id") for row in inputs.values()} - {None}
        forbidden |= {(row["result"].get("origin") or {}).get("session_id") for row in inputs.values()} - {None}
        forbidden |= {sid for row in inputs.values() for sid in row["result"]["data"].get("producer_sessions", [])}
        if role == "graph_review":
            from .review_reuse import sessions
            forbidden.update(*(sessions(row["result"]) for row in inputs.values()))
            require(not forbidden.intersection(result.additional_sessions),
                    "A source review worker participated in the registry or independent census.")
        if "interface_checks" in inputs:
            forbidden.add(data(inputs, "interface_checks").get("producer_session"))
        require(actual_session not in forbidden, "Review session must differ from all candidate authors and translators.")
        for finding in value["findings"]:
            require(finding["node"] in {node["id"] for node in data(inputs, "inventory")["nodes"]}, "A finding references an unknown original item.")
            if task.options.get("review_partition"):
                require(finding["node"] in targets, "A finding must identify a mathematical item in the assigned review scope.")
            if finding["source"] and "intake" in inputs:
                source_span(finding["source"], payload_path(inputs, "intake", data(inputs, "intake")["view"]))
        if role == "proof_review":
            from .dispositions import validate_repair_review
            missing_repairs = validate_repair_review(
                value, [row for row in data(inputs, "proofs")["repairs"] if targets is None or row["node"] in targets],
                [node for node in inventory["nodes"] if targets is None or node["id"] in targets])
        if role == "final_review":
            revisions = {row["id"] for row in data(inputs, "report_draft")["interface_revisions"]} if interface_ids is None else set(interface_ids)
            validate_interface_decisions(value, revisions)
        if role == "graph_review":
            from .review_reuse import sessions

            producers = set().union(*(sessions(row["result"]) for row in inputs.values()))
            require(not ({actual_session, *result.additional_sessions} & producers),
                    "Graph reviewers must be independent of the frozen source-candidate producers.")
            validate_graph_matches(value["matches"], graph_match_binding(inputs, census_observations))
        if disposition := validate_review_disposition(role, value, inputs, owners=owners):
            result.outcome = disposition
        elif role == "proof_review" and missing_repairs:
            result.outcome = "needs_revision"
            result.rework_category = "proof"
            result.message = "The independent proof assessment requires an author-supplied repair record for " + ", ".join(
                row["node"] + " (" + row["required_kind"] + ")" for row in missing_repairs) + "."
            result.data = {**value, "missing_proof_repair_records": missing_repairs}
    elif role == "edition_review":
        expected = {(item["source"], page) for item in data(inputs, "intake")["pdfs"] for page in range(1, item["pages"] + 1)}
        actual = [(row["file"], row["page"]) for row in value["pages"]]
        require(len(actual) == len(set(actual)) and set(actual) == expected, "Review every supplied physical PDF page against the frozen TeX/edition.")
    elif role == "revision_review":
        from .revision import revision_items
        plan = data(inputs, "change_impact")
        require(value["plan_sha256"] == plan["sha256"], "The revision review targets a different impact plan.")
        actual = [(row["node"], row["dimension"]) for row in value["decisions"]]
        require(len(actual) == len(set(actual)) and set(actual) == revision_items(plan), "Review each program-selected revision candidate once in its own dimension.")
        if any(row["decision"] == "needs_revision" for row in value["decisions"]):
            result.outcome = "needs_revision"
    elif role == "literature":
        validate_literature_evidence(value, context)


def literature_document(work, name):
    import re

    require(not re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", name), "Save the exact literature document as a local artifact: " + name)
    path = inside(work, name, exists=False)
    require(not path.name.endswith(".access.txt") and path.name != "source-access-limits.json",
            "A log of unavailable sources cannot establish a historical result.")
    require(path.is_file() and path.stat().st_size > 0, "Literature evidence file is missing or empty: " + name)
    return path


RESEARCH_DECISIONS = {"possible_extension", "possible_corollary", "partial_overlap", "different_proof"}


def validate_comparison_links(value):
    """Bind the comparison to this contribution before launching any Lean workers."""
    comparisons = unique(value["comparisons"])
    for claim in value["claims"]:
        cid = claim.get("comparison")
        if claim["decision"] in RESEARCH_DECISIONS:
            require(cid is None and claim.get("priors") and all(
                str(claim.get(k, "")).strip() for k in ("limits", "reason")),
                    "A qualitative comparison needs a named earlier source, reasons and limits, with no formal bridge claim.")
        positive = claim["decision"] in {"reduction", "strict_extension"}
        if cid is None and not positive:
            continue
        require(cid in comparisons and comparisons[cid]["target_claim"] == claim["id"],
                claim["id"] + ": historical comparison must target this exact contribution.")
        if positive:
            row = comparisons[cid]
            require(row["bridge"]["outcome"] == "proved", cid + ": historical bridge must prove its target.")
            if claim["decision"] == "strict_extension":
                require(row.get("separation") and row["separation"]["outcome"] == "proved",
                        cid + ": strict extension requires a positive separation witness.")


def historical_limits(claim, prior):
    """Surface unresolved effects. Incidental defects cannot waive a substantive comparison."""
    effect = prior.get("impact") or {}
    same = prior.get("relation") == "same_result"
    relies = same or (claim["decision"] in {"reduction","strict_extension","prior_result"}
                      and prior.get("relation") in {"special_case","extension"})
    if "unresolved" in (effect.get("correctness"),effect.get("priority")):
        yield "The effect of the historical limitation remains unresolved."
    if prior.get("proof_status") == "reviewed" and not prior.get("proof_source"):
        yield "The claimed proof review has no primary proof location."
    limited = (prior.get("proof_status") in {"unresolved","not_available"} or
               prior.get("statement_status") == "unresolved")
    if limited and (relies or effect.get("correctness") != "unaffected" or effect.get("priority") != "unaffected"):
        yield "An unavailable or unresolved prior needs a settled effect on both correctness and priority."
    if same and (prior.get("statement_status")!="matched" or prior.get("proof_status")!="reviewed"):
        yield "A same-result comparison needs the matching statement and reviewed printed proof."


def validate_literature_evidence(value, context):
    from .evidence_dates import validate_evidence_date
    inventory = data(context.inputs, "inventory")
    require(set(unique(value["claims"])) == {row["id"] for row in inventory["contributions"]},
            "Assess every registered contribution.")
    final_literature_requirements(value)
    contribution_kinds(inventory, value)
    validate_comparison_links(value)
    require(value["searches"] or not value["claims"] or not context.config["check_novelty"], "Record performed literature searches and their limits.")
    require(not context.config["check_novelty"] or all(row["decision"] != "outside_scope" for row in value["claims"]), "The Agent cannot drop authorized novelty verification.")
    claim_ids = {claim["id"] for claim in value["claims"]}
    covered = set()
    for item in value["searches"]:
        scope = set(item.get("claims", claim_ids))
        require(scope <= claim_ids, "A search references an unregistered contribution.")
        covered.update(scope)
        validate_evidence_date(item["date"])
    require(not context.config["check_novelty"] or covered == claim_ids,
            "Every contribution needs a scoped or common search record.")
    for claim in value["claims"]:
        require(context.config.get("novelty_mode", "formal") == "research" or claim["decision"] not in RESEARCH_DECISIONS,
                "A formal historical comparison cannot be replaced by a qualitative assessment.")
        require(claim["decision"] != "prior_result" or claim["priors"], "A confirmed precedent needs exact primary-source and publication evidence.")
        for prior in unique(claim["priors"]).values():
            validate_evidence_date(prior["publication_date"], publication=True)
            for name in ("date_source", "statement_source", "proof_source"):
                if prior[name]:
                    literature_document(context.work, prior[name]["file"])
    expected_problems = unique(inventory["problems"])
    reviewed_problems = unique(value["problem_reviews"])
    require(not context.config["check_novelty"] or expected_problems.keys() == reviewed_problems.keys(), "Review every registered original open problem.")
    inventoried_nodes = {node["id"] for node in inventory["nodes"]}
    for iid, review in reviewed_problems.items():
        require(iid in expected_problems, "A problem review has an unknown source question.")
        literature_document(context.work, review["source"]["file"])
        require(unique(review["parts"]).keys() == unique(expected_problems[iid]["parts"]).keys(), "Assess each original subproblem separately.")
        for part in review["parts"]:
            require(set(part["nodes"]) <= inventoried_nodes, "Problem coverage references an unknown formalized item.")
            require(part["decision"] != "covered" or part["nodes"], "A claimed solved subproblem needs actual mapped mathematical results.")
    for comparison in value["comparisons"]:
        validate_evidence_date(comparison["publication_date"], publication=True)
        for field in ("publication_source", "prior_source", "proof_source"):
            literature_document(context.work, comparison[field]["file"])


def challenge_evidence(inputs, issue):
    """Attach one question to the affected item's new independent judgments. Never infer its answer."""
    node = issue["node"]
    source = next((r for r in data(inputs,"inventory")["nodes"] if r["id"]==node), None)
    records = {}
    required = {"statement_review":("direct","round_trip")}
    if source and source["kind"]!="definition":
        required["proof_review"]=("original_proof","proof_route")
    missing = []
    for role, aspects in required.items():
        record=inputs[role]
        selected=[row for row in data(inputs, role).get("checks",[]) if row["item"]==node and row["aspect"] in aspects]
        reused=any(row.get("node")==node for row in record["result"].get("reused_items",[]))
        if reused or (record["result"].get("origin") or {}).get("kind")=="inherited":
            missing.append(role+"/fresh")
        for aspect in aspects:
            if not any(r["aspect"]==aspect and r.get("reason","").strip() and
                       r["decision"]!="unresolved" for r in selected):
                missing.append(role+"/"+aspect)
        records[role]={"checks":selected,"attempt":record.get("attempt"),
                       "manifest_sha256":record.get("manifest",{}).get("sha256")}
    if not source or source.get("scope_role")!="target":
        missing.append("explicit_target")
    expected = issue.get("pending_comparisons") or []
    if expected or issue.get("related_citations"):
        # A positive rereading of the Lean proof cannot discharge an open
        # journal comparison. A confirmed defect may close it with findings.
        final = inputs.get("final_review") or {}
        evidence = final.get("result", {})
        answers = evidence.get("data", {}).get("checks", [])
        if (not final.get("attempt") or not final.get("manifest", {}).get("sha256")
                or (evidence.get("origin") or {}).get("kind")=="inherited" or evidence.get("reused_items")):
            missing.append("final_review/fresh_prior" if expected else "final_review/fresh_source")
        matched = []
        for row in expected:
            selected = [a for a in answers if (a["item"],a["aspect"])==(row["item"],row["aspect"])]
            if (len(selected)!=1 or not selected[0].get("reason","").strip()
                    or selected[0].get("decision") in (None,"","unresolved","not_applicable")):
                missing.append("final_review/"+row["item"]+"/"+row["aspect"])
            else:
                matched.extend(selected)
        # A prior and its journal attribution can be attached to different
        # manuscript nodes. Neither reading discharges the other one.
        if related := issue.get("related_citations"):
            registered = {c["id"]:(c["node"],c["external"]) for c in
                          data(inputs,"inventory").get("citation_uses",[])}
            current = inputs.get("citations") or {}
            source = current.get("result",{})
            if (not current.get("attempt") or not current.get("manifest",{}).get("sha256")
                    or (source.get("origin") or {}).get("kind")=="inherited"):
                missing.append("citations/fresh_source")
            source_rows = []
            for use in related:
                item = use["item"]
                rows = [a for a in answers if a["item"]==item and a["aspect"]=="citation_source"]
                if (registered.get(item)!=(use["node"],use["external"]) or len(rows)!=1
                        or not rows[0].get("reason","").strip()
                        or rows[0].get("decision") in (None,"","unresolved","not_applicable")):
                    missing.append("final_review/"+item+"/citation_source")
                else:
                    source_rows.extend(rows)
            records["citation_sources"]={"attempt":current.get("attempt"),
                "manifest_sha256":current.get("manifest",{}).get("sha256"),
                "review_attempt":final.get("attempt"),"checks":source_rows}
        if expected:
            records["historical_comparison"]={"attempt":final.get("attempt"),
                    "manifest_sha256":final.get("manifest",{}).get("sha256"),"checks":matched}
    return {"request_sha256":digest(issue),"parent_binding":issue["parent_binding"],"node":node,
            "intent":issue["intent"],"judgments":records,"missing":missing}


def final_decision(inputs, *, proof_route="required", proof_route_nodes=(), review_request=None):
    from .dispositions import assess_manuscript
    from .revision import revision_items
    blockers, findings = {}, {}

    def need(condition, text, *, job, kind, step=5, item=None, evidence=()):
        if not condition:
            key = digest({"job": job, "kind": kind, "item": item})
            references = []
            for name in dict.fromkeys(evidence or (job,)):
                record = inputs.get(name, {})
                references.append({"job": name, "attempt": record.get("attempt"),
                                   "manifest_sha256": record.get("manifest", {}).get("sha256")})
            blockers[key] = {"id": key, "reason": text, "step": step, "job": job, "kind": kind,
                             "item": item, "evidence": references}
    for name, value in inputs.items():
        result = value["result"]
        need(result["outcome"] == "complete", name + ": task incomplete",
             job=name, kind="completion")
        need(not result["synthetic"], name + ": synthetic evidence cannot establish mathematical acceptance",
             job=name, kind="synthetic")
    for name in ("inventory_checks", "interface_checks", "proof_checks", "citation_checks", "historical_checks"):
        need(data(inputs, name).get("ok") is True, name + ": required machine checks have not passed",
             job=name, step={"inventory_checks": 2, "interface_checks": 3, "proof_checks": 4}.get(name, 5), kind="machine_check")
    for name in ("graph_review", "statement_review", "proof_review", "final_review"):
        review = data(inputs, name)
        stage = {"graph_review": 2, "statement_review": 3, "proof_review": 4, "final_review": 5}[name]
        need(review.get("verdict") in {"passed", "completed_with_findings"}, name + ": independent review is open",
             job=name, step=stage, kind="review_verdict")
        for finding in review.get("findings", []):
            need(finding["id"] not in findings or findings[finding["id"]] == finding, finding["id"] + ": conflicting finding records",
                 job=name, step=stage, kind="finding_conflict", item=finding["id"])
            findings[finding["id"]] = finding
        for row in review.get("checks", []):
            need(row["decision"] != "unresolved", name + ": unresolved judgment",
                 job=name, step=stage, kind="review_judgment", item={key: row[key] for key in ("item", "aspect")})
    inventory, candidate = data(inputs, "inventory"), data(inputs, "citations")
    if "inference_plan" in data(inputs, "inventory_checks") or "proof_step_bindings" in data(inputs, "citation_checks"):
        from .obligations import inference_gaps
        gaps = inference_gaps(data(inputs, "inventory_checks").get("inference_plan"), inventory,
                              data(inputs, "graph_review"), data(inputs, "citation_checks"), data(inputs, "proof_review"))
        need(not gaps, "Missing or stale inference coverage", job="citation_checks",
             kind="inference_coverage", item=gaps,
             evidence=("inventory_checks", "graph_review", "citation_checks", "proof_review"))
    checked = data(inputs, "citation_checks")["checked_certificates"]
    for row in data(inputs, "citation_checks").get("open_contexts") or ():
        need(False, "Mandatory local checks have open context premises",
             job="citations", step=4, kind="local_premise", item=row,
             evidence=("inventory", "proof_checks", "citation_checks"))
    assessment = assess_manuscript(inventory, candidate, checked, data(inputs, "proof_review"), list(findings.values()), proof_route=proof_route, proof_route_nodes=proof_route_nodes)
    confirmed = set(assessment["confirmed_findings"])
    for role, stage in (("graph_review", 2), ("statement_review", 3), ("proof_review", 4), ("final_review", 5)):
        for item, aspect in uncovered(role, data(inputs, role), inputs, confirmed=confirmed):
            need(False, f"{item}: {aspect} has no matching confirmed finding", job=role, step=stage,
                 kind="uncovered_finding", item={"item": item, "aspect": aspect})
    alignment = fidelity_status(inventory, {3: data(inputs, "interface_checks"), 4: data(inputs, "proof_checks"),
                                          5: data(inputs, "citation_checks")},
                                {key: data(inputs, key) for key in ("graph_review", "statement_review", "proof_review", "final_review")},
                                assessment)
    for issue in alignment["issues"]:
        job = issue["job"]
        need(False, issue["item"] + ": " + issue["reason"], job=job, kind="dependency_fidelity",
             step={"graph_review": 2, "interface_checks": 3, "statement_review": 3, "proof_checks": 4,
                   "proof_review": 4}.get(job, 5), item=issue, evidence=("inventory", job, "citation_checks"))
    for row in assessment["nodes"]:
        interface = row["representation_open"] or bool(row["negative_components"])
        message = "original manuscript, required route, finding or repair has no closed disposition"
        if (not interface and row["original_proof"] in {"valid", "routine_omission"}
                and row["lean_route"] in {"substantive_completion", "alternative"}
                and proof_route == "required" and (not proof_route_nodes or row["node"] in proof_route_nodes)):
            message = (f"written proof assessed as {row['original_proof']}, Lean route as {row['lean_route']}. "
                       "The required original route remains open. Locate the divergent inference and verify a "
                       "source-route proof independently or document the unresolved difference.")
        need(row["closed"], row["node"] + ": " + message,
             job="statement_review" if interface else "proof_review", step=3 if interface else 4,
             kind="representation" if interface else "proof_disposition", item=row["node"],
             evidence=("inventory", "interface_checks", "statement_review") if interface else ("inventory", "proof_checks", "proof_review", "final_review"))
    materials = [row for row in inventory["materials"] if row["status"] != "available"]
    for row in materials:
        need(False, row["id"] + ": missing or ambiguous material: " + row["reason"],
             job="intake", step=1, kind="material", item=row["id"], evidence=("intake", "inventory"))
    intake = data(inputs, "intake")
    need(intake.get("source_mode") == "tex" or bool(intake["pdfs"]), "The rendered PDF edition has not been supplied; visual source review remains open",
         job="intake", step=1, kind="missing_pdf")
    edition = data(inputs, "edition_review")
    for row in edition["pages"]:
        need(row["decision"] == "consistent", "TeX/PDF edition review has unresolved mathematical differences",
             job="edition_review", step=1, kind="edition_mismatch", item={key: row[key] for key in ("file", "page")},
             evidence=("intake", "edition_review"))
    literature = data(inputs, "literature")
    from .obligations import citation_evidence_conflicts
    for use, error in citation_evidence_conflicts(inventory, candidate["uses"], checked):
        need(False, use + ": " + error, job="citations", step=4, kind="citation_evidence",
             item={"use": use, "error": error}, evidence=("inventory", "citations", "citation_checks"))
    validate_comparison_links(literature)
    historical = data(inputs, "historical_checks").get("comparisons", {})
    comparisons = unique(literature["comparisons"])
    for claim in literature["claims"]:
        if claim["decision"] not in {"reduction", "strict_extension"}:
            continue
        cid = claim["comparison"]
        record = historical.get(cid, {})
        path = record.get("historical_dependency_path") or []
        comparison = comparisons[cid]
        need(record.get("target_claim") == claim["id"] and record.get("comparison_sha256") == digest(comparison)
             and (claim["decision"] != "reduction" or
                  (record.get("path_mode") == "body" and len(path) >= 2 and path[0] == comparison["bridge"]["proof"]
                   and path[-1] == comparison["prior_declaration"])),
             claim["id"] + ": missing or mismatched historical proof receipt",
             job="historical_checks", kind="historical_comparison", item=cid, evidence=("literature", "historical_checks"))
    kinds, unconfirmed_kinds = contribution_kinds(inventory, literature, data(inputs, "final_review"))
    for item in unconfirmed_kinds:
        need(False, item + ": source-bound contribution classification has no independent confirmation",
             job="final_review", kind="contribution_kind", item=item, evidence=("literature", "final_review"))
    for row in literature["claims"]:
        need(intake.get("novelty_mode", "formal") == "research" or row["decision"] not in RESEARCH_DECISIONS,
             row["id"] + ": qualitative assessment does not satisfy the explicit formal comparison mode",
             job="literature", step=4, kind="literature_comparison", item=row["id"])
        for prior in row.get("priors",[]):
            for reason in historical_limits(row,prior):
                item = row["id"] + "/" + prior["id"]
                need(False, item + ": " + reason, job="literature", step=4, kind="historical_effect",
                     item=item, evidence=("literature","historical_checks","final_review"))
        need(row["decision"] != "unresolved", row["id"] + ": literature comparison is unresolved",
             job="literature", step=4, kind="literature_comparison", item=row["id"])
        need(row["adequacy"] != "unresolved", row["id"] + ": the manuscript contribution claim is not yet adjudicated",
             job="literature", step=4, kind="claim_adequacy", item=row["id"])
        if row["adequacy"] == "overstated":
            need(any(finding["scope"] == "contribution" and finding["contribution"] == row["id"] and finding["id"] in assessment["confirmed_findings"] for finding in findings.values()), row["id"] + ": contribution overstatement has no closed finding",
                 job="literature", step=4, kind="claim_disposition", item=row["id"])
    for problem in literature["problem_reviews"]:
        need(all(part["decision"] != "unresolved" for part in problem["parts"]), problem["id"] + ": original open-problem coverage is unresolved",
             job="literature", step=4, kind="problem_coverage", item=problem["id"])
        claims_solution = [row for row in inventory["contributions"] if kinds[row["id"]] == "problem_solution" and problem["id"] in row["problems"]]
        for claim in claims_solution:
            closed_overstatement = any(finding["scope"] == "contribution" and finding["contribution"] == claim["id"] and finding["id"] in assessment["confirmed_findings"] for finding in findings.values())
            need(all(part["decision"] == "covered" for part in problem["parts"]) or closed_overstatement, claim["id"] + ": the claimed complete problem solution does not cover every original part",
                 job="literature", step=4, kind="claim_scope", item={"problem": problem["id"], "claim": claim["id"]})
    from .source_access import (TEXT_MATERIALS, access_limit, access_notices, check_choices,
                                check_source, citation_review_issues, source_material)
    conditional = []
    archive = inputs["citations"].get("artifact")
    root = Path(archive) if archive else None
    check_choices(candidate["uses"], inventory["citation_uses"], root=root)
    checks = data(inputs, "final_review")["checks"]
    for key, kind, message in citation_review_issues(inventory["citation_uses"], candidate["uses"], checks):
        need(False, key + ": " + message, job="final_review", kind=kind, item=key)
    verified_sources = {r["item"] for r in checks if r["aspect"] == "citation_source"
                        and r["decision"] in {"valid", "consistent"} and r.get("reason", "").strip()}
    materials, cache, checked_texts = {}, {}, set()
    for row in candidate["uses"]:
        if row.get("edition_access") or (row.get("source_file") or "").endswith(".access.txt"):
            check_source(row, root)
        recorded = access_limit(row)
        kind = materials[row["id"]] = source_material(row, root, cache)
        if row["source_status"] == "verified" and row["id"] in verified_sources and kind in TEXT_MATERIALS:
            checked_texts.add(row["id"])
        need(kind != "missing", row["id"] + ": no archived source or access record",
             job="citations", step=4, kind="citation_material", item=row["id"])
        source_finding = any(finding["scope"] == "source" and finding["use"] == row["id"] and finding["id"] in assessment["confirmed_findings"] for finding in findings.values())
        need(recorded or row["source_status"] == "verified" or row["source_status"] == "incorrect" and source_finding, row["id"] + ": exact cited source has not cleared or its error has no closed finding",
             job="citations", step=4, kind="citation_source", item=row["id"])
        need(row["decision"] != "unresolved", row["id"] + ": citation applicability is unresolved",
             job="citations", step=4, kind="citation_applicability", item=row["id"], evidence=("citations", "citation_checks"))
        if row["conditional_parameters"]:
            conditional.append({"use": row["id"], "parameters": row["conditional_parameters"]})
            need(False, row["id"] + ": external mathematical premises remain explicit conditions",
                 job="citations", step=4, kind="citation_condition", item=row["id"])
        if row["decision"] == "not_applicable":
            need(any(finding["scope"] == "citation" and finding["use"] == row["id"] and finding["id"] in assessment["confirmed_findings"]
                     for finding in findings.values()), row["id"] + ": a rejected citation needs its own closed finding",
                          job="citations", step=4, kind="citation_disposition", item=row["id"])
    plan, revision = data(inputs, "change_impact"), data(inputs, "revision_review")
    need(revision["plan_sha256"] == plan["sha256"], "Revision review is stale",
         job="revision_review", kind="revision_version", evidence=("change_impact", "revision_review"))
    decisions = {(row["node"], row["dimension"]): row for row in revision["decisions"]}
    for node, dimension in sorted(decisions.keys() ^ revision_items(plan)):
        need(False, "The program-selected revision candidates are not fully reviewed",
             job="revision_review", kind="revision_coverage", item={"node": node, "dimension": dimension},
             evidence=("change_impact", "revision_review"))
    for row in decisions.values():
        need(row["decision"] in {"reviewed", "unchanged"}, "Revision decisions remain open",
             job="revision_review", kind="revision_decision", item={key: row[key] for key in ("node", "dimension")})
    for row in candidate["mappings"]:
        need(row["status"] != "conditional", row["node"] + ": only a conditional formalization is available",
             job="proofs", step=4, kind="conditional_proof", item=row["node"], evidence=("proof_checks", "citations"))
    answer = challenge_evidence(inputs,review_request) if review_request else None
    if answer:
        need(not answer["missing"], "Independent recheck of the named source item is incomplete",
             job="revision_review",kind="challenge",item=answer["node"],
             evidence=("inventory","statement_review","proof_review","revision_review"))
    next_steps = sorted(blockers.values(), key=lambda row: (row["step"], row["job"], row["id"]))
    blockers = sorted({row["reason"] for row in next_steps})
    notices = access_notices(candidate["uses"], materials)
    limited = any(kind not in TEXT_MATERIALS for kind in materials.values())
    result = {"policy": POLICY, "status": "interim" if blockers else "completed_with_findings" if confirmed or limited else "accepted",
              "blockers": blockers, "findings": list(findings.values()), "human_review": "pending",
              "manuscript_review": assessment, "conditional_results": conditional, "dependency_fidelity": alignment,
              "interface_revisions": [{**row, "independent_decision": unique(data(inputs, "final_review")["interface_revision_decisions"])[row["id"]]}
                                      for row in data(inputs, "report_draft")["interface_revisions"]],
              "dimensions": {"strict_formalization": all(data(inputs, key).get("ok") is True for key in ("interface_checks", "proof_checks", "citation_checks")) and all(row["status"] in {"defined", "proved"} for row in candidate["mappings"]) and not conditional and not any(row["negative_components"] or row["representation_open"] for row in assessment["nodes"]),
                             "statement_fidelity": all(row["decision"] in {"consistent", "valid", "minor_completion"} for row in data(inputs, "statement_review")["checks"]),
                             "dependency_fidelity": alignment["status"] in {"reviewed", "explained"},
                             "original_written_proof": assessment["original_manuscript_passed"],
                             "original_route": all(row["original_route_formalized"] or row["original_proof"] in {"not_applicable", "outside_scope"} for row in assessment["nodes"]),
                             "scope_closed": assessment["closed"], "human_review": "pending"},
              "revision": {"candidates": len(decisions), "reviewed": sum(row["decision"] in {"reviewed", "unchanged"} for row in decisions.values()),
                           "needs_modification": sum(row["decision"] == "needs_revision" for row in decisions.values())}}
    if answer:
        result["reader_recheck"] = answer
    if notices:
        result["source_notices"] = notices
    if inventory["citation_uses"]:
        result["dimensions"]["all_source_texts_checked"] = all(
            u["id"] in checked_texts for u in inventory["citation_uses"])
    result["next_steps"] = next_steps
    return result
