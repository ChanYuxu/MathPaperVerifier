"""Changed inferences need author attention, never a machine-invented proof goal."""
from ..core.contracts import digest, require, write_json
from ..core.files import read_json_at


DRAFT = "step-dispositions.json"
TEMPLATE = "step-dispositions-template.json"
INSTRUCTIONS = (
    " Preflight groups all initially uncovered steps, then only changed ones. "
    "Add a precise local check for each substantive unaccounted inference. For genuine exceptions "
    "fill only the remaining rows of step-dispositions-template.json in step-dispositions.json. "
    "Use kind=shared with same-node proof check IDs in checks, or kind=connective with checks=[] "
    "for a transition without a separate obligation. Use kind=review with checks=[] when allocation "
    "needs the independent reader. Explain the mathematical uncertainty. Preflight all rows together. "
    "Every step still needs a Lean mapping and independent review.")


def _sites(inventory):
    premises = {p["id"]: p for p in inventory.get("premises", [])}
    for node in inventory["nodes"]:
        checks = {c["id"]: c for c in node["required_checks"] if c.get("kind") != "statement_clause"}
        bound = {c["step"] for c in checks.values()}
        for step in node["proof_steps"]:
            key = (node["id"], step["id"])
            refs = [premises.get(p) for p in step.get("premises", [])]
            yield key, (step, refs, step["id"] in bound, checks)


def changed_steps(before, after):
    """Check the change to a step, including its actual premise records and lost bindings."""
    old = dict(_sites(before))
    sites = {}
    for key, (step, refs, bound, checks) in _sites(after):
        if bound or (key in old and old[key][:3] == (step, refs, False)
                     and all(checks.get(k) == goal for k,goal in old[key][3].items())):
            continue
        src = step["source"]
        sites[key] = {"node": key[0], "step": key[1], "at": [src["file"], src["start_line"], src["end_line"]],
                      "binding": digest([key, step, refs, checks]), "available": sorted(checks)}
    return sites


def _answers(path, sites):
    require(path.is_file() and not path.is_symlink(), "Missing author exceptions. Use the current template.")
    rows = read_json_at(path.parent, path.name)
    require(isinstance(rows, list), "Use a list of author exceptions.")
    seen = set()
    for row in rows:
        require(isinstance(row, dict) and set(row) == {"node","step","binding","kind","checks","reason"}
                and isinstance(row["node"], str) and isinstance(row["step"], str),
                "Keep the template fields.")
        key = (row["node"], row["step"])
        site = sites.get(key)
        require(site and key not in seen and row["binding"] == site["binding"],
                f"Changed, duplicate or unrelated exception {key}. Refresh the template.")
        seen.add(key)
        ids = row["checks"]
        require(isinstance(ids, list) and all(isinstance(c, str) and c in site["available"] for c in ids)
                and len(set(ids)) == len(ids), f"{key} requires same-node proof checks.")
        require(row["kind"] in (("shared",) if ids else ("connective","review")) and isinstance(row["reason"], str)
                and row["reason"].strip() and row["reason"].strip().lower() not in ("todo", "...", "n/a", "tbd", "-"),
                f"Give the source reason for {key} and check IDs only for shared coverage.")
    require(seen == set(sites), "Address each remaining step exactly once.")
    return rows


def inspect(work, before, after, *, publish=False):
    """Structural self-check only. An author's rationale is never an independent judgment."""
    sites = changed_steps(before, after)
    if not sites:
        return {}
    if not publish:
        template = [{k: row[k] for k in ("node", "step", "binding")} |
                    {"kind": "", "checks": [], "reason": ""} for row in sites.values()]
        write_json(work / TEMPLATE, template)
    try:
        answers = _answers(work / DRAFT, sites)
    except (ValueError, OSError, RuntimeError) as exc:
        return {"ok": False, "error": str(exc), "step_exceptions": list(sites.values()),
                "step_template": TEMPLATE, "step_action": INSTRUCTIONS.strip()}
    if publish:
        write_json(work / "controller-step-dispositions.json",
                   {"source": digest(before), "inventory": digest(after), "answers": answers, "approval": False})
    return {"step_exceptions_checked": len(answers)}

