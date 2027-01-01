from collections import Counter
from pathlib import Path
import re
import shutil
import sys

from ..core.contracts import ComponentInfo, Context, ContractError, Result, load_json, require, write_json
from ..core.files import freeze_tree, inside, tree_manifest, read_json_at
from ..core.obligations import (
    RISK_CHECK_KINDS, coincident_proof_passages, inference_plan, passage_review_rows, proof_passages,
)
from ..core.source import (
    derive_local_reference_targets, normalize_bibliographic_targets, normalize_nonlocal_reference_links,
    reference_coverage, span_binding, tex_references, verify_references,
)
from ..core.policy import (
    data, payload_path, unique, validate_inventory, validate_inventory_citation, validate_inventory_node,
    validate_inventory_premise, validate_inventory_reference,
)
from ..runtime.process import execute


class FrozenSource:
    info = ComponentInfo("source.frozen", "2", ("source.frozen",))

    def execute(self, task, context):
        original = context.run / "inputs/manuscript"
        freeze_tree(original, context.work / "view")
        pdfs = []
        # An embedded figure is not a separately designated mathematical edition.
        entry = context.config.get("entrypoint", "")
        selected_pdf = context.config.get("pdf") or (entry if entry.lower().endswith(".pdf") else None)
        source_mode = context.config.get("source_mode", "edition")
        if source_mode == "tex" and (context.config.get("execution","legacy") != "legacy"
                                     or context.config.get("review_request") or context.config.get("fresh_manuscript")):
            selected_pdf = None  # source.preview handles optional display independently.
        for path in ([inside(original, selected_pdf)] if selected_pdf else []):
            relative = path.relative_to(original).as_posix()
            destination = context.work / "pages" / relative
            destination.mkdir(parents=True)
            if source_mode == "tex" and not (shutil.which("pdftotext") and shutil.which("pdftoppm")):
                context.emit("preview_unavailable", {"source": relative, "reason": "Poppler not installed"})
                continue
            try:
                require(shutil.which("pdftotext") and shutil.which("pdftoppm"), "PDF intake needs Poppler: pdftotext and pdftoppm.")
                text = destination / "text.txt"
                execute(["pdftotext", "-layout", str(path), str(text)], context.work, destination / "text-execution",
                        timeout=context.config["command_timeout_seconds"], cancelled=context.cancelled)
                pages = text.read_text(errors="replace").split("\f")
                if pages and not pages[-1].strip():
                    pages.pop()
                for index, content in enumerate(pages if source_mode == "edition" else (), 1):
                    target = context.work / "view" / (relative + ".pages") / f"{index:04}.txt"
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content)
                # A layout extractor splits accents and superscripts into separate
                # rows. Keep the original extraction for reading and freeze a second
                # sequence of glyphs for independent, exact boundary comparisons.
                from ..core.pdf_print import freeze_print_order
                extra = destination / "print-order.txt"
                execute(["pdftotext", "-raw", str(path), str(extra)], context.work,
                        destination / "print-order-execution", timeout=context.config["command_timeout_seconds"],
                        cancelled=context.cancelled)
                order = (freeze_print_order(context.work / "view", relative, len(pages), extra.read_bytes())
                         if source_mode == "edition" else None)
                execute(["pdftoppm", "-scale-to", "1400", "-png", str(path), str(destination / "page")],
                        context.work, destination / "render-execution", timeout=context.config["command_timeout_seconds"],
                        cancelled=context.cancelled)
                images = sorted(destination.glob("page-*.png"))
                require(len(images) == len(pages) and images, "Rendered PDF pages and extracted page count differ.")
                pdfs.append({"source": relative, "pages": len(pages), "print_order": order,
                             "images": [p.relative_to(context.work).as_posix() for p in images]})
            except (OSError, ContractError) as error:
                if source_mode != "tex":
                    raise
                context.emit("preview_unavailable", {"source": relative, "reason": str(error)[:300]})
        candidates = []
        for path in sorted((context.work / "view").rglob("*.tex")):
            for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
                if re.search(r"\\begin\{(?:theorem|lemma|proposition|corollary|definition|claim|thm|lem|prop|defn)\}", line):
                    candidates.append({"id": path.relative_to(context.work / "view").as_posix() + ":" + str(number),
                                       "file": path.relative_to(context.work / "view").as_posix(), "line": number})
        baseline = None
        if (context.run / "inputs/lean-baseline").is_dir():
            freeze_tree(context.run / "inputs/lean-baseline", context.work / "baseline")
            baseline = "baseline"
        return Result({"view": "view", "baseline": baseline, "source_mode": source_mode,
                       "novelty_mode": context.config.get("novelty_mode", "formal"),
                       "pdfs": pdfs if source_mode == "edition" else [],
                       "reader_pdfs": pdfs if source_mode == "tex" else [], "candidates": candidates,
                       "cross_reference_candidates": tex_references(context.work / "view"),
                       "files": tree_manifest(original), "source_view": tree_manifest(context.work / "view")})


ORIGINAL_ORIGINS = frozenset({"numbered", "prose", "inline"})


def whole_paper_scope(config):
    return config["scope"] == "whole-paper" or (
        config["scope"] == "revision" and config["revision_scope"] == "whole-paper")


def apply_scope_assignment(inventory, config):
    """Apply the user's whole-paper scope to items already registered in the original."""
    if not whole_paper_scope(config):
        return []
    changes = []
    for node in inventory["nodes"]:
        if node["origin"] in ORIGINAL_ORIGINS and node["scope_role"] == "prerequisite":
            node["scope_role"] = "target"
            changes.append({"node": node["id"], "source": node["source"],
                            "previous": "prerequisite", "assigned": "target"})
    return changes


def inventory_pdf_anchors(inventory, inputs, *, update=False):
    from ..core.pdf_anchors import check_pdf_anchors

    intake = data(inputs, "intake")
    view = payload_path(inputs, "intake", intake["view"])
    return check_pdf_anchors(inventory, view, intake.get("pdfs", []), update=update)


def pdf_reading_queue(inventory, pdf):
    """Group missing start pointers by exact frozen passage for the author, never for clearance."""
    groups = {}
    for node in inventory["nodes"]:
        for part, field in (("statement", "pdf_location"), ("proof", "proof_pdf_location")):
            row = pdf["bindings"].get(node["id"], {}).get(part, {})
            if row.get("status") != "unresolved" or node.get(field):
                continue
            source = row.get("source")
            if not source:
                continue
            file = row.get("file")
            key = (file, source["file"], source["start_offset"], source["end_offset"])
            group = groups.setdefault(key, {"pdf": file, "file": source["file"],
                "lines": [source["start_line"], source["end_line"]],
                "offsets": [source["start_offset"], source["end_offset"]], "uses": []})
            hints = {name: edge["page"] for name, edge in row.get("anchors", {}).items()
                     if edge and edge.get("page")}
            group["uses"].append({"node":node["id"], "part":part, "page_hints":hints})
    return list(groups.values())


class InventoryChecks:
    info = ComponentInfo("inventory.validate", "15", ("inventory.validate",))

    def execute(self, task, context):
        inventory = data(context.inputs, "inventory")
        view = payload_path(context.inputs, "intake", data(context.inputs, "intake")["view"])
        nodes = validate_inventory(inventory, view)
        pdf = inventory_pdf_anchors(inventory, context.inputs)
        require(not pdf["corrections"], "A frozen inventory differs from the PDF pages verified by its exact source anchors.")
        resolved = unique(inventory["scope_resolution"], "request")
        require(resolved.keys() == set(context.config["targets"]), "Resolve each authorized target to exact source IDs.")
        require(set(context.config["required_nodes"]) <= nodes.keys(), "A frozen required target was omitted from the inventory.")
        require(set(context.config["proof_route_nodes"]) <= {nid for nid, node in nodes.items() if node["scope_role"] == "target"}, "A required original proof route is missing or outside the target scope.")
        for requested, row in resolved.items():
            require(requested not in nodes or requested in row["nodes"], "A known target ID was silently replaced.")
            require(all(nodes[nid]["scope_role"] == "target" for nid in row["nodes"]), "An authorized target cannot be downgraded to a prerequisite.")
        require(not whole_paper_scope(context.config)
                or all(node["scope_role"] == "target" for node in nodes.values() if node["origin"] in ORIGINAL_ORIGINS),
                "Whole-paper source items cannot be excluded from original-proof review.")
        excluded = inventory["excluded"]
        from ..core.tex_proofs import require_named_proofs
        require_named_proofs(inventory, view)
        crossrefs = verify_references(inventory, view, data(context.inputs, "intake")["cross_reference_candidates"])
        for candidate in data(context.inputs, "intake")["candidates"]:
            if context.config["scope"] == "scoped" or context.config["scope"] == "revision" and context.config["revision_scope"] == "scoped":
                break
            matching = [node["source"] for node in nodes.values()] + [row["source"] for row in excluded]
            require(any(span["file"] == candidate["file"] and span["start_line"] <= candidate["line"] <= span["end_line"]
                        for span in matching), f"Unaccounted TeX mathematical environment: {candidate['id']}")
        bindings = [{"node": nid, "binding": span_binding(node["source"], view),
                     "proof": span_binding(node["proof_source"], view) if node["proof_source"] else None}
                    for nid, node in nodes.items()]
        extra = {}
        if task is not None and task.id == "inventory_checks":
            from .source_arguments import publish
            from ..core.spine import statement_spine
            spine = statement_spine(inventory, context.config["required_nodes"] + context.config["proof_route_nodes"])
            extra["statement_spine"] = spine
            write_json(context.work / "statement-spine.json", spine)
            extra["inference_plan"] = inference_plan(inventory)
            extra["argument_index"] = publish(context.work, inventory, view)
        return Result({**extra, "ok": True, "nodes": len(nodes), "formal_candidates": len(data(context.inputs, "intake")["candidates"]),
                       "source_bindings": bindings,
                       "cross_references": crossrefs, "proof_passages": proof_passages(inventory, view),
                       "pdf_anchors": pdf["bindings"],
                       "premise_origin_bindings": premise_origin_bindings(inventory, crossrefs, view)})


def derive_clause_checks(inventory):
    """Turn each explicitly registered compound clause into its own obligation."""
    derived = []
    check_ids = {row["id"] for node in inventory["nodes"] for row in node["required_checks"]}
    for node in inventory["nodes"]:
        if len(node["clauses"]) < 2:
            continue
        for clause in node["clauses"]:
            if clause["check"] is not None:
                continue
            require("roles" not in clause, "Specify explicit local permissions for a classified clause.")
            name = f"clause:{node['id']}/{clause['id']}"
            require(name not in check_ids, "An automatically derived clause check collides with an existing check: " + name)
            check_ids.add(name)
            clause["check"] = name
            check = {"id": name, "kind": "statement_clause", "claim": clause["claim"], "source": clause["source"],
                     "step": None, "allowed_dependencies": list(node["statement_dependencies"])}
            node["required_checks"].append(check)
            derived.append({"node": node["id"], "clause": clause["id"], "check": check})
    return derived


def premise_origin_bindings(inventory, references, view):
    """Trace explicit premise uses back to the registered origin in the same edition."""
    nodes = unique(inventory["nodes"])
    by_owner = {}
    for ref in references:
        resolution = ref["resolution"]
        if resolution["resolved_node"] and resolution["role"] != "background" and ref.get("scope") != "local_proof":
            by_owner.setdefault(ref["node"], []).append(ref)
    results = []
    for premise in inventory["premises"]:
        if premise["kind"] not in {"definition", "earlier_result"} or len(premise["dependencies"]) != 1:
            continue
        target = premise["dependencies"][0]
        if target == premise["node"]:
            continue
        statement = nodes[target]["source"]
        location = span_binding(premise["source"], view)
        origin = span_binding(statement, view)
        if location["file"] == origin["file"] and origin["start_offset"] <= location["start_offset"] < origin["end_offset"]:
            continue  # The premise already points into its registered origin.
        choices = {
            ref["candidate"]["id"]: ref["candidate"] for ref in by_owner.get(premise["node"], [])
            if ref["resolution"]["resolved_node"] == target and ref["candidate"]["source"]["file"] == location["file"]
            and location["start_offset"] <= ref["candidate"]["start_offset"] < ref["candidate"]["end_offset"] <= location["end_offset"]
        }
        if len(choices) == 1:
            reference = next(iter(choices.values()))
            results.append({"premise": premise["id"], "node": premise["node"], "target": target,
                            "use_source": premise["source"], "origin_source": statement,
                            "reference": reference["id"], "reference_source": reference["source"]})
    return results


def derive_proof_edges(inventory):
    """Publish an explicit use of a registered definition or result in the proof graph once."""
    premises = unique(inventory["premises"])
    nodes = unique(inventory["nodes"])
    additions = []
    for nid, node in nodes.items():
        recorded = set(node["proof_dependencies"])
        for step in node["proof_steps"]:
            for pid in step["premises"]:
                premise = premises.get(pid)
                if not premise or premise["kind"] not in {"definition", "earlier_result"}:
                    continue
                for dependency in premise["dependencies"]:
                    if dependency == nid or dependency in recorded or dependency not in nodes:
                        continue
                    recorded.add(dependency)
                    node["proof_dependencies"].append(dependency)
                    additions.append({"node": nid, "dependency": dependency, "step": step["id"], "premise": pid,
                                      "premise_kind": premise["kind"], "premise_source": premise["source"],
                                      "consuming_source": step["source"]})
    return additions

# Shared by whole-paper, region and controller checks. Keys also appear in preflight diagnostics.
REGISTRY_CHANGES = {
    "derived_clause_checks": ("derived-clause-checks.json", "source_clause_checks_derived", "checks"),
    "derived_proof_edges": ("derived-proof-dependencies.json", "source_proof_edges", "derived"),
    "derived_local_references": ("derived-local-reference-targets.json", "source_local_references_bound", "references"),
    "normalized_nonlocal_references": ("normalized-nonlocal-reference-links.json", "source_nonlocal_reference_links_normalized", "references"),
    "normalized_bibliographic_targets": ("normalized-bibliographic-targets.json", "source_bibliographic_targets_normalized", "references"),
}


def derive_registry(candidate, view, references, *, changes=None, context=None):
    """Apply rules in order. Keep earlier diagnostics if a later rule rejects the candidate."""
    if changes is None:
        changes = {}

    def record(key, rows):
        changes[key] = rows
        if rows and context is not None:
            filename, event, count = REGISTRY_CHANGES[key]
            write_json(context.work / filename, rows)
            context.emit(event, {count: len(rows)})

    record("derived_clause_checks", derive_clause_checks(candidate))
    record("derived_proof_edges", derive_proof_edges(candidate))
    record("derived_local_references", derive_local_reference_targets(candidate, view, references))
    record("normalized_nonlocal_references", normalize_nonlocal_reference_links(candidate, view, references))
    record("normalized_bibliographic_targets", normalize_bibliographic_targets(candidate, view, references))
    return changes


def publish_inventory(result, context, view):
    """Controller-only publication. A retry must not project new edges automatically."""
    config = context.config
    references = data(context.inputs, "intake")["cross_reference_candidates"]
    if assignments := apply_scope_assignment(result.data, config):
        write_json(context.work / "whole-paper-scope-assignment.json", assignments)
        context.emit("whole_paper_scope_assigned", {"nodes": len(assignments)})
    derive_registry(result.data, view, references, context=context)
    if (config.get("fresh_manuscript") and config.get("scope") == "whole-paper"
            and not config.get("rework") and not result.origin and not result.reused_items):
        from .inventory_first_pass import derive_reference_edges
        if projected := derive_reference_edges(result.data, view, references):
            write_json(context.work / "derived-reference-edges.json", projected)
            context.emit("source_reference_edges_derived", {"references": len(projected)})
    publish_pdf_corrections(result.data, context)


def publish_pdf_corrections(candidate, context):
    pdf = inventory_pdf_anchors(candidate, context.inputs, update=True)
    if pdf["corrections"]:
        write_json(context.work / "pdf-location-corrections.json", pdf)
        context.emit("source_pdf_locations_corrected", {"locations": len(pdf["corrections"])})

def census_location_candidates(nodes, observations, *, statement_owner=None):
    """Navigate candidate source enclosures without identifying mathematical items."""
    result = {}
    for observation in observations:
        span = observation["source"]
        nearby = []
        for node in nodes:
            include_proof = statement_owner is None or node["id"] == statement_owner
            sections = [{"role": "statement", "span": node["source"]}]
            sections.extend(part for part in node["sources"] if include_proof or part["role"] != "proof")
            if include_proof and node["proof_source"]:
                sections.append({"role": "proof", "span": node["proof_source"]})
            overlaps = [part for part in sections if part["span"]["file"] == span["file"]
                        and part["span"]["start_line"] <= span["start_line"] <= span["end_line"] <= part["span"]["end_line"]]
            if overlaps:
                nearby.append({"node": node["id"], "enclosing_roles": sorted({part["role"] for part in overlaps}),
                               "exact_excerpt": any(part["span"]["excerpt"] == span["excerpt"]
                                                    and part["span"]["start_line"] == span["start_line"] for part in overlaps)})
        if nearby:
            result[observation["id"]] = sorted(nearby, key=lambda row: (not row["exact_excerpt"], row["node"]))
    return result


def census_preview(inventory, census, *, view=None):
    """Show possible coverage issues at exactly linked source passages."""
    nodes = inventory["nodes"]
    hints = []
    matched = {}
    for observed in census["nodes"]:
        span = observed["source"]
        labels = set(re.findall(r"\\label\s*\{([^{}]+)\}", span["excerpt"]))
        candidates = [node for node in nodes if node["source"]["file"] == span["file"]
                      and (node["source"]["excerpt"] == span["excerpt"] and node["source"]["start_line"] == span["start_line"]
                           or node["tex_label"] and node["tex_label"] in labels)]
        if len(candidates) != 1:
            continue
        matched[observed["id"]] = candidates[0]
    for observed in census["nodes"]:
        node = matched.get(observed["id"])
        if node is None:
            continue
        span = observed["source"]
        registered = {row["check"] for row in node["clauses"] if row["check"]}
        registered.update(row["id"] for row in node["required_checks"] if row["kind"] == "statement_clause")
        if len(observed["clauses"]) > 1 and len(registered) < len(observed["clauses"]):
            hints.append({"item": observed["id"], "candidate": node["id"], "source": span,
                          "independent_components": observed["clauses"], "registered_clause_checks": sorted(registered)})
        present = Counter(row["kind"] for row in node["risks"])
        known_check_kinds = {row["kind"] for row in node["required_checks"]}
        extra = [row for row in observed["risks"] if row["kind"] not in present
                 and RISK_CHECK_KINDS.get(row["kind"]) not in known_check_kinds]
        if extra:
            hints.append({"item": observed["id"], "candidate": node["id"], "source": span,
                          "independent_risks": extra,
                          "registered_risks_by_kind": dict(present)})
        edges = []
        for edge in observed.get("dependencies", []):
            target = matched.get(edge["target"])
            if target and target["id"] != node["id"] and target["id"] not in node[edge["role"] + "_dependencies"]:
                edges.append({**edge, "inventory_target": target["id"]})
        if edges:
            hints.append({"item": observed["id"], "candidate": node["id"], "source": span,
                          "independent_dependency_differences": edges})
    unmatched = [row for row in census["nodes"] if row["id"] not in matched]
    enclosures = census_location_candidates(nodes, unmatched)
    unresolved = [{"observation": row["id"], "claim": row.get("claim", row["source"]["excerpt"]),
                   "kind": row["kind"], "source": row["source"],
                   "possible_registrations": enclosures.get(row["id"], [])} for row in unmatched]
    prompts = {}
    if view is not None:
        from .source_coverage import coverage_questions, passage_index
        from .author_sites import compare
        interval = passage_index(view)
        prompts["passage_questions"] = coverage_questions(inventory, census, view, interval=interval)
        prompts["author_sites"] = compare(inventory, census, view, matched, interval=interval)
    return {**prompts, "exact_location_matches": len(matched), "observed_items": len(census["nodes"]), "compare": hints,
            "unmatched_source_locations": unresolved,
            "purpose": "Source-location pointers for the author to examine. The later graph review judges coverage and correspondence."}


def proof_context_preview(inventory):
    """Distinguish admitted dependencies from premises the author actually registered."""
    premises = unique(inventory["premises"])
    hints = []
    for node in inventory["nodes"]:
        for step in node["proof_steps"]:
            goals = [goal for goal in node["required_checks"] if goal["kind"] == "proof_step" and goal["step"] == step["id"]]
            permitted = {dep for goal in goals for dep in goal["allowed_dependencies"]}
            consumed = [premises[name] for name in step["premises"]]
            linked = {dep for premise in consumed for dep in premise["dependencies"]}
            detail = {"node": node["id"], "step": step["id"], "source": step["source"]}
            if missing := permitted - linked:
                hints.append({**detail, "allowed_without_explicit_premise": sorted(missing)})
            circular = [premise["id"] for premise in consumed if premise.get("kind") == "earlier_result"
                        and premise["node"] == node["id"] and premise["step"] == step["id"]]
            if circular:
                hints.append({**detail, "recorded_earlier_results_from_this_step": circular})
    return {"compare": hints, "purpose": "A permission is not an assertion of use. Add a source premise only where the written inference actually consumes it."}


def inventory_problems(candidate, view):
    """Diagnose each independent item using the same checks as publication."""
    groups = {key: candidate[key] for key in ("nodes", "sections", "premises")}
    groups["local obligations"] = [check for node in candidate["nodes"] for check in node["required_checks"]]
    problems = [{"collection": group, "id": record, "error": "Duplicate ID"}
                for group, rows in groups.items() for record, count in Counter(row["id"] for row in rows).items() if count > 1]
    if problems:
        return problems
    nodes, sections, premises = (unique(groups[key]) for key in ("nodes", "sections", "premises"))
    for node in nodes.values():
        try:
            validate_inventory_node(node, nodes, premises, sections, view)
        except (ContractError, FileNotFoundError) as error:
            problems.append({"node": node["id"], "source": node["source"], "error": str(error)})
    externals, uses = unique(candidate["external_results"]), unique(candidate["citation_uses"])
    for field, validator, args in (
        ("premises", validate_inventory_premise, (nodes, view)),
        ("references", validate_inventory_reference, (nodes, uses, view)),
        ("citation_uses", validate_inventory_citation, (nodes, externals, view)),
    ):
        for row in candidate[field]:
            try:
                validator(row, *args)
            except (ContractError, FileNotFoundError) as error:
                problems.append({"collection": field, "node": row["node"], "source": row["source"], "error": str(error)})
    return problems


def preflight_candidate(run, attempt, filename):
    """Give an active author exact structural feedback before publication."""
    from ..core import census, source_locators, source_transport
    from ..core.schemas import SCHEMAS, SOURCE_CENSUS, validate
    from ..core.store import Store

    work = inside(run / "work", attempt)
    attempt_context = load_json(work / "controller-context.json")
    author = attempt_context["task"]
    role = author["role"]
    require(role in {"inventory", "independent_inventory"}, "This preview checks a source-inventory candidate.")
    inputs = Store(run).completed(only={"intake", "independent_inventory"} if role == "inventory" else {"intake"})
    source = data(inputs, "intake")
    view = payload_path(inputs, "intake", source["view"])
    request = load_json(run / "request.json")
    files = [row["source"] for row in load_json(work / "source-index.json")["files"]]
    require(set(files) <= source["source_view"].keys(), "The candidate source index points outside the frozen edition.")
    references = source["cross_reference_candidates"] if role == "inventory" else ()
    transport = source_transport.schema(SOURCE_CENSUS if role == "independent_inventory" else SCHEMAS[role],
                                        targets=request["targets"], compact_references=bool(references))
    pointers = source_transport.SourcePointers(view, files, references)
    from .source_arguments import FILE as argument_file
    require(inside(work,filename) != (work/argument_file).resolve(), "Keep the generated index separate from the draft.")
    submitted = read_json_at(work, filename)
    rework = (attempt_context.get("context") or {}).get("rework")
    base = None
    draft_path = work / "inventory-assembly-recovery.json"
    if role == "inventory" and not rework and draft_path.is_file() and (
            draft_hash := read_json_at(work, draft_path.name).get("draft_sha256")):
        from . import inventory_delta

        base = inventory_delta.assembly_basis(work,draft_hash)
        contract = inventory_delta.schema(transport,base["sha256"])
        candidate = inventory_delta.decode(submitted,contract,base,pointers,request["targets"])
    elif role == "inventory" and ("base_sha256" in submitted or rework):
        from . import inventory_delta, registry_edits

        config = {**request, "rework": rework or []}
        context = Context(run, work, attempt, config, inputs, lambda: False, lambda *_: None)
        base = registry_edits.rework_basis(author["id"], context)
        require(base or "base_sha256" not in submitted, "An inventory edit needs a committed run-local base.")
        contract = inventory_delta.schema(transport, base["sha256"]) if base else transport
        candidate = inventory_delta.decode(submitted, contract, base, pointers, request["targets"])
    else:
        candidate = source_transport.decode(submitted, transport, pointers, request["targets"])
    validate(candidate, SCHEMAS[role])
    spec = load_json(work/"request.json") if (work/"request.json").is_file() else {}
    if role == "inventory":
        from ..core.dependency_roles import preflight_roles
        if problems := preflight_roles(candidate,spec):
            return problems
    corrections = source_locators.normalize(candidate, view)
    changes = {key: [] for key in REGISTRY_CHANGES}
    scope_assignments, projected = [], []
    supplement = None
    if role == "independent_inventory":
        from .census_recheck import allowed_lines, prior_record, validate_supplement

        census.validate(candidate, view, source, request)
        rework = (attempt_context.get("context") or {}).get("rework", [])
        ctx = Context(run, work, attempt, {**request, "rework": rework}, inputs, lambda: False, lambda *_: None)
        # Read the controller's source-only assignment and verified prior record,
        # never a candidate's copy of the old census or its allowed ranges.
        if prior := prior_record(ctx):
            scope, record = prior
            supplement = {"allowed_lines": allowed_lines(scope),
                          "reference_targets":scope.get("reference_targets",[]),
                          "base_observations": len(record["result"]["data"]["nodes"])}
            try:
                supplement["added"] = validate_supplement(candidate, scope, record["result"])
            except ContractError as error:
                return {"ok": False, "error": str(error), "supplement": supplement, "publication": False}
    else:
        references = source["cross_reference_candidates"]
        gaps = []
        try:
            scope_assignments = apply_scope_assignment(candidate, request)
            derive_registry(candidate, view, references, changes=changes)
            if (request.get("fresh_manuscript") and request.get("scope") == "whole-paper"
                    and not attempt_context.get("context", {}).get("rework") and "base_sha256" not in submitted):
                from .inventory_first_pass import derive_reference_edges
                projected = derive_reference_edges(candidate, view, references)
            gaps = reference_coverage(candidate, view, references)
            require(not gaps, "Resolve each original reference occurrence.")
            pdf = inventory_pdf_anchors(candidate, inputs, update=True)
            inputs["inventory"] = {"result": {"data": candidate}}
            checked = InventoryChecks().execute(None, Context(run, work, attempt, request, inputs, lambda: False, lambda *_: None))
        except (ContractError, FileNotFoundError) as error:
            from .inventory_assembly import cycle_witnesses
            from .inventory_first_pass import failed_draft_notes
            from ..core.tex_proofs import named_proof_gaps
            reference_problems = []
            try:
                verify_references(candidate, view, references, problems=reference_problems)
            except (ContractError, FileNotFoundError) as reference_error:
                reference_problems.append({"error": str(reference_error)})
            unique_nodes = len({n["id"] for n in candidate["nodes"]}) == len(candidate["nodes"])
            fragments = named_proof_gaps(candidate, view)
            return {"ok": False, "error": str(error), "inventory_problems": inventory_problems(candidate, view),
                    "dependency_cycles": list(cycle_witnesses(candidate)) if unique_nodes else [],
                    "incomplete_named_proofs": fragments,
                    **failed_draft_notes(candidate, view, references, fragments),
                    **{key: rows for key, rows in changes.items() if key != "derived_proof_edges"},
                    "derived_reference_edges": projected,
                    "scope_assignments": scope_assignments,
                    "reference_gaps": gaps, "reference_problems": reference_problems, "publication": False}
    result = {"ok": True, "candidate_nodes": len(candidate["nodes"]), "normalized_locators": len(corrections),
              **{key: rows for key, rows in changes.items() if rows or key.startswith("derived_")}, "publication": False}
    if projected:
        result["derived_reference_edges"] = projected
    if scope_assignments:
        result["scope_assignments"] = scope_assignments
    if "independent_inventory" in inputs:
        result["independent_census_preview"] = census_preview(candidate, data(inputs, "independent_inventory"),
                                                              view=view if role == "inventory" else None)
    if role == "inventory":
        from .inventory_first_pass import preflight_notes
        from .source_arguments import publish
        result["argument_index"] = publish(work, candidate, view)
        if rework:
            from .inventory_delta import previous_inventory
            from .object_flow import repeated_questions
            from .source_arguments import FILE, Sources
            if previous := previous_inventory(run, inputs["intake"]):
                from .argument_state import publish_changes
                result["argument_index"]["argument_changes"] = publish_changes(work,previous["data"],candidate)
                index = load_json(work/FILE)["object_uses"]
                result["argument_index"]["object_delta"] = repeated_questions(
                    previous["data"], candidate, index, Sources(view).lines)
        result["first_pass"] = preflight_notes(candidate, view)
        from .source_questions import incomplete_ranges
        if unresolved := incomplete_ranges(candidate, pdf["bindings"]):
            result["incomplete_pdf_ranges"] = unresolved
        result["proof_context_preview"] = proof_context_preview(candidate)
        result["coincident_proof_passages"] = coincident_proof_passages(candidate)
        result["shared_proof_passages"] = list(passage_review_rows(checked.data).values())
        result["pdf_location_corrections"] = pdf["corrections"]
        if queue := pdf_reading_queue(candidate, pdf):
            result["pdf_reading_queue"] = queue
        if spec.get("changed_inference_review"):
            from .step_disposition import inspect
            previous_data = base["data"] if rework and base and not base.get("assembly_draft") else {"nodes":[]}
            result.update(inspect(work, previous_data, candidate))
    elif supplement is not None:
        result["supplement"] = supplement
    elif role == "independent_inventory" and request.get("scope") == "whole-paper":
        from .inventory_first_pass import census_notes
        result["source_only_hints"] = census_notes(candidate, view, files)
    return result
