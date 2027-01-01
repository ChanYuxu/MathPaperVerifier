"""Statement/proof impact is calculated over both frozen graphs."""
from collections import deque

from .contracts import digest, index_by_id


def effective_scope(request):
    return request.get("revision_scope", "whole-paper") if request.get("scope") == "revision" else request.get("scope")


def node_fingerprints(node, inventory):
    def content(span):
        return span["excerpt"] if span else None
    statement = {key: node.get(key) for key in ("kind", "statement_dependencies", "context_dependencies", "clauses", "risks")}
    statement["source"] = content(node["source"])
    statement["sources"] = [{"role": row["role"], "text": content(row["span"])} for row in node.get("sources", []) if row["role"] != "proof"]
    # Positions are provenance, not mathematical changes. Keep all actual text,
    # clauses and risk evidence while separately reporting locator movement.
    for key in ("clauses", "risks"):
        statement[key] = [{**{k: v for k, v in row.items() if k != "source"}, "source": content(row["source"])} for row in node.get(key, [])]
    proof = {"source": content(node.get("proof_source")), "scope_role": node.get("scope_role"), "dependencies": node["proof_dependencies"],
             "steps": [{**{k: v for k, v in row.items() if k != "source"}, "source": content(row["source"])} for row in node["proof_steps"]],
             "checks": [{**{k: v for k, v in row.items() if k != "source"}, "source": content(row["source"])} for row in node["required_checks"]],
             "uses": [{**{key: value for key, value in row.items() if key != "source"}, "source": content(row["source"])}
                      for row in inventory["citation_uses"] if row["node"] == node["id"] and row["role"] == "proof"]}
    refs = [{key: value for key, value in row.items() if key not in {"source", "id"}} for row in inventory.get("references", []) if row["node"] == node["id"]]
    statement["references"] = [row for row in refs if row["role"] == "statement"]
    proof["references"] = [row for row in refs if row["role"] == "proof"]
    referenced = {pid for step in node["proof_steps"] for pid in step["premises"]}
    referenced.update(pid for row in inventory["citation_uses"] if row["node"] == node["id"] for pid in row.get("context", []))
    authored_premises = [row for row in inventory.get("premises", [])
                       if row["node"] == node["id"] or row.get("supporting_sources") and row["id"] in referenced]
    context = [{**{key: value for key, value in row.items() if key != "source"}, "source": content(row["source"])}
               for row in authored_premises]
    support_locators = {}
    for record, original in zip(context, authored_premises, strict=True):
        if supporting := original.get("supporting_sources"):
            record["supporting_sources"] = [{**entry, "source": content(entry["source"])} for entry in supporting]
            support_locators[record["id"]] = [entry["source"] for entry in supporting]
    proof["local_context"] = context
    # Local Lean goals have a source-facing statement of their own. A changed
    # check/context must reopen its semantic review even when the paper theorem
    # and the previously compiled goal type happen to be byte-identical.
    check_steps = {row.get("step") for row in node["required_checks"]}
    goal_sources = {"checks": proof["checks"], "context": context,
                    "steps": [row for row in proof["steps"] if row["id"] in check_steps]}
    if any("roles" in c for c in statement["clauses"]):
        goal_sources["clause_roles"] = []
        for c in statement["clauses"]:
            roles = c["roles"]
            goal_sources["clause_roles"].append([c["id"],c["check"],c["type_inputs"],roles])
            c["roles"] = {k:v for k,v in roles.items() if k!="check_only"}
        proof["check_only"] = [[cid,r["check_only"]] for cid,_,_,r in goal_sources["clause_roles"]]
    locators = {key: node.get(key) for key in ("source", "sources", "proof_source", "pdf_location", "proof_pdf_location")}
    if support_locators:
        locators["premise_support"] = support_locators
    return {"statement": digest(statement), "proof": digest(proof),
            "goal_sources": digest(goal_sources), "locator": digest(locators)}


def impact(before, after, *, environment_changed=False, source_unknown=False, lean_before=None, lean_after=None):
    old = index_by_id(before.get("nodes", []))
    new = index_by_id(after["nodes"])
    old_fp = {nid: node_fingerprints(node, before) for nid, node in old.items()}
    new_fp = {nid: node_fingerprints(node, after) for nid, node in new.items()}
    seeds, moved = {}, []
    for nid in sorted(old.keys() | new.keys()):
        if nid not in old or nid not in new:
            for dimension in ("statement", "proof"):
                seeds[(nid, dimension)] = "added" if nid not in old else "removed"
        else:
            for dimension in ("statement", "proof"):
                changed = old_fp[nid][dimension] != new_fp[nid][dimension]
                if lean_before is not None and lean_after is not None:
                    changed |= lean_before.get(nid, {}).get(dimension) != lean_after.get(nid, {}).get(dimension)
                if changed:
                    seeds[(nid, dimension)] = "source_or_lean_changed"
            if old_fp[nid]["locator"] != new_fp[nid]["locator"]:
                moved.append(nid)
    if environment_changed or source_unknown:
        for nid in new:
            for dimension in ("statement", "proof"):
                seeds[(nid, dimension)] = "environment_changed" if environment_changed else "incomplete_baseline"
    reverse = {}
    for label, graph in (("baseline", old), ("current", new)):
        for nid, node in graph.items():
            for parent in node["statement_dependencies"] + node.get("context_dependencies", []):
                for target in ("statement", "proof"):
                    reverse.setdefault((parent, "statement"), []).append(((nid, target), label))
            reverse.setdefault((nid, "statement"), []).append(((nid, "proof"), label))
            for parent in node["proof_dependencies"]:
                for dimension in ("statement", "proof"):
                    reverse.setdefault((parent, dimension), []).append(((nid, "proof"), label))
        # A change to the containing statement can change the interpretation
        # of a cited part. This review path is not a Lean dependency edge.
        for ref in (before if label == "baseline" else after).get("references", []):
            if ref.get("label_owner") and ref["role"] in {"statement", "proof"}:
                reverse.setdefault((ref["label_owner"], "statement"), []).append(((ref["node"], ref["role"]), label))
    paths, queue = {}, deque()
    for vertex, reason in sorted(seeds.items()):
        paths[vertex] = {"node": vertex[0], "dimension": vertex[1], "trigger": vertex[0], "reason": reason,
                         "path": [{"node": vertex[0], "dimension": vertex[1]}], "graph": "direct"}
        queue.append(vertex)
    while queue:
        vertex = queue.popleft()
        for child, graph in reverse.get(vertex, []):
            if child in paths:
                continue
            paths[child] = {**paths[vertex], "node": child[0], "dimension": child[1], "graph": graph,
                            "path": paths[vertex]["path"] + [{"node": child[0], "dimension": child[1]}]}
            queue.append(child)
    selected = [value for (nid, _), value in sorted(paths.items()) if nid in new]
    literature = []
    for field, dimension in (("citation_uses", "citation"), ("contributions", "contribution")):
        previous, current = (index_by_id(source.get(field, [])) for source in (before, after))
        for iid in sorted(previous.keys() | current.keys()):
            if previous.get(iid) != current.get(iid):
                literature.append({"node": iid, "dimension": dimension, "reason": "literature_record_changed",
                                   "before": previous.get(iid), "after": current.get(iid)})
    return {"schema": "mpv-change-impact/2", "baseline": bool(old), "source_unknown": source_unknown,
            "environment_changed": environment_changed, "added": sorted(new.keys() - old.keys()),
            "removed": sorted(old.keys() - new.keys()), "locator_changes": moved,
            "statement": [row for row in selected if row["dimension"] == "statement"],
            "proof": [row for row in selected if row["dimension"] == "proof"],
            "literature": literature, "source_fingerprints": new_fp,
            "removed_paths": [value for (nid, _), value in sorted(paths.items()) if nid not in new]}


def revision_items(plan):
    if not plan["baseline"]:
        return set()
    return {(row["node"], dimension) for dimension in ("statement", "proof") for row in plan[dimension]} | {
        (row["node"], row["dimension"]) for row in plan["literature"] if row.get("after") is not None}
