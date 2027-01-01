"""Expand author-selected premise evidence into each original use."""
from copy import deepcopy

from ..core.contracts import load_json, require
from ..core.files import inside
from ..core.obligations import mandatory_goals, source_premises
from ..core.policy import unique
from ..core.schemas import STRINGS, TEXT, arr, obj, validate


FILENAME = "premise-bindings.json"
SCHEMA = obj({"bindings": arr(obj({"premise": TEXT, "proposition": TEXT, "proof": TEXT,
                                  "goals": {"anyOf": [STRINGS, {"const": "all_assigned_uses"}]}}))})


def expand(candidate, plan, inventory, targets):
    validate(plan, SCHEMA)
    result = deepcopy(candidate)
    requirements = mandatory_goals(inventory, targets)
    contexts = {row["id"]: unique(row["premises"]) for row in unique(result["local_contexts"]).values()}
    assigned = {iid: {row["id"]: row for row in source_premises(inventory, requirement)}
                for iid, requirement in requirements.items()}
    seen = set()
    for row in plan["bindings"]:
        premise = row["premise"]
        goals = [iid for iid, premises in assigned.items() if premise in premises] if row["goals"] == "all_assigned_uses" else row["goals"]
        require(goals and len(goals) == len(set(goals)),
                "A premise binding needs distinct assigned local goals.")
        for iid in goals:
            key = (iid, premise)
            require(key not in seen, "A premise binding names the same use twice: " + iid + " / " + premise)
            original = assigned.get(iid, {}).get(premise)
            current = contexts.get(iid, {}).get(premise)
            require(original and current, "A premise binding refers to an unassigned source use: " + iid + " / " + premise)
            require(current["mode"] != "original_hypothesis", "An original hypothesis cannot be replaced by a premise binding: " + premise)
            pair = {"id": "context:" + iid + ":" + premise, "goal": row["proposition"], "proof": row["proof"], "outcome": "proved"}
            if current["mode"] == "established":
                existing = current["certificate"]
                require(existing and all(existing[key] == pair[key] for key in ("goal", "proof", "outcome")),
                        "A premise binding conflicts with an existing certificate: " + iid + " / " + premise)
            else:
                current.update(mode="established", certificate=pair)
            seen.add(key)
    return result, len(seen)


def realize(work, candidate, inventory, targets):
    path = inside(work, FILENAME, exists=False)
    if not path.is_file():
        return candidate, 0
    return expand(candidate, load_json(path), inventory, targets)
