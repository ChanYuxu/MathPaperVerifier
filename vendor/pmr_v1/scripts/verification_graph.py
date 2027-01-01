"""Check a frozen source graph and compare its statement and proof obligations."""
from collections import defaultdict
from pathlib import PurePosixPath
import re

from source_display import tex_without_comments
from verification_evidence import dimension_evidence
from verification_impact import (DIMENSIONS, NON_PROOF, definition_number_conflicts, differences,
                                 names, reverse_paths, seal)

CHECK_SCHEMA = "pmr-verifier-source-graph/1"
IMPACT_SCHEMA = "pmr-verifier-source-graph-impact/1"
REVIEW_SCHEMA = "pmr-verifier-source-graph-review/1"
LABEL = re.compile(r"\\label\s*\{([^{}\r\n]+)\}")


def layout_diagnostics(report):
    """Check the one-to-one inventory and the edge fields of a Step 2 subject."""
    try:
        inventory = names(report.get("inventory"), "Inventory IDs")
        nodes = report.get("nodes")
        if not isinstance(nodes, list) or any(not isinstance(node, dict) for node in nodes):
            raise ValueError("Nodes must be an array of node objects.")
        node_ids = names([node.get("id") for node in nodes], "Node IDs")
        if any(nid != nid.strip() for nid in inventory | node_ids):
            raise ValueError("Stable IDs cannot have leading or trailing whitespace.")
    except ValueError as error:
        return [str(error)]

    diagnostics = []
    if not inventory:
        diagnostics.append("A source graph needs a nonempty inventory.")
    if inventory - node_ids:
        diagnostics.append("Inventory IDs missing from nodes: " + ", ".join(sorted(inventory - node_ids)))
    if node_ids - inventory:
        diagnostics.append("Node IDs missing from inventory: " + ", ".join(sorted(node_ids - inventory)))
    coverage = report.get("coverage")
    if not isinstance(coverage, dict) or type(coverage.get("complete")) is not bool:
        diagnostics.append("Coverage must declare a boolean complete field.")
    source_items = report.get("source_items", [])
    if not isinstance(source_items, list):
        diagnostics.append("Source items must be an array when supplied.")
    else:
        try:
            extra_items = names([item.get("id") or item.get("source_id") if isinstance(item, dict) else item
                                 for item in source_items], "Source item IDs") - inventory
            if extra_items:
                diagnostics.append("Source item IDs missing from inventory: " + ", ".join(sorted(extra_items)))
        except ValueError as error:
            diagnostics.append(str(error))
    for node in sorted(nodes, key=lambda entry: entry["id"]):
        nid, kind = node["id"], node.get("kind")
        if not isinstance(kind, str) or not kind.strip():
            diagnostics.append(f"{nid}: a node needs a kind.")
            continue
        if (kind == "definition" or "numbered" in node) and type(node.get("numbered")) is not bool:
            diagnostics.append(f"{nid}: numbered must be a boolean.")
        if "source_label" in node and node["source_label"] is not None and (
                not isinstance(node["source_label"], str) or not node["source_label"].strip()):
            diagnostics.append(f"{nid}: source_label must be a nonempty TeX label or null.")
        try:
            context = names(node.get("context_dependencies", []), "Context dependencies")
            if context - node_ids:
                diagnostics.append(f"{nid}: unknown context targets: " + ", ".join(sorted(context - node_ids)))
            if kind in NON_PROOF:
                for field in ("dependencies", "statement_dependencies", "proof_dependencies"):
                    if names(node.get(field, []), field):
                        diagnostics.append(f"{nid}: context nodes can only have context dependencies.")
                        break
            else:
                names(node.get("dependencies"), "Operative dependencies")
        except ValueError as error:
            diagnostics.append(f"{nid}: {error}")
    return diagnostics


def source_binding_diagnostics(report, evidence):
    diagnostics = []
    for node in sorted(report["nodes"], key=lambda entry: entry["id"]):
        nid = node["id"]
        spans = evidence["statements"].get(nid, [])
        if not spans:
            continue
        primary = [span for span in spans if span["artifact"] == node.get("source_artifact")
                   and span["file_sha256"] == node["source_sha256"]
                   and span["sha256"] == node["source_excerpt_sha256"]]
        if not primary:
            diagnostics.append(f"{nid}: the primary statement is outside its declared source snapshot.")
            continue
        label = node.get("source_label")
        if label and any(PurePosixPath(span["file"]).suffix.lower() == ".tex" for span in primary):
            labels = {key.strip() for span in spans if PurePosixPath(span["file"]).suffix.lower() == ".tex"
                      for key in LABEL.findall(tex_without_comments(span["text"]))}
            if label not in labels:
                diagnostics.append(f"{nid}: TeX label {label} is absent from the bound statement spans.")
    for uid, use in evidence["uses"].items():
        if use["role"] == "proof":
            supporting = {item["evidence"]["node"] for item in use["premises"] if "node" in item["evidence"]}
            omitted = supporting - set(evidence["dependency_roles"].get(use["node"], {}).get("proof", []))
            if omitted:
                diagnostics.append(f"{uid}: citation premise nodes missing from proof dependencies: "
                                   + ", ".join(sorted(omitted)))
    return diagnostics


def source_dimensions(run, state, report, evidence):
    from verification_manuscript import revision_content

    dimensions = dimension_evidence(run, state, report, evidence, rows=None)
    contract = evidence.get("contract", {})
    for field in ("parts", "interfaces", "risks", "missing"):
        for identifier, row in contract.get(field, {}).items():
            roles = {"proof"} if row.get("kind") in {"disputed_inference", "citation_bridge"} else {"statement"}
            if "dimension" in row:
                roles = set(DIMENSIONS) if row["dimension"] == "both" else {row["dimension"]}
            own = {key: item for key, item in row.items() if key not in {"paths", "outside_impact"}}
            for nid in row.get("nodes") or [row["node"]]:
                node = dimensions["nodes"][nid]
                affected_roles = {"statement"} if node["statement"]["kind"] == "definition" else roles
                for role in sorted(affected_roles):
                    node[role].setdefault(field, {})[identifier] = revision_content(own)
    use_sites = {}
    for nid, node in dimensions["nodes"].items():
        definition = node["statement"].get("definition")
        if definition:
            excerpts = definition["excerpts"]
            sites = [digest for role, digest in excerpts if role == "use"]
            if sites:
                use_sites[nid] = sites
            definition["excerpts"] = [(role, digest) for role, digest in excerpts if role != "use"]
        references = evidence["proofs"].get(nid, {}).get("references", {})
        node["proof"]["reference_roles"] = [
            {key: row.get(key) for key in ("command", "key", "role", "target", "reason")}
            for row in sorted(references.values(), key=lambda row: (row["source"], row["start"], row["end"]))
        ]
        for uid, citation in node["proof"]["citations"].items():
            result = evidence["results"][evidence["uses"][uid]["result"]]
            citation["additional_sources"] = [span["sha256"] for span in result.get("additional_sources", [])]
    return dimensions | {"definition_uses": use_sites}


def source_vertices(dimensions):
    """One statement vertex per mathematical item and a proof vertex where applicable."""
    nodes, roles = dimensions["nodes"], dimensions["roles"]
    vertices = {}

    def proof_of(nid):
        return nid, "statement" if nodes[nid]["statement"]["kind"] == "definition" else "proof"

    for nid, row in nodes.items():
        statement = (nid, "statement")
        vertices[statement] = {(dep, "statement") for dep in roles[nid]["statement"]}
        proof_prerequisites = {proof_of(dep) for dep in roles[nid]["proof"]}
        if row["statement"]["kind"] == "definition":
            vertices[statement].update(proof_prerequisites)
        else:
            vertices[(nid, "proof")] = {statement} | proof_prerequisites
    return vertices


def compare_source_graphs(baseline, current, before, after):
    previous, latest = source_vertices(before), source_vertices(after)
    triggers = {}
    for vertex in sorted(previous.keys() | latest.keys()):
        nid, dimension = vertex
        if vertex not in previous:
            triggers[vertex] = {"change": "added"}
        elif vertex not in latest:
            triggers[vertex] = {"change": "removed"}
        else:
            fields = differences(before["nodes"][nid][dimension], after["nodes"][nid][dimension])
            removed = previous[vertex] - latest[vertex]
            added = latest[vertex] - previous[vertex]
            if fields or removed or added:
                trigger = {"change": "modified", "fields": fields}
                if removed or added:
                    trigger["changed_prerequisites"] = {
                        "removed": [{"id": dep, "dimension": role} for dep, role in sorted(removed)],
                        "added": [{"id": dep, "dimension": role} for dep, role in sorted(added)],
                    }
                triggers[vertex] = trigger

    paths = {edition: reverse_paths(vertices, set(triggers))
             for edition, vertices in (("baseline", previous), ("current", latest))}
    affected = sorted(set(paths["baseline"]) | set(paths["current"]))
    queues = {dimension: [] for dimension in DIMENSIONS}
    for vertex in affected:
        nid, dimension = vertex
        witnesses = []
        for edition, edition_paths in paths.items():
            path = edition_paths.get(vertex)
            if path:
                witnesses.append({"edition": edition,
                                  "path": [{"id": node_id, "dimension": role} for node_id, role in path],
                                  "trigger": triggers[path[-1]]})
        queues[dimension].append({"id": nid, "present_before": vertex in previous,
                                  "present_after": vertex in latest, "paths": witnesses})

    return seal({
        "schema_version": IMPACT_SCHEMA, "ok": True, "read_only": True, "acceptance": False,
        "baseline": baseline["binding"], "current": current["binding"],
        "coverage_complete_claims": {"baseline": baseline["coverage_complete_claim"],
                                     "current": current["coverage_complete_claim"]},
        "definition_number_conflicts": definition_number_conflicts(before["definition_numbers"], after["definition_numbers"]),
        "definition_use_changes": differences(before["definition_uses"], after["definition_uses"]),
        "unbound_input_changes": differences(before["residual"], after["residual"])
        if baseline["binding"]["input_sha256"] != current["binding"]["input_sha256"] else [],
        "triggers": [{"id": nid, "dimension": dimension, **change}
                     for (nid, dimension), change in triggers.items()],
        "review_queues": {dimension: [row["id"] for row in queue] for dimension, queue in queues.items()},
        "affected": queues,
    })


def node_evidence(evidence, nid):
    uses = {uid: row for uid, row in evidence["uses"].items() if row["node"] == nid}
    record = {
        "statement": evidence["statements"].get(nid),
        "definition": evidence["definitions"].get(nid),
        "proof": evidence["proofs"].get(nid),
        "dependencies": evidence["dependency_roles"].get(nid),
        "citation_uses": uses,
        "cited_results": {rid: evidence["results"][rid] for rid in sorted({row["result"] for row in uses.values()})},
    }
    if contract := evidence.get("contract"):
        record["contract"] = {
            field: {identifier: row for identifier, row in contract[field].items() if row.get("node") == nid}
            for field in ("parts", "interfaces", "risks", "required_checks")
        }
        record["contract"]["missing"] = {
            identifier: row for identifier, row in contract["missing"].items()
            if any(path["node"] == nid for path in row["paths"])
        }
    return record


def evidence_artifacts(value):
    """Collect checkpoint references from the verified source selectors."""
    if isinstance(value, dict):
        if isinstance(value.get("artifact"), str) and isinstance(value.get("file_sha256"), str):
            yield value["artifact"]
        for item in value.values():
            yield from evidence_artifacts(item)
    elif isinstance(value, list):
        for item in value:
            yield from evidence_artifacts(item)


def graph_summary(check, report):
    evidence = check.get("source_evidence")
    if evidence is None:
        return {}
    summary = {
        "evidence_sha256": evidence["sha256"],
        "node_ids": sorted(node["id"] for node in report["nodes"]),
        "counts": {field: len(evidence[field]) for field in ("statements", "definitions", "proofs", "results", "uses")},
        "unlocated_external_results": [rid for rid, row in evidence["results"].items() if row["source"] is None],
    }
    if contract := evidence.get("contract"):
        summary["contract"] = {"coverage": contract["coverage"], "missing": sorted(contract["missing"])}
    return summary


def issue_scope(issues, before, after, node_ids):
    if not isinstance(issues, list):
        return set(), 1
    targets = {}
    for evidence in (before, after):
        for uid, use in evidence["uses"].items():
            targets.setdefault(uid, set()).add(use["node"])
            targets.setdefault(use["result"], set()).add(use["node"])
    scope, unscoped = set(), 0
    for issue in issues:
        if not isinstance(issue, dict):
            unscoped += 1
            continue
        fields = [issue.get("node_id")]
        fields.extend(nid for key in ("node_ids", "items") if isinstance(issue.get(key), list) for nid in issue[key])
        ids = {key for key in fields if isinstance(key, str)}
        owners = (ids & node_ids) | {nid for key in ids for nid in targets.get(key, ()) if nid in node_ids}
        scope.update(owners)
        unscoped += not owners
    return scope, unscoped


def review_revision(run, state, baseline, current, previous, report, prior_review):
    before, after = baseline["source_evidence"], current["source_evidence"]
    impact = compare_source_graphs(baseline, current, source_dimensions(run, state, previous, before),
                                   source_dimensions(run, state, report, after))
    old_nodes = {node["id"]: node for node in previous["nodes"]}
    nodes = {node["id"]: node for node in report["nodes"]}
    common = old_nodes.keys() & nodes.keys()
    modified = {nid for nid in common if old_nodes[nid] != nodes[nid]
                or node_evidence(before, nid) != node_evidence(after, nid)}
    added, removed = nodes.keys() - old_nodes.keys(), old_nodes.keys() - nodes.keys()
    issue_nodes, unscoped = issue_scope((prior_review or {}).get("issues", []), before, after, nodes.keys())
    queues = impact["review_queues"]
    inspect = (set(queues["statement"]) | set(queues["proof"]) | modified | added | issue_nodes) & nodes.keys()
    standalone = {key for key in previous.keys() | report.keys() if key not in {"nodes", "source_registry", "inventory"}
                  and previous.get(key) != report.get(key)}
    return {
        "baseline": baseline["binding"],
        "impact_sha256": impact["sha256"],
        "statement_queue": queues["statement"], "proof_queue": queues["proof"],
        "direct_record_changes": sorted(modified),
        "added": sorted(added), "removed": sorted(removed),
        "metadata_changes": sorted(standalone),
        "changed_external_results": differences(before["results"], after["results"]),
        "definition_number_conflicts": impact["definition_number_conflicts"],
        "definition_use_changes": impact["definition_use_changes"],
        "open_issue_nodes": sorted(issue_nodes), "unscoped_issues": unscoped,
        "inspect_node_ids": sorted(inspect),
        "unchanged_outside_queue": sorted(common - inspect),
    }


def repeated_step_citations(evidence, scope):
    hints = []
    for nid, proof in evidence["proofs"].items():
        if nid not in scope:
            continue
        steps_by_citation = defaultdict(list)
        for sid, step in proof["steps"].items():
            for uid in step["citations"]:
                steps_by_citation[uid].append(sid)
        hints.extend({"node": nid, "citation": uid, "steps": steps}
                     for uid, steps in sorted(steps_by_citation.items()) if len(steps) > 1)
    return hints
