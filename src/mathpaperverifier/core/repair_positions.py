"""A manuscript passage and a Lean repair live in different coordinate systems."""
from pathlib import Path

from .contracts import RevisionRequired, digest, load_json, require, write_json
from .files import IGNORED, file_binding, inside
from .lean_bindings import DECLARATION_NAME
from .policy import data, payload_path, source_span, unique


POSITION_ERRORS = (OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError)


def frozen_manuscript(inputs):
    try:
        return payload_path(inputs, "intake", data(inputs, "intake")["view"])
    except POSITION_ERRORS:
        # bind_repairs produces a scoped original_source finding for each affected row.
        return None


def problem(repair, field, message, **details):
    return {"repair": repair["id"], "node": repair["node"], "step": repair["step"],
            "field": field, "message": str(message), **details}


def reject(errors, owner, work=None):
    if not errors:
        return
    nodes = sorted({error["node"] for error in errors})
    details = {"repair_position_errors": errors, "findings": [{"node": node} for node in nodes]}
    if work is not None:
        details["repair_position_check"] = "repair-position-check.json"
        write_json(work / details["repair_position_check"], {"ok": False, "errors": errors})
    first = errors[0]
    raise RevisionRequired(owner, f"{len(errors)} repair binding error(s) on {', '.join(nodes)}. "
                           f"{first['repair']} {first['field']}: {first['message']}", details=details)


def lean_file(project, name):
    relative = Path(name)
    require(relative.suffix == ".lean" and not IGNORED.intersection(relative.parts),
            "Use a .lean source file relative to the submitted project, not manuscript text or build products.")
    path = inside(project, name)
    require(path.is_file() and path.relative_to(project.resolve()).as_posix() == name,
            "Use a canonical Lean source path inside the project.")
    return path


def declaration_span(project, row):
    """Convert Lean's 1-based lines and exclusive columns to an exact source_span."""
    file = row["source_file"]
    lines = lean_file(project, file).read_text(encoding="utf-8").splitlines()
    start, left, end, right = row["source_range"]
    if right == 0:
        end -= 1
        require(1 <= end <= len(lines), "Invalid declared end of Lean source.")
        right = len(lines[end - 1])
    require(1 <= start <= end <= len(lines) and 0 <= left < len(lines[start - 1]) and
            0 < right <= len(lines[end - 1]), "Invalid compiler source range.")
    selected = "\n".join(lines[start - 1:end])
    stop = len(selected) - len(lines[end - 1]) + right
    require(left < stop, "Empty compiler source range.")
    return {"file": file, "start_line": start, "end_line": end, "offsets": {"start": left, "end": stop},
            "excerpt": selected[left:stop]}


def compiled_errors(candidate, project, rows):
    """A real Lean excerpt from a different command cannot support this proof."""
    errors = []
    for repair in candidate["repairs"]:
        name = repair["revised_proof"]
        try:
            actual = declaration_span(project, rows[name])
            span = repair["revised_source"]
            require(span["file"] == actual["file"] and
                    actual["start_line"] <= span["start_line"] <= span["end_line"] <= actual["end_line"],
                    "Use the file and lines of the actual compiled declaration.")
            offsets = source_span(span, project)["offsets"]
            if span["start_line"] == actual["start_line"]:
                require(offsets["start"] >= actual["offsets"]["start"], "Excerpt starts before the declaration.")
            if span["end_line"] == actual["end_line"]:
                lines = lean_file(project, span["file"]).read_text(encoding="utf-8").splitlines()
                preceding = sum(len(line) + 1 for line in lines[actual["start_line"] - 1:span["start_line"] - 1])
                require(preceding + offsets["end"] <= actual["offsets"]["end"], "Excerpt ends after the declaration.")
        except POSITION_ERRORS as error:
            row = rows.get(name, {})
            errors.append(problem(repair, "revised_source", f"Bind the compiled revised_proof {name}. {error}",
                                  expected_file=row.get("source_file"), expected_range=row.get("source_range")))
    return errors


def checked_catalogue(record):
    snapshot = record["result"]["data"]
    name = snapshot["catalogue_file"]
    path = inside(Path(record["artifact"]), name)
    require(snapshot.get("ok") is True and file_binding(path)["sha256"] == record["manifest"]["files"][name]["sha256"],
            "The checked declaration catalogue is missing or changed.")
    catalogue = load_json(path)
    require(catalogue.get("complete") is True and catalogue["schema_version"] == "pmr-lean-declarations/1",
            "A complete compiler catalogue is required.")
    return unique(catalogue["declarations"], "lean_name")


def derive_span(repair, mapping, checked, project, cache):
    """Only a uniquely mapped proof in an unchanged checked file is eligible."""
    require(checked, "No checked declaration mapping is available.")
    snapshot = checked["result"]["data"]
    name = repair["revised_proof"]
    matches = [row for row in snapshot["mappings"] if row.get("proof") == name]
    require(len(matches) == 1 and mapping.get("proof") == name and
            all(matches[0].get(key) == mapping.get(key) for key in ("node", "statement", "construction", "status")),
            "The revised proof does not have a unique matching checked node mapping.")
    prior = matches[0]
    if "rows" not in cache:
        cache["rows"] = checked_catalogue(checked)
    actual = cache["rows"][name]
    file = prior["proof_file"]
    require(actual["source_file"] == file and actual.get("is_proof") is True and
            file_binding(lean_file(project, file))["sha256"] == snapshot["source_manifest"][file]["sha256"],
            "The checked proof source changed or its location is unavailable.")
    span = declaration_span(project, actual)
    require((span["start_line"], span["end_line"]) == (prior["proof_start_line"], prior["proof_end_line"]),
            "The compiler range and checked node mapping disagree.")
    return span


def bind_repairs(candidate, inventory, source, project, *, owner, work=None, checked=None):
    """Validate all submitted fields together. Only explicit author null requests extraction."""
    nodes, mappings = unique(inventory["nodes"]), unique(candidate["mappings"], "node")
    errors, generated, repairs, cache = [], [], [], {}
    for row in unique(candidate["repairs"]).values():
        nid = row["node"]
        if nid not in nodes or nid not in mappings:
            errors.append(problem(row, "node", "Use an assigned manuscript node and its Lean mapping."))
            continue
        node, mapping = nodes[nid], mappings[nid]
        steps = unique(node["proof_steps"])
        if row["step"] is not None and row["step"] not in steps:
            errors.append(problem(row, "step", "Choose a registered inference on this node."))
        else:
            expected = node["source"] if row["step"] is None else steps[row["step"]]["source"]
            try:
                require(source is not None, "The frozen manuscript view is unavailable.")
                require(row["original_source"] == expected, "Copy the exact frozen node or step span, including offsets.")
                source_span(row["original_source"], source)
            except POSITION_ERRORS as error:
                errors.append(problem(row, "original_source", f"Use the registered passage in the frozen manuscript. {error}",
                                      expected_file=expected["file"], expected_lines=[expected["start_line"], expected["end_line"]]))
        try:
            if "revised_source" in row and row["revised_source"] is None and checked is not None:
                revised = derive_span(row, mapping, checked, project, cache)
                row = {**row, "revised_source": revised}
                generated.append({"repair": row["id"], "node": nid, "proof": row["revised_proof"],
                                  "declaration": source_span(revised, project)})
            else:
                revised = row["revised_source"]
                require(revised, "Supply the exact Lean span. Automatic binding requires a checked proof mapping.")
                lean_file(project, revised["file"])
                source_span(revised, project)
        except POSITION_ERRORS as error:
            errors.append(problem(row, "revised_source", f"Use an exact project-relative Lean span for {row['revised_proof']}. {error}",
                                  proof=row["revised_proof"]))
        if row["original_goal"] != mapping["statement"]:
            errors.append(problem(row, "original_goal", "Bind the original mapped statement, even for a local step.",
                                  expected_declaration=mapping["statement"], submitted=row["original_goal"]))
        invalid = [name for name in row.get("allowed_dependencies", []) if not DECLARATION_NAME.fullmatch(name)]
        if invalid:
            errors.append(problem(row, "allowed_dependencies", "List Lean declaration names, not manuscript node IDs.",
                                  invalid=invalid))
        if not set(row["steps"]) <= steps.keys():
            errors.append(problem(row, "steps", "Reference registered steps on this node."))
        if nid not in row["affected_nodes"] or not set(row["affected_nodes"]) <= nodes.keys():
            errors.append(problem(row, "affected_nodes", "Include this node and only registered manuscript nodes."))
        repairs.append(row)
    reject(errors, owner, work)
    if generated and work is not None:
        write_json(work / "repair-position-bindings.json", {"input_sha256": digest(candidate["repairs"]),
                   "checked_manifest_sha256": checked["manifest"]["sha256"], "generated": generated,
                   "mathematical_verdict": None})
    return {**candidate, "repairs": repairs} if generated else candidate
