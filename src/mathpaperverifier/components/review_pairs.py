"""Line-indexed original and Lean evidence for one assigned review.

No interpretation or verdict is generated here. The ordinary assignment,
frozen project and compiled packet remain authoritative. A blind translation
worker must never have a manuscript pairing.
"""
from pathlib import Path

from ..core.contracts import canonical, digest, require
from ..core.files import inside, file_sha256
from ..core.obligations import mandatory_goals
from ..core.policy import data, payload_path, unique


NAME = "review-pairs.jsonl"


def _reading_index(inputs, section, field):
    if "backtranslation" not in inputs:
        return {}
    return unique(data(inputs, "backtranslation").get(section, []), field)


def _join_reading(lean, reading, field):
    if reading is None:
        return {}
    require(lean and reading[field] == lean[field], "Stale blind translation in the reading view.")
    return {"blind_reading": reading["natural_language"]}


def _declaration(row):
    if not row:
        return None
    return {name: row[name] for name in ("statement", "goal", "lean", "type", "construction")
            if row.get(name) is not None}


def paired_rows(task, inputs):
    """Exact source, typed target and, when assigned, the checked step range."""
    role = task.role
    require(role in {"statement_review", "proof_review"}, "Only a source-facing review can pair evidence.")
    proof = role == "proof_review"
    key = "proof_checks" if proof else "interface_checks"
    inventory, checked = data(inputs, "inventory"), data(inputs, key)
    require(checked.get("ok") is True, "Missing compiler receipt for the paired source view.")
    targets = set(task.options["target_nodes"])
    nodes = {row["id"]:row for row in inventory["nodes"] if row["id"] in targets}
    require(targets and targets == nodes.keys(), "Unassigned source in the paired review.")
    requirements = mandatory_goals(inventory, targets)
    readings, local = {}, {}
    if not proof and task.options.get("statement_review_part") != "direct":
        readings = _reading_index(inputs, "translations", "node")
        local = _reading_index(inputs, "local_translations", "id")
    packet = checked["lean_packet"]
    mapped = unique([r for r in checked.get("mappings", []) if r["node"] in targets], "node")
    bindings = {}
    if proof:
        for binding in checked.get("proof_step_bindings", []):
            item = binding["node"],binding["step"]
            if item[0] in targets:
                require(item not in bindings, "Ambiguous inference in the paired review.")
                bindings[item] = binding
    files = {}

    def snippet(where):
        name = where["file"]
        if name not in files:
            project = payload_path(inputs, key, checked["project"])
            path = inside(project,name)
            expected = checked["source_manifest"][name]["sha256"]
            require(file_sha256(path) == expected, "Paired Lean file was modified.")
            lines = path.read_text(encoding="utf-8").splitlines()
            require(file_sha256(path) == expected, "Paired Lean file changed while reading.")
            files[name] = lines
        first, last = where["start_line"], where["end_line"]
        require(1 <= first <= last <= len(files[name]), "Invalid source lines in the paired review.")
        return "\n".join(files[name][first-1:last])

    for nid, node in nodes.items():
        declaration = packet["nodes"].get(nid)
        head = {"node":nid, "statement":node["source"], "clauses":node["clauses"],
                "compiled":_declaration(declaration),
                **_join_reading(declaration, readings.get(nid), "statement")}
        if record := mapped.get(nid):
            require(declaration and declaration["statement"] == record["statement"],
                    "The mapped declaration is not the compiled statement.")
            head["statement_location"] = {k:record[k] for k in ("file","start_line","end_line")}
            if proof and record.get("proof") and record.get("proof_file"):
                location = {k:record["proof_" + k] for k in ("file","start_line","end_line")}
                head["proof_declaration"] = {"name":record["proof"], "location":location}
                if location != head["statement_location"] or record["proof"] != record["statement"]:
                    head["proof_declaration"]["lean"] = snippet(location)
        if proof and node.get("proof_source"):
            head["written_proof"] = node["proof_source"]
        yield head
        for gid, requirement in requirements.items():
            if requirement["node"] != nid:
                continue
            item = packet["local_goals"].get(gid)
            yield {"node":nid, "obligation":requirement, "compiled":_declaration(item),
                   **_join_reading(item, local.get(gid), "goal")}
        if proof:
            for step in node["proof_steps"]:
                binding = bindings.get((nid, step["id"]))
                entry = {"node":nid, "source_step":step, "mapped_step":None}
                if binding:
                    location = binding["mapping"]
                    require((location["node"],location["step"]) == (nid,step["id"]), "Wrong inference owner.")
                    fragment = snippet(location)
                    require(digest(fragment) == binding["source_sha256"], "Proof snippet differs from its receipt.")
                    entry["mapped_step"] = {"owner":binding["owner"], "location":location, "lean":fragment}
                yield entry


def attach(task, context, request):
    if task.role not in {"statement_review","proof_review"} or not task.options.get("target_nodes"):
        return
    key = "proof_checks" if task.role == "proof_review" else "interface_checks"
    if key not in context.inputs or "inventory" not in context.inputs:
        return
    path = Path(context.work) / NAME
    try:
        chunks, ranges = [], {}
        for line, row in enumerate(paired_rows(task, context.inputs),1):
            chunks.append(canonical(row) + b"\n")
            ranges.setdefault(row["node"], [line,line])[1] = line
        require(not path.is_symlink() and not path.exists(), "Unexpected paired evidence file.")
        path.write_bytes(b"".join(chunks))
        request["paired_review"] = {"file":NAME, "ranges":ranges, "sha256":file_sha256(path)}
        request["instructions"] += (
            "\nUse review-pairs.jsonl for each assigned original and its actual typed declaration. "
            "Line ranges in paired_review are inclusive. A null record is missing evidence. "
            "Author explanations are proposals only. Read the linked premises, dependencies, code, full source "
            "and relevant bodies for all required judgments. Decide every review ID independently.")
    except (ValueError,TypeError,KeyError,OSError,IndexError) as error:
        # Never silently replace a missing row by a corresponding-looking
        # neighboring declaration. Preserve the full ordinary packet.
        context.emit("review_pairs_unavailable", {"role":task.role,"reason":str(error)[:240]})
