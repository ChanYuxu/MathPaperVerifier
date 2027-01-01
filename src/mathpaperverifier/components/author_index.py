"""Deterministic evidence assembly for Lean authors.

Authors choose the exact source IDs, mathematical declarations and inference
correspondence. This transport supplies no positive verification decision.
"""
from collections import defaultdict
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

from ..core.contracts import ContractError, digest, require
from ..core.files import inside, tree_manifest
from ..core.obligations import mandatory_goals
from ..core.policy import unique
from ..core.schemas import SCHEMAS, STRINGS, TEXT, arr, obj, validate
from . import premise_assignments, proof_delta
from .preflight import author_candidate_schema, statement_context_template


FORMAT = "mpv-lean-index/1"
GUIDE = (
    "Write Lean continuously. In the index, key nodes and goals by assigned source ID. "
    "Use a qualified name for a definition or open proposition, {\"proved\":\"Name\"} for a theorem serving as "
    "both target and proof, or {\"statement\":\"Target\",\"proof\":\"Proof\"} for separate declarations. "
    "Use different names for a construction witness and a proposition specifying it. Check universe scope "
    "in the parent statement and all local goals. Each step needs node, step, owner (a declaration), an exact unique "
    "fragment of Lean code in that owner, and your explanation. For repeated code, supply at_line with the "
    "absolute first line. The exact fragment must occur just once there. For a long excerpt set fragment to its first "
    "unique anchor and through to its last. Additional declarations are optional. "
    "The controller resolves files and lines and registers all original premises. For established premises "
    "give explicit premise/proposition/proof/goals bindings in premises. Never mark an unsupported use as established. "
    "Any individual step can instead be an ordinary full proof_steps row. "
    "Use full candidates for conditional/negative results, repairs, ambiguous declaration names or deletions."
)


def schema(base=None):
    def selection(witness=False):
        fields = {"statement": TEXT, "proof": TEXT}
        if witness:
            fields["construction"] = TEXT
        item = {"anyOf": [TEXT, obj({"proved": TEXT}), obj(fields, required=["statement"])]}
        return {"type": "object", "additionalProperties": item}

    step = obj({"node": TEXT, "step": TEXT, "owner": TEXT, "fragment": TEXT, "through": TEXT, "explanation": TEXT,
                "declarations": STRINGS, "at_line": {"type": "integer", "minimum": 1}},
               required=["node", "step", "owner", "fragment", "explanation"])
    full_step = SCHEMAS["proofs"]["properties"]["proof_steps"]["items"]
    fields = {"schema": {"const": FORMAT}, "modules": STRINGS, "nodes": selection(True),
              "goals": selection(), "steps": arr({"anyOf": [step, full_step]}),
              "premises": premise_assignments.SCHEMA["properties"]["bindings"]}
    if base is not None:
        fields["base_sha256"] = {"const": digest(base)}
        fields["return_response"] = obj({"history_sha256": TEXT,
                                         "answers": {"type":"object", "additionalProperties": TEXT}})
    return obj(fields, required=["schema", "nodes"] + (["base_sha256"] if base is not None else []))


def starter(base=None):
    return {"schema": FORMAT, **({"base_sha256": digest(base)} if base is not None else {}),
            "nodes": {}, "goals": {}, "premises": [], "steps": []}


def selection(record, *, goal=False):
    name = record["goal" if goal else "statement"]
    proof, witness = record.get("proof"), record.get("construction")
    if not witness and not proof:
        return name
    if not witness and proof == name:
        return {"proved": name}
    return {"statement": name, **({"proof": proof} if proof else {}), **({"construction": witness} if witness else {})}


def continued_index(candidate):
    """Re-express only a safely staged draft. The author must explicitly submit it."""
    require(not candidate.get("repairs") and
            all(row["status"] in {"defined", "pending", "proved"} for row in candidate["mappings"]) and
            all(row["outcome"] == "proved" for row in candidate["local_checks"]),
            "Negative or repaired drafts need full records.")
    result = starter()
    if candidate["modules"]:
        result["modules"] = candidate["modules"]
    result["nodes"] = {row["node"]: selection(row) for row in candidate["mappings"]}
    checks = unique(candidate["local_checks"])
    result["goals"] = {row["id"]: selection(checks.get(row["id"], row), goal=True) for row in candidate["local_goals"]}
    require(checks.keys() <= result["goals"].keys() and all(
        checks[row["id"]]["goal"] == row["goal"] for row in candidate["local_goals"] if row["id"] in checks),
        "A continued certificate must use the assigned declaration.")
    result["steps"] = deepcopy(candidate["proof_steps"])
    uses = defaultdict(list)
    for row in candidate["local_contexts"]:
        if row["id"] not in result["goals"]:
            continue
        for premise in row["premises"]:
            if premise["mode"] == "established":
                cert = premise["certificate"]
                require(cert and cert["outcome"] == "proved", "Missing continued premise evidence.")
                uses[(premise["id"], cert["goal"], cert["proof"])].append(row["id"])
    result["premises"] = [{"premise": pid, "proposition": goal, "proof": proof, "goals": goals}
                          for (pid, goal, proof), goals in uses.items()]
    return result


@lru_cache(maxsize=128)
def _declarations(text):
    from .lean import source_display_tool
    return source_display_tool().lean_declarations(text)


def catalogue(project):
    """An exact-name lexical index. Compiler locations remain authoritative."""
    names = defaultdict(list)
    for file in tree_manifest(project):
        path = Path(file)
        if path.suffix != ".lean" or path.name == "lakefile.lean" or any(p.startswith(".") for p in path.parts):
            continue
        for name, records in _declarations(inside(project, file).read_text(encoding="utf-8")).items():
            names[name].extend({**record, "file": file} for record in records)
    return names


def _one(names, name):
    rows = names.get(name, ())
    require(len(rows) == 1, "Missing or ambiguous declaration in the working Lean tree: " + name)
    return rows[0]


def _selection(value):
    if isinstance(value, str):
        return value, None, None
    if "proved" in value:
        return value["proved"], value["proved"], None
    return value["statement"], value.get("proof"), value.get("construction")


class FragmentLocationError(ContractError):
    """An exact, non-ambiguous source quote is still required from the author."""


def _step(names, row):
    from .lean import source_display_tool
    owner = row["owner"]
    decl = _one(names, owner)
    code = decl["code"]
    masked = source_display_tool().lean_mask(code)

    def anchor(fragment, line=None):
        offsets = []
        pos = code.find(fragment)
        while pos >= 0:
            offsets.append((pos, decl["start_line"] + code.count("\n", 0, pos)))
            pos = code.find(fragment, pos+1)
        hits = [pos for pos, n in offsets if line is None or n == line]
        if len(hits) != 1:
            raise FragmentLocationError(
                "Supply one unique exact Lean fragment for " + row["node"] + "/" + row["step"] + " in " + owner +
                ". Matching lines: " + str([n for _, n in offsets[:12]]) +
                ". Use the correct at_line or a longer exact quote.")
        start = hits[0]
        require(masked[start:start + len(fragment)].strip(),
                "The supplied inference fragment only contains a comment, string or whitespace.")
        return start, start + len(fragment.rstrip("\n"))

    start, end = anchor(row["fragment"], row.get("at_line"))
    if "through" in row:
        last, stop = anchor(row["through"])
        require(last >= end, "The last Lean anchor must follow the first.")
        end = stop
    begin = decl["start_line"] + code.count("\n", 0, start)
    return {"node": row["node"], "step": row["step"], "file": decl["file"], "start_line": begin,
            "end_line": begin + code.count("\n", start, end), "explanation": row["explanation"],
            "declarations": list(dict.fromkeys([*row.get("declarations", []), owner]))}


def expand(index, work, inventory, targets=None, *, template=None, handoff=None, draft_anchors=None):
    """Produce the ordinary candidate, still subject to every existing gate."""
    validate(index, schema(template))
    nodes = unique(inventory["nodes"])
    scope = set(targets if targets is not None else nodes)
    require(scope <= nodes.keys() and index["nodes"].keys() <= scope, "Unassigned manuscript node in the Lean index.")
    if template is None:
        scope = set(index["nodes"])  # partial draft
    expected = mandatory_goals(inventory, scope)
    require(index.get("goals", {}).keys() <= expected.keys(), "Unassigned local goal in the Lean index.")
    base = template if template is not None else {
        "project": "project", "modules": [], "mappings": [], "local_goals": [], "local_checks": [],
        "proof_steps": [], "local_contexts": statement_context_template(inventory, scope), "repairs": []}
    names = catalogue(inside(work, base["project"]))
    updates = {"mappings": [], "local_goals": [], "local_checks": [], "proof_steps": []}
    prior = unique(base["mappings"], "node")
    for nid, selected in index["nodes"].items():
        statement, proof, construction = _selection(selected)
        definition = nodes[nid]["kind"] == "definition"
        require(not definition or not proof, "A definition cannot claim a proof in the Lean index.")
        require(prior.get(nid, {}).get("status") not in {"conditional", "refuted"},
                "Use a complete candidate to revise a conditional or refuted mapping.")
        decl = _one(names, statement)
        if proof:
            _one(names, proof)
        if construction:
            _one(names, construction)
        updates["mappings"].append({"node": nid, "statement": statement, "proof": proof, "construction": construction,
            "status": "defined" if definition else "proved" if proof else "pending", "conditional_parameters": [],
            "conditional_goal": None, "conditional_proof": None,
            **{key: decl[key] for key in ("file", "start_line", "end_line")}})
    existing_checks = unique(base["local_checks"])
    for iid, selected in index.get("goals", {}).items():
        goal, proof, _ = _selection(selected)
        _one(names, goal)
        previous = existing_checks.get(iid)
        require(not previous or (proof and previous["outcome"] == "proved"),
                "Use a complete candidate to remove or revise a negative certificate.")
        updates["local_goals"].append({"id": iid, "goal": goal})
        if proof:
            _one(names, proof)
            updates["local_checks"].append({"id": iid, "goal": goal, "proof": proof, "outcome": "proved"})
    steps = {(nid, step["id"]) for nid in scope for step in nodes[nid]["proof_steps"]}
    for step in index.get("steps", []):
        key = step["node"], step["step"]
        require(key in steps, "Duplicate or unassigned source inference: " + "/".join(key))
        steps.remove(key)
        updates["proof_steps"].append(_step(names, step) if "owner" in step else step)

    if "modules" in index:
        updates["modules"] = index["modules"]
    elif not base["modules"]:
        updates["modules"] = (["PaperOrder"] if inside(work, base["project"] + "/PaperOrder.lean", exists=False).is_file()
                              else sorted({m["file"][:-5].replace("/", ".") for m in updates["mappings"]}))
    receipt = {}
    if handoff is not None:
        delta = {"schema": proof_delta.FORMAT, "base_sha256": index.get("base_sha256"), "updates": updates}
        candidate, receipt = proof_delta.expand(delta, base, handoff, work, author_candidate_schema(SCHEMAS["proofs"]))
    else:
        candidate = deepcopy(base)
        for field, entries in updates.items():
            if field == "modules":
                candidate[field] = entries
            else:
                rows = {proof_delta.row_key(field, row): row for row in candidate[field]}
                require(len(rows) == len(candidate[field]), "Duplicate rows in the source template: " + field)
                rows.update({proof_delta.row_key(field, row): deepcopy(row) for row in entries})
                candidate[field] = list(rows.values())
        if draft_anchors is not None:
            from .statement_anchors import refresh
            receipt.update(refresh(work,template,candidate,names,index,draft_anchors))
    uses = 0
    if index.get("premises"):
        candidate, uses = premise_assignments.expand(candidate, {"bindings": index["premises"]}, inventory, scope)
    validate(candidate, author_candidate_schema(SCHEMAS["statements"]))
    return candidate, {**receipt, "schema": FORMAT, "index_sha256": digest(index), "candidate_sha256": digest(candidate),
                       "declarations_located": len(updates["mappings"]), "goals_bound": len(updates["local_goals"]),
                       "fragments_located": sum("owner" in row for row in index.get("steps", [])),
                       "explicit_ranges": sum("file" in row for row in index.get("steps", [])), "premise_uses_bound": uses,
                       "contexts": len(candidate["local_contexts"]), "acceptance_inherited": False}
