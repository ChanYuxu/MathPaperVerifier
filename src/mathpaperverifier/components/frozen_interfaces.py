"""Readable frozen boundaries; only actual compiler bindings decide drift."""
import json
from pathlib import Path

from ..core.contracts import RevisionRequired, digest, write_json
from ..core.files import inside, read_json_at


def interface_expression(raw):
    """Ignore only generated instance binder names in the extractor's DAG."""
    if not isinstance(raw, str) or not raw.startswith("{"):
        return raw
    try:
        expr = json.loads(raw)
    except ValueError:
        return raw
    if not isinstance(expr, dict) or expr.get("format") != "lean-expr-dag/1":
        return raw
    changed = False
    for node in expr["nodes"]:
        if node[0] not in {"lam", "forallE"} or node[-1] != "Lean.BinderInfo.instImplicit":
            continue
        name = node[1]
        # Bound references use de Bruijn indices. These names carry the
        # elaborator's module-specific hygiene context, not a named interface.
        if all(fragment in name for fragment in ('«_@».', '"_hygCtx"', '"_hyg"')):
            node[1] = None
            changed = True
    return expr if changed else raw


def definitions(saved):
    audit = saved["result"]["data"]
    root = Path(saved["artifact"])
    catalogue = read_json_at(root, audit["catalogue_file"])
    project = inside(root, audit["project"])
    mapped = {name for row in audit["mappings"] for name in (row["statement"], row.get("construction")) if name}
    from .lean import declaration_source
    output = []
    for row in catalogue["declarations"] + catalogue.get("inspected_declarations", []):
        name = row["lean_name"]
        if (name not in audit["signature"]["declarations"] or row.get("is_proof")
                or row["module"] not in catalogue["modules"] or not row.get("source_file") or not row.get("source_range")):
            continue
        output.append({"name": name, "file": row["source_file"], "range": row["source_range"],
                       "source_mapped": name in mapped, "code": declaration_source(project, row)})
    return output


def write_index(saved, work):
    rows = definitions(saved)
    path = work / "frozen-declarations.json"
    write_json(path, {"signature_sha256": saved["result"]["data"]["signature"]["sha256"],
                     "approved_project": str(inside(Path(saved["artifact"]), saved["result"]["data"]["project"])),
                     "instructions": "Preserve the actual types and definition bodies of approved declarations. Source files and ranges refer to approved_project. Keep each mapped paper statement in its approved file. Line numbers may move. Append helpers and proofs. Moving code between modules can change generated instance and numeral proofs. Check the dependency changes returned by compiled preflight. Restore accidental edits or request statement rework for any necessary change.",
                     "definitions": [{key: value for key, value in row.items() if key != "code" or row["source_mapped"]} for row in rows]})
    return path.name


def source_changes(saved, project):
    """Advisory source locations, never a type/body equality verdict.

    Formatting, documentation and moving a definition can change its source
    fragment without changing its actual Lean type or body. Both unchanged and
    changed fragments still require the actual compiler comparison.
    """
    texts, changes = {}, []
    for row in definitions(saved):
        if not row["source_mapped"]:
            continue
        if row["file"] not in texts:
            path = inside(project, row["file"], exists=False)
            texts[row["file"]] = path.read_text() if path.is_file() else ""
        if row["code"] not in texts[row["file"]]:
            changes.append({"name": row["name"], "file": row["file"], "old_range": row["range"],
                            "old_code": row["code"], "old_code_sha256": digest(row["code"]),
                            "issue": "frozen_source_fragment_changed", "mathematical_equivalence_decided": False})
    return changes


def placement_changes(inputs, rows, *, preview=False):
    """A type can survive moving a paper item into a helper or a different section."""
    changes = []
    for key, part, field in (("interface_checks", "statement", "file"), ("proof_checks", "proof", "proof_file")):
        if key not in inputs:
            continue
        for binding in inputs[key]["result"]["data"].get("mappings", []):
            name, expected = binding.get(part), binding.get(field)
            if not name or not expected:
                continue
            actual = rows.get(name, {}).get("source_file")
            if preview and not actual:
                continue  # Advisory queries may return only a slice of the current environment.
            if expected != actual:
                changes.append({"node": binding["node"], "part": part, "declaration": name,
                                "expected_file": expected, "actual_file": actual})
    return changes


def signature_changes(before, after):
    declarations = [{"name": name, "before": before["declarations"].get(name), "after": row}
                    for name, row in after["declarations"].items() if before["declarations"].get(name) != row]
    imports = [name for name, value in before["environment"]["imports"].items()
               if after["environment"]["imports"].get(name) != value]
    runtime = [key for key in ("toolchain", "executables") if before["environment"][key] != after["environment"][key]]
    return {"declarations": declarations, "existing_imports": imports, "runtime": runtime}


def reject_compiled_changes(work, category, differences, moved, affected, phase, plan, targets, mappings, rows):
    """Report concurrent errors on one build, including the new proof's own destination.

    A new library target can change the build context of every statement.
    Its presence must not hide the particular proof that was misplaced.
    The locations assembled here can only reject, never rebind a declaration.
    """
    from .preflight import check_layout, expected_files

    details = {"compiled": True}
    notes, placements = [], list(moved)
    if phase:
        positions = [{**m, "file": rows.get(m["statement"], {}).get("source_file"),
                      "proof_file": rows.get(m.get("proof"), {}).get("source_file")} for m in mappings]
        try:
            check_layout(positions, expected_files(plan, targets, phase), phase, work)
        except RevisionRequired as err:
            notes.append(str(err))
            details["source_layout"] = err.details["source_layout"]
            seen = {(x["node"], x["declaration"], x["expected_file"]) for x in placements}
            placements.extend(x for x in err.details["layout_errors"]
                              if (x["node"], x["declaration"], x["expected_file"]) not in seen)
    if moved:
        details["frozen_location_changes"] = "frozen-location-changes.json"
        write_json(work / details["frozen_location_changes"], {"compiled": True, "moved": moved})
        notes.append("Mapped declarations left their approved files. Restore the public declarations in the "
                     "original paper files, factoring out shared helpers only. " + ", ".join(
                         f"{x['declaration']}: {x['actual_file']} -> {x['expected_file']}" for x in moved[:6]))
    if placements:
        details["layout_errors"] = placements
    if any(differences.values()):
        details.update(frozen_interfaces_match=False, interface_freeze_diff="interface-freeze-diff.json")
        write_json(work / details["interface_freeze_diff"], {"compiled": True, **differences})
        notes.append("The candidate changed frozen declarations or existing imports: " +
                     ", ".join([r["name"] for r in differences["declarations"]] +
                               differences["existing_imports"] + differences["runtime"]) + ".")
    if affected:
        details["reviewed_interface_changes"] = "reviewed-interface-changes.json"
        write_json(work / details["reviewed_interface_changes"],
                   {"compiled": True, "changes": affected, "mapped_moves": moved})
        if any(x["build_configuration_changed"] for x in affected):
            notes.append("Build configuration changed. Restore the frozen Lake files and toolchain.")
        notes.append(f"{len(affected)} reviewed statement inputs changed. Check reachable helpers and their "
                     "modules in reviewed-interface-changes.json.")
    if affected or placements:
        details["findings"] = [{"node": nid} for nid in sorted({x["node"] for x in placements + affected})]
    notes.append("Restore the approved snapshot or explicitly request statement rework with a mathematical rationale.")
    raise RevisionRequired(category, " ".join(notes), details=details)


def preview_changes(frozen, rows):
    """Use the final interface binding algorithm on the actual draft rows."""
    from .lean import interface_binding

    changed = []
    for name, before in frozen.items():
        row = rows[name]
        after = interface_binding(row)
        if after != before:
            removed = set(before.get("dependencies", ())) - set(after["dependencies"])
            added = set(after["dependencies"]) - set(before.get("dependencies", ()))
            changed.append({"declaration": name, "file": row.get("source_file"), "range": row.get("source_range"),
                            "dependencies_removed": sorted(removed), "dependencies_added": sorted(added),
                            "compare": "type and its expansion" if row.get("is_proof")
                                       else "type, its expansion and the actual definition body"})
    return changed
