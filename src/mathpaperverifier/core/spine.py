"""Separate mathematical order, provisional scheduling and physical proof placement."""
from .traversal import walk
from .contracts import digest, require, index_by_id


def statement_spine(inventory, required=()):
    """A scheduling projection only. Never treat it as an approval or a scope cut."""
    rows = inventory["nodes"]
    nodes = index_by_id(rows)
    require(len(nodes) == len(rows), "Duplicate spine owner.")
    roots = set(required)
    roots.update(n for row in inventory.get("scope_resolution", ()) for n in row["nodes"])
    roots.update(r["id"] for r in rows if r.get("main_result") or r["kind"] in
                 {"definition", "theorem", "lemma", "proposition", "corollary"})
    if not roots:
        roots.update(nodes)
    def parents(key):
        require(key in nodes, "Unknown statement prerequisite: " + key)
        return nodes[key]["statement_dependencies"]

    selected = set(walk(roots, parents))
    edges = sorted([key, dep] for key in selected for dep in nodes[key]["statement_dependencies"])
    # A stable adjacency list does not imply identical hypotheses or definitions.
    statements = {k: digest({f: nodes[k].get(f) for f in (
        "kind", "label", "scope_role", "source", "clauses", "statement_dependencies",
        "context_dependencies", "parent_item", "main_result")}) for k in sorted(selected)}
    return {"schema": "mpv-statement-spine/1", "candidate_only": True,
            "roots": sorted(roots), "nodes": sorted(selected), "edges": edges,
            "topology": digest([sorted(selected), edges]), "statements": statements,
            "later": sorted(nodes.keys() - selected)}


def proof_placement(inventory):
    """Propagate earliest feasible paper-order proof slots. Never rewrite source rows.

    Uses of proved facts need the producer's proof, whereas a type reference
    needs only its declaration. A definition has no separate proof file.
    """
    nodes = index_by_id(inventory["nodes"])
    rank = {r["id"]: r["ordinal"] for r in inventory.get("sections", ())}
    if not rank:
        return {}
    current = {k: n.get("proof_section") or n["section"] for k, n in nodes.items()}
    planned = dict(current)
    consumers = {k: set() for k in nodes}
    for k, n in nodes.items():
        if n["kind"] == "definition" and not n.get("proof_source"):
            planned[k] = n["section"]
            continue
        parts = [current[k], n["section"]]
        parts.extend(nodes[d]["section"] for d in n.get("statement_dependencies", ()))
        planned[k] = max(parts, key=rank.__getitem__)
        for d in n.get("proof_dependencies", ()):
            consumers[d].add(k)
    pending = list(nodes)
    while pending:
        dep = pending.pop()
        for k in consumers[dep]:
            if rank[planned[k]] < rank[planned[dep]]:
                planned[k] = planned[dep]
                pending.append(k)
    return {k: planned[k] for k in sorted(nodes) if planned[k] != current[k]}


def execution_rows(inventory, moves):
    """Only the engineering plan receives projected destinations."""
    return [dict(n, proof_section=moves[n["id"]]) if n["id"] in moves else n
            for n in inventory["nodes"]]


def layout_rows(inventory):
    return execution_rows(inventory, proof_placement(inventory))
