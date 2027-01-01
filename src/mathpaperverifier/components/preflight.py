"""Mechanical publication constraints belong before mathematical review."""
from copy import deepcopy
import json

from ..core.traversal import reachable as dependency_closure
from ..core.contracts import Context, RevisionRequired, Task, digest, index_by_id, load_json, require, write_json
from ..core.files import inside, tree_manifest, read_json_at
from ..core.obligations import citation_certificates, coincident_proof_passages, mandatory_goals, source_premises
from ..core.policy import data, unique, validate_project_candidate


def author_candidate_schema(schema):
    """Allow the controller to supply preliminary declaration positions."""
    transport = deepcopy(schema)
    mapping = transport["properties"]["mappings"]["items"]
    mapping["required"] = [key for key in mapping["required"] if key not in {"start_line", "end_line"}]
    mapping["dependentRequired"] = {"start_line": ["end_line"], "end_line": ["start_line"]}
    contract = "Fully qualified name of a Lean declaration. Put the proposition itself in the Lean source."
    goal = transport["properties"]["local_goals"]["items"]["properties"]
    goal["goal"] = {**goal["goal"], "description": contract}
    pair = transport["properties"]["local_checks"]["items"]["properties"]
    pair["goal"] = {**pair["goal"], "description": contract}
    pair["proof"] = {**pair["proof"], "description": "Fully qualified name of the Lean declaration proving or refuting the goal."}
    repair = transport["properties"]["repairs"]["items"]["properties"]
    repair["original_source"] = {"anyOf": [repair["original_source"], {"type": "null"}],
        "description": "Exact registered manuscript span. Explicit null copies it from the selected node or step."}
    repair["revised_source"] = {"anyOf": [repair["revised_source"], {"type": "null"}],
        "description": "Exact Lean excerpt inside revised_proof, relative to the project. Explicit null requests "
                       "extraction from a unique compiler-checked proof mapping on the unchanged source file."}
    repair["original_goal"] = {"anyOf": [repair["original_goal"], {"type": "null"}],
        "description": "The node's mapped Lean statement. Explicit null requests unique lookup."}
    repair["allowed_dependencies"] = {**repair["allowed_dependencies"], "description": "Lean declaration names."}
    return transport


def resolve_author_repairs(value, inputs, work, category, *, preview=False):
    """Only the author transport can request a machine-generated source span."""
    from ..core.repair_positions import bind_repairs, frozen_manuscript
    checked = inputs.get("proof_checks") or inputs.get("interface_checks")
    inventory = data(inputs, "inventory")
    nodes, mappings = unique(inventory["nodes"]), unique(value["mappings"], "node")
    expanded, bindings = deepcopy(value), []
    for repair in expanded["repairs"]:
        node = nodes.get(repair["node"])
        if not node or node["id"] not in mappings:
            continue  # bind_repairs reports the original selector error.
        source = node if repair["step"] is None else unique(node["proof_steps"]).get(repair["step"])
        if not source:
            continue
        for name, item in (("original_goal", mappings[node["id"]]["statement"]), ("original_source", source["source"])):
            if name in repair and repair[name] is None:
                repair[name] = item
                bindings.append(dict(repair=repair["id"], node=node["id"], step=repair["step"],
                                     field=name, value_sha256=digest(item)))
    result = bind_repairs(expanded, inventory, frozen_manuscript(inputs), inside(work, value["project"]),
                          owner=category, work=None if preview else work, checked=checked)
    if bindings and not preview:
        write_json(work / "repair-field-bindings.json",
                   dict(generated=bindings, inventory_sha256=digest(inventory),
                        mappings_sha256=digest(result["mappings"]), mathematical_verdict=None))
    return result


def locate_author_declarations(value, work):
    """Resolve unambiguous lexical locations before validating a submitted candidate."""
    from .lean import source_display_tool

    if all("start_line" in row and "end_line" in row for row in value["mappings"]):
        return value, []
    project = inside(work, value["project"])
    parsed = {}
    locations, rows = [], []
    for row in value["mappings"]:
        if "start_line" not in row:
            file = row["file"]
            if file not in parsed:
                parsed[file] = source_display_tool().lean_declarations(inside(project, file).read_text())
            matches = parsed[file].get(row["statement"], [])
            require(len(matches) == 1, "Supply an explicit range for " + row["statement"] + " in " + file + ".")
            position = {key: matches[0][key] for key in ("start_line", "end_line")}
            row = {**row, **position}
            locations.append({"node": row["node"], "declaration": row["statement"], "file": file, **position})
        rows.append(row)
    return {**value, "mappings": rows}, locations


def expected_files(plan, targets, phase):
    targets = set(targets)
    return {node["id"]: plan["module_layout"][node["section"] if phase == "statement" else node["proof_section"] or node["section"]]
            for node in plan["nodes"] if node["id"] in targets}


def conflicting_witnesses(mappings):
    """This is already rejected by construction_witness_used after compilation."""
    return [{"node": m["node"], "declaration": m["statement"],
             "message": "The construction and its specification name the same declaration. "
                        "Supply the object and a distinct proposition that uses it."}
            for m in mappings if m.get("construction") and m["construction"] == m.get("statement")]


def universe_advice(project, candidate):
    """Lexical advice about explicit Type 0 binders. Never infer source intent."""
    import re
    from .author_index import catalogue
    from .lean import source_display_tool
    names = catalogue(project)
    fixed = re.compile(r"[(\[{]\s*[\w' ]+\s*:\s*Type(?:\s+0)?\s*[)\]}]")
    selected = {}
    for key, field, owner in (("mappings","statement","node"), ("local_goals","goal","id")):
        for item in candidate.get(key, []):
            selected.setdefault(item[field], []).append(item[owner])
    result = []
    for name, uses in selected.items():
        if len(names.get(name, ())) != 1:
            continue
        row = names[name][0]
        code = source_display_tool().lean_mask(row["code"])
        binders = sorted({m.group() for m in fixed.finditer(code)})
        if binders:
            result.append({"declaration": name, "uses": uses, "file": row["file"], "line": row["start_line"],
                           "binders": binders})
    if not result:
        return {}
    return {"fixed_type_binders": result, "advisory_only": True,
            "question": "Does the manuscript quantify over arbitrary universes? Check the target, each "
                        "specialization and its consumer. A fixed Type may be intentional."}


def missing_construction_witnesses(inventory, mappings):
    return [{"node": node["id"], "statement": mappings[node["id"]]["statement"],
             "message": "A specified construction needs its actual object/function declaration, in addition to a proposition."}
            for node in inventory["nodes"] if node["kind"] == "construction" and not mappings[node["id"]]["construction"]]


def compiled_goal_errors(inventory, mappings, local_goals, requirements, rows):
    """A conclusion must already elaborate to a provable proposition at interface freeze."""
    targets = [{"node": node["id"], "declaration": mappings[node["id"]]["statement"],
                "source": node["source"], "kind": node["kind"]}
               for node in inventory["nodes"] if node["kind"] != "definition"]
    targets += [{"node": item["node"], "check": iid, "declaration": local_goals[iid]["goal"],
                 "source": item["source"], "kind": item["kind"]} for iid, item in requirements.items()]
    errors = []
    for target in targets:
        row = rows.get(target["declaration"])
        if row and not (row.get("is_proof") is True or row.get("returns_prop") is True):
            errors.append({**target, "actual_lean_type": row.get("type"),
                           "message": "The registered goal must be a proposition. For a construction, keep the data-valued witness and map a separate proposition specifying it."})
    return errors


def preflight_scope(requested, lean_type_check="not_run"):
    descriptions = {
        "not_run": "Checked candidate structure only. Lean declaration types and certificate proofs were not checked by this invocation.",
        "target_rejected": "Lean rejected a comparison target before dependency extraction could finish.",
        "reused": "Same-assignment compiler results rechecked against current files, imports and targets. No new extraction or acceptance.",
        "executed": "Compiler-backed candidate checks ran. Source fidelity and final acceptance require separate review.",
    }
    return {"requested": "compiled_dependencies" if requested else "structure_only",
            "lean_type_check": lean_type_check, "meaning": descriptions[lean_type_check]}


def submission_checks(role, options, config):
    """Use the same submission default for the CLI, candidate file and edit feedback."""
    return (role in {"statements", "proofs"} and options.get("paper_batch") is True
            and (config.get("execution_profile") == "prompt-paced" or config.get("execution") == "external"))


def diagnostics_by_node(errors):
    """Group for navigation only. All paths and separate findings remain in errors."""
    groups = {}
    def row(nid):
        return groups.setdefault(nid, {"local_checks":[], "step_ids":[], "witnesses":[]})
    for problem in errors:
        if not isinstance(problem, dict):
            continue
        for issue in problem.get("unavailable_conclusions",[]):
            if issue.get("node") and issue.get("check"):
                row(issue["node"])["local_checks"].append(issue["check"])
        if problem.get("node"):
            if problem.get("step"):
                row(problem["node"])["step_ids"].append(problem["step"])
            if problem.get("witness"):
                row(problem["node"])["witnesses"].append(problem["witness"])
    return groups


def rejected_target_fields(value, requirements, names):
    """Locate the actual goal operands in the expanded candidate. Proof fields are context only."""
    failures = []
    for name in names:
        matches = {}
        for i, check in enumerate(value["local_checks"]):
            iid = check["id"]
            if iid not in requirements or check["goal"] != name:
                continue
            match = matches.setdefault(iid, {"node": requirements[iid]["node"], "local_goal": iid,
                                             "source": requirements[iid]["source"], "fields": []})
            match["fields"].append({"path": ["local_checks", i, "goal"], "declaration": name,
                                    "role": "rejected_comparison_goal"})
            match["fields"].append({"path": ["local_checks", i, "proof"], "declaration": check["proof"],
                                    "role": "paired_proof_not_checked"})
        for i, goal in enumerate(value["local_goals"]):
            if goal["id"] in matches and goal["goal"] == name:
                matches[goal["id"]]["fields"].append({"path": ["local_goals", i, "goal"], "declaration": name,
                                                      "role": "registered_goal"})
        failures.append({"declaration": name, "bindings": list(matches.values())})
    return failures


def shared_target_advice(requirements, goals, mappings, rows):
    """Show nonidentical local claims sharing a Lean target outside the written proof's root.

    A valid stronger lemma may discharge both. Paths prompt a reading, never
    a rejection, a change of binding, or a claim of semantic equivalence.
    """
    from .lean import dependency_path
    groups = {}
    for key, row in goals.items():
        if key in requirements:
            groups.setdefault((requirements[key]["node"],row["goal"]),[]).append(key)
    claimed = {r["goal"] for r in goals.values()}
    hints = []
    for (node,goal), keys in sorted(groups.items()):
        if len({requirements[k].get("claim") for k in keys}) < 2:
            continue
        mapping = mappings.get(node,{})
        proof = mapping.get("proof") or mapping.get("conditional_proof")
        if proof not in rows or goal not in rows or dependency_path(rows,proof,{goal}):
            continue
        helpers = []
        for name in sorted(set(rows[proof].get("dependencies",()))-claimed):
            item = rows.get(name)
            if item and item.get("is_proof") is True and item.get("source_range") and not name.startswith("_private."):
                helpers.append({"name":name,"module":item.get("module"),"line":item["source_range"][0]})
        hints.append({"node":node,"shared_target":goal,"root":proof,
                      "claims":[{"id":k, "kind":requirements[k]["kind"], "step":requirements[k].get("step"),
                                 "source_line":requirements[k].get("source",{}).get("start_line")} for k in sorted(keys)],
                      "other_direct_proofs":helpers,"advisory_only":True})
    return hints


def separate_step_advice(inventory, requirements, checks, mappings, rows, *, bindings=()):
    """Look for a local calculation that may live only beside the main argument.

    The proof root may legitimately need another result at a different step.
    Names and paths alone never decide attribution or proof fidelity.
    """
    from functools import lru_cache

    @lru_cache(maxsize=None)
    def reachable(root):
        return dependency_closure([root], lambda name: (dep for dep in rows[name].get("dependencies", ()) if dep in rows))

    nodes = index_by_id(inventory["nodes"])
    alerts = []
    for cert in checks:
        spec = requirements.get(cert["id"], {})
        allowed = set(spec.get("allowed_dependencies", ()))
        if not spec.get("step") or not allowed or not allowed <= mappings.keys() or cert.get("outcome") != "proved":
            continue
        nid = spec["node"]
        root = mappings.get(nid, {}).get("proof")
        proof = cert.get("proof")
        if not root or root not in rows or proof not in rows or proof in reachable(root):
            continue
        anchors = {mappings[dep].get(field) for dep in allowed
                   for field in ("statement", "proof", "construction", "conditional_proof")} - {None}
        if not anchors or not anchors <= rows.keys() or reachable(root).intersection(anchors):
            continue
        extra = []
        for dep in sorted(set(nodes[nid].get("proof_dependencies", ())) - allowed):
            other = mappings.get(dep, {}).get("proof")
            if (other and other in rows and other in rows[root].get("dependencies", ())
                    and other not in reachable(proof)):
                extra.append({"node": dep, "path": [root, other]})
        if extra:
            from .route_consumers import named_consumers, other_implementations
            others = other_implementations(inventory, bindings, mappings, rows, nid, spec["step"], proof)
            shared = {n for row in others for n in row["common_helpers"]}
            alerts.append({"node": nid, "step": spec["step"], "check": cert["id"], "proof": root,
                           "source_line": spec.get("source", {}).get("start_line"),
                           "separate_certificate": proof, "permitted_items_not_named": sorted(allowed),
                           "other_implementations": others,
                           "shared_helper_consumers": named_consumers(rows, shared, mappings, checks),
                           "other_direct_references": extra, "advisory_only": True})
    return alerts


def construction_advisories(requirements, goals, compiled):
    """Point authors to weak proposition shapes in construction claims."""
    findings = []
    for iid, item in requirements.items():
        if item["kind"] not in {"model_bridge", "construction"} or iid not in goals:
            continue
        goal = goals[iid]["goal"]
        declaration = compiled.get(goal, {})
        expression = (declaration.get("body_expr_repr") if declaration.get("returns_prop") and not declaration.get("is_proof")
                      else declaration.get("type_expr_repr"))
        if not expression:
            continue
        value = json.loads(expression)
        if value.get("format") != "lean-expr-dag/1":
            continue
        nodes = value["nodes"]

        def conclusion(index):
            while nodes[index][0] in {"lam", "forallE", "mdata"}:
                index = nodes[index][2 if nodes[index][0] == "mdata" else 3]
            return nodes[index]

        head, arguments = conclusion(value["root"]), []
        while head[0] == "app":
            arguments.append(head[2])
            head = nodes[head[1]]
        exists_only = head[:2] == ["const", "`Nonempty"] or (
            head[:2] == ["const", "`Exists"] and arguments and conclusion(arguments[0])[:2] == ["const", "`True"])
        reflexive = head[:2] == ["const", "`Eq"] and len(arguments) == 3 and arguments[0] == arguments[1]
        if not exists_only and not reflexive:
            continue
        message = ("The compiled goal equates an expression to itself. Check whether it describes the construction, "
                   "independence or specified identities in the source." if reflexive else
                   "Compare this compiled existence proposition with the original. If the source specifies an object or map, "
                   "bind that witness and its stated computation or inverse laws.")
        findings.append({"check": iid, "node": item["node"], "declaration": goal, "source": item["source"],
                         "original_obligation": item["claim"], "message": message})
    return findings


def author_checklist(inventory, files, targets, candidate, phase):
    """Summarize the exact assigned work before the author elaborates its code."""
    mappings = {row["node"]: row for row in candidate["mappings"]}
    goals = {row["id"]: row["goal"] for row in candidate["local_goals"]}
    certificates = {row["id"]: row["proof"] for row in candidate["local_checks"]}
    requirements = mandatory_goals(inventory, targets)
    nodes = []
    for node in inventory["nodes"]:
        nid = node["id"]
        if nid not in targets:
            continue
        local = []
        for iid, requirement in requirements.items():
            if requirement["node"] != nid:
                continue
            local.append({key: requirement.get(key) for key in ("id", "kind", "claim", "source", "step", "allowed_dependencies")}
                         | {"frozen_goal": goals.get(iid), "candidate_proof": certificates.get(iid)})
        nodes.append({"id": nid, "printed_number": node["printed_number"], "kind": node["kind"],
                      "source": node["source"], "proof_source": node["proof_source"] if phase == "proof" else None,
                      "file": files[nid], "mapped_statement": mappings.get(nid, {}).get("statement"),
                      "requires_construction_witness": node["kind"] == "construction",
                      "mapped_construction": mappings.get(nid, {}).get("construction"),
                      "statement_dependencies": node["statement_dependencies"], "proof_dependencies": node["proof_dependencies"],
                      "proof_steps": node["proof_steps"] if phase == "proof" else [], "local_obligations": local,
                      "inference_ids": [step["id"] for step in node["proof_steps"]]})
    shared = coincident_proof_passages(inventory, targets) if phase == "proof" else []
    result = {"phase": phase, "nodes": nodes, "assigned_count": len(nodes), "coincident_proof_passages": shared}
    if phase == "proof":
        done = {(row["node"], row["step"]) for row in candidate.get("proof_steps", [])}
        by_file = {}
        for node in nodes:
            group = by_file.setdefault(node["file"], {"members": [], "prerequisite_nodes": set(), "steps_without_source_map": []})
            group["members"].append(node["id"])
            group["prerequisite_nodes"].update(node["proof_dependencies"])
            group["steps_without_source_map"].extend(
                {"node": node["id"], "step": step["id"]} for step in node["proof_steps"] if (node["id"], step["id"]) not in done)
        result["proof_modules"] = {
            file: {**group, "prerequisite_nodes": sorted(group["prerequisite_nodes"] - set(group["members"]))}
            for file, group in by_file.items()}
        uses = {}
        for context in candidate.get("local_contexts", []):
            if context["id"] not in requirements:
                continue
            requirement = requirements[context["id"]]
            for premise in context["premises"]:
                if premise["mode"] == "open":
                    uses.setdefault(premise["id"], []).append({"goal": context["id"], "node": requirement["node"],
                        "allowed_dependencies": requirement.get("allowed_dependencies", []),
                        "available_premises": sorted(row["id"] for row in context["premises"] if row["id"] != premise["id"])})
        paper_items = index_by_id(inventory["nodes"])
        result["open_premises"] = []
        for row in inventory["premises"]:
            if row["id"] not in uses:
                continue
            entry = {"source_premise": row, "uses": uses[row["id"]]}
            if row["kind"] == "earlier_result" and len(row["dependencies"]) == 1:
                earlier_id, = row["dependencies"]
                earlier = paper_items[earlier_id]
                if earlier["kind"] != "definition" and len(earlier["clauses"]) == 1 and earlier["clauses"][0]["source"] == row["source"]:
                    mapping = mappings.get(earlier_id, {})
                    entry["registered_earlier_item"] = {"node": earlier_id, "statement": mapping.get("statement"),
                                                        "proof": mapping.get("proof"), "source": row["source"]}
            result["open_premises"].append(entry)
    return result


def statement_context_template(inventory, targets):
    """Generate the exact required source premise IDs before the Lean author starts."""
    required = mandatory_goals(inventory, targets)
    return [{"id": iid, "premises": [{"id": row["id"],
                                     "mode": "original_hypothesis" if row["kind"] == "hypothesis" else "open",
                                     "certificate": None} for row in source_premises(inventory, requirement)]}
            for iid, requirement in required.items()]


def populate_statement_contexts(defaults, existing, *, allow_certificate=None):
    """Start with the frozen source, retaining only compatible editable evidence."""
    from collections import Counter

    counts = Counter(row["id"] for row in existing)
    prior = {row["id"]: row["premises"] for row in existing if counts[row["id"]] == 1}
    for context in defaults:
        entries = prior.get(context["id"], [])
        source_ids = {row["id"] for row in context["premises"]}
        supplied = index_by_id(entries)
        if len(supplied) != len(entries) or not supplied.keys() <= source_ids:
            continue
        for i, default in enumerate(context["premises"]):
            older = supplied.get(default["id"])
            if not older:
                continue
            mode, certificate = older["mode"], older["certificate"]
            if mode == "established":
                if not certificate or certificate["outcome"] != "proved":
                    continue
                if allow_certificate and not allow_certificate(certificate):
                    continue
            elif certificate or mode not in {default["mode"], "open"}:
                continue
            context["premises"][i] = deepcopy(older)
    return defaults


def local_context_records(inventory, requirements, contexts):
    """Match candidate premises to the frozen source and collect positive certificates."""
    errors = []
    certificates = []
    open_contexts = []
    if missing := requirements.keys() - contexts.keys():
        errors.append({"field": "original contexts", "missing": sorted(missing)})
    if extra := contexts.keys() - requirements.keys():
        errors.append({"field": "original contexts", "unassigned": sorted(extra)})
    for iid, requirement in requirements.items():
        if iid not in contexts:
            continue
        expected = unique(source_premises(inventory, requirement))
        supplied = unique(contexts[iid]["premises"])
        if supplied.keys() != expected.keys():
            errors.append({"goal": iid, "missing_premises": sorted(expected.keys() - supplied.keys()),
                           "unassigned_premises": sorted(supplied.keys() - expected.keys())})
        for pid, premise in supplied.items():
            if pid not in expected:
                continue
            if premise["mode"] == "original_hypothesis":
                if expected[pid]["kind"] != "hypothesis":
                    errors.append({"goal": iid, "premise": pid, "source_kind": expected[pid]["kind"],
                                   "message": "An unavailable result cannot be treated as an original hypothesis."})
            elif premise["mode"] == "established":
                if premise["certificate"] and premise["certificate"]["outcome"] == "proved":
                    certificates.append({**premise["certificate"], "id": "context:" + iid + ":" + pid})
                else:
                    errors.append({"goal": iid, "premise": pid,
                                   "message": "Established premises need actual positive Lean proof evidence."})
            else:
                open_contexts.append({"goal": iid, "premise": pid})
    return errors, certificates, open_contexts


def blocking_open_premises(inventory, requirements, mappings, open_contexts, phase):
    """Keep unbound premises out of a completed positive proof phase."""
    if phase == "statement":
        return []
    pending_citations = {(use["node"], use["step"]) for use in inventory["citation_uses"] if use["role"] == "proof"}
    premises = index_by_id(inventory["premises"])
    blocking = []
    for row in open_contexts:
        requirement = requirements[row["goal"]]
        node, step = requirement["node"], requirement.get("step")
        premise = premises[row["premise"]]
        if mappings[node]["status"] in {"pending", "conditional", "refuted"}:
            continue  # These dispositions remain explicit, including in final acceptance.
        if phase == "proof" and (requirement["kind"] in {"citation_premise", "citation_consequence"}
                                 or premise["kind"] == "external" and (node, step) in pending_citations):
            continue
        blocking.append({**row, "node": node, "premise_source": premise["source"],
                         "goal_source": requirement["source"]})
    return blocking


def layout_problems(mappings, expected, phase):
    field = "file" if phase == "statement" else "proof_file"
    return [{"node": row["node"], "declaration": row["statement"] if phase == "statement" else row.get("proof"),
             "actual_file": row.get(field), "expected_file": expected[row["node"]]}
            for row in mappings if row["node"] in expected and not (phase == "proof" and row["status"] in {"conditional", "defined"})
            and row.get(field) != expected[row["node"]]]


def proof_layout_advice(project, mappings, expected):
    """Locate plainly written candidate proofs for feedback before a build."""
    from .lean import source_display_tool

    names = {row["proof"] for row in mappings if row["proof"] and row["node"] in expected}
    if not names:
        return []
    locations = {name: [] for name in names}
    locate = source_display_tool().lean_declarations
    for file in tree_manifest(project):
        if not file.endswith(".lean"):
            continue
        parsed = locate(inside(project, file).read_text())
        for name in names.intersection(parsed):
            locations[name].extend(file for _ in parsed[name])
    located = [{**row, "proof_file": locations[row["proof"]][0]} for row in mappings
               if row["proof"] in locations and len(locations[row["proof"]]) == 1]
    return layout_problems(located, expected, "proof")


def proof_destinations(plan, targets, mappings):
    """Use proof sections even while the formal task checks statements."""
    expected = expected_files(plan, targets, "proof")
    return {row["node"]: expected[row["node"]] for row in mappings
            if row.get("proof") and row["node"] in expected and row["status"] not in {"defined", "conditional"}}


def proof_move_advice(project, inventory, layout, mappings, issues):
    """Group all out-of-section roots before the writer freezes its imports."""
    if not issues:
        return {}
    from .working_layout import relocation_plan
    found = {issue["node"] for issue in issues}
    try:
        result = relocation_plan(project, [row for row in mappings if row["node"] in found], inventory, layout)
    except (OSError, ValueError, KeyError):
        return {"unresolved": sorted(found), "advisory_only": True}
    if any(item["import_would_cycle"] for item in result["groups"]):
        result["cycle_guidance"] = (
            "Factor only shared prerequisites into Support. A later theorem may depend on these directly. "
            "Expose the assigned paper statements and prove their actual consequences in the printed files. "
            "A wrapper around an unchanged misplaced proof does not establish route fidelity. "
            "Keep frozen types, definition bodies and source dependencies intact.")
    return result


def check_layout(mappings, expected, phase, work):
    errors = layout_problems(mappings, expected, phase)
    receipt = {"phase": phase, "expected_files": expected, "errors": errors, "ok": not errors,
               "mathematical_judgment": False}
    write_json(work / "source-layout-check.json", receipt)
    if errors:
        detail = "; ".join(row["node"] + " (" + str(row["declaration"]) + "): " + str(row["actual_file"]) + " -> " + row["expected_file"] for row in errors)
        raise RevisionRequired(phase, "Source-facing declaration location mismatch: " + detail + ". Move the source-facing argument to its frozen paper subsection; preserve approved types/definition bodies and use Support for shared prerequisites.",
                               details={"compiled": True, "source_layout": "source-layout-check.json", "layout_errors": errors})
    return receipt


def integration_checks(checks, inputs, inventory, targets):
    """Check unchanged prerequisite local certificates in the same compilation.

    Integration already retains these unassigned goals. Anticipating them avoids
    a second extraction just to ask the kernel the remaining comparisons. Assigned
    items stay under the current candidate's control; no old certificate replaces
    their selected proof, goal or outcome.
    """
    output = list(checks); identifiers = {row["id"] for row in output}
    targets = set(targets)
    if "interface_checks" not in inputs:
        return output
    requirements = mandatory_goals(inventory)
    prior = inputs["interface_checks"]["result"]["data"].get("checked_certificates", [])
    for row in prior:
        requirement = requirements.get(row["id"])
        if requirement and requirement["node"] not in targets and row["id"] not in identifiers:
            output.append(row); identifiers.add(row["id"])
    return output


def working_assignment(task):
    """The controller publishes the component task before dispatching its agent role."""
    return (task.id == "working_draft" and task.stage == 3
            and task.options.get("resume_unfinished") is True
            and (task.role == task.id or (
                task.role is None and task.component == "lean.support-draft" and task.options.get("snapshot_inventory") is True
                and task.options.get("capability", task.component) == "lean.support-draft"
                and set(task.dependencies) == {"intake", "primary_draft"})))


def check_working_dispatch(store, attempt, provenance):
    """A writable worker directory cannot grant itself a different role or source epoch."""
    with store.transaction(write=False) as db:
        record = db.execute("SELECT j.spec,a.inputs_sha256 FROM jobs j JOIN attempts a ON a.job=j.id "
                            "WHERE j.id='working_draft' AND a.id=? AND j.attempt=a.id AND j.active=1 "
                            "AND a.generation=j.generation AND j.state='running' AND a.state='running'",
                            (attempt,)).fetchone()
    require(record and json.loads(record[0]) == provenance["task"]
            and record[1] == digest({k: provenance[k] for k in ("inputs", "context")}),
            "The continuation differs from its controller assignment.")


def preview_lean_candidate(run, attempt, relative, *, compiled_dependencies=False):
    """Check an active draft's records against the exact author assignment."""
    from ..core.schemas import SCHEMAS, validate
    from ..core.lean_bindings import invalid_declaration_names
    from ..core.store import Store

    work = inside(run / "work", attempt)
    provenance = load_json(work / "controller-context.json")
    spec = provenance["task"]
    task = Task(**{**spec, "dependencies": tuple(spec["dependencies"])})
    provisional = working_assignment(task)
    require((task.id != "working_draft" and task.role in {"statements", "proofs", "citations"}) or provisional,
            "Select a statement, proof, unfinished continuation or citation author worktree.")
    store = Store(run)
    require(store.attempt_current(task.id, attempt), "The author assignment is no longer active.")
    if provisional:
        check_working_dispatch(store, attempt, provenance)
    restored = {}
    def restore(key):
        binding = provenance["inputs"].get(key)
        if binding:
            record = store.committed_attempt(binding["attempt"])
            require(record and record["manifest"]["sha256"] == binding["manifest_sha256"], "An author input changed since dispatch: " + key)
            restored[key] = record
    for key in ("inventory", "node_plan", "interface_checks", "proof_checks"):
        restore(key)
    value = read_json_at(work, relative)
    if provisional:
        from .author_remaining import preview_continued
        active = lambda: store.attempt_current(task.id, attempt, respect_control=True)
        require("inventory" in restored and active(), "The working author has no active source snapshot.")
        return preview_continued(work, restored["inventory"], value, compiled_dependencies, active)
    locate_declarations = task.role in {"statements", "proofs"}
    schema = SCHEMAS[task.role]
    if locate_declarations and isinstance(value, dict):
        from . import author_index, proof_delta

        basis = None
        if task.role == "proofs" and value.get("schema") in (proof_delta.FORMAT, author_index.FORMAT):
            handoff = load_json(work / "request.json").get("proof_handoff")
            require(handoff and handoff["file"] == proof_delta.HANDOFF, "No compiled proof handoff for this author assignment.")
            basis = read_json_at(work, proof_delta.HANDOFF)
            require(digest(basis) == handoff["sha256"] and basis["interface_receipt_sha256"] == restored["interface_checks"]["manifest"]["sha256"],
                    "The proof handoff changed or belongs to another compiled snapshot.")
        if value.get("schema") == author_index.FORMAT:
            request = load_json(work / "request.json")
            require(request.get("lean_index") == "lean-index-template.json", "No Lean index for this author assignment.")
            template = read_json_at(work, proof_delta.TEMPLATE)
            require(read_json_at(work, request["lean_index"])["base_sha256"] == digest(template),
                    "The author template changed. Restore its original contents.")
            anchors = None
            if task.role=="statements" and (ref:=request.get("draft_anchors")):
                from . import statement_anchors
                anchors = read_json_at(work, statement_anchors.FILE)
                require(ref=={"file":statement_anchors.FILE,"sha256":digest(anchors)},
                        "The position index changed. Restore the assigned draft anchors.")
            value, _ = author_index.expand(value, work, data(restored, "inventory"), task.options.get("target_nodes"),
                                           template=template, handoff=basis, draft_anchors=anchors)
        elif basis:
            value, _ = proof_delta.expand(value, read_json_at(work, proof_delta.TEMPLATE), basis, work,
                                          author_candidate_schema(schema))
    validate(value, author_candidate_schema(schema) if locate_declarations else schema)
    invalid = invalid_declaration_names(value)
    if invalid:
        return {"ok": False, "errors": invalid, "check_scope": preflight_scope(compiled_dependencies), "publication": False}
    if locate_declarations:
        value, _ = locate_author_declarations(value, work)
    context = Context(run, work, attempt, load_json(run / "request.json"), restored, lambda: False, lambda *_: None)
    inventory = data(restored, "inventory")
    repair_checks, generated = [], []
    if value["repairs"]:
        from ..core.dispositions import bound_repair_checks
        restore("intake")
        owner = {"statements": "statement", "proofs": "proof", "citations": "citation"}[task.role]
        requested = {row["id"] for row in value["repairs"] if row["revised_source"] is None}
        try:
            value = resolve_author_repairs(value, restored, work, owner, preview=True)
            repair_checks = bound_repair_checks(value, context, owner)
        except RevisionRequired as error:
            errors = error.details["repair_position_errors"]
            return {"ok": False, "candidate_phase": task.role, "publication": False,
                    "check_scope": preflight_scope(compiled_dependencies), "errors": errors,
                    "repair_by_node": diagnostics_by_node(errors)}
        generated = [{"repair": row["id"], "node": row["node"], "revised_source": row["revised_source"]}
                     for row in value["repairs"] if row["id"] in requested]
    if locate_declarations:
        validate(value, schema)
    validate_project_candidate(value, task, context)
    targets = task.options.get("target_nodes")
    from .premise_assignments import realize

    value, premise_use_count = realize(work, value, inventory, targets)
    phase = {"statements": "statement", "proofs": "proof"}.get(task.role)
    locations, proof_files = {}, {}
    if phase and "node_plan" in restored:
        layout_targets = targets or [node["id"] for node in inventory["nodes"]]
        plan = data(restored, "node_plan")
        locations = expected_files(plan, layout_targets, phase)
        proof_files = proof_destinations(plan, layout_targets, value["mappings"])
    layout_advice = proof_layout_advice(inside(work, value["project"]), value["mappings"], proof_files) if proof_files else []
    requirements = mandatory_goals(inventory, targets)
    goals = unique(value["local_goals"])
    contexts = unique(value["local_contexts"])
    errors, _, open_contexts = local_context_records(inventory, requirements, contexts)
    if missing := requirements.keys() - goals.keys():
        errors.append({"field": "local goals", "missing": sorted(missing)})
    checked_role = "proof_checks" if task.role == "citations" and "proof_checks" in restored else "interface_checks"
    frozen = {}
    if checked_role in restored:
        frozen = data(restored, checked_role)["local_bindings"]
        for iid in goals.keys() & requirements.keys():
            prior = frozen.get(iid)
            if prior and goals[iid]["goal"] != prior["goal"]:
                errors.append({"goal": iid, "expected_declaration": prior["goal"], "candidate_declaration": goals[iid]["goal"]})
    if phase == "statement" and locations:
        for row in value["mappings"]:
            if row["file"] != locations[row["node"]]:
                errors.append({"node": row["node"], "expected_file": locations[row["node"]], "candidate_file": row["file"]})
    drafted_checks = unique(value["local_checks"])
    if task.role == "proofs":
        required_proofs = {iid for iid, goal in requirements.items() if goal["kind"] not in {"citation_premise", "citation_consequence"}}
        if missing := required_proofs - drafted_checks.keys():
            errors.append({"field": "local certificates", "missing": sorted(missing)})
    for iid in drafted_checks.keys() & goals.keys():
        if drafted_checks[iid]["goal"] != goals[iid]["goal"]:
            errors.append({"certificate": iid, "expected_goal": goals[iid]["goal"], "actual_goal": drafted_checks[iid]["goal"]})
    from .lean import local_dependency_errors, proof_step_location_problem, proof_step_owners
    mappings = {row["node"]: row for row in data(restored, "interface_checks").get("mappings", [])} if "interface_checks" in restored else {}
    mappings.update({row["node"]: row for row in value["mappings"]})
    blocked_contexts = blocking_open_premises(inventory, requirements, mappings, open_contexts, phase or "citation")
    if blocked_contexts:
        errors.append({"field": "open source premises", "uses": len(blocked_contexts),
                       "distinct_premises": len({row["premise"] for row in blocked_contexts})})
    local_inventory = {**inventory, "nodes": [node for node in inventory["nodes"] if targets is None or node["id"] in targets]}
    checks = [*value["local_checks"], *repair_checks]
    if task.role == "citations":
        operative, problems = citation_certificates(inventory, value["uses"], goals | frozen)
        errors.extend(problems)
        checks.extend(operative)
    errors.extend(missing_construction_witnesses(local_inventory, mappings))
    errors.extend(conflicting_witnesses(value["mappings"]))
    prohibited = local_dependency_errors(local_inventory, checks, mappings, {})
    compiled = None
    steps = value["proof_steps"]
    constructions = [mappings[node["id"]] for node in local_inventory["nodes"] if node["kind"] == "construction"]
    frozen_interfaces = data(restored, "interface_checks").get("signature", {}).get("declarations", {}) if "interface_checks" in restored else {}
    construction_goals = {goals[iid]["goal"] for iid, item in requirements.items()
                          if iid in goals and item["kind"] in {"model_bridge", "construction"}}
    proposition_names = {mappings[node["id"]]["statement"] for node in local_inventory["nodes"] if node["kind"] != "definition"}
    proposition_names.update(goals[iid]["goal"] for iid in requirements if iid in goals)
    if compiled_dependencies and (checks or steps or constructions or frozen_interfaces or proposition_names) and not errors and not prohibited:
        from .author_dependencies import NonPropositionTarget, read_dependencies
        project = inside(work, value["project"])
        inspected = {row["proof"] for row in checks} | {row["proof"] for row in mappings.values() if row["proof"]}
        inspected |= {row["conditional_proof"] for row in value["mappings"] if row["conditional_proof"]}
        inspected |= {name for step in steps for name in step["declarations"]}
        for repair in value["repairs"]:
            inspected.update(repair["added_lemmas"] + repair["allowed_dependencies"])
            if repair["original_certificate"]:
                inspected.add(repair["original_certificate"])
        inspected |= {row[field] for row in constructions for field in ("statement", "construction")}
        inspected |= proposition_names
        permitted = {nid for goal in requirements.values() for nid in goal.get("allowed_dependencies", [])}
        permitted_proofs = {mappings[nid]["proof"] for nid in permitted.intersection(mappings)
                            if mappings[nid].get("status") == "proved" and mappings[nid]["proof"]}
        diagnostic = {}
        try:
            rows, receipt, elapsed, type_errors = read_dependencies(
                project, value["modules"], inspected, work, context.config["command_timeout_seconds"],
                frozen_names=set(frozen_interfaces) | construction_goals, certificates=checks, permitted_proofs=permitted_proofs,
                feedback=diagnostic, cancelled=lambda: not store.attempt_current(task.id, attempt, respect_control=True))
        except NonPropositionTarget as error:
            return {"ok": False, "candidate_phase": task.role, "publication": False,
                    "check_scope": preflight_scope(True, "target_rejected"),
                    "errors": [{"field": "compiled proposition targets", "message": str(error),
                                "targets": rejected_target_fields(value, requirements, error.names),
                                "process_evidence": error.evidence}],
                    "compiled_dependency_feedback": None}
        compiled = {"declarations": len(rows), "certificate_types_checked": len(checks),
                    "receipt": receipt, "elapsed_seconds": elapsed, **diagnostic}
        if value["repairs"]:
            from ..core.dispositions import repair_dependency_errors
            from ..core.repair_positions import compiled_errors
            from .lean import dependency_path
            errors.extend(compiled_errors(value, project, rows))
            errors.extend(repair_dependency_errors(value, rows, dependency_path, inventory))
        if (phase == "proof" and locations) or (phase == "statement" and proof_files):
            actual = [{**row, "proof_file": rows.get(row["proof"], {}).get("source_file")} for row in value["mappings"]]
            if phase == "proof":
                if mismatches := layout_problems(actual, locations, "proof"):
                    errors.append({"field": "compiled proof locations", "mismatches": mismatches})
            else:
                known = [row for row in actual if row.get("proof_file")]
                located = {row["node"] for row in known}
                layout_advice = layout_problems(known, proof_files, "proof") + [
                    issue for issue in layout_advice if issue["node"] not in located]
        compiled["source_construction_advisories"] = construction_advisories(requirements, goals, rows)
        from .principal_claims import compare
        if focus := compare(local_inventory, mappings, rows):
            compiled["principal_claim_focus"] = focus
        if repeated := shared_target_advice(requirements,goals,mappings,rows):
            compiled["shared_targets_outside_proof"] = repeated
        if separate := separate_step_advice(inventory, requirements, value["local_checks"], mappings, rows,
                                           bindings=value.get("proof_steps", [])):
            compiled["separate_step_calculations"] = separate
        if phase == "proof" and "interface_checks" in restored:
            from .route_consumers import replaced_step_consumers
            previous = data(restored, "interface_checks")
            if consumers := replaced_step_consumers(previous, value, mappings, rows):
                compiled["replaced_step_consumers"] = consumers
        if type_errors:
            errors.append({"field": "local certificate types", "mismatches": type_errors})
        if invalid_targets := compiled_goal_errors(local_inventory, mappings, goals, requirements, rows):
            errors.append({"field": "compiled proposition targets", "mismatches": invalid_targets})
        if phase != "statement":
            from .frozen_interfaces import placement_changes
            if changed_files := placement_changes(restored, rows, preview=True):
                errors.append({"field": "frozen paper declaration locations", "mismatches": changed_files})
        if frozen_interfaces:
            from .frozen_interfaces import preview_changes
            changed = preview_changes(frozen_interfaces, rows)
            compiled["frozen_declarations_checked"] = len(frozen_interfaces)
            if changed:
                errors.append({"field": "frozen Lean types and definition bodies", "changes": changed})
        prohibited = local_dependency_errors(local_inventory, checks, mappings, rows)
        from .lean import construction_witness_used
        for row in constructions:
            if not construction_witness_used(rows, row):
                errors.append({"node": row["node"], "witness": row["construction"], "statement": row["statement"],
                               "message": "The construction specification/proof does not use the designated witness."})
        for step in steps:
            mapping = mappings.get(step["node"])
            if mapping is None:
                errors.append({"node": step["node"], "step": step["step"], "message": "Mapped inference has no assigned statement."})
                continue
            absent, owners = proof_step_owners(rows, mapping, step)
            if absent or not owners:
                errors.append(proof_step_location_problem(rows, step, absent, owners))
    if prohibited:
        errors.append({"field": "local certificate dependencies", "unavailable_conclusions": prohibited})
    open_report = None
    if open_contexts:
        open_report = "author-preflight/" + digest(value["local_contexts"]) + ".json"
        uses = {}
        for row in open_contexts:
            uses.setdefault(row["premise"], []).append(row["goal"])
        write_json(inside(work, open_report, exists=False), {"premises": uses, "uses": len(open_contexts),
                                                             "blocking_uses": blocked_contexts})
    from .principal_claims import open_clauses
    clause_focus = open_clauses(requirements, goals, drafted_checks, mappings) if phase == "statement" else {}
    return {"ok": not errors, "candidate_phase": task.role, "mappings": len(value["mappings"]),
            **({"open_clause_targets":clause_focus} if clause_focus else {}),
            **({"generated_repair_positions": generated} if generated else {}),
            **({"repair_by_node":groups} if (groups:=diagnostics_by_node(errors)) else {}),
            "check_scope": preflight_scope(compiled_dependencies, "not_run" if compiled is None else
                                           "reused" if compiled.get("extraction_reused") else "executed"),
            "registered_goals": len(requirements), "source_steps": len(value["proof_steps"]), "errors": errors,
            "premise_bindings_expanded": premise_use_count,
            "open_context_count": len(open_contexts), "open_context_report": open_report,
            "blocking_open_context_count": len(blocked_contexts),
            "open_contexts_require_proof_stage_follow_up": task.role == "statements",
            "source_layout_advisories": layout_advice,
            "source_scope_advisories": universe_advice(inside(work, value["project"]), value),
            **({"proof_moves": proof_move_advice(inside(work, value["project"]), inventory,
                plan["module_layout"], value["mappings"], layout_advice)} if layout_advice else {}),
            "compiled_dependency_feedback": compiled, "publication": False}


def preview_literature_candidate(run, attempt, filename):
    """Check the active literature candidate's dates, file bindings and task coverage."""
    from .literature_preflight import preview
    from ..core.store import Store

    work = inside(run / "work", attempt)
    provenance = load_json(work / "controller-context.json")
    task = provenance["task"]
    require(task["role"] == "literature" or
            (task["id"] == "literature_draft" and task["options"].get("capability") == "history.dossier"),
            "Select the active literature assignment.")
    store = Store(run)
    require(store.attempt_current(task["id"], attempt), "The literature assignment is no longer active.")
    inventory = provenance["inputs"]["inventory"]
    inputs = store.checkpoint(inventory["attempt"])
    require(inputs["inventory"]["manifest"]["sha256"] == inventory["manifest_sha256"],
            "The literature assignment's source registry changed.")
    candidate = read_json_at(work, filename)
    context = Context(run, work, attempt, load_json(run / "request.json"), inputs, lambda: False, lambda *_: None)
    report = preview(candidate, context)
    if report["ok"] and (work/"prior-literature-archive.json").is_file():
        from .history_return import compare
        archive = read_json_at(work, "prior-literature-archive.json")
        if archive.get("worklist") == "history-worklist.json":
            base = read_json_at(work, "prior-literature-candidate.json")
            require(digest(base)==archive["base_sha256"],"The original prior-work candidate changed.")
            report["returned_evidence"] = compare(base,candidate,read_json_at(work, "historical-return-scope.json"))
    return report
