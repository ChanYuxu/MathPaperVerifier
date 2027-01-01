"""Prompt the first author and both readers about statement strength.

These are small structural observations, never approval, a premise or a reason
to reject a candidate. Only the existing compiler output is inspected.
"""
from __future__ import annotations

from functools import lru_cache
import json
import re

AUTHOR = (
    " Preserve every stated conclusion in the mapped proposition or its linked construction. "
    "For a chain keep the intermediate objects and links. For specified maps expose their "
    "formulas and computation or inverse laws. Nonempty alone records existence. Local lemmas "
    "can prove such clauses but cannot silently supply missing ones. A hypothesis H is not "
    "an unconditional conclusion. Keep H in the main type and certify its exact encoding "
    "(for example as an equivalence to the source formula) before freezing its clause."
)
FEEDBACK = (
    " Inspect open_clause_targets and principal_claim_focus before freezing."
)
READER = (
    " Compare the mapped principal proposition and linked construction to all stated clauses "
    "first, separately from local certificates. Check each intermediate link and any specified "
    "maps or inverse laws. A local proof cannot silently strengthen an existence-only claim. "
    "Accept equivalent encodings when the checked interface actually entails the stated data. "
    "Distinguish proof details from claims. For hypotheses check both the main binder and "
    "that the local target can be proved without silently assuming the result. Report omissions now."
)
BLIND = (
    " Translate each principal type on its own terms. Preserve intermediate objects, each link, "
    "and the distinction between Nonempty and a witness with specified formulas. Never add facts "
    "from a separate local goal or proof body."
)

_LINK = re.compile(r"\\(?:cong|simeq|iso|isom)(?![a-zA-Z])|[≅≃]")
_MAP = re.compile(r"\b(?:explicit(?:ly)?|specified|given by)\b.{0,80}\b(?:maps?|inverses?|isomorphisms?|"
                  r"coordinates?|equivalences?)\b|\b(?:mutually )?inverse maps?\b|显式(?:给出|的)?(?:映射|同构|逆)", re.I | re.S)


def observations(inventory, targets):
    """Use only the principal statement, never infer an obligation from proof prose."""
    for node in inventory["nodes"]:
        nid = node["id"]
        if nid not in targets or node.get("kind") == "definition":
            continue
        source = node.get("source") or {}
        text = source.get("excerpt") or ""
        chain = len(_LINK.findall(text))
        explicit = bool(_MAP.search(text))
        if chain >= 2 or explicit:
            yield {"node": nid, "line": source.get("start_line"),
                   "link_markers": chain, "map_language": explicit}


def _positive_leaves(declarations):
    """Look through local Prop aliases, not hypotheses, proof terms or arbitrary arguments."""
    @lru_cache(maxsize=256)
    def diagram(name):
        row = declarations.get(name) or {}
        key = "type_expr_repr" if row.get("is_proof") else "body_expr_repr" if row.get("returns_prop") else None
        raw = row.get(key)
        if not isinstance(raw, str) or len(raw) > 2_000_000:
            return None
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and parsed.get("format") == "lean-expr-dag/1":
            return parsed
        return None

    def scan(name):
        stack = [(name, None)]
        seen, leaves = set(), []
        while stack and len(seen) < 4096:
            owner, index = stack.pop()
            graph = diagram(owner)
            if not graph:
                continue
            nodes = graph["nodes"]
            if index is None:
                index = graph["root"]
            if (owner, index) in seen:
                continue
            seen.add((owner,index))
            head = nodes[index]
            if head[0] in {"lam", "forallE", "mdata"}:
                stack.append((owner, head[2 if head[0] == "mdata" else 3]))
                continue
            args = []
            while head[0] == "app" and len(args) < 64:
                args.append(head[2])
                head = nodes[head[1]]
            if head[0] != "const":
                continue
            const = head[1].removeprefix("`")
            if const == "Nonempty" and args:
                leaves.append(owner)
            elif const == "And" and len(args) == 2:
                stack.extend((owner, arg) for arg in args)
            elif const == "Exists" and args:
                stack.append((owner,args[0]))
            elif (const in declarations and declarations[const].get("returns_prop")
                  and not declarations[const].get("is_proof")):
                stack.append((const,None))
        return leaves
    return scan


def compare(inventory, mappings, declarations):
    scan = _positive_leaves(declarations)
    found = []
    for row in observations(inventory, mappings):
        mapping = mappings[row["node"]]
        name = mapping.get("statement")
        if not name:
            continue
        try:
            leaves = scan(name)
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError):
            continue  # Missing/unsupported diagrams never yield a conclusion.
        if leaves and (row["map_language"] or len(leaves) < row["link_markers"]):
            found.append({**row, "statement":name, "linked_construction":mapping.get("construction"),
                          "nonempty_subexpressions":len(leaves), "owners":sorted(set(leaves))[:8],
                          "advisory_only":True})
    return found


_ASSUMPTION = re.compile(r"\b(?:assumptions?|hypotheses|hypothesis|suppose|assuming|assume[ds]?)\b|假设|前提", re.I)


def open_clauses(requirements, goals, checked, mappings):
    """Highlight open interfaces, without deciding which source clauses are hypotheses."""
    pending = []
    for key, requirement in requirements.items():
        if key in checked or requirement["kind"] != "statement_clause" or key not in goals:
            continue
        owner = requirement["node"]
        submitted = bool(mappings.get(owner, {}).get("proof"))
        marker = bool(_ASSUMPTION.search(requirement.get("claim", "")))
        if submitted or marker:
            pending.append({"node":owner, "check":key, "goal":goals[key]["goal"],
                            "main_proof_supplied":submitted, "assumption_language":marker})
    return ({"advisory_only":True, "targets":pending,
             "action":"Check these clause targets before interface freeze. If H is an assumption, "
                      "preserve it as a premise and certify its exact interpretation. A proof of "
                      "H ↔ formula cannot prove H unconditionally."} if pending else {})


def instructions(role):
    if role == "backtranslation":
        return BLIND
    if role in {"statement_review", "working_statement_review"}:
        return READER
    if role in {"statements", "working_draft", "evidence_draft"}:
        return AUTHOR + FEEDBACK
    if role == "primary_draft":
        return AUTHOR
    return ""
