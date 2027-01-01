"""Typed source change index. Hash equality is never a mathematical verdict."""
from collections import defaultdict

from ..core.traversal import reachable
from ..core.contracts import digest, require
from ..core.obligations import citation_goal_id

SCHEMA = "mpv-source-dimensions/1"


def core_closure(nodes, nid):
    """Transitive statement and context parents, excluding proof-only edges."""
    def parents(key):
        row = nodes[key]
        deps = set(row["statement_dependencies"] + row["context_dependencies"])
        require(deps <= nodes.keys(), "A core statement prerequisite is missing.")
        return deps

    return reachable([nid], parents)


def typed_bindings(evidence, parents):
    """Index just the affected source objects, with the certified intake bound.

    A local obligation includes its available premises, inference and any
    operative citation. Display coordinates never stand in for original text.
    Formal admission still checks all scoped judgments and exact Lean inputs.
    """
    review = evidence.review
    edition = review.edition["intake"]

    def bind(value):
        return digest([edition, review.exact_evidence(value)])

    use_keys, per_node, goal_use = {}, defaultdict(dict), {}
    for uid, use in review.uses.items():
        nid = use["node"]
        proof, linked = review.proof_context([], uses=[use], references=[
            ref for ref in review.by_node[nid] if ref["resolution"].get("use") == uid])
        use_keys[uid] = bind([proof, review.context({nid}, additional=linked)])
        per_node[nid][uid] = use_keys[uid]
        if use["role"] == "proof":
            for premise in [None, *use["premises"]]:
                goal_use[citation_goal_id(use, premise)] = use_keys[uid]

    own = {}
    for nid, node in review.nodes.items():
        refs = [ref for ref in review.by_node[nid] if ref["resolution"]["role"] != "proof"]
        uses = {uid: value for uid, value in per_node[nid].items() if review.uses[uid]["role"] != "proof"}
        own[nid] = bind([review.statement(node), refs, uses])
    core = {nid: digest({parent: own[parent] for parent in keys}) for nid, keys in parents.items()}

    result = {}
    for nid, node in review.nodes.items():
        steps = {row["id"]: row for row in node["proof_steps"]}
        proofs = [ref for ref in review.by_node[nid] if ref["resolution"]["role"] == "proof"]
        uses = {uid: value for uid, value in per_node[nid].items() if review.uses[uid]["role"] == "proof"}
        proof, linked = review.proof_context(node["proof_steps"], references=proofs)
        proof_keys = {parent: core[parent] for parent in set(node["proof_dependencies"]) | linked}
        goals = {}
        for goal in evidence.goals[nid]:
            gid = goal["id"]
            premises = evidence.goal_context[nid][gid]
            step = steps.get(goal.get("step"))
            refs = [row for row in proofs if (step and row["resolution"].get("local_step") == step["id"])
                    or (row["candidate"].get("source") and review.intersects(row["candidate"]["source"], goal["source"]))]
            context, involved = review.proof_context([step] if step else [], references=refs, premises=premises)
            involved.update(goal.get("allowed_dependencies", []))
            goals[gid] = bind([goal, core[nid], context, {parent: core[parent] for parent in involved}, goal_use.get(gid)])
        presentation = {field: node.get(field) for field in ("ordinal", "pdf_location", "proof_pdf_location")}
        result[nid] = {
            "statement": core[nid],
            "proof": bind([core[nid], node["proof_source"], [r for r in node["sources"] if r["role"] == "proof"],
                           proof_keys, proof, uses]),
            "goals": goals,
            "citations": per_node[nid],
            "display": digest([presentation, review.pdf_anchors.get(nid)]),
        }
    return result


def dimension_changes(before, after):
    """Classify affected items. Changes in admission status are tracked separately."""
    result = {}
    for nid in sorted(before.keys() | after.keys()):
        if nid not in before or nid not in after:
            result[nid] = {"status": "added" if nid in after else "removed"}
            continue
        old, new = before[nid], after[nid]
        changed = {key: True for key in ("statement", "proof", "display") if old[key] != new[key]}
        for key in ("goals", "citations"):
            if old[key] != new[key]:
                changed[key] = sorted(i for i in old[key].keys() | new[key].keys() if old[key].get(i) != new[key].get(i))
        if changed:
            result[nid] = changed
    return result
