"""Carry the compiled proof draft through a local edit to its evidence records."""

from copy import deepcopy
from pathlib import Path

from ..core.contracts import digest, require
from ..core.files import inside, tree_manifest, file_sha256
from ..core.schemas import obj, validate


FORMAT = "mpv-proof-delta/1"
HANDOFF = "proof-handoff.json"
TEMPLATE = "candidate-template.json"
KEYS = {"mappings": ("node",), "local_checks": ("id",), "local_goals": ("id",), "local_contexts": ("id",),
        "proof_steps": ("node", "step"), "repairs": ("id",)}


def row_key(field, row):
    return tuple(row[name] for name in KEYS[field])


def handoff(template, checked):
    """Keep exact fragments accepted by the statement compiler, with their owner."""
    audit = checked["result"]["data"]
    require(audit["ok"], "A proof handoff needs the actual checked interface snapshot.")
    project = inside(Path(checked["artifact"]), audit["project"])
    bindings = {row_key("proof_steps", row): row for row in audit["proof_step_bindings"]}
    fragments = []
    lines = {}
    for step in template["proof_steps"]:
        receipt = bindings.get(row_key("proof_steps", step))
        if not receipt or receipt["mapping"] != step:
            continue
        file = step["file"]
        if file not in lines:
            lines[file] = inside(project, file).read_text().splitlines()
        excerpt = lines[file][step["start_line"] - 1:step["end_line"]]
        require(excerpt and digest("\n".join(excerpt)) == receipt["source_sha256"],
                "A carried proof fragment differs from the compiler-checked snapshot.")
        fragments.append({"node": step["node"], "step": step["step"], "owner": receipt["owner"], "lines": excerpt})
    checked_goals = {row["id"]: row for row in audit["checked_certificates"]}
    statement_files = {row["file"] for row in template["mappings"]}
    files = {name: file_sha256(inside(project, name)) for name in sorted(statement_files)}
    return {"schema": FORMAT, "base_sha256": digest(template), "interface_receipt_sha256": checked["manifest"]["sha256"],
            "statement_files": files,
            "carried_steps": fragments, "checked_local_certificates": sorted(row["id"] for row in template["local_checks"]
                                                                            if checked_goals.get(row["id"]) == row),
            "open_premise_uses": len(audit["open_contexts"])}


def exact_return(template, checked, work, resumed):
    """A revision may use the same small delta only on the exact checked Lean and steps."""
    if (not checked or resumed.get("unaccepted_candidate") is not False or resumed.get("proof_return")
            or resumed.get("candidate") != template or not template.get("proof_steps")):
        return None
    snapshot = checked["result"]["data"]
    files = snapshot.get("source_manifest") or {}
    names = {row["file"] for field in ("mappings", "proof_steps") for row in template[field]}
    if not names <= files.keys():
        return None
    project = inside(work, template["project"])
    if tree_manifest(project) != files:
        return None
    basis = handoff(template, checked)
    if len(basis["carried_steps"]) != len(template["proof_steps"]):
        return None
    return basis


def delta_schema(full_schema, base_sha256):
    fields = {name: full_schema["properties"][name] for name in ("modules", *KEYS)}
    return obj({"schema": {"const": FORMAT}, "base_sha256": {"const": base_sha256}, "updates": obj(fields, required=[])})


def expand(value, template, basis, work, full_schema):
    """Apply explicit updates. Preserve an old proof span only on the same text."""
    validate(value, delta_schema(full_schema, basis["base_sha256"]))
    require(digest(template) == basis["base_sha256"], "The proof delta template changed after the handoff.")
    changes = value["updates"]
    result = deepcopy(template)
    if "modules" in changes:
        result["modules"] = changes["modules"]
    for field in KEYS.keys() & changes.keys():
        entries = {row_key(field, row): row for row in changes[field]}
        require(len(entries) == len(changes[field]), "Duplicate proof delta updates in " + field + ".")
        prior = {row_key(field, row): row for row in result[field]}
        result[field] = list((prior | entries).values())

    explicit = {row_key("proof_steps", row) for row in changes.get("proof_steps", [])}
    carried = {row_key("proof_steps", row): row["lines"] for row in basis["carried_steps"]}
    lines, relocated = {}, 0
    project = inside(work, result["project"])
    edited_files = {file for file, sha in basis["statement_files"].items()
                    if not (path := inside(project, file, exists=False)).is_file() or file_sha256(path) != sha}
    mapped_updates = {row["node"] for row in changes.get("mappings", [])}
    for mapping in result["mappings"]:
        if mapping["node"] not in mapped_updates and mapping["file"] in edited_files:
            # Use the ordinary named-declaration locator on edited files.
            mapping.pop("start_line", None)
            mapping.pop("end_line", None)
    for step in result["proof_steps"]:
        key = row_key("proof_steps", step)
        if key in explicit:
            continue
        excerpt = carried.get(key)
        name = step["file"]
        require(excerpt, "Supply an explicit proof-step update for " + " / ".join(key) + ".")
        if name not in lines:
            path = inside(project, name, exists=False)
            lines[name] = path.read_text().splitlines() if path.is_file() else []
        source = lines[name]
        if source[step["start_line"] - 1:step["end_line"]] == excerpt:
            continue
        matches = [index for index, line in enumerate(source) if line == excerpt[0] and source[index:index + len(excerpt)] == excerpt]
        require(len(matches) == 1, "The carried fragment moved ambiguously or changed for " + " / ".join(key) +
                ". Supply the current Lean step mapping explicitly.")
        step.update(start_line=matches[0] + 1, end_line=matches[0] + len(excerpt))
        relocated += 1
    return result, {"updated_records": sum(len(rows) for name, rows in changes.items() if name in KEYS),
                    "carried_proof_steps": len(result["proof_steps"]) - len(explicit), "relocated_proof_steps": relocated}
