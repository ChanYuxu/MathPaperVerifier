"""Source-facing layout advice while a Lean author is still editing."""
from collections import defaultdict, deque
from pathlib import PurePosixPath

from ..core.contracts import digest, load_json, write_json, index_by_id
from ..core.files import inside, tree_manifest
from ..core.spine import layout_rows


def source_files(node, layout):
    statement = layout[node["section"]]
    if node["kind"] == "definition" and not node.get("proof_source"):
        return statement, None
    return statement, layout[node.get("proof_section") or node["section"]]


def section_routes(inventory, layout, project):
    """Show import traps before declarations or final mappings exist.

    Source roles project to possible file needs. These are not imports
    required by Lean. A proof in the introduction may cite a later proof
    even when the referenced *statement* is also in the introduction.
    """
    from .lean import source_display_tool
    files = {n["id"]: source_files(n, layout) for n in layout_rows(inventory)}
    source, imports, evidence = defaultdict(set), defaultdict(set), defaultdict(list)

    def link(here, there, node, role, dep):
        if here and there and here != there:
            source[here].add(there)
            evidence[here, there].append([node,role,dep])

    for n in inventory["nodes"]:
        nid = n["id"]
        statement, proof = files[nid]
        link(proof,statement,nid,"own_statement",nid)
        for dep in n.get("statement_dependencies", []):
            link(statement,files[dep][0],nid,"statement",dep)
        for dep in n.get("proof_dependencies", []):
            target, established = files[dep]
            link(proof,established or target,nid,"proof",dep)
    if not evidence:
        return []
    reader = source_display_tool()
    pending, seen = list(set(layout.values())), set()
    while pending:
        file = pending.pop()
        if file in seen:
            continue
        seen.add(file)
        path = inside(project,file,exists=False)
        if path.is_file():
            for mod in reader.lean_imports(path.read_text(encoding="utf-8")):
                other = mod.replace(".","/") + ".lean"
                if inside(project,other,exists=False).is_file():
                    imports[file].add(other)
                    pending.append(other)

    def path_back(edges,start,end):
        queue, visited = deque([[start]]), {start}
        while queue:
            path = queue.popleft()
            for neighbor in sorted(edges.get(path[-1],set()) - visited):
                if neighbor == end:
                    return [*path,end]
                visited.add(neighbor)
                queue.append([*path,neighbor])
        return []

    concerns = []
    for (here,there),rows in sorted(evidence.items()):
        if path_back(imports,here,there):
            continue
        via_source = path_back(source,there,here)
        via_imports = path_back(imports,there,here)
        if via_source or via_imports:
            concerns.append({"consumer":here,"provider":there,"uses":rows,
                             "source_return_path":via_source,"lean_return_path":via_imports})
    return sorted(concerns,key=lambda row: (not bool(row["lean_return_path"]),-len(row["uses"])))


def placement_issues(node, layout, mapping):
    statement, proof = source_files(node, layout)

    def belongs(file, section):
        return section and (file == section or file.startswith(section[:-5] + "/"))

    issues = []
    for part, field, expected, other in (("statement", "file", statement, proof), ("proof", "proof_file", proof, statement)):
        file = mapping.get(field)
        if file is None or file == expected:
            continue
        if not isinstance(file, str) or not file.endswith(".lean") or PurePosixPath(file).is_absolute() or any(
                bit in {"", ".", ".."} for bit in file.split("/")) or "\\" in file:
            kind = "invalid_relative_lean_path"
        elif expected is None:
            kind = "no_source_proof_assignment"
        elif belongs(file, expected):
            kind = "same_section_helper"
        elif belongs(file, other):
            kind = "other_part_section"
        elif file.startswith(("PaperOrder/Support/", "Support/")):
            kind = "support_as_primary_mapping"
        elif any(belongs(file, owner) for owner in layout.values()):
            kind = "other_section"
        else:
            kind = "outside_assigned_file"
        issues.append({"part": part, "file": file, "expected_file": expected, "reason": kind})
    return {"node": node["id"], "statement_file": statement, "proof_file": proof, "issues": issues}


def relocation_plan(project, mappings, inventory, layout):
    """Group misplaced declarations by actual import path. No Lean edits or approvals."""
    from functools import lru_cache
    from .author_index import catalogue
    from .draft_recovery import local_sources

    names = catalogue(project)
    nodes = index_by_id(layout_rows(inventory))

    @lru_cache(maxsize=None)
    def imports(file):
        if not inside(project, file, exists=False).is_file():
            return set()
        return set(local_sources(project, [file]))

    groups, unresolved = {}, []
    for row in mappings:
        if not isinstance(row, dict) or not isinstance(row.get("node"), str) or row["node"] not in nodes:
            continue
        statement, proof = source_files(nodes[row["node"]], layout)
        for part, target in (("statement", statement), ("proof", proof)):
            name = row.get(part)
            if not target or not isinstance(name, str) or not name:
                continue
            matches = names.get(name, [])
            item = {"node": row["node"], "part": part, "name": name, "expected_file": target}
            if len(matches) != 1:
                unresolved.append({**item, "reason": "missing_or_ambiguous_declaration"})
                continue
            match = matches[0]
            file = match["file"]
            if file == target:
                continue
            pair = file, target
            if pair not in groups:
                cycle = target in imports(file)
                available = file in imports(target)
                groups[pair] = {"current_file": file, "expected_file": target, "items": [],
                                "import_would_cycle": cycle, "already_imported": available,
                                "possible_import": None if cycle or available else "import " + file[:-5].replace("/", ".")}
            groups[pair]["items"].append({**item, "start_line": match["start_line"], "end_line": match["end_line"]})
    return {"advisory_only": True, "publication": False, "unresolved": unresolved,
            "guide": "Plan each file pair once. Move or refactor the actual source-facing statement and proof. "
                     "An import alone does not relocate either declaration or verify the proof route.",
            "groups": list(groups.values())}


def marker_placement(work, inventory, layout, view=None):
    """Give the continuous writer placement feedback before any JSON submission."""
    from . import author_capture, author_index
    project = inside(work,"project")
    if view is None:
        view = author_capture.capture(work,inventory)
    if view["inventory_sha256"] != digest(inventory):
        return None
    mappings = []
    for nid,choice in view["index"]["nodes"].items():
        statement,proof,_ = author_index._selection(choice)
        mappings.append(dict(node=nid,statement=statement,proof=proof))
    ambiguous = [r for r in view["unresolved"] if r["kind"]=="marker" and r.get("candidates")
                 and r.get("id","").startswith(("node ","proof "))]
    if not mappings and not ambiguous:
        return None
    report = relocation_plan(project,mappings,inventory,layout)
    if (not report["groups"] and not report["unresolved"] and not ambiguous
            or view["project_sha256"] != digest(tree_manifest(project))):
        return None
    report.update(project_sha256=view["project_sha256"], inventory_sha256=view["inventory_sha256"],
                  ambiguous=ambiguous)
    report["guide"] += (" Check shared lines against the manuscript and use explicit node IDs where necessary. "
                        "A helper with a similar filename is not the planned section. On a return path, "
                        "isolate reusable prerequisites in Support and keep the substantive argument in place.")
    return report


def working_layout_feedback(work, inventory, layout, citation, authority, probe=None):
    """Compare exact node IDs and reported paths; never change Lean or candidate records."""
    nodes = index_by_id(layout_rows(inventory))
    output = {"authority": authority, "inventory": citation, "advisory_only": True, "publication": False}
    if (work / "project").is_dir():
        try:
            risks = section_routes(inventory,layout,inside(work,"project"))
            if risks:
                output["section_import_risks"] = {"pairs":len(risks),"first":risks[:3],
                    "guide":"Each use lists consumer, role and input. Inspect the return paths before importing. "
                            "Separate shared prerequisites into Support. Keep the exact original argument, "
                            "source-facing statement and proof in their assigned files. No graph edge has changed."}
        except (OSError, KeyError, ValueError) as error:
            output["section_import_incomplete"] = str(error)[:120]
    if probe is not None:
        nid = probe["node"]
        output["requested_node"] = (placement_issues(nodes[nid], layout, probe) if nid in nodes
                                    else {"node": nid, "reason": "unknown_node_in_this_inventory"})
    try:
        packet_path = inside(work, "working-statements.json", exists=False)
        if not packet_path.is_file():
            if (work/"project").is_dir() and inventory.get("sections"):
                try:
                    if notice := marker_placement(work,inventory,layout):
                        output["marker_placement"] = notice
                except (OSError, KeyError, ValueError, TypeError) as error:
                    output["marker_placement_unavailable"] = str(error)[:160]
            return {**output, "mapping_status": "awaiting_first_mapping"}
        packet = load_json(packet_path)
        if not isinstance(packet, dict) or packet.get("inventory_sha256") != citation["manifest_sha256"]:
            return {**output, "mapping_status": "different_or_missing_inventory"}
        candidate = packet.get("candidate")
        from . import author_index
        if isinstance(candidate, dict) and candidate.get("schema") == author_index.FORMAT:
            candidate, receipt = author_index.expand(candidate, work, inventory)
            output["index"] = receipt
        mappings = candidate.get("mappings") if isinstance(candidate, dict) else None
        if not isinstance(mappings, list):
            return {**output, "mapping_status": "awaiting_mappings"}
    except (OSError, ValueError) as error:
        return {**output, "mapping_status": "unreadable_working_packet", "reason": str(error)}
    issues = []
    for index, mapping in enumerate(mappings):
        nid = mapping.get("node") if isinstance(mapping, dict) else None
        if not isinstance(nid, str) or nid not in nodes:
            issues.append({"row": index, "node": nid, "reason": "unknown_node_in_this_inventory"})
            continue
        if not mapping.get("file") and not mapping.get("proof_file"):
            issues.append({"row": index, "node": nid, "reason": "awaiting_reported_file"})
            continue
        row = placement_issues(nodes[nid], layout, mapping)
        if row["issues"]:
            issues.append(row)
    path = work / "working-layout-feedback.json"
    extra = {}
    if (work / "project").is_dir() and any(isinstance(row, dict) and row.get("statement") for row in mappings):
        try:
            plan = relocation_plan(inside(work, "project"), mappings, inventory, layout)
            extra = {"relocation_plan": plan}
            output["file_pairs"] = len(plan["groups"])
            output["unresolved_declarations"] = len(plan["unresolved"])
        except (OSError, ValueError) as error:
            output["relocation_unavailable"] = str(error)
    if "index" in output:
        from ..core.author_transfer import delivery_gaps
        from .preflight import universe_advice
        gaps = delivery_gaps(inventory, candidate)
        extra["delivery_gaps"] = gaps
        output["binding_gaps"] = gaps["counts"]
        extra["source_scope_advisories"] = universe_advice(inside(work,"project"), candidate)
        output["fixed_type_binders"] = len(extra["source_scope_advisories"].get("fixed_type_binders", []))
    write_json(path, {"authority": authority, "inventory": citation, "advisory_only": True,
                      "basis": "lexical_declarations" if "index" in output else "author_reported_paths",
                      "mappings_sha256": digest(mappings), "issues": issues, **extra})
    return {**output, "mapping_status": "compared", "mappings": len(mappings), "rows_needing_attention": len(issues),
            "details": str(path)}
