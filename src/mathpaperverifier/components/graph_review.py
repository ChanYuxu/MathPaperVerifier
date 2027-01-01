"""Distribute an independent graph review while freezing only the complete verdict."""
from collections import Counter
from dataclasses import replace
import json
from math import ceil
import re

from ..core.traversal import reachable, source_parents
from ..core.contracts import ContractError, Result, digest, load_json, require, write_json, index_by_id, manifest_hashes
from ..core.files import inside, verify_tree, file_sha256, read_json_at
from ..core.obligations import PASSAGE_REVIEW, passage_review_rows
from ..core.pdf_anchors import requested_ranges, verified_request
from ..core.policy import (
    census_units, data, graph_match_binding, payload_path, review_requirements, unknown_graph_owners,
    validate_candidate, validate_graph_matches,
)
from ..core.source import passage_identity, span_binding
from ..core.review_reuse import sessions as reviewer_sessions
from ..core.store import Store
from .final_review import merge_results, run_workers
from .graph_evidence import ReviewEvidence, overlaps, proof_steps_at, reference_step_checks
from .graph_locality import (
    comparison_hints, proof_locations, repaired_objection, review_load, separate_goal, source_review_scopes,
)
from .graph_brief import assigned_owners, changed_fields, prerequisite_changes, write_review_brief


def reading_positions(inputs, all_rows, *, paced):
    """Source navigation only. Same-line placement is never a coverage match."""
    independent = data(inputs, "independent_inventory")
    inventory = data(inputs, "inventory")

    def position(span):
        return span["file"], span["start_line"]

    nodes = {node["id"]: position(node["source"]) for node in inventory["nodes"]}
    observations = {node["id"]: position(node["source"]) for node in independent["nodes"]}
    if paced:
        nodes.update(proof_locations(inventory["nodes"]))
        observations.update(proof_locations(independent["nodes"]))
    locations = {(node, aspect): place for node, place in nodes.items() for aspect in ("inventory", "dependencies")}
    locations.update({("census:" + item, "coverage"): observations[unit["node"]]
                      for item, unit in census_units(independent).items()})
    for node in independent["nodes"]:
        for step in node["proof_steps"]:
            locations[("census:" + node["id"] + "/step:" + step["id"], "coverage")] = position(step["source"])
    checked = data(inputs, "inventory_checks")
    locations.update({(row["node"] + "/" + row["candidate"]["id"], "dependency_role"): position(row["candidate"]["source"])
                      for row in checked["cross_references"]})
    locations.update({(item, PASSAGE_REVIEW): position(row["source"]) for item, row in passage_review_rows(checked).items()})
    locations.update({("census-section:" + row["id"], "coverage"): position(row["source"])
                      for row in independent["sections"]})
    locations.update({("census-reference:" + str(i), "dependency_role"): position(row["source"])
                      for i, row in enumerate(independent.get("references", []), 1)})
    require(all_rows - locations.keys() == {("task_scope", "coverage")}, "Graph checks have unassigned source positions.")
    return locations, inventory


def assigned_scopes(inputs, width, remaining_rows=None, *, paced=False, config=None):
    all_rows = review_requirements("graph_review", inputs)
    expected = all_rows if remaining_rows is None else set(remaining_rows)
    require(expected and expected <= all_rows, "The source review workload is empty or has unknown checks.")
    locations, inventory = reading_positions(inputs, all_rows, paced=paced)
    # Keep compound clauses together. In large paced jobs all consumers
    # of a physical reference form their own same-line reading group.
    clusters = {}
    for item in sorted(expected):
        clusters.setdefault(locations.get(item, ("", 0)), set()).add(item)
    rows_per_scope = 60 if remaining_rows is None else 40
    if width > 8:
        rows_per_scope //= 2
    limit = min(width, ceil(len(expected) / rows_per_scope), len(clusters))
    if remaining_rows is not None:
        # Small revisions can still span independent paper sections. Split
        # substantial scopes without paying for one session per observation.
        sections = {node["section"] for node in inventory["nodes"] if node.get("section") and
                    any((node["id"], facet) in expected for facet in ("inventory", "dependencies"))}
        limit = max(limit, min(width, len(clusters), len(sections), len(expected) // 12))
    if paced:
        if remaining_rows is not None and (config or {}).get("execution") != "external":
            # A single section can contain many independent proof passages.
            limit = max(limit, min(width, len(clusters), len(expected) // 16))
        def reader_only(rows):
            return reference_reading(rows) or findings_only(config, rows)
        groups = source_review_scopes(clusters, inventory, limit, revision=remaining_rows is not None,
                                      reader_only=reader_only if config else None)
    else:
        groups, current, remaining = [], set(), len(expected)
        for index, location in enumerate(sorted(clusters)):
            current.update(clusters[location])
            left = limit - len(groups)
            if left > 1 and (left * len(current) >= remaining or len(clusters) - index == left):
                groups.append(current)
                remaining -= len(current)
                current = set()
        if current:
            groups.append(current)
    require(len(groups) <= width and set().union(*groups) == expected and sum(map(len, groups)) == len(expected),
            "Parallel graph scopes are not an exact partition.")
    return {"source-" + str(index): items for index, items in enumerate(groups, 1)}


def finding_identity(finding, view):
    payload = {key: value for key, value in finding.items() if key != "id"}
    if view is not None and finding.get("source"):
        try:
            binding = span_binding(finding["source"], view)
        except (ContractError, FileNotFoundError):
            return digest(payload)
        source = {key: binding[key] for key in ("file", "source_sha256", "start_offset", "end_offset")}
        if ranges := requested_ranges(finding):
            return digest({"node": finding["node"], "source": source, "pdf_ranges": ranges})
        payload["source"] = source
    return digest(payload)


def finding_records(scoped_results, view=None):
    findings, origins, cases = [], {}, {}
    for name, result in scoped_results:
        for finding in result.data.get("findings", []):
            identity = finding_identity(finding, view)
            report = {"scope": name, "session": result.session_id, "id": finding["id"], "sha256": digest(finding)}
            if identity in cases:
                origin, first = cases[identity]
                origin.setdefault("reports", [first]).append(report)
                continue
            key = finding["id"]
            locator = view is not None and requested_ranges(finding)
            if locator:
                key = "pdf-" + identity[:24]
            while key in origins:
                key = name + "/" + key
            registered = {**finding, "id": key}
            findings.append(registered)
            origin = {"scope": name, "session": result.session_id, "sha256": digest(registered)}
            if view is not None:
                origin["issue_sha256"] = identity
            if locator:
                origin["reports"] = [report]
            origins[key] = origin
            cases[identity] = origin, report
    return findings, origins


def combine_observations(scopes, results, *, findings=None):
    """A negative pass preserves every concurrent review's diagnostic work."""
    adverse = next((row for outcome in ("needs_revision", "blocked") for row in results if row.outcome == outcome), None)
    if adverse is None:
        merged = merge_results(results)
        if notes := [note for result in results for note in result.data.get("research_notes", [])]:
            merged.data["research_notes"] = notes
        return merged
    rows = list(zip(scopes, results, strict=True))
    if findings is None:
        findings, _ = finding_records(rows)
    payload = {
        "verdict": adverse.outcome,
        "checks": [check for _, result in rows for check in result.data.get("checks", [])],
        "matches": [match for _, result in rows for match in result.data.get("matches", [])],
        "findings": findings, "proof_assessments": [], "repair_decisions": [],
        "reason": "\n".join(f"{name}: {result.message or result.data.get('reason', result.outcome)}"
                            for name, result in rows),
    }
    if notes := [note for result in results for note in result.data.get("research_notes", [])]:
        payload["research_notes"] = notes
    return replace(adverse, data=payload, message=payload["reason"])


OUTCOMES = "checks/graph-review-outcomes.json"
INVALID_AGGREGATE = "checks/graph-review-invalid-aggregate.json"
FINDING_ORIGINS = "checks/graph-finding-origins.json"
SOURCE_PREFLIGHT = "checks/source-census-preflight.json"
NEW_OWNERS = "checks/census-new-assignment.json"


def reference_reading(rows):
    """Only pure occurrence scopes act as dedicated readers.

    An omitted patch never makes the objection disappear. The author
    receives the unresolved finding. If the reviewer nevertheless submits
    an edit that enters the registry, the normal producer guard still runs.
    """
    return bool(rows) and all(aspect == "dependency_role" for _, aspect in rows)


def findings_only(config, rows):
    """Keep large independent readings separate from making registry changes.

    Native read-only requests also prohibit edits in the output schema.
    Contributor checks still apply to every archived and plugin result.
    """
    large = len(rows) >= 40 and not reference_reading(rows)
    paced = (config.get("execution_profile") == "prompt-paced"
             and config.get("author_mode") == "continuous" and config.get("process_workers", 0) >= 4)
    # In particular, a single reviewer editing the registry would disqualify
    # every one of their own judgments on the very next revision.
    return large and not config.get("author_continuation") and (
        paced or config.get("execution_profile") == "standard")


def parallel_source_return(config, scopes, findings):
    if any(row.get("registry_edits") for row in findings):
        return True
    # A concurrent blind census does not depend on the registry author.
    # A census omission alone must not force a rewrite of the registry.
    return (any(findings_only(config, rows) for name,rows in scopes.items() if name.startswith("source-"))
            and any(row.get("kind") == "inventory" and row.get("node") and row.get("source")
                    and row.get("scope") in {"proof_step","component"} for row in findings))


def observation_ids(rows):
    return sorted(item.removeprefix("census:") for item, aspect in rows
                  if aspect == "coverage" and item.startswith("census:"))


def reference_reading_context(node, references, uses=None):
    """Supply the owner and exact consuming steps for occurrence-only review."""
    spans = [row["candidate"]["source"] for row in references]
    local_steps = {row["resolution"].get("local_step") for row in references}
    uses = uses or {}
    local_steps.update(uses[use].get("step") for row in references
                       if (use := row["resolution"].get("use")) in uses)
    steps = proof_steps_at(node, spans, local_steps)
    keep = ("id", "kind", "label", "origin", "tex_label", "source", "proof_source", "statement_dependencies",
            "proof_dependencies", "context_dependencies")
    checks = reference_step_checks(node, steps)
    return {**{key: node[key] for key in keep}, "proof_steps": steps, "required_checks":checks}


def shared_passage_evidence(checked, rows, nodes):
    """Present one passage with its registered inference readings and use sites."""
    local_steps = {(node["id"], step["id"]) for node in nodes for step in node["proof_steps"]}
    passages, links = [], {}
    for passage in checked.get("proof_passages", []):
        if len(passage["uses"]) < 2:
            continue
        keys = {(row["node"], row["step"]) for row in passage["uses"]}
        if (passage["id"], PASSAGE_REVIEW) in rows or keys & local_steps:
            passages.append(passage)
            links.update({(row["node"], row["step"]): {"id": row["step"], "passage": passage["id"],
                                                       "reading": row["reading"]} for row in passage["uses"]})
    return passages, links


def scope_index(inventory, independent, rows):
    """Global navigation for the reader of scope, without predicting a match."""
    if ("task_scope", "coverage") not in rows:
        return {}

    def entry(node):
        def loc(span):
            return [span["file"], span["start_line"], span["end_line"]] if span else None
        return [node["id"], node.get("section"), loc(node["source"]), loc(node.get("proof_source"))]

    return {"global_scope": {
        "columns": ["item", "section", "statement_location", "proof_location_if_available"],
        "registered": [entry(n) for n in inventory["nodes"]],
        "observed": [entry(n) for n in independent["nodes"]],
        "sections": inventory.get("sections", []),
        "census_sections": independent["sections"],
        "exclusions": inventory.get("excluded", []),
        "material_limits": inventory.get("materials", []),
        "scope_resolution": inventory.get("scope_resolution", []),
        "main_results": [n["id"] for n in inventory["nodes"] if n.get("main_result")]}}


def reading_packet(inputs, rows):
    """Select the source evidence attached to the assigned checklist."""
    from .source import census_location_candidates, census_preview, proof_context_preview

    inventory = data(inputs, "inventory")
    independent = data(inputs, "independent_inventory")
    census = census_units(independent)
    observed = {census[iid]["node"] for iid in observation_ids(rows)}
    checked = data(inputs, "inventory_checks")
    crossrefs = [row for row in checked["cross_references"]
                 if (row["node"] + "/" + row["candidate"]["id"], "dependency_role") in rows]
    observed_refs = [item for item, aspect in rows if aspect == "dependency_role" and item.startswith("census-reference:")]
    same_occurrences = {}
    if observed_refs:
        occurrences = ReviewEvidence(inputs).reference_occurrences
        attached = {(row["node"], row["candidate"]["id"]): row for row in crossrefs}
        for item in sorted(observed_refs):
            attached.update({(row["node"], row["candidate"]["id"]): row for row in occurrences.get(item, [])})
            if linked := [row["node"] + "/" + row["candidate"]["id"] for row in occurrences.get(item, [])
                          if (row["node"] + "/" + row["candidate"]["id"], "dependency_role") in rows]:
                same_occurrences[item] = linked
        crossrefs = list(attached.values())
    selected = {item for item, aspect in rows if aspect in {"inventory", "dependencies"}}
    registered_refs = {}
    for row in crossrefs:
        registered_refs.setdefault(row["node"], []).append(row)
    relevant = [node for node in inventory["nodes"] if node["id"] in selected]
    by_use = index_by_id(inventory["citation_uses"])
    reference_context = [reference_reading_context(node, registered_refs[node["id"]], by_use) for node in inventory["nodes"]
                         if node["id"] in registered_refs and node["id"] not in selected]
    scoped = relevant + reference_context
    passages, links = shared_passage_evidence(checked, rows, scoped)
    pdf_anchors = checked.get("pdf_anchors", {})

    def linked_steps(node):
        result = {**node, "proof_steps": [links.get((node["id"], step["id"]), step) for step in node["proof_steps"]]}
        locations = pdf_anchors.get(node["id"], {})
        for part, field in (("statement", "pdf_location"), ("proof", "proof_pdf_location")):
            if locations.get(part, {}).get("status") == "verified":
                result.pop(field, None)  # The authoritative page range appears once, below.
        return result

    passage_owners = {use["node"] for passage in passages for use in passage["uses"]}
    dependencies = {dep for node in scoped for dep in
                    node["statement_dependencies"] + node["proof_dependencies"] + node["context_dependencies"]}
    use_ids = {row["resolution"]["use"] for row in crossrefs}
    uses = [row for row in inventory["citation_uses"] if row["node"] in selected or row["id"] in use_ids]
    selected_observations = [node for node in independent["nodes"] if node["id"] in observed]
    external = {row["external"] for row in uses}
    premise_ids = {pid for node in scoped for step in node["proof_steps"] for pid in step["premises"]}
    premise_ids.update(pid for passage in passages for reading in passage["readings"].values() for pid in reading["premises"])
    premise_ids.update(row["resolution"].get("local_premise") for row in crossrefs)
    premise_ids.update(pid for row in uses for pid in row["context"])
    premises = [row for row in inventory["premises"] if row["id"] in premise_ids or row["node"] in selected]
    visible_premises = {row["id"] for row in premises}
    census_locations = census_location_candidates(inventory["nodes"], selected_observations)
    visible = selected | registered_refs.keys() | passage_owners | {
        row["node"] for matches in census_locations.values() for row in matches
    }
    return {**scope_index(inventory, independent, rows),
            "comparison_hints": comparison_hints(inventory, checked, selected, crossrefs),
            "same_occurrences": same_occurrences,
            "assigned_nodes": [linked_steps(node) for node in relevant],
            "reference_context": [linked_steps(node) for node in reference_context],
            "shared_proof_passages": passages,
            "pdf_anchors": {nid: by_part for nid, by_part in pdf_anchors.items() if nid in visible},
            "source_bindings": [row for row in checked.get("source_bindings", []) if row["node"] in visible],
            "registered_context": [{key: node[key] for key in ("id", "label", "kind", "source")}
                                   for node in inventory["nodes"]
                                   if node["id"] in (dependencies | passage_owners) - selected - registered_refs.keys()],
            "premises": premises,
            "premise_origin_bindings": [row for row in checked.get("premise_origin_bindings", []) if row["premise"] in visible_premises],
            "cross_references": crossrefs, "citation_uses": uses,
            "external_results": [row for row in inventory["external_results"] if row["id"] in external],
            "independent_nodes": selected_observations,
            "census_location_candidates": census_locations,
            "observations_without_enclosure": sorted(observed - census_locations.keys()),
            "independent_sections": [row for row in independent["sections"] if ("census-section:" + row["id"], "coverage") in rows],
            "independent_references": [{"id": "census-reference:" + str(index), **row}
                                       for index, row in enumerate(independent.get("references", []), 1)
                                       if ("census-reference:" + str(index), "dependency_role") in rows],
            "candidate_scope_differences": [row for row in census_preview(inventory, independent)["compare"]
                                           if row["item"] in observed or row["candidate"] in selected],
            "candidate_premise_differences": [row for row in proof_context_preview(inventory)["compare"]
                                             if row["node"] in selected]}


def compact_reading_packet(packet, view=None, *, index_all=False):
    """Index identical exact spans without omitting any review evidence."""
    counts = Counter()
    index, passages = {}, {}
    source_fields = {"file", "start_line", "end_line", "excerpt"}
    positions = {}

    def key_for(span):
        key = digest(span)
        if view is None:
            return key
        if key not in positions:
            positions[key] = passage_identity(span, view)
        return positions[key]

    def count(value):
        if isinstance(value, list):
            for item in value:
                count(item)
        elif isinstance(value, dict):
            if source_fields <= value.keys():
                counts[key_for(value)] += 1
            else:
                for item in value.values():
                    count(item)

    def encode(value):
        if isinstance(value, list):
            return [encode(item) for item in value]
        if not isinstance(value, dict):
            return value
        if source_fields <= value.keys():
            key = key_for(value)
            if counts[key] == 1 and not index_all:
                return value
            if key not in index:
                index[key] = f"P{len(passages) + 1:03d}"
                passages[index[key]] = value
            stored = passages[index[key]]
            return {"span": f"{index[key]} {stored['file']}:{stored['start_line']}-{stored['end_line']}"}
        return {key: encode(item) for key, item in value.items()}

    count(packet)
    return encode(packet), passages


def scope_fields(inventory, focus=None):
    global_fields = {field: inventory[field] for field in ("sections", "excluded", "scope_resolution")}
    global_fields["materials"] = [row for row in inventory["materials"]
                                  if focus is None or not row["nodes"] or focus.intersection(row["nodes"])]
    return global_fields


def scope_binding(inputs, rows, matches, *, veto=(), local=False):
    inventory = data(inputs, "inventory")
    nodes = index_by_id(inventory["nodes"])
    checked = data(inputs, "inventory_checks")
    references = checked["cross_references"]
    passages = [row for item, row in passage_review_rows(checked).items() if (item, PASSAGE_REVIEW) in rows]
    focus = {item for item, aspect in rows if aspect in {"inventory", "dependencies"}}
    focus.update(row["node"] for row in references
                 if (row["node"] + "/" + row["candidate"]["id"], "dependency_role") in rows)
    focus.update(row["node"] for row in matches if row["node"] is not None)
    focus.update(use["node"] for passage in passages for use in passage["uses"])
    if not focus <= nodes.keys():
        return None
    focus = reachable(focus, lambda key: source_parents(nodes[key]))
    if focus.intersection(veto):
        return None
    uses = [row for row in inventory["citation_uses"] if row["node"] in focus]
    external = {row["external"] for row in uses}
    premise_ids = {pid for nid in focus for step in nodes[nid]["proof_steps"] for pid in step["premises"]}
    premise_ids.update(pid for row in uses for pid in row["context"])
    if local:
        contributions = [row for row in inventory["contributions"] if focus.intersection(row["nodes"])]
        related_problems = {problem for row in contributions for problem in row["problems"]}
        problems = [row for row in inventory["problems"] if row["id"] in related_problems
                    or any(focus.intersection(part["nodes"]) for part in row["parts"])]
    else:
        contributions, problems = inventory["contributions"], inventory["problems"]
    return digest({
        "frozen_source": inputs["intake"]["manifest"]["sha256"],
        "independent_source_census": inputs["independent_inventory"]["manifest"]["sha256"],
        "assigned_rows": sorted(rows), "all_node_ids": sorted(nodes),
        "nodes": [nodes[nid] for nid in sorted(focus)],
        "global_scope": scope_fields(inventory, focus if local else None),
        "contributions": contributions, "problems": problems,
        "premises": [row for row in inventory["premises"] if row["node"] in focus or row["id"] in premise_ids],
        "references": [row for row in references if row["node"] in focus],
        "citation_uses": uses, "external_results": [row for row in inventory["external_results"] if row["id"] in external],
        "passages": passages,
    })


def latest_outcomes(task, context, *, before_id=None):
    store = Store(context.run)
    attempts = store.attempts(only=task.id)
    if before_id is not None:
        attempts = attempts[:[row["id"] for row in attempts].index(before_id)]
    for attempt in reversed(attempts):
        if attempt["state"] in {"interrupted", "running", "pending"}:
            continue
        if not attempt["artifact"] or attempt["state"] not in {"done", "needs_revision"}:
            return None
        manifest = json.loads(attempt["artifact_manifest"])
        root = inside(context.run, attempt["artifact"])
        if OUTCOMES not in manifest["files"]:
            if "adjudication.json" in manifest["files"] and attempt["state"] == "needs_revision":
                from .graph_continuity import validated_adjudication
                try:
                    records = validated_adjudication(store, attempt["id"])
                except (ContractError, KeyError, TypeError, OSError, ValueError):
                    return None
                return (attempt, root, manifest, records) if records else None
            if (SOURCE_PREFLIGHT in manifest["files"] and attempt["state"] == "needs_revision"
                    and attempt["result"]["data"].get("source_census_recheck")):
                verify_tree(root, manifest)
                require(read_json_at(root, SOURCE_PREFLIGHT)["supplement"] ==
                        attempt["result"]["data"]["source_census_recheck"], "Unbound graph preflight.")
                # This was a deterministic routing attempt. The most recent
                # independent opinions still belong to an earlier attempt.
                continue
            return None
        if INVALID_AGGREGATE in manifest["files"] and not aggregate_missing_nodes(root, manifest):
            return None
        path = inside(root, OUTCOMES)
        require(file_sha256(path) == manifest["files"][OUTCOMES]["sha256"], "Previous graph-review receipts changed.")
        if "usage-observation.json" in manifest["files"]:
            from .section_clearance import load_graph_wave
            from .section_statements import wave_inputs
            receipt = {"attempt":attempt["id"], "result":attempt["result"],
                       "artifact":str(root), "manifest":manifest}
            outcomes, _ = load_graph_wave(receipt,wave_inputs(store,receipt))
            return attempt, root, manifest, outcomes
        return None
    return None


def aggregate_missing_nodes(root, manifest):
    """Only an exact inverse-coverage gap can reuse scoped positive judgments."""
    if INVALID_AGGREGATE not in manifest["files"]:
        return []
    path = inside(root, INVALID_AGGREGATE)
    require(file_sha256(path) == manifest["files"][INVALID_AGGREGATE]["sha256"],
            "Previous graph aggregate diagnostic changed.")
    return load_json(path).get("missing_nodes", [])


def coverage_scope(inputs, missing):
    """Group the unaccounted candidates and their nearest exact source observations."""
    from .source import census_location_candidates

    inventory = data(inputs, "inventory")
    independent = data(inputs, "independent_inventory")
    nodes = [row for row in inventory["nodes"] if row["id"] in missing]
    locations = census_location_candidates(nodes, independent["nodes"])
    census = census_units(independent)
    rows = {("task_scope", "coverage")}
    rows.update((node["id"], aspect) for node in nodes for aspect in ("inventory", "dependencies"))
    rows.update(("census:" + iid, "coverage") for iid, unit in census.items() if unit["node"] in locations)
    return rows


def missing_observation_scope(inputs, missing):
    """A graph-only pass cannot match an item with no assigned observations."""
    from .census_recheck import recheck_scope

    absent = {node for node in missing if not observation_ids(coverage_scope(inputs, [node]))}
    return recheck_scope(inputs, absent) if absent else None


def retained_scopes(task, context, scopes, previous=None):
    # Overall completeness is adjudicated anew. Local results may rebind only
    # with the exact frozen source and unchanged assigned evidence closure.
    eligible = {name: rows for name, rows in scopes.items() if ("task_scope", "coverage") not in rows}
    forbidden = set().union(*(reviewer_sessions(row["result"]) for row in context.inputs.values()))
    retained = {}
    previous = previous or latest_outcomes(task, context)
    if previous is None:
        return retained
    attempt, root, manifest, prior = previous
    if INVALID_AGGREGATE in manifest["files"]:
        return retained
    veto = {finding["node"] for value in prior.values() for finding in value["candidate"].get("findings", [])}
    if veto - {node["id"] for node in data(context.inputs, "inventory")["nodes"]}:
        return retained
    for name, rows in eligible.items():
        saved = prior.get(name)
        if not saved or saved.get("rows") != [list(row) for row in sorted(rows)]:
            continue
        candidate, session = saved["candidate"], saved["session"]
        if saved["outcome"] != "complete" or candidate.get("verdict") != "passed" or not session or session in forbidden:
            continue
        basis = scope_binding(context.inputs, rows, candidate["matches"], veto=veto)
        if basis and basis == saved.get("binding"):
            retained[name] = {**saved, "retained_from": saved.get("retained_from") or {
                "attempt": attempt["id"], "artifact_sha256": manifest["sha256"]}}
            forbidden.add(session)
    return retained


def check_owners(inputs, matches):
    """Give a check a reusable unit only when it names an exact manuscript item."""
    owners = {(node["id"], aspect): node["id"] for node in data(inputs, "inventory")["nodes"]
              for aspect in ("inventory", "dependencies")}
    owners.update({(row["node"] + "/" + row["candidate"]["id"], "dependency_role"): row["node"]
                   for row in data(inputs, "inventory_checks")["cross_references"]})
    owners.update({("census:" + iid, "coverage"): match["node"] for iid, match in matches.items() if match["node"]})
    owners.update({(iid, PASSAGE_REVIEW): row["owner"]["node"]
                   for iid, row in passage_review_rows(data(inputs, "inventory_checks")).items()})
    return owners


def located_finding(finding, node, intersects=overlaps):
    """Accept a narrow recheck only for reviewed, exact Step 2 edit locations."""
    source = finding.get("source")
    edits = finding.get("registry_edits", [])
    if source and finding.get("pdf_locator_parts") and finding.get("scope") == "source" and not edits:
        if any(finding.get(k) for k in ("component", "certificate", "use", "contribution", "step")):
            return None
        if finding.get("pdf_locator_ranges") and not requested_ranges(finding):
            return None
        if any(span and intersects(span, source) for span in (node["source"], node["proof_source"])):
            return {"source": source, "facets": {"locator"}}
    if not source or not edits:
        return None
    located_steps = proof_steps_at(node, [source], intersects=intersects)
    steps = {step["id"] for step in located_steps}
    goals = {row["id"] for row in node["required_checks"] if intersects(row["source"], source)}
    item_spans = [node["source"], node["proof_source"], *(row["span"] for row in node["sources"])]
    local_source = any(span and intersects(span, source) for span in item_spans)
    proof_edits = {"attach_premise", "detach_premise", "register_premise"}
    premise_edits = {"add_premise_support", "rebind_premise"}
    premises_in_source = {pid for step in located_steps for pid in step["premises"]}
    goal_edits = {"correct_check_claim", "extend_check_dependencies", "remove_check_dependencies", "bind_clause_check"}
    facets = set()
    for edit in edits:
        operation = edit.get("operation")
        if (operation in proof_edits and edit.get("step") in steps
                or operation in premise_edits and edit.get("premise") in premises_in_source
                or operation in {"add_dependency", "remove_dependency"} and edit.get("role") == "proof" and steps):
            facets.add("proof")
        elif (operation == "register_check" and local_source and (edit.get("step") is None or edit["step"] in steps)
              or operation in goal_edits and edit.get("id") in goals):
            facets.add("goal")
        else:
            return None
    return {"source": source, "facets": facets}


def filter_reusable_census_matches(inputs, carry, *, preserve_exclusions=False):
    """Retain independently checked siblings whose named certificates are still distinct."""
    census = census_units(data(inputs, "independent_inventory"))
    checks = {node["id"]: {goal["id"] for goal in node["required_checks"]}
              for node in data(inputs, "inventory")["nodes"]}
    clauses = {}
    rejected = set()
    for iid, unit in census.items():
        key = ("census:" + iid, "coverage")
        if unit["kind"] == "clause" and unit["mandatory"]:
            clauses.setdefault(unit["node"], set()).add(key)
        if key not in carry:
            continue
        match = carry[key]["match"]
        if preserve_exclusions and match and match["node"] is None:
            continue
        goals = set(match["checks"]) if match else set()
        if not match or match["node"] not in checks or not goals <= checks[match["node"]] or unit["mandatory"] and not goals:
            rejected.add(key)
    for group in clauses.values():
        selected = carry.keys() & group
        if not selected:
            continue
        goals = [goal for key in selected if carry[key]["match"] for goal in carry[key]["match"]["checks"]]
        if selected & rejected or len(goals) != len(set(goals)):
            rejected.update(selected)
    return {key: value for key, value in carry.items() if key not in rejected}


def retained_clause_context(census, retained, rows):
    """Give each open clause its retained siblings and their exact certificate allocations."""
    assignments = {}
    for iid in observation_ids(rows):
        unit = census[iid]
        if unit["mandatory"] and unit["kind"] == "clause":
            assignments.setdefault(unit["node"], []).append(iid)
    locked = {}
    for key, entry in retained.items():
        match = entry.get("match")
        if not match or match["node"] is None:
            continue
        iid = match["observed"]
        unit = census[iid]
        if unit["kind"] != "clause" or unit["node"] not in assignments:
            continue
        for open_id in assignments[unit["node"]]:
            locked.setdefault(open_id, {})[iid] = match["checks"]
    return locked


def validate_retained_clause_context(matches, locked):
    for match in matches:
        for sibling, ids in locked.get(match["observed"], {}).items():
            conflicts = set(ids).intersection(match["checks"])
            require(not conflicts, f"{match['observed']} and independently retained {sibling} reuse {sorted(conflicts)}. "
                    "Use the exact distinct certificate or report a located finding on the prior allocation.")


def exact_reconciliation_checks(before, after, checks, matches, owners, origins, forced, forbidden):
    """Retain positive judgments when only inverse correspondence was incomplete."""
    independent = data(before, "independent_inventory")
    # An explicit full observation set checks every normal matching constraint
    # except inverse coverage of the missing registry items.
    try:
        validate_graph_matches(list(matches.values()), graph_match_binding(before, census_units(independent)))
    except ContractError:
        return None
    basis = digest(manifest_hashes(after))
    current = review_requirements("graph_review", after)
    carry = {key: {"key": list(key), "node": owners.get(key), "binding": basis,
                   "check": check, "match": matches.get(key[0].removeprefix("census:")) if key[1] == "coverage" else None,
                   "reviewer": origins[key]}
             for key, check in checks.items() if key in current and key not in forced
             and check["decision"] in {"consistent", "valid"}
             and origins[key]["session"] and origins[key]["session"] not in forbidden}
    return filter_reusable_census_matches(after, carry, preserve_exclusions=True)


def census_extension(previous, current):
    """Use exact old observations only with controller-recorded census lineage."""
    if previous.get("artifact") and current.get("artifact") and previous.get("attempt") and current.get("attempt"):
        from .census_lineage import append_path
        return bool(append_path(previous, current))
    old, new = previous["result"], current["result"]
    base, revised = old["data"], new["data"]
    if (base.get("census_kind") != "source-first/1" or not new.get("session_id")
            or new["session_id"] in reviewer_sessions(old)):
        return False
    old_nodes, new_nodes = base["nodes"], revised["nodes"]
    lineage = {row["node"]: row["current_binding"] for row in new.get("reused_items", [])
               if row["role"] == "independent_inventory"}
    return (len(new_nodes) >= len(old_nodes) and new_nodes[:len(old_nodes)] == old_nodes
            and {k: v for k, v in revised.items() if k != "nodes"} == {k: v for k, v in base.items() if k != "nodes"}
            and lineage == {node["id"]: digest(node) for node in old_nodes})


def exact_reconciliation_inputs(before, after):
    if before.keys() != after.keys():
        return False
    changed = {key for key in before if before[key]["manifest"]["sha256"] != after[key]["manifest"]["sha256"]}
    return not changed or (changed == {"independent_inventory"}
                           and census_extension(before["independent_inventory"], after["independent_inventory"]))


def newly_assigned_owners(before, after, matches, retained):
    """A fresh semantic match can point outside its predicted source enclosure."""
    previous = census_units(data(before, "independent_inventory"))
    return sorted({row["node"] for row in matches if row["observed"] not in previous and row["node"] is not None
                   and any((row["node"], aspect) in retained for aspect in ("inventory", "dependencies"))})


def _prior_judgments(prior, provenance, expected):
    """Fail closed unless every assigned row and observation appears exactly once."""
    matches, checks, origins = {}, {}, {}
    section_complaints = {}
    research = {}
    findings_by_node = {}
    for saved in prior.values():
        candidate = saved["candidate"]
        findings = candidate.get("findings", [])
        if candidate.get("verdict") not in {"passed", "needs_revision"} or saved["outcome"] == "needs_revision" and not findings:
            return None
        for row in findings:
            findings_by_node.setdefault(row["node"], []).append(row)
        keys = {tuple(row) for row in saved["rows"]}
        observed = {row["observed"]: row for row in candidate["matches"]}
        entries = {(row["item"], row["aspect"]): row for row in candidate["checks"]}
        for (item,aspect), row in entries.items():
            if (aspect == "coverage" and item.startswith("census-section:")
                    and row["decision"] in {"gap","different"} and candidate["verdict"] == "needs_revision"
                    and saved["outcome"] == "needs_revision" and findings):
                section_complaints[item.removeprefix("census-section:")] = findings
        coverage = entries.get(("task_scope", "coverage"))
        if coverage and coverage["decision"] not in {"valid", "consistent"}:
            if coverage["decision"] not in {"gap", "different"} or not findings or any(not row.get("source") for row in findings):
                return None
        if (keys != entries.keys() or len(entries) != len(candidate["checks"]) or keys & checks.keys()
                or observed.keys() != set(observation_ids(keys)) or len(observed) != len(candidate["matches"])
                or observed.keys() & matches.keys()):
            return None
        existing = {tuple(row["key"]): row["reviewer"] for row in saved.get("retained_checks", [])}
        for note in candidate.get("research_notes", []):
            research.setdefault((note["item"], note["aspect"]), []).append(note)
        origin = {"session": saved["session"], **saved.get("retained_from", provenance)}
        origins.update({key: existing.get(key, origin) for key in keys})
        matches.update(observed)
        checks.update(entries)
    if checks.keys() != expected:
        return None
    return matches, checks, origins, section_complaints, research, findings_by_node


def _locate_objections(findings_by_node, prior_nodes, same_edition, old, new, checks):
    def locate(finding, node):
        if (same_edition and verified_request(finding, old.pdf_anchors, old.view)
                and verified_request(finding, new.pdf_anchors, new.view)):
            return {"source": finding["source"], "facets": set()}
        try:
            location = located_finding(finding, node, old.intersects) or repaired_objection(finding, old, new, checks)
            if same_edition and location and location["facets"] == {"goal"}:
                if added := separate_goal(finding, old, new):
                    location["separate_goal"] = added
            return location
        except (ContractError, FileNotFoundError):
            return None

    return {nid: [locate(finding, prior_nodes[nid]) for finding in findings]
            for nid, findings in findings_by_node.items()}


def retained_checks(before, after, prior, provenance, *, reconciliation=(), analysis=None,
                    section_guard=False, alternatives=None, snapshots=None, compare_sites=False):
    """Rebind only positive independent judgments of the same evidence."""
    if any(row["outcome"] not in {"complete", "needs_revision"} for row in prior.values()):
        return {}
    expected = review_requirements("graph_review", before)
    current = review_requirements("graph_review", after)
    from .review_state import Snapshot
    old, new = snapshots or (Snapshot(before), Snapshot(after))
    same_edition = old.view is not None and new.view is not None and old.edition["intake"] == new.edition["intake"]
    evidence = _prior_judgments(prior, provenance, expected)
    if evidence is None:
        return {}
    matches, checks, origins, section_complaints, research, findings_by_node = evidence
    pending = {tuple(k) for record in prior.values() for k in (
        *record.get("guarded_rows", []), *record.get("owner_rows", []))}
    # The current adjudication can discharge a local impact. It cannot
    # waive a coverage comparison on a future revision. Restore that guard
    # instead of treating every unchanged secondary fact as a new question.
    pending.update(tuple(r["key"]) for r in prior.get("adjudication",{}).get("retained_checks",[])
                   if r.get("mode")=="linked" and not r.get("compare_after_repair",True))
    if pending and not section_guard:
        return {}
    # A judge may skip an exact, disjoint reading for this dispute only.
    # If a registry repair follows, the original reader's open section
    # mandate still needs an explicit comparison on the revised evidence.
    handoff = {tuple(r["key"]) for r in prior.get("adjudication",{}).get("retained_checks",[])
               if r.get("compare_after_repair")}
    for key, row in (alternatives or {}).items():
        # Older independent approvals only. The editor's recorded objections
        # remain binding, even when another reader previously approved a row.
        if checks[key]["decision"] != row["check"]["decision"]:
            continue
        if row.get("compare_only"):
            handoff.add(key)
        checks[key], origins[key] = row["check"], row["reviewer"]
        if row["match"]:
            matches[row["match"]["observed"]] = row["match"]
        if row.get("coverage_guard") or row.get("owner_guard"):
            pending.add(key)
        if row.get("research_notes"):
            research[key] = row["research_notes"]
        else:
            research.pop(key,None)
    prior_nodes = index_by_id(data(before, "inventory")["nodes"])
    if findings_by_node.keys() - prior_nodes.keys():
        return {}
    located = _locate_objections(findings_by_node, prior_nodes, same_edition, old, new, checks)
    veto = {nid for nid, findings in located.items() if None in findings}
    local_findings = {nid: findings for nid, findings in located.items() if nid not in veto}
    owners = check_owners(before, matches)
    after_owners = check_owners(after, matches)
    bibliography = {("census-section:" + row["id"], "coverage")
                    for row in data(before, "independent_inventory")["sections"]
                    if re.fullmatch(r"\\begin\{thebibliography\}\{[^{}]+\}", row["source"]["excerpt"].strip())}
    for key, check in checks.items():
        node = owners.get(key)
        if check["decision"] not in {"consistent", "valid"}:
            if node and (node not in local_findings or key[1] != "inventory" and
                         not any(finding["facets"] for finding in local_findings[node])):
                veto.add(node)
            elif (key[0].startswith("census-section:")
                  and key[0].removeprefix("census-section:") not in section_complaints
                  and not (key in bibliography and check["decision"] == "not_applicable")):
                return {}
    forbidden = set().union(*(reviewer_sessions(row["result"]) for row in after.values()))
    from .census_references import affected, verified_reading
    supplement = (old.edition["intake"] == new.edition["intake"]
                  and old.edition["independent_inventory"] != new.edition["independent_inventory"])
    refreshed = verified_reading(before["independent_inventory"],after["independent_inventory"],
                                 old.edition["intake"]) if supplement else []
    prefix = supplement and (bool(refreshed) or census_extension(
        before["independent_inventory"],after["independent_inventory"]))
    forced = set(reconciliation)
    if refreshed:
        touched_roles = affected(refreshed, old, new, checks.keys() & current, owners, after_owners)
        if not touched_roles:
            return {}
        forced.update(touched_roles)
    section_rows, guarded, disjoint = set(), set(), set()
    if section_complaints:
        from .graph_sections import reopen_sections, _extra_enclosure
        if not same_edition or not (prefix or old.edition == new.edition):
            return {}
        extra = reopen_sections(old, new, section_complaints, checks.keys() & current,
                                owners, after_owners, matches)
        if extra is None:
            # A section owner may have reported the gap while a different
            # reader located a defect there. Never infer that they agree.
            # Look for exact locations only to prepare *new* readings.
            # All keys must be decided afresh, including unrelated sections.
            if analysis is None or len(prior) < 2:
                return {}
            joint = {name:[f for values in findings_by_node.values() for f in values]
                     for name in section_complaints}
            if reopen_sections(old, new, joint, checks.keys() & current,
                               owners, after_owners, matches) is None:
                return {}
            section_complaints = joint
            extra = checks.keys() & current
            analysis["cross_reader_gaps"] = sorted(joint)
        # Separate section-only reassignment from a census or reconciliation
        # mandate. All of these rows still require a fresh independent decision.
        section_rows = extra - forced
        forced.update(extra)
        if section_guard and analysis is not None and not analysis.get("cross_reader_gaps"):
            objections = [f for rows in findings_by_node.values() for f in rows]
            boundaries = (old, new, section_complaints, checks.keys() & current,
                          owners, after_owners, matches)
            exact = reopen_sections(*boundaries, precise=True, direct_only=True, objections=objections)
            closure = reopen_sections(*boundaries, precise=True, objections=objections)
            if exact is not None and closure is not None:
                guarded = {k for k in section_rows - exact
                           if k[1] not in {"inventory","dependencies"}
                           # A new independent observation can change the role
                           # of an otherwise identical use in a reopened section.
                           and not (prefix and k[1] == "dependency_role"
                                    and old.census["sections"] and _extra_enclosure(
                                        old.census["sections"][0]["source"]) == "abstract")}
                # Exact secondary readings whose *entire* source closure misses
                # every reported span may travel with a new owner/section review.
                # Never treat an ownerless or multi-owner use as disjoint.
                disjoint = {k for k in guarded - closure if owners.get(k) and k[1]=="coverage"
                            and owners[k] not in findings_by_node and all(
                                (owners[k],aspect) in section_rows for aspect in ("inventory","dependencies"))}
                analysis["open_sections"] = sorted(section_complaints)
    causal_roots = set(veto)
    if prefix:
        # An open objection to a statement's mathematical content also
        # affects consumers that still have exactly the old Lean/source text.
        semantic = {nid for nid in veto if not findings_by_node.get(nid) or any(
            finding.get("scope") in {"statement", "component"} for finding in findings_by_node[nid])}
        consumers = {}
        for node in new.nodes.values():
            for field in ("statement_dependencies", "proof_dependencies", "context_dependencies"):
                for dep in node[field]:
                    consumers.setdefault(dep, set()).add(node["id"])
        frontier = list(semantic)
        while frontier:
            children = consumers.get(frontier.pop(), set()) - semantic
            semantic.update(children)
            frontier.extend(children)
        veto.update(semantic)
        # Reopen every plausible owner of the appended observations. A source
        # enclosure is a navigation hint, never a certified correspondence.
        from .source import census_location_candidates
        additions = new.census["nodes"][len(old.census["nodes"]):]
        locations = census_location_candidates(list(new.nodes.values()), additions)
        touched = {row["node"] for candidates in locations.values() for row in candidates}
        new_targets = {(nid, aspect) for nid in touched for aspect in ("inventory", "dependencies")}
        new_targets.update(("census:" + iid, "coverage") for iid, match in matches.items() if match["node"] in touched)
        section_rows.difference_update(new_targets)
        forced.update(new_targets)
        forced.update(("census-section:" + item["section"], "coverage") for item in additions if "section" in item)
        forced.add(("task_scope", "coverage"))
    footprints = {}
    if (compare_sites and section_guard and analysis is not None and section_rows and not analysis.get("cross_reader_gaps")
            and ("task_scope","coverage") in forced and analysis.get("open_sections")):
        from .graph_rechecks import secondary_uses
        # A prior judge can require an explicit follow-up even on identical
        # support. Keep alternative witnesses and edited roles with a fresh reader.
        special = {k for k, r in (alternatives or {}).items()
                   if r.get("alternative") or r.get("role_changes") or r.get("context_pair")}
        footprints = secondary_uses(old, new, section_rows - guarded - special,
                                    [f for rows in findings_by_node.values() for f in rows],
                                    checks, matches, veto)
        def exact_support(key):
            match = matches.get(key[0][7:]) if key[0].startswith("census:") else None
            binding = old.binding(key, match, census_prefix=prefix)
            return binding and binding == new.binding(key, match, census_prefix=prefix)
        footprints = {k:v for k,v in footprints.items() if exact_support(k)}
        guarded.update(footprints)
        # Comparisons are reassigned to the independent impact reader, never
        # automatically carried. Its response must name each transferred ID.
        handoff.difference_update(footprints)
    guarded.intersection_update(section_rows)
    if pending:
        forced.add(("task_scope","coverage"))
    if reconciliation and not pending and not handoff and not section_complaints and not veto and not local_findings and exact_reconciliation_inputs(before, after):
        reused = exact_reconciliation_checks(before, after, checks, matches, owners, origins, forced, forbidden)
        if reused is not None:
            return reused
    retained = {}
    for key in sorted(checks.keys() & current):
        item, aspect = key
        check, origin, node = checks[key], origins[key], owners.get(key)
        if (key in handoff or (key in forced and key not in guarded) or check["decision"] not in {"consistent", "valid"} or not origin["session"] or origin["session"] in forbidden
                or after_owners.get(key) != node or node in veto):
            continue
        match = matches.get(item.removeprefix("census:")) if aspect == "coverage" and item.startswith("census:") else None
        if aspect == PASSAGE_REVIEW and any(use["node"] in veto for use in old.passages[item]["uses"]):
            continue
        if any(ref["node"] in veto for ref in old.reference_occurrences.get(item, [])):
            continue
        if old.has_local_finding(key, node, match, local_findings):
            continue
        binding = old.binding(key, match, census_prefix=prefix)
        if binding and binding == new.binding(key, match, census_prefix=prefix):
            retained[key] = {"key": list(key), "node": node, "binding": binding,
                             "check": check, "match": match, "reviewer": origin}
            if key in pending or (key in guarded and key not in disjoint):
                retained[key]["coverage_guard"] = True
                if key in footprints:
                    retained[key]["support_paths"] = footprints[key]
            elif key in guarded:
                retained[key]["owner_guard"] = True
            if key in research:
                retained[key]["research_notes"] = research[key]
    retained = filter_reusable_census_matches(after, retained)
    if analysis is not None and same_edition and (prefix or old.edition == new.edition):
        from .graph_delta import compare_reviews
        sections = {}
        if section_rows:
            # Use the very same canonicalization (including merged reports
            # of one physical PDF defect) as the archived review.
            from types import SimpleNamespace
            merged, _ = finding_records([(k,SimpleNamespace(session_id=r["session"],data=r["candidate"]))
                                          for k,r in prior.items()],old.view)
            canonical = {finding_identity(f,old.view):f for f in merged}
            for name, objections in section_complaints.items():
                sections[name] = [canonical[finding_identity(f,old.view)] for f in objections]
        challenges = None
        if (compare_sites and section_guard and sections and not analysis.get("cross_reader_gaps")
                and analysis.get("open_sections")):
            from .graph_consequences import Challenges
            special = {k for k, r in (alternatives or {}).items()
                       if r.get("alternative") or r.get("context_pair") or r.get("role_changes")}
            challenges = Challenges(old, new, checks, owners, origins, merged, veto, special,
                                    matches=matches, forbidden=forbidden, roots=causal_roots)
        analysis.update(compare_reviews(old, new, checks, matches, origins, owners, after_owners,
                                        forbidden, current, retained, forced, prefix, local_findings, veto,
                                        objections=findings_by_node, section_rows=section_rows, sections=sections, handoff=handoff,
                                        separate_shared=compare_sites, challenges=challenges))
        for key, prior_row in (alternatives or {}).items():
            candidate = analysis["candidates"].get(key)
            if candidate and prior_row.get("role_changes"):
                if not candidate.get("handoff"):
                    del analysis["candidates"][key]
                    continue
                candidate["role_changes"] = prior_row["role_changes"]
            if candidate and prior_row.get("alternative"):
                if pair := prior_row.get("context_pair"):
                    if (not candidate.get("handoff") or
                            digest(analysis["changes"][candidate["change"]])!=pair["change_sha256"]):
                        del analysis["candidates"][key]
                        continue
                    candidate.update(context_pair=pair,witness_basis=pair["current"])
                require(key in handoff and candidate.get("witness_basis"),
                        "A conflicting selection cannot authorize a silent handoff.")
                candidate["alternative"] = prior_row["alternative"]
        # A disputed witness or changed role can remove a comparison after the
        # initial classification. Dispatch and accounting must agree on a full read.
        for row in analysis["rows"]:
            if (row["mode"] in {"context_review", "objection_review"}
                    and tuple(row["key"]) not in analysis["candidates"]):
                analysis["counts"][row["mode"]] -= 1
                analysis["counts"]["full"] = analysis["counts"].get("full", 0) + 1
                row.update(mode="full", comparison_withdrawn=True)
    return retained


def previous_inputs(context, previous):
    _, root, manifest, _ = previous
    path = root / "controller-context.json"
    require(file_sha256(path) == manifest["files"][path.name]["sha256"], "Previous graph-review inputs changed.")
    references = load_json(path)["inputs"]
    store = Store(context.run)
    independent = context.inputs["independent_inventory"]
    reference = references["independent_inventory"]
    if independent["manifest"]["sha256"] != reference["manifest_sha256"]:
        earlier = store.committed_attempt(reference["attempt"])
        from .census_references import verified_reading
        if (not earlier or earlier["manifest"]["sha256"] != reference["manifest_sha256"]
                or not (census_extension(earlier,independent) or verified_reading(
                    earlier,independent,context.inputs["intake"]["manifest"]["sha256"]))):
            return None
        verify_tree(inside(context.run, "artifacts/" + earlier["attempt"]), earlier["manifest"])
        independent = earlier
    checkpoint = store.checkpoint(references["inventory_checks"]["attempt"])
    bound = {**checkpoint, "independent_inventory": independent}
    require(all(bound[name]["manifest"]["sha256"] == value["manifest_sha256"]
                for name, value in references.items()), "Previous graph-review evidence is unavailable.")
    return {name: bound[name] for name in references}


def repeated_locator_blocker(before, after, prior_findings, findings):
    """A second unchanged locator-only result needs explicit resolution."""
    if not findings or not prior_findings:
        return None
    if (before["intake"]["manifest"]["sha256"] != after["intake"]["manifest"]["sha256"]
            or data(before, "inventory") != data(after, "inventory")
            or data(before, "inventory_checks").get("pdf_anchors") != data(after, "inventory_checks").get("pdf_anchors")):
        return None
    view = payload_path(after, "intake", data(after, "intake")["view"])

    def keys(rows):
        if any(row["scope"] != "source" or not row.get("pdf_locator_parts") or not row.get("source")
               or row.get("registry_edits") for row in rows):
            return None
        return {(row["node"], tuple(sorted(row["pdf_locator_parts"])), passage_identity(row["source"], view),
                 requested_ranges(row))
                for row in rows}

    try:
        current = keys(findings)
        if not current or current != keys(prior_findings):
            return None
    except ContractError:
        return None
    nodes = sorted({row[0] for row in current})
    return "Repeated unresolved PDF boundaries on unchanged source evidence: " + ", ".join(nodes) + "."


def reject_response(context, error, result=None):
    """Keep a completed native attempt without promoting its rejected judgments."""
    if result is None:
        path = context.work / "usage-observation.json"
        if not path.is_file():
            raise error
        observed = load_json(path)
        if not observed.get("completed") or not observed.get("session_id"):
            raise error
        result = Result({}, session_id=observed["session_id"], usage=observed["usage"])
    return replace(result, outcome="needs_revision", retry_self=True, rework_category=None,
                   message=str(error), data={"controller_error": str(error)})


def paced_graph(config):
    """External verification has no primary draft but can use the same source scheduler."""
    return config.get("execution_profile") == "prompt-paced" or config.get("execution") == "external"


def prioritize_readings(context, assigned, review):
    """Feed the longest expected source reads to the launcher first.

    The merge still binds each response to its original assigned scope.
    """
    if len(assigned) < 2 or not paced_graph(context.config):
        return review
    from ..runtime.process_slots import launch_priority
    registry = data(context.inputs, "inventory")
    nodes = index_by_id(registry["nodes"])
    weights = {name: review_load(rows, registry, by_id=nodes) for name, rows in assigned.items()}
    order = sorted(assigned, key=lambda name: (-weights[name], name))
    rank = {key: (i + 1) / (len(order) + 1) for i, key in enumerate(order)}
    context.emit("source_review_priority", {"weights":weights, "order":order})
    def scheduled(task, ctx, name, rows):
        with launch_priority(rank[name]):
            return review(task, ctx, name, rows)
    return scheduled


def perform_reviews(task, context, assigned, review):
    scheduled = prioritize_readings(context, assigned, review)
    first, identities, usage = run_workers(task, context, assigned, scheduled, "graph-review")
    results = dict(zip(assigned, first, strict=True))
    rejected = {name: result for name, result in results.items() if result.retry_self}
    if not rejected:
        return results, identities, usage

    aliases = {name + "-retry": name for name in rejected}
    retry_rows = {name: assigned[original] for name, original in aliases.items()}
    diagnostics = {name: {"message": result.message, "session_id": result.session_id,
                         "artifact": "review-workers/" + name} for name, result in rejected.items()}
    write_json(context.work / "checks/graph-review-rejected.json", diagnostics)
    context.emit("graph_review_scope_retry", {"scopes": sorted(rejected)})

    def retry_review(task, context, name, rows):
        original = aliases[name]
        prior = diagnostics[original]
        explanation = ("\nThe previous response for this scope failed a mechanical coverage check: " + prior["message"] +
                       "\nRecheck the assigned observations. If a distinct required obligation is absent, "
                       "submit a source-located inventory finding that explains the missing obligation.")
        task = replace(task, options={**task.options, "instructions": task.options.get("instructions", "") + explanation})
        return review(task, context, name, rows)

    from .partition_retry import retry_wave
    later, _, identities, usage = retry_wave(
        context.work, identities, usage, lambda: run_workers(
            task, context, retry_rows, prioritize_readings(context, retry_rows, retry_review), "graph-review-retry"))
    results.update({aliases[name]: row for name, row in zip(retry_rows, later, strict=True)})
    return results, identities, usage


def plan_assignments(task, context, previous, scopes, width, paced, *, memory=None):
    """Single assignment boundary for the scheduler and read-only archive replay."""
    before, reconciliation, differences, analysis = None, [], {}, {}
    required = set().union(*scopes.values())
    carry = {}
    forced = set()
    if previous and (before := previous_inputs(context, previous)):
        attempt, root, manifest, prior = previous
        differences = changed_fields(before, context.inputs)
        if exact_reconciliation_inputs(before, context.inputs):
            reconciliation = aggregate_missing_nodes(root, manifest)
        if NEW_OWNERS in manifest["files"]:
            path = inside(root, NEW_OWNERS)
            require(file_sha256(path) == manifest["files"][NEW_OWNERS]["sha256"], "Changed census handoff.")
            live_nodes = {row["id"] for row in data(context.inputs, "inventory")["nodes"]}
            reconciliation = sorted((set(reconciliation) | set(load_json(path)["nodes"])) & live_nodes)
        if reconciliation:
            forced = coverage_scope(context.inputs, reconciliation)
        from .graph_continuity import earlier_approvals
        alternatives = earlier_approvals(context.run, before, prior, context.inputs)
        from . import review_state
        old, current = review_state.Snapshot(before), review_state.Snapshot(context.inputs)
        parent = review_state.load(previous,before,old)
        if memory is not None:
            memory.update(parent=parent, snapshot=current)
            if not parent:
                from .argument_state import facts
                memory["previous_facts"] = dict(attempt=attempt["id"],facts=facts(old.inventory))
        carry = retained_checks(before, context.inputs, prior, {"attempt": attempt["id"], "artifact_sha256": manifest["sha256"]},
                                reconciliation=forced, analysis=analysis, section_guard=True,
                                alternatives=alternatives, snapshots=(old,current), compare_sites=True)
        for row in context.config.get("pending_registry", []):
            for aspect in ("inventory", "dependencies"):
                carry.pop((row["node"], aspect), None)
        if parent:
            context.emit("argument_state_read",{"parent":parent["attempt"],"prior_lookups":len(old.hits)})
            if memory is not None:
                memory["prior_lookups"] = len(old.hits)
        if forced:
            carry = filter_reusable_census_matches(context.inputs, {key: item for key, item in carry.items() if key not in forced},
                                                  preserve_exclusions=True)
    # Size the partition after comparison. A lead, citation reader or
    # translation may have started while evidence was being reconciled.
    resized = False
    if paced and width > 1:
        from ..runtime.process_slots import launch_scope
        scope = launch_scope.get()
        if scope and (width >= 5 or scope[0].core_reserved):
            planned = scope[0].graph_width(width)
            if planned < width:
                context.emit("graph_reader_rebalanced", {"previous":width, "planned":planned})
                width, resized = planned, True
    if context.config.get("execution") == "external" and analysis.get("candidates") and width > 1:
        # An objection group shares its previous and current context. Count
        # every decision, with half the scheduling weight for a comparison.
        # This only sizes the reader pool. The partition below still binds
        # every required answer, including unchanged readings with guards.
        fresh = required - carry.keys() - forced
        comparisons = fresh & analysis["candidates"].keys()
        count = len(fresh) - len(comparisons) // 2
        planned = max(1, ceil(count / 60)) + bool(forced)
        if planned < width:
            context.emit("graph_comparison_batch", {"previous":width, "planned":planned,
                         "fresh":len(fresh), "comparisons":len(comparisons)})
            width, resized = planned, True
    retained = {}
    if carry or forced or resized:
        all_rows = set().union(*scopes.values())
        remaining = all_rows - carry.keys() - forced
        if forced and width == 1:
            scopes = {"reconciliation": forced | remaining}
        else:
            scopes = assigned_scopes(context.inputs, width - bool(forced), remaining if carry or forced else None, paced=paced,
                                     config=context.config) if remaining else {}
            if forced:
                scopes["reconciliation"] = forced
    if carry:
        scopes["retained-by-item"] = set(carry)
        reused = [carry[key] for key in sorted(carry)]
        retained["retained-by-item"] = {
            "outcome": "complete", "message": "Independent item judgments rebound to exact unchanged evidence.",
            "session": reused[0]["reviewer"]["session"], "rows": sorted(carry),
            "candidate": {"verdict": "passed", "checks": [row["check"] for row in reused],
                          "matches": [row["match"] for row in reused if row["match"] is not None],
                          "findings": [], "proof_assessments": [], "repair_decisions": [],
                          "reason": "Independent item judgments rebound to exact unchanged evidence."},
            "retained_checks": [{key: row[key] for key in ("key", "node", "binding", "reviewer")} for row in reused],
            "binding": scope_binding(context.inputs, scopes["retained-by-item"], [row["match"] for row in reused if row["match"] is not None]),
        }
        if owner_keys := [row["key"] for row in reused if row.get("owner_guard")]:
            retained["retained-by-item"]["owner_rows"] = owner_keys
            analysis["counts"]["retained"] -= len(owner_keys)
            analysis["counts"]["owner_bound"] = len(owner_keys)
            for row in analysis["rows"]:
                if carry.get(tuple(row["key"]),{}).get("owner_guard"):
                    row.update(mode="owner_bound",reason="disjoint_evidence")
        if guarded := [row["key"] for row in reused if row.get("coverage_guard")]:
            retained["retained-by-item"]["guarded_rows"] = guarded
            analysis["counts"]["retained"] -= len(guarded)
            analysis["counts"]["impact"] = len(guarded)
            for row in analysis["rows"]:
                if carry.get(tuple(row["key"]), {}).get("coverage_guard"):
                    row.update(mode="impact", reason="unchanged_section_context")
        if notes := [note for row in reused for note in row.get("research_notes", [])]:
            retained["retained-by-item"]["candidate"]["research_notes"] = notes
    elif previous and not forced and not analysis:
        retained = retained_scopes(task, context, scopes, previous)
    assigned = {name: rows for name, rows in scopes.items() if name not in retained}
    if (len(assigned) > 1 and data(context.inputs, "independent_inventory").get("census_kind") == "source-first/1"):
        from .argument_review import Arguments
        positions, _ = reading_positions(context.inputs, required, paced=paced)
        arguments = Arguments(context.inputs)
        def read_only(rows):
            return findings_only(context.config, rows) or reference_reading(rows)
        assigned = arguments.distribute(assigned, positions, read_only)
        from .reading_partition import on_return
        revised = on_return(arguments, assigned, positions, read_only, analysis.get("candidates", {}),
                            sum(bool(r.get("coverage_guard")) for r in carry.values()))
        if revised != assigned:
            analysis["read_only_scopes"] = [name for name,rows in assigned.items()
                                            if name.startswith("source-") and read_only(rows)]
            assigned = revised
        scopes.update(assigned)
    require(sum(map(len,scopes.values())) == len(required) and set().union(*scopes.values()) == required,
            "Graph assignments must partition the complete checklist.")
    active = set().union(*assigned.values())
    for row in carry.values():
        if row.get("owner_guard"):
            require({(row["node"],a) for a in ("inventory","dependencies")} <= active
                    and ("task_scope","coverage") in active
                    and all(k in active for k in required if k[0].startswith("census-section:")),
                    "Disjoint checks still require fresh owner, section and manuscript decisions.")
    return before, differences, reconciliation, analysis, carry, forced, retained, assigned, scopes


def _route_revision(combined, context, by_scope, scopes, findings, previous, before, view, reconciliation):
    """Route source corrections before mechanical retries of independent review."""
    from .census_recheck import recheck_scope, unmatched_review_scope

    if any(row.retry_self for row in by_scope.values()):
        combined.retry_self = not any(row.outcome == "needs_revision" and not row.retry_self for row in by_scope.values())
        if combined.retry_self:
            combined.rework_category = None
    elif findings:
        supplement = unmatched_review_scope(context.inputs, combined.data.get("matches", []), context.config.get("rework", []))
        from .census_references import contested
        if numbers := contested(context.inputs, combined.data, context.config.get("rework", [])):
            owners = {r["node"] for r in (supplement or {}).get("passages",[])}
            supplement = recheck_scope(context.inputs, owners, references=numbers)
        if supplement:
            combined.data["source_census_recheck"] = supplement
            combined.data["parallel_inventory_revision"] = parallel_source_return(context.config, scopes, findings)
    if previous and before:
        prior_findings = previous[0]["result"]["data"].get("findings", [])
        if reason := repeated_locator_blocker(before, context.inputs, prior_findings, combined.data.get("findings", [])):
            context.emit("graph_locator_no_progress", {"reason": reason})
            return replace(combined, outcome="blocked", rework_category=None, message=reason,
                           data={**combined.data, "verdict": "blocked", "reason": reason})
    if findings:
        anchors = data(context.inputs, "inventory_checks").get("pdf_anchors", {})
        if all(verified_request(finding, anchors, view) for finding in findings):
            message = "Requested locator ranges already match the verified PDF. Independently recheck the outstanding judgments on that evidence."
            context.emit("graph_verified_locators", {"findings": [row["id"] for row in findings]})
            return replace(combined, retry_self=True, rework_category=None, message=message)
    if reconciliation and not combined.retry_self and not combined.data.get("source_census_recheck"):
        scoped = by_scope.get("reconciliation")
        findings = combined.data.get("findings", [])
        affected = {row["node"] for row in findings}
        if scoped and scoped.outcome == "needs_revision" and affected and affected <= set(reconciliation):
            scope = recheck_scope(context.inputs, affected)
            if scope:
                combined.data["source_census_recheck"] = scope
    return combined


def execute(task, context, worker):
    from .census_recheck import early_supplement, source_location_gaps

    previous = latest_outcomes(task, context)
    census = data(context.inputs, "independent_inventory")
    if census.get("census_kind") == "source-first/1":
        gaps = source_location_gaps(context.inputs)
        supplement = early_supplement(context.inputs, gaps["registered_without_source_overlap"], context.config.get("rework", []))
        write_json(context.work / SOURCE_PREFLIGHT, {**gaps, "supplement": supplement})
        if supplement:
            message = ("An independent reader must check these original passages with no enclosed source-first observation: "
                       + ", ".join(row["node"] for row in supplement["passages"]))
            context.emit("source_census_preflight", {**gaps, "scope_sha256": supplement["scope_sha256"]})
            return Result({"source_census_recheck": supplement, "reason": message},
                          outcome="needs_revision", rework_category="inventory", message=message)

    width = min(context.config["workers"], context.config.get("review_parallelism", 1))
    if context.config.get("execution_profile") == "prompt-paced":
        width = min(width, max(1, context.config["process_workers"] - 2))
    paced = paced_graph(context.config)
    scopes = assigned_scopes(context.inputs, width, paced=paced, config=context.config)
    from . import graph_progress
    all_checks = set().union(*scopes.values())
    positions, _ = reading_positions(context.inputs, all_checks, paced=paced)
    old_findings = previous[0]["result"]["data"].get("findings", []) if previous else []

    from . import argument_review
    arguments = argument_review.Arguments(context.inputs) if census.get("census_kind") == "source-first/1" else None
    argument_counts = {}
    reading_counts = {}
    stream = None
    def review(task, context, name, rows):
        instructions = task.options.get("instructions", "") + (
            "\nA component-scoped finding registering one statement_clause check assigns it to that exact component. "
            "Use a node-level finding when proposing an additional check without changing a clause binding."
            "\nInspect comparison_hints for differing readings of one occurrence and unbound same-span clauses. "
            "For steps_without_explicit_local_check, compare each inference to the written proof, risk "
            "checks, adjacent goals and any separate operative citation obligations. Check the scope of "
            "existing goals too. A step can be a connective or already covered. Do not infer adequacy or "
            "a missing goal from linkage alone. Report all genuinely missing local claims on this pass. "
            "For indirect_permissions, follow via_premises from the consuming check back to the earlier use. "
            "Does the local claim itself require the same dependency? An indirect path alone decides neither way. "
            "Read each same_occurrences site once with all its consumers, keeping a decision for each ID. "
            "Decide each assigned item independently. Different roles can be valid. A shared span does not prove equivalence."
            "\nSeparate facts needed to state an item, premises consumed by its actual proof, and contextual mentions. "
            "Keep both roles when the original uses both. "
            "Report each gap once, including all affected uses. Keep every required "
            "clause, model, proof, premise and risk check. Extra investigations beyond those obligations may go in "
            "research_notes as {item,aspect,suggestion,outside_scope} for an independently affirmed checklist row. "
            "Never put an uncertainty or a required check there.")
        spine = data(context.inputs, "inventory_checks").get("statement_spine", {})
        primary = sorted(n for n in spine.get("nodes", ()) if (n, "dependencies") in rows)
        if primary:
            instructions += ("\nCheck the statement prerequisites of these backbone nodes first: "
                             + ", ".join(primary) + ". Distinguish actual source edges from Lean file placement. "
                             "Check all assigned proof, reference and coverage items separately in the same pass.")
        diagnose = (findings_only(context.config, rows) or reference_reading(rows)
                    or name in analysis.get("read_only_scopes", ()))
        if diagnose:
            instructions += ("\nReport all defects and necessary changes, with exact supporting evidence. "
                             "This is an independent read-only assignment. Do not submit registry_edits. "
                             "The controller or registry author performs corrections separately.")
        if not reference_reading(rows) and not diagnose:
            instructions += ("\nRegister an independent premise at its introduction, with step=null when "
                             "it is an earlier definition or result, and bind its ID at the consuming step. "
                             "Use bind_clause_check for an existing exact goal: identify the same component, "
                             "certificate, source and step in the finding and supply clause and id in the edit. "
                             "For reclassify_cross_reference, name the occurrence, resolved_node, previous_role, "
                             "role (including background) and reason. Include every necessary edit.")
        prior_issues, prior_findings = [], []
        if ("task_scope", "coverage") in rows:
            instructions += ("\nYour task_scope judgment covers the entire configured scope, beyond your local "
                             "items. Use global_scope to compare both inventories with the full manuscript. "
                             "Check every exclusion, section, target, material limit and main result. Repeated "
                             "prose may be accounted for by another occurrence. Establish this from the text "
                             "or report a gap. A section heading alone is insufficient.")
        assess = impact and ("task_scope", "coverage") in rows
        if assess:
            write_json(context.work/"coverage-impact.json",impact)
            instructions += ("\nReview coverage-impact.json against the current source and both inventories. "
                             "For EACH numbered item independently check whether section omissions, prior objections "
                             "or context changes invalidate its otherwise unchanged judgment or correspondence. "
                             "If uncertain or affected, return needs_revision with a located owner finding, "
                             "including affected IDs, and a coverage gap. Never bulk-approve by default. "
                             "Only when all survive, write coverage-impact-answer.json with sha256 copied from "
                             "that packet, confirmed (array of every individually confirmed integer ID exactly once), "
                             "and reason (nonempty explanation of the impact analysis). "
                             "For items with support_paths also give one impact explanation per owner with "
                             "the exact numbered members. Use r.impact(confirmed,reason,paths=[(owner,[ids],effect),...]) "
                             "before r.save(). A changed witness needs a new individual reading.")
        owners = assigned_owners(context.inputs, rows)
        if assess:
            owners.update(f["node"] for f in old_findings)
            owners.update(r["node"] for r in impact["items"] if r["node"])
        from .review_transport import checklist
        reading = graph_progress.reading_order(checklist(rows), positions, analysis)
        linked = [v for v in carry.values() if v.get("owner_guard") and (v["node"],"inventory") in rows]
        if linked:
            reading["unchanged_matches"] = [{"owner":v["node"], "key":v["key"], "match":v["match"]} for v in linked]
            instructions += ("\nCheck source-round.json unchanged_matches as part of each current inventory "
                             "decision. Check that the owner still covers these observations and their checks. "
                             "If anything is doubtful return a located inventory finding against the owner.")
        if previous:
            # Coverage is a separate decision. Surface section evidence even
            # when an earlier worker reported the relevant finding elsewhere.
            earlier = graph_progress.open_sections(previous[3],
                all_checks if analysis.get("cross_reader_gaps") else rows)
            if earlier:
                reading["section_returns"] = earlier
                if analysis.get("cross_reader_gaps"):
                    instructions += ("\nA section gap lacked a matching location from its own reader. "
                                     "Re-read each open section in source-round.json in full. A different reader's "
                                     "located finding does not resolve the gap. Return all remaining objections.")
                owners.update(f["node"] for f in old_findings)
                instructions += ("\nReview open sections in source-round.json against the original text. "
                                 "Read findings across assignments. The same location does not imply the same defect. "
                                 "Bind each remaining section gap to the actual source and affected owner.")
            for row in analysis.get("rows", []):
                if tuple(row["key"]) in rows:
                    if row.get("owner"):
                        owners.add(row["owner"])
                    owners.update(row.get("reference_owners", []))
            affected = {nid for row in analysis.get("rows", []) if tuple(row["key"]) in rows
                        for nid in row.get("changed_statements", [])}
            affected.update(issue["node"] for key, choice in analysis.get("candidates",{}).items()
                            if key in rows and (choice.get("sections") or choice.get("handoff"))
                            for issue in analysis["contested"][choice["change"]])
            prior_findings = [finding for finding in previous[0]["result"]["data"].get("findings", [])
                              if finding["node"] in owners or finding["node"] in affected]
            if prior_findings:
                write_json(context.work / "prior-graph-findings.json", prior_findings)
                prior_issues = [{k: finding[k] for k in ("id", "node", "component", "scope", "step", "claim")
                                 if finding.get(k)} for finding in prior_findings]
                instructions += ("\nCheck prior-graph-findings.json against current source evidence. Explain resolution "
                                 "for assigned owners or return a located finding. For other owners, assess only the "
                                 "impact on your assigned consumers. Their own objections are decided separately.")
        from .graph_delta import packet as delta_packet, PACKET, write_brief, validate_objections
        delta = delta_packet(analysis, checklist(rows), manifest_hashes(context.inputs),
                             findings=prior_findings) if analysis else None
        if delta:
            validate_objections(context.work, delta)
            if delta.get("paths"):
                instructions += ("\nFor consequence groups use r.consequence as in the helper guide, or full individual "
                                 "answers. Explicitly review both dependency graphs (consumer, role, input), current "
                                 "text, every earlier objection and the independent questions. A registered path "
                                 "does not establish mathematical dependence or rule out missing premises.")
            if any(r.get("kind")=="shared_registry" for r in delta["statement_changes"]):
                instructions += ("\nFor shared_registry changes compare the old and current material, contribution "
                                 "and problem scopes. Account for the effect on every use in your explanation. "
                                 "Read the actual source. Recheck all named objections and answer each ID. "
                                 "If a selection, premise or conclusion changes, submit the full corrected entry.")
            if any(g.get("handoff") for g in delta["groups"]):
                instructions += ("\nFor handoff groups re-read every adjudicated issue against each affected "
                                 "source item. The comparison baseline is an older independent opinion only. "
                                 "Give a fresh, explicit decision for each ID. Explain all exceptions individually.")
            write_json(context.work / PACKET, delta)
            write_brief(context.work, delta)
        write_json(context.work / "source-round.json", reading)
        instructions += ("\nUse source-round.json for the current checklist in manuscript order. Read one "
                         "passage and check all its IDs before moving on. Positions and earlier changes are hints, "
                         "never assignments of mathematical owners. Make a separate decision for every ID.")
        packet = None
        if arguments:
            packet = arguments.packet(checklist(rows), delta, reading, scope=name, attempt=context.attempt,
                                      prior=prior_findings, impact=impact if assess else None)
            write_json(context.work / argument_review.PACKET, packet)
            changes = [v for g in (delta or {}).get("groups",[]) for v in g["items"]]
            reading_counts[name] = {
                "full_read":len(rows)-len(changes),
                "consequence_items":sum(bool(v.get("consequence")) for v in changes),
                "consequence_groups":sum(bool(g.get("consequence")) for g in (delta or {}).get("groups",[])),
                "recheck_with_prior":len(changes),
                "named_local_review":sum(bool(v.get("owner_review")) for v in changes),
                "explicit_selection":sum(bool(v.get("alternative")) for v in changes),
                "changed_support_context":sum(bool(v.get("context_pair")) for v in changes),
                "reopened_reference_users":sum(bool(v.get("reopened_roles")) for v in changes),
            }
            context.emit("graph_arguments_assigned", {"scope": name, "cards": len(packet["cards"]),
                         "questions": len(packet["units"]), "checks": len(rows),**reading_counts[name]})
        scoped = replace(task, options={**task.options, "graph_review_scope": name,
                         **({"argument_sha256": packet["sha256"]} if packet else {}),
                         **({"source_reader_only": True} if diagnose else {}),
                         **({"graph_context_sha256": delta["sha256"]} if delta else {}),
                         **({"impact_sha256":impact["sha256"]} if assess else {}),
                         "instructions": instructions,
                         "assigned_graph_rows": sorted(rows), "assigned_census": observation_ids(rows),
                         "graph_changes": {nid: differences[nid] for nid in sorted(owners & differences.keys())},
                         "prerequisite_changes": prerequisite_changes(context.inputs, owners, differences),
                         "graph_prior_issues": prior_issues,
                         "retained_clause_context": retained_clause_context(census_units(census), carry, rows),
                         "reconcile_graph_nodes": reconciliation if name.startswith("reconciliation") else []})
        result = None
        try:
            actual = {}
            def track(kind, payload):
                if kind == "graph_arguments_answered":
                    actual.update(payload)
                context.emit(kind, payload)
            result = worker(scoped, replace(context, emit=track) if packet else context)
            if packet:
                argument_review.check_files(context.work, packet)
            if result.outcome == "needs_revision" and result.data.get("findings"):
                registered = {n["id"] for n in data(context.inputs, "inventory")["nodes"]}
                bad = unknown_graph_owners(result.data["findings"], registered)
                require(not bad, "Use only affected registered nodes in finding.node, not section or census IDs. "
                        "Recheck these findings against the source: " + str(bad))
            if delta:
                try:
                    confirmed = load_json(context.work / PACKET)
                except (OSError, ValueError) as exc:
                    raise ContractError("Missing or corrupted graph context after independent review.") from exc
                require(confirmed == delta, "The assigned dependency changes were altered.")
                validate_objections(context.work, delta)
            if assess and result.outcome == "complete":
                from .graph_continuity import confirm_impact
                try:
                    require(read_json_at(context.work, "coverage-impact.json") == impact, "Changed impact packet.")
                    answer = read_json_at(context.work, "coverage-impact-answer.json")
                    confirm_impact(impact, answer, result)
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    raise ContractError("Unconfirmed section impact: " + str(exc)) from exc
            if result.outcome == "complete":
                validate_candidate(scoped, result, context, review_rows=rows, census_observations=observation_ids(rows))
                validate_retained_clause_context(result.data["matches"], scoped.options["retained_clause_context"])
        except ContractError as error:
            return reject_response(context, error, result)
        if packet and result.session_id:
            argument_counts[result.session_id] = (len(packet["cards"]), actual.get("questions", 0),
                                                   actual.get("checks", 0),actual.get("individual",0),
                                                   int("individual" in actual))
        if stream is not None:
            stream.submit(name, context.work, result)
        return result

    memory = {}
    before, differences, reconciliation, analysis, carry, forced, retained, assigned, scopes = plan_assignments(
        task, context, previous, scopes, width, paced, memory=memory)
    from .graph_continuity import impact_packet
    impact = impact_packet(carry, analysis, context.inputs)
    if impact:
        require(sum(("task_scope","coverage") in rows for rows in assigned.values()) == 1,
                "No independent reader for the coverage impact.")
        write_json(context.work/"checks/coverage-impact.json", impact)
    if analysis:
        write_json(context.work / "checks/graph-reassessment.json",
                   {"previous_attempt": previous[0]["id"], "counts": analysis["counts"], "rows": analysis["rows"],
                    "cross_reader_gaps": analysis.get("cross_reader_gaps",[])})
        context.emit("graph_reassessment", analysis["counts"])
    elif previous:
        # Some coverage decisions close the item-level reuse route before
        # comparison. Record the actual assignment without changing it.
        from .graph_delta import assignment_diagnostics
        diagnostic = assignment_diagnostics(context.inputs, previous[3], assigned, retained)
        write_json(context.work / "checks/graph-reassessment.json",
                   {"previous_attempt": previous[0]["id"], **diagnostic})
        context.emit("graph_reassessment", diagnostic["counts"])
    if forced:
        context.emit("graph_census_reconciliation", {"missing_nodes": reconciliation, "reconciliation_rows": len(forced),
                                                      "retained_rows": len(carry), "fresh_rows": sum(map(len, assigned.values()))})
    if paced and not any(
            row["result"].get("synthetic") for row in context.inputs.values()):
        from .source_frontier import GraphStream
        stream = GraphStream(context, assigned, retained)
    fresh, sessions, usage = perform_reviews(task, context, assigned, review)
    outcomes = dict(retained)
    by_scope = {name: Result(row["candidate"], session_id=row["session"], message=row["message"]) for name, row in retained.items()}
    prior_sessions = {saved["session"] for saved in retained.values()}
    prior_sessions.update(item["reviewer"]["session"] for saved in retained.values() for item in saved.get("retained_checks", []))
    require(not set(sessions).intersection(prior_sessions), "A fresh graph scope reused an earlier reviewer identity.")
    for name, result in fresh.items():
        outcomes[name] = {"session": result.session_id, "outcome": result.outcome, "message": result.message,
                          "candidate": result.data, "rows": sorted(scopes[name]),
                          "binding": scope_binding(context.inputs, scopes[name], result.data.get("matches", []))}
        by_scope[name] = result
    if impact:
        reader = next(name for name, rows in assigned.items() if ("task_scope","coverage") in rows)
        if fresh[reader].outcome == "complete":
            outcomes["retained-by-item"]["impact_receipt"] = {
                "sha256": impact["sha256"], "session": fresh[reader].session_id}
    write_json(context.work / OUTCOMES, outcomes)
    context.emit("graph_review_reuse", {"retained_scopes": sorted(retained), "fresh_scopes": sorted(assigned),
                                        "retained_rows": sum(len(scopes[name]) for name in retained),
                                        "fresh_rows": sum(map(len, assigned.values()))})
    for name, result in by_scope.items():
        if result.outcome == "complete":
            validate_candidate(task, result, context, review_rows=scopes[name], census_observations=observation_ids(scopes[name]))
    view = payload_path(context.inputs, "intake", data(context.inputs, "intake")["view"])
    findings, origins = finding_records(((name, by_scope[name]) for name in scopes), view)
    combined = replace(combine_observations(scopes, [by_scope[name] for name in scopes], findings=findings), session_id=sessions[0],
                       additional_sessions=sessions[1:], usage=usage)
    summary = graph_progress.round_summary(all_checks, assigned, retained, analysis, old_findings, findings, view)
    if reading_counts and reading_counts.keys()==assigned.keys():
        summary["reading_by_scope"] = reading_counts
        summary["counts"].update({k:sum(v[k] for v in reading_counts.values())
                                  for k in next(iter(reading_counts.values()))})
    if fresh and all(r.session_id in argument_counts for r in fresh.values()):
        totals = tuple(map(sum, zip(*(argument_counts[r.session_id] for r in fresh.values()))))
        summary["counts"].update(arguments=totals[0], joint_answers=totals[1], joint_checks=totals[2])
        if totals[4]==len(fresh):
            summary["counts"].update(individual_answers=totals[3], explicit_answers=totals[1]+totals[3],
                                     answered_checks=totals[2]+totals[3])
    if arguments and all(r.outcome in {"complete","needs_revision"} for r in fresh.values()):
        from . import review_state
        state = review_state.publish(context.work,context.attempt,context.inputs,outcomes,
                                    snapshot=memory.get("snapshot"),parent=memory.get("parent"),
                                    previous_facts=memory.get("previous_facts"))
        summary["counts"].update(prior_basis_reads=memory.get("prior_lookups",0),
                                 indexed_checks=len(state["records"]))
        if delta := state.get("changes"):
            summary["counts"].update(stable_facts=delta["unchanged"],linked_facts=len(delta["follow"]),
                                     edited_facts=sum(len(delta[t]) for t in ("edited","added","removed")))
    write_json(context.work / "checks/source-round.json", summary)
    context.emit("graph_round_summary", summary["counts"])
    if combined.data.get("findings") and combined.outcome in {"needs_revision", "blocked"}:
        write_json(context.work / FINDING_ORIGINS, origins)
    if carry and (owners := newly_assigned_owners(before, context.inputs, combined.data.get("matches", []), carry)):
        write_json(context.work / NEW_OWNERS, {"nodes": owners})
        if combined.outcome == "complete":
            message = "Independently check the newly assigned source observations against these owners: " + ", ".join(owners)
            return replace(combined, outcome="needs_revision", retry_self=True, rework_category=None, message=message,
                           data={**combined.data, "verdict": "needs_revision", "reason": message})
    if combined.outcome == "needs_revision":
        return _route_revision(combined, context, by_scope, scopes, findings, previous, before, view, reconciliation)
    if combined.outcome == "complete":
        try:
            validate_candidate(task, combined, context)
        except ContractError as error:
            covered = {row["node"] for row in combined.data["matches"] if row["node"] is not None}
            registered = {row["id"] for row in data(context.inputs, "inventory")["nodes"]}
            missing = sorted(registered - covered) if covered <= registered else []
            message = "Independent source coverage is missing for " + ", ".join(missing) + "." if missing else str(error)
            write_json(context.work / INVALID_AGGREGATE, {"message": message, "scopes": sorted(scopes),
                                                         "missing_nodes": missing})
            if scope := missing_observation_scope(context.inputs, missing):
                message = "A fresh source-only census must independently register or resolve the uncovered passages: " + ", ".join(
                    row["node"] for row in scope["passages"]) + "."
                return replace(combined, outcome="needs_revision", rework_category="inventory", retry_self=False,
                               message=message, data={**combined.data, "verdict": "needs_revision", "reason": message,
                                                      "source_census_recheck": scope})
            raise ContractError(message) from error
    return combined
