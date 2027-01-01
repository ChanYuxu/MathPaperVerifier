"""Deterministic revision scope from frozen Verifier records and Lean evidence."""
from collections import Counter, defaultdict, deque
import json
from graphlib import CycleError, TopologicalSorter

from lean_environment_audit import PIN_FILES, restore_body_expr_repr, sha, validate_dependency_roles

SCHEMA = "pmr-verifier-impact/1"
SPLIT_SCHEMA = "pmr-verifier-impact/2"
DIMENSIONS = ("statement", "proof")
NON_PROOF = {"background", "open_problem"}
SOURCE_FIELDS = (
    "kind", "statement", "source_statement", "source_locator", "source_sha256",
    "source_excerpt_sha256", "source_byte_span", "source_proof_byte_span",
    "source_proof_excerpt_sha256", "source_proof_excerpt_tex", "source_derivation",
    "source_proof_locator", "source_proof_line_span", "source_proof_labels",
    "corrects_source_id", "numbered", "printed_number", "is_main",
)


def fingerprint(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    return sha(data.encode("utf-8"))


def names(value, label):
    if not isinstance(value, list) or any(not isinstance(n, str) or not n.strip() for n in value):
        raise ValueError(f"{label} must be an array of nonempty names.")
    if len(value) != len(set(value)):
        raise ValueError(f"{label} contains duplicate names.")
    return frozenset(value)


def read_nodes(report, index, source_binding):
    nodes = report.get("nodes")
    if not isinstance(nodes, list) or any(not isinstance(node, dict) for node in nodes):
        raise ValueError("A revision needs a frozen Verifier report with node records.")
    inventory = names(report.get("inventory"), "Inventory IDs")
    names([node.get("id") for node in nodes], "Node IDs")
    sources = defaultdict(list)
    for item in index["items"]:
        for nid in item["node_ids"]:
            sources[nid].append((item["id"], item["source"]))

    def source_details(entry):
        return {k: entry.get(k) for k in SOURCE_FIELDS}, source_binding(entry)

    result = {}
    for node in nodes:
        nid = node["id"]
        primary = node.get("lean_declarations", [])
        targets = names(primary, f"{nid} mapped declarations")
        supporting = names(node.get("supporting_declarations", []), f"{nid} supporting declarations")
        owner = node.get("owning_declaration")
        if owner is not None and (not isinstance(owner, str) or not owner.strip()):
            raise ValueError(f"Invalid owner declaration for {nid}.")
        premises = node.get("external_dependencies", [])
        if not isinstance(premises, list) or any(not isinstance(p, dict) for p in premises):
            raise ValueError(f"{nid}: invalid external premise records.")
        result[nid] = {
            "math": node.get("kind") not in NON_PROOF,
            "kind": node.get("kind"),
            "source": (source_details(node), {sid: source_details(item) for sid, item in sources[nid]}),
            "mapping": (targets, supporting, owner, next(iter(primary), None)),
            "roots": targets | supporting | ({owner} if owner else set()),
            "dependencies": names(node.get("dependencies", []), f"{nid} prerequisites"),
            "external_dependencies": sorted(fingerprint(p) for p in premises),
        }
    diagnostics = sorted(inventory ^ set(result))
    return result, diagnostics


def read_catalogue(catalogue, project_files):
    """Parse actual environment evidence into the fields needed for comparison."""
    if (catalogue.get("schema_version") != "pmr-lean-declarations/1"
            or any(catalogue.get(field) is not True
                   for field in ("complete", "includes_private", "includes_unused"))):
        raise ValueError("A complete actual declaration catalogue is required.")
    expected = {path: digest for path, digest in project_files.items()
                if path.endswith(".lean") or path in PIN_FILES}
    scanned = catalogue.get("scanned_files")
    if (not isinstance(scanned, dict) or not {"lean-toolchain", "lake-manifest.json"} <= scanned.keys()
            or not ({"lakefile.toml", "lakefile.lean"} & scanned.keys())
            or any(scanned.get(path) != digest for path, digest in expected.items())
            or any(project_files.get(path) != digest for path, digest in scanned.items())
            or set(catalogue.get("source_hashes", [])) != set(scanned.values())):
        raise ValueError("The declaration catalogue does not match the frozen project paths and hashes.")
    modules, counts = catalogue.get("modules"), catalogue.get("module_declaration_counts")
    rows = catalogue.get("declarations")
    if (not isinstance(modules, dict) or len(modules) != len(set(modules.values()))
            or set(modules.values()) != {path for path in scanned if path.endswith(".lean") and path != "lakefile.lean"}
            or not set(modules) <= names(catalogue.get("actual_imported_modules"), "Imported modules")
            or not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows)):
        raise ValueError("The environment catalogue does not account for every frozen Lean module.")
    names([row.get("lean_name") for row in rows], "Declared constants")
    result = {}
    for row in rows:
        name, module = row["lean_name"], row.get("module")
        path = modules.get(module)
        if not path or row.get("source_file") != path or row.get("source_sha256") != scanned[path]:
            raise ValueError(f"Unbound catalogue source for {name}.")
        types = tuple(row.get(key) for key in ("type", "type_expr_repr", "expanded_type_expr_repr"))
        flags = tuple(row.get(key) for key in ("private", "unsafe", "partial"))
        if (not all(isinstance(t, str) and t for t in types)
                or row.get("expanded_type_fingerprint") != sha(types[0].encode("utf-8"))
                or not all(type(flag) is bool for flag in flags) or not row.get("kind")):
            raise ValueError(f"Invalid structural type or declaration flags for {name}.")
        body = restore_body_expr_repr(row)
        result[name] = {
            "type": fingerprint(types),
            "body": None if body is None else sha(body.encode("utf-8")),
            "axioms": names(row.get("axioms"), f"{name} axioms"),
            "dependencies": names(row.get("dependencies"), f"{name} constant references"),
            "declaration": (row["kind"], row.get("level_parameters"), flags, module, path),
        }
        if "type_dependencies" in row:
            validate_dependency_roles(row)
            result[name].update(
                type_dependencies=frozenset(row["type_dependencies"]),
                proof_dependencies=frozenset(row["body_dependencies"]),
                proof_types=frozenset(row["body_type_dependencies"]),
                is_proof=row["is_proof"],
            )
    actual_counts = Counter(row["module"] for row in rows)
    if counts != {module: actual_counts[module] for module in modules}:
        raise ValueError("Catalogue module declaration counts do not match its rows.")
    return result


def roots_diagnostics(report, nodes, rows):
    """A stale mapping cannot narrow the candidate review scope."""
    problems = []
    for node in report["nodes"]:
        nid = node["id"]
        if not nodes[nid]["math"]:
            continue
        for root in sorted(nodes[nid]["roots"] - rows.keys()):
            problems.append(f"{nid}: {root} is outside the actual declaration catalogue.")
        primary = node.get("lean_declarations", [])
        if not primary:
            problems.append(f"{nid}: no mapped Lean declaration.")
            continue
        types = node.get("expanded_type_fingerprints")
        if types is None and len(primary) == 1:
            types = {primary[0]: node.get("expanded_type_fingerprint")}
        expected = {name: rows[name]["expanded_type_fingerprint"] for name in primary if name in rows}
        if types != expected or len(expected) != len(primary):
            problems.append(f"{nid}: mapped types differ from the audited declarations.")
        if any(name in rows and not mapped_file_matches(node, rows[name]) for name in primary):
            problems.append(f"{nid}: mapped proof bytes differ from the audited declarations.")
    return problems


def mapped_file(node, name):
    bindings = node.get("lean_sources")
    if isinstance(bindings, dict) and isinstance(bindings.get(name), dict):
        entry = bindings[name]
        path, digest = entry.get("file"), entry.get("sha256")
        return (path, digest) if isinstance(path, str) and isinstance(digest, str) else (None, None)
    digest = node.get("proof_sha256")
    return node.get("proof_file"), digest if isinstance(digest, str) else None


def mapped_file_matches(node, actual):
    path, digest = mapped_file(node, actual["lean_name"])
    return digest == actual["source_sha256"] and (not path or path == actual.get("source_file"))


def catalogue_metadata(catalogue):
    extractor = catalogue.get("extractor", {})
    tools = catalogue.get("toolchain_executables", {})
    metadata = {field: catalogue.get(field)
                for field in ("lean_toolchain", "definition_body_format", "type_expansion")}
    metadata.update(
        extractor_fingerprints={field: extractor.get(field)
                                for field in ("wrapper_sha256", "template_sha256")},
        toolchain_fingerprints={tool: tools.get(tool, {}).get("sha256") for tool in ("lake", "lean")},
        imported=imported_fingerprints(catalogue),
    )
    if not all(isinstance(metadata[field], str) and metadata[field]
               for field in ("lean_toolchain", "definition_body_format", "type_expansion")) or any(
        not isinstance(digest, str) or len(digest) != 64
        for field in ("extractor_fingerprints", "toolchain_fingerprints") for digest in metadata[field].values()
    ):
        raise ValueError("Missing exact extractor or Lean toolchain identity.")
    return metadata


def imported_fingerprints(catalogue):
    digests = catalogue.get("imported_module_fingerprints")
    imported = set(catalogue["actual_imported_modules"]) - catalogue["modules"].keys()
    if (isinstance(digests, dict) and set(digests) == imported
            and all(isinstance(digest, str) and len(digest) == 64
                    and all(ch in "0123456789abcdef" for ch in digest) for digest in digests.values())):
        return digests
    return None


def differences(before, after):
    return sorted(key for key in before.keys() | after.keys() if before.get(key) != after.get(key))


def definition_number_conflicts(history, current):
    last_number = max(history.values(), default=0)
    return sorted(nid for nid, number in current.items()
                  if (nid in history and history[nid] != number)
                  or (nid not in history and number <= last_number))


def reverse_paths(graph, seeds):
    """One stable shortest witness per affected vertex in a single edition."""
    dependents = defaultdict(set)
    for vertex, prerequisites in graph.items():
        for prerequisite in prerequisites:
            dependents[prerequisite].add(vertex)
    frontier = deque(sorted(seeds & (graph.keys() | dependents.keys())))
    paths = {name: (name,) for name in frontier}
    while frontier:
        current = frontier.popleft()
        for dependent in sorted(dependents[current]):
            if dependent not in paths:
                paths[dependent] = (dependent, *paths[current])
                frontier.append(dependent)
    return paths


def graph(records):
    return {key: value["dependencies"] for key, value in records.items()}


def source_graph_diagnostics(nodes):
    diagnostics = [f"{nid}: missing/non-mathematical prerequisite {dep}."
                   for nid, node in sorted(nodes.items()) for dep in sorted(node["dependencies"])
                   if dep not in nodes or not nodes[dep]["math"]]
    try:
        ordered = {nid: sorted(node["dependencies"]) for nid, node in sorted(nodes.items())}
        TopologicalSorter(ordered).prepare()
    except CycleError as error:
        diagnostics.append("The source prerequisite graph has a cycle: " + " -> ".join(error.args[1]) + ".")
    return diagnostics


def witness(old_roots, new_roots, paths):
    return min((path[name] for roots, path in zip((old_roots, new_roots), paths)
                for name in roots if name in path),
               key=lambda path: (len(path), path), default=())


def seal(result):
    return {**result, "sha256": fingerprint(result)}


def compare(before, after):
    """Find potential impacts. No source or mathematical judgment is inferred."""
    if after.get("dimensions") is not None:
        return compare_dimensions(before, after)
    result = {"schema_version": SCHEMA, "before": before["binding"] if before else None,
              "after": after["binding"], "status": "no_baseline",
              "acceptance": False, "diagnostics": [],
              "changed_project_files": [], "changed_imported_modules": [],
              "changed_declarations": {}, "nodes": [], "review_queue": [],
              "summary": {"before_nodes": 0, "after_nodes": len(after["nodes"]), "needs_review": 0,
                          "compiled_impact": 0, "lean_file_impact": 0, "added_nodes": 0, "removed_nodes": 0}}
    if before is None:
        return seal(result)

    old, new = before["nodes"], after["nodes"]
    ids = sorted(old.keys() | new.keys())
    diagnostics = []
    scope = set()
    files = differences(before["files"], after["files"])
    pin_changes = any(path.rsplit("/", 1)[-1] in PIN_FILES for path in files)
    represented_files = {entry["declaration"][-1] for snapshot in (before, after)
                         for entry in snapshot["declarations"].values()}
    if any(path.endswith(".lean") and path not in represented_files for path in files):
        scope.add("unmapped_lean_source_changed")
    if before["binding"]["input_sha256"] != after["binding"]["input_sha256"]:
        scope.add("frozen_source_changed")
    if pin_changes:
        scope.add("project_pins_changed")

    # Missing evidence widens review; it cannot produce an unchanged verdict.
    for side, snapshot in (("before", before), ("after", after)):
        diagnostics.extend(f"{side}: {message}" for message in snapshot["diagnostics"])
    acat, bcat = before["catalogue"], after["catalogue"]
    if acat is not None and bcat is not None:
        aext, bext = acat["imported"], bcat["imported"]
        if aext is None or bext is None:
            diagnostics.append("An edition lacks fingerprints for all imported Lean modules outside its catalogue.")
        else:
            result["changed_imported_modules"] = differences(aext, bext)
            if result["changed_imported_modules"]:
                scope.add("imported_modules_changed")
        for field in ("lean_toolchain", "definition_body_format", "type_expansion", "extractor_fingerprints"):
            if acat.get(field) != bcat.get(field):
                scope.add("lean_environment_changed")
        if acat["toolchain_fingerprints"] != bcat["toolchain_fingerprints"]:
            scope.add("lean_environment_changed")

    a, b = before["declarations"], after["declarations"]
    ag, bg = graph(a), graph(b)
    changed = {}
    if a and b:
        for name in sorted(a.keys() | b.keys()):
            if name not in a or name not in b:
                changed[name] = ["added" if name in b else "removed"]
            else:
                fields = differences(a[name], b[name])
                if fields:
                    changed[name] = fields
    changed_paths = [reverse_paths(g, set(changed)) for g in (ag, bg)]
    touched = set(files)
    file_seeds = {name for rows in (a, b) for name, entry in rows.items()
                  if entry["declaration"][-1] in touched}
    file_paths = [reverse_paths(g, file_seeds) for g in (ag, bg)]
    direct = {}
    lean_paths, lean_file_paths = {}, {}
    for nid in ids:
        reasons = direct[nid] = set()
        x, y = old.get(nid), new.get(nid)
        for field, reason in (("source", "source_binding_changed"),
                              ("mapping", "declaration_mapping_changed"),
                              ("dependencies", "source_prerequisites_changed"),
                              ("external_dependencies", "external_premises_changed")):
            if x and y and x[field] != y[field]:
                reasons.add(reason)
        if not x or not y:
            reasons.add("node_added" if y else "node_removed")
        old_roots = (x or {}).get("roots", set())
        new_roots = (y or {}).get("roots", set())
        if path := witness(old_roots, new_roots, changed_paths):
            lean_paths[nid] = list(path)
            reasons.add("lean_declaration_changed")
        if path := witness(old_roots, new_roots, file_paths):
            lean_file_paths[nid] = list(path)
            reasons.add("lean_source_file_changed")
    seeds = {nid for nid, reasons in direct.items() if reasons}
    source_paths = [reverse_paths(graph(nodes), seeds) for nodes in (old, new)]
    if diagnostics:
        scope.add("incomplete_comparison_evidence")
    impacted = result["nodes"]
    for nid in ids:
        reasons = direct[nid]
        path = witness({nid}, {nid}, source_paths)
        if len(path) > 1:
            reasons.add("source_dependent")
        math = (old.get(nid) or {}).get("math", False) or (new.get(nid) or {}).get("math", False)
        reasons.update(scope if math else ())
        impacted.append({"id": nid, "present_before": nid in old, "present_after": nid in new,
                         "needs_review": bool(reasons) and math, "reasons": sorted(reasons),
                         "lean_path": lean_paths.get(nid, []), "lean_file_path": lean_file_paths.get(nid, []),
                         "source_path": list(path) if len(path) > 1 else []})
    queue = [node["id"] for node in impacted if node["needs_review"]]
    result.update(status="conservative" if scope else "compared",
                  diagnostics=diagnostics, changed_project_files=files, changed_declarations=changed,
                  review_queue=queue, summary={
                      "before_nodes": len(old), "after_nodes": len(new), "needs_review": len(queue),
                      "compiled_impact": len(lean_paths), "lean_file_impact": len(lean_file_paths),
                      "added_nodes": len(new.keys() - old.keys()), "removed_nodes": len(old.keys() - new.keys()),
                  })
    return seal(result)


def assess_review(impact, review):
    """Normalize the independent review decisions against the exact program queue."""
    split = impact.get("schema_version") == SPLIT_SCHEMA
    expected = ({(nid, role) for role, queue in impact["review_queues"].items() for nid in queue}
                if split else {(nid, None) for nid in impact["review_queue"]})
    literature = {(row["kind"], row["id"]) for row in impact.get("literature_queue", [])}
    result = {"status": "pending" if expected or literature else "not_required",
              "decisions": {}, "diagnostics": [], "impact_sha256": impact["sha256"]}
    if not (expected or literature):
        return result
    section = review.get("change_impact_review") if review else None
    if not isinstance(section, dict) or section.get("impact_sha256") != impact["sha256"]:
        result["diagnostics"].append("Independent review of the exact change-impact calculation is missing.")
        return result
    entries = section.get("nodes", [])
    allowed = {"no_change_needed", "revision_verified", "needs_revision", "unresolved"}

    def valid(rows):
        return isinstance(rows, list) and all(
            isinstance(row, dict) and isinstance(row.get("id"), str)
            and isinstance(row.get("decision"), str) and row["decision"] in allowed
            and isinstance(row.get("reason"), str) and row["reason"].strip() for row in rows)

    if not valid(entries):
        result["diagnostics"].append("Each impact decision requires an ID, a supported decision and a reason.")
        return result
    if split and any(row.get("dimension") not in DIMENSIONS for row in entries):
        result["diagnostics"].append("Each revision decision must identify statement or proof.")
        return result
    by_id = {(row["id"], row.get("dimension") if split else None):
             {"decision": row["decision"], "reason": row["reason"]} for row in entries}
    if len(by_id) != len(entries) or set(by_id) != expected:
        result["diagnostics"].append("Impact decisions must cover every program-selected review item exactly once.")
        return result
    for (nid, dimension), decision in sorted(by_id.items()):
        if split:
            result["decisions"].setdefault(nid, {})[dimension] = decision
        else:
            result["decisions"][nid] = decision
    literature_entries = section.get("literature", [])
    if literature or literature_entries:
        if not valid(literature_entries) or any(row.get("kind") not in ("citation", "contribution")
                                                for row in literature_entries):
            result["diagnostics"].append("Each literature decision needs a kind, ID, decision and reason.")
            return result
        mapped = {(row["kind"], row["id"]): {"decision": row["decision"], "reason": row["reason"]}
                  for row in literature_entries}
        if len(mapped) != len(literature_entries) or set(mapped) != literature:
            result["diagnostics"].append("Review every changed citation use and contribution exactly once.")
            return result
        result["literature"] = {}
        for (kind, identifier), decision in sorted(mapped.items()):
            result["literature"].setdefault(kind, {})[identifier] = decision
    result["status"] = ("needs_work" if any(row["decision"] in {"needs_revision", "unresolved"}
                                           for row in [*entries, *literature_entries]) else "complete")
    return result


def dimension_graph(snapshot):
    """Version-local graph whose vertices distinguish types from proof bodies."""
    result = {}
    nodes, declarations = snapshot["nodes"], snapshot["declarations"]
    roles = (snapshot.get("dimensions") or {}).get("roles", {})

    def reference(name):
        return ("lean", name, "proof" if declarations.get(name, {}).get("is_proof") else "statement")

    for name, row in declarations.items():
        statement = ("lean", name, "statement")
        model_deps = row.get("proof_dependencies", ()) if row.get("is_proof") is False else ()
        result[statement] = {reference(dep) for dep in set(row.get("type_dependencies", ())) | set(model_deps)}
        result[("lean", name, "proof")] = (
            {statement} | {reference(dep) for dep in row.get("proof_dependencies", ())}
            | {("lean", dep, "statement") for dep in row.get("proof_types", ())})
    for nid, node in nodes.items():
        statement = ("source", nid, "statement")
        primary, _, owner, _ = node["mapping"]
        targets = primary | ({owner} if owner else set())
        edges = roles.get(nid, {})
        result[statement] = ({("lean", name, "statement") for name in targets}
                             | {("source", dep, "statement") for dep in edges.get("statement", ())})
        result[("source", nid, "proof")] = ({statement} | {("lean", name, "proof") for name in node["roots"]}
                                           | {("source", dep, "proof") for dep in edges.get("proof", ())})
    return result


def compare_dimensions(before, after):
    binding = after["binding"]
    queues = {role: [] for role in DIMENSIONS}
    result = {"schema_version": SPLIT_SCHEMA, "before": before["binding"] if before else None,
              "after": binding, "status": "no_baseline", "acceptance": False, "diagnostics": [],
              "changed_project_files": [], "changed_imported_modules": [],
              "changed_declarations": {}, "nodes": [], "review_queue": [], "review_queues": queues,
              "summary": {"before_nodes": 0, "after_nodes": len(after["nodes"]), "needs_review": 0,
                          "statement": 0, "proof": 0, "added_nodes": 0, "removed_nodes": 0,
                          "compiled_impact": 0, "lean_file_impact": 0}}
    if before is None:
        return seal(result)

    old, new = before["nodes"], after["nodes"]
    changed, diagnostics, scope = result["changed_declarations"], result["diagnostics"], set()
    a, b = before["declarations"], after["declarations"]
    x, y = before.get("dimensions") or {}, after["dimensions"]
    files = result["changed_project_files"] = differences(before["files"], after["files"])
    if any(path.rsplit("/", 1)[-1] in PIN_FILES for path in files):
        scope.add("project_pins_changed")
    represented = {row["declaration"][-1] for rows in (a, b) for row in rows.values()}
    if any(path.endswith(".lean") and path not in represented for path in files):
        scope.add("unmapped_lean_source_changed")
    if before["binding"]["input_sha256"] != binding["input_sha256"] and x.get("residual") != y.get("residual"):
        scope.add("frozen_source_changed")
    for label, edition, dimensions in (("before", before, x), ("after", after, y)):
        diagnostics.extend(f"{label}: {message}" for message in edition["diagnostics"])
        if not dimensions.get("ready") or not edition["catalogue"]:
            diagnostics.append(f"{label}: complete evidence for separate statement/proof comparison is unavailable.")
    acat, bcat = before["catalogue"], after["catalogue"]
    if acat and bcat:
        if acat["imported"] is None or bcat["imported"] is None:
            diagnostics.append("An edition lacks imported-module fingerprints.")
        else:
            result["changed_imported_modules"] = differences(acat["imported"], bcat["imported"])
            if result["changed_imported_modules"]:
                scope.add("imported_modules_changed")
        if differences({k: v for k, v in acat.items() if k != "imported"},
                       {k: v for k, v in bcat.items() if k != "imported"}):
            scope.add("lean_environment_changed")

    history = x.get("definition_numbers", {}) | y.get("historical_numbers", {})
    conflicts = definition_number_conflicts(history, y.get("definition_numbers", {}))
    if conflicts:
        result["definition_number_conflicts"] = conflicts
        diagnostics.extend(f"{nid}: a previously assigned body-text definition number was changed or reused."
                           for nid in conflicts)
    if diagnostics:
        scope.add("incomplete_comparison_evidence")

    seeds = defaultdict(set)
    detail = {}
    for name in sorted(a.keys() | b.keys()):
        left, right = a.get(name), b.get(name)
        if left is None or right is None:
            changed[name] = ["added" if left is None else "removed"]
            for role in DIMENSIONS:
                seeds[("lean", name, role)].add("lean_declaration_changed")
            continue
        keys = differences(left, right)
        if not keys:
            continue
        changed[name] = keys
        details = {field: {"before": left[field], "after": right[field]}
                   for field in ("type", "body") if field in keys}
        detail[("lean", name)] = details
        statement = {"type", "type_dependencies", "is_proof"}
        proof = {"body", "axioms", "proof_dependencies", "proof_types"}
        declaration = left["declaration"][:-1] != right["declaration"][:-1]
        if statement.intersection(keys) or declaration or ("body" in keys and (
                left.get("is_proof") is False or right.get("is_proof") is False)):
            seeds[("lean", name, "statement")].add("lean_declaration_changed")
        if proof.intersection(keys) or declaration:
            seeds[("lean", name, "proof")].add("lean_declaration_changed")

    ids = sorted(old.keys() | new.keys())
    for nid in ids:
        for role in DIMENSIONS:
            left = x.get("nodes", {}).get(nid, {}).get(role)
            right = y.get("nodes", {}).get(nid, {}).get(role)
            key = ("source", nid, role)
            if nid not in old or nid not in new:
                seeds[key].add("node_added" if nid not in old else "node_removed")
            elif left != right:
                seeds[key].add(f"{role}_evidence_changed")
                detail[key] = {"before": left, "after": right}
            if (old.get(nid) or new[nid]).get("mapping") != (new.get(nid) or old[nid]).get("mapping"):
                seeds[key].add("declaration_mapping_changed")

    candidates = [reverse_paths(dimension_graph(snapshot), set(seeds)) for snapshot in (before, after)]
    state_editions = ("baseline", "current")
    for nid in ids:
        related = [node for node in (old.get(nid), new.get(nid)) if node and node["math"]]
        if not related:
            continue
        dimensions = {}
        for role in DIMENSIONS:
            if role == "proof" and all(node.get("kind") == "definition" for node in related):
                continue
            key = ("source", nid, role)
            paths = []
            reasons = set(scope)
            for edition, calculated in zip(state_editions, candidates):
                path = calculated.get(key)
                if path:
                    trigger = path[-1]
                    reasons.update(seeds[trigger])
                    paths.append({"edition": edition, "path": [
                        {"kind": domain, "id": identifier, "dimension": dim}
                        for domain, identifier, dim in path],
                        "evidence": detail.get(trigger, detail.get(trigger[:2]))})
            if reasons:
                dimensions[role] = {"reasons": sorted(reasons), "paths": paths}
                queues[role].append(nid)
        reasons = sorted({reason for value in dimensions.values() for reason in value["reasons"]})
        result["nodes"].append({"id": nid, "present_before": nid in old, "present_after": nid in new,
                                "needs_review": bool(dimensions), "dimensions": dimensions, "reasons": reasons})
    result["review_queue"] = sorted(set(queues["statement"]) | set(queues["proof"]))
    result["status"] = "conservative" if scope else "compared"
    result["summary"].update(before_nodes=len(old), after_nodes=len(new), needs_review=len(result["review_queue"]),
                             statement=len(queues["statement"]), proof=len(queues["proof"]),
                             added_nodes=len(new.keys() - old.keys()), removed_nodes=len(old.keys() - new.keys()),
                             compiled_impact=sum("lean_declaration_changed" in r["reasons"] for r in result["nodes"]))
    return seal(result)
