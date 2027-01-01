"""One directly readable projection of an independent review assignment.

The complete request, original text, candidate schema and exact packet remain
authoritative. No judgment, exclusion, dependency or match is pre-selected.
"""
from collections import deque
import json

from ..core.contracts import digest, require, write_json
from ..core.policy import data, payload_path, unique
from .review_transport import checklist


def page_index(inputs):
    """Point source readers at already rendered pages in the frozen intake."""
    intake = data(inputs, "intake")
    result = []
    for doc in intake.get("pdfs", []):
        images = doc.get("images")
        if not images:
            continue
        require(doc.get("pages") == len(images), "Inconsistent rendered page count.")
        for number, image in enumerate(images,1):
            text = f"{intake['view']}/{doc['source']}.pages/{number:04}.txt"
            result.append({"file":doc["source"], "physical_page":number,
                           "rendered":str(payload_path(inputs,"intake",image)),
                           "text":str(payload_path(inputs,"intake",text))})
    return result


def changed_fields(before, after):
    """Field-level input deltas keyed by registered item, including removed IDs."""
    if not before:
        return {}
    old, new = (data(inputs, "inventory") for inputs in (before, after))
    by_id = unique(old["nodes"])
    changes = {}
    for node in new["nodes"]:
        nid = node["id"]
        prior = by_id.get(nid)
        if prior is None:
            changes[nid] = {"new": True}
            continue
        differences = {}
        for field in sorted(set(prior) | set(node)):
            if prior.get(field) == node.get(field):
                continue
            if field in {"statement_dependencies", "proof_dependencies", "context_dependencies"}:
                a, b = set(prior[field]), set(node[field])
                differences[field] = ({"added": sorted(b - a), "removed": sorted(a - b)} if a != b else "reordered")
            elif field in {"clauses", "required_checks", "proof_steps", "risks"}:
                a, b = unique(prior[field]), unique(node[field])
                differences[field] = {"added": sorted(b.keys() - a.keys()), "removed": sorted(a.keys() - b.keys()),
                                      "edited": sorted(k for k in a.keys() & b.keys() if a[k] != b[k])}
            else:
                differences[field] = "changed"
        if differences:
            changes[nid] = differences
    for nid in by_id.keys() - unique(new["nodes"]).keys():
        changes[nid] = {"removed": True}
    for field in ("premises", "citation_uses"):
        a, b = unique(old[field]), unique(new[field])
        for iid in sorted(a.keys() | b.keys()):
            if a.get(iid) == b.get(iid):
                continue
            for owner in {row["node"] for row in (a.get(iid), b.get(iid)) if row}:
                changes.setdefault(owner, {}).setdefault(field, []).append(iid)
    a, b = unique(old["external_results"]), unique(new["external_results"])
    for eid in sorted(a.keys() | b.keys()):
        if a.get(eid) != b.get(eid):
            for owner in {row["node"] for reg in (old, new) for row in reg["citation_uses"] if row["external"] == eid}:
                changes.setdefault(owner, {}).setdefault("external_results", []).append(eid)
    def references(inputs):
        return {(row["node"], row["candidate"]["id"]): row
                for row in data(inputs, "inventory_checks")["cross_references"]}
    a, b = references(before), references(after)
    for owner, ref in sorted(a.keys() | b.keys()):
        if a.get((owner, ref)) != b.get((owner, ref)):
            changes.setdefault(owner, {}).setdefault("references", []).append(ref)
    return changes


def assigned_owners(inputs, rows):
    """Include occurrence-only and shared-passage owners in the scoped delta."""
    checked = data(inputs, "inventory_checks")
    owners = {item for item, aspect in rows if aspect in {"inventory", "dependencies"}}
    owners.update(ref["node"] for ref in checked["cross_references"]
                  if (ref["node"] + "/" + ref["candidate"]["id"], "dependency_role") in rows)
    owners.update(use["node"] for passage in checked.get("proof_passages", [])
                  if (passage["id"], "proof_passage_uses") in rows for use in passage["uses"])
    return owners


def prerequisite_changes(inputs, owners, changes):
    """Shortest navigation paths to changed prerequisite statements, never judgments."""
    if not changes:
        return {}
    nodes = unique(data(inputs, "inventory")["nodes"])
    fields = {"statement_dependencies", "context_dependencies", "source", "clauses", "new", "sources"}
    result, evidence = {}, {}
    for owner in sorted(owners & nodes.keys()):
        visited = {owner}
        queue = deque([[owner]])
        while queue:
            path = queue.popleft()
            node = nodes[path[-1]]
            edges = set(node["statement_dependencies"] + node["context_dependencies"])
            if len(path) == 1:
                edges.update(node["proof_dependencies"])
            for target in sorted((edges & nodes.keys()) - visited):
                visited.add(target)
                queue.append([*path, target])
                delta = {k: v for k, v in changes.get(target, {}).items() if k in fields}
                if delta:
                    evidence[target] = delta
                    result.setdefault(owner, []).append([*path[1:], target])
    return {"paths_from": result, "changes": evidence} if result else {}


def brief_value(value):
    """Move transport details and byte provenance to the full packet."""
    if isinstance(value, list):
        return [brief_value(row) for row in value]
    if not isinstance(value, dict):
        return value
    if "roles" in value and "type_inputs" in value:
        return {**brief_value({k:v for k,v in value.items() if k not in {"roles","type_inputs"}}),
                "type_inputs":value["type_inputs"],"roles":value["roles"]}
    if set(value) == {"span"}:
        return value["span"].split()[0]
    if {"file", "start_line", "end_line", "excerpt"} <= value.keys():
        return [f"{value['file']}:{value['start_line']}-{value['end_line']}", value["excerpt"]]
    return {k: brief_value(v) for k, v in value.items()
            if v is not None and v != [] and k not in {"source_sha256", "excerpt_sha256", "start_offset", "end_offset"}}


def index_graph_request(work, request, index):
    """Expose each checklist and issue once in the reading path, keeping the exact task."""
    task = request["task"]
    options = task["options"]
    rows = [tuple(item) for item in options["assigned_graph_rows"]]
    require(index == checklist(set(rows)) and len(rows) == len(index["rows"]),
            "Graph brief and assigned checklist disagree.")
    census = sorted(item[7:] for item, aspect in rows if aspect == "coverage" and item.startswith("census:"))
    require(options["assigned_census"] == census and task["role"] == "graph_review",
            "Graph brief and census assignments disagree.")
    brief = request["graph_brief"]
    with (work / brief).open(encoding="utf-8") as handle:
        require(json.loads(next(handle))["checklist_sha256"] == index["sha256"] and all(
            json.loads(next(handle)) == [item["id"], item["item"], item["aspect"]] for item in index["rows"]),
            "The reading brief has an incomplete or reordered checklist.")
    # The frozen assignment remains the controller's source of truth.
    # Only the native worker's launch document gets the smaller projection.
    write_json(work / "graph-assignment.json", task)
    request["graph_assignment"] = {"file": "graph-assignment.json", "sha256": digest(task),
                                   "rows": len(rows), "checklist_sha256": index["sha256"]}
    mirrored = {"assigned_graph_rows", "assigned_census", "graph_changes", "prerequisite_changes",
                "graph_prior_issues", "retained_clause_context", "reconcile_graph_nodes"}
    if options.get("instructions", "") in request["instructions"]:
        mirrored.add("instructions")
    request["task"] = {**task, "options": {k: v for k, v in options.items() if k not in mirrored}}


def write_review_brief(task, context, packet, passages):
    """Emit compact JSON lines. Each review ID retains its exact controller index."""
    rows = set(map(tuple, task.options["assigned_graph_rows"]))
    index = checklist(rows)
    lines = [{"checklist_sha256": index["sha256"], "rows": len(rows),
              "guide": "Rows are [ID,item,aspect]. Decide each ID. Every census: row needs a match or exclusion. "
                       "Pnnn points to exact TeX below. Empty fields and byte offsets are in graph-review-evidence.json. "
                       "Changes are navigation hints, never reviewer judgments. Inspect the full source for scope and context."}]
    if any("roles" in c for n in packet.get("assigned_nodes",[]) if isinstance(n,dict)
           for c in n.get("clauses",[])):
        lines[0]["guide"] += (" Independently verify each clause's body, type, provider paths, "
                              "background and check-only aids. Trace proof use to actual premises. "
                              "A permission does not establish use.")
    lines.extend([row["id"], row["item"], row["aspect"]] for row in index["rows"])
    for key in ("graph_changes", "prerequisite_changes", "retained_clause_context", "reconcile_graph_nodes"):
        if task.options.get(key):
            lines.append({key: task.options[key]})
    if task.options.get("graph_prior_issues"):
        lines.append({"prior_objections": task.options["graph_prior_issues"]})
    for key, section in packet.items():
        if not section or key == "source_bindings":
            continue
        if key == "pdf_anchors":
            section = {nid: {part: {k: v for k, v in entry.items() if k in {
                "status", "file", "start_page", "end_page", "page", "reason", "tex_label"}}
                for part, entry in location.items()} for nid, location in section.items()}
        if isinstance(section, list):
            lines.extend({key: brief_value(value)} for value in section)
        else:
            lines.append({key: brief_value(section)})
    lines.extend({pid: brief_value(span)} for pid, span in passages.items())
    if task.options.get("graph_review_scope"):
        # One-based line ranges make the long evidence navigable without
        # ingesting neighboring observations again after a local edit.
        sections = {"checklist": [2, 1 + len(rows)]}
        for number, line in enumerate(lines[1 + len(rows):], 2 + len(rows)):
            key = next(iter(line))
            name = "source_passages" if key in passages else key
            sections.setdefault(name, [number, number])[1] = number
        lines[0]["line_ranges"] = sections
    target = context.work / "graph-brief.jsonl"
    with target.open("w", encoding="utf-8") as handle:
        for line in lines:
            handle.write(json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n")
    return target.name
