"""Localize abandoned draft failures before rebuilding every section together."""
from pathlib import Path
import re

from ..core.contracts import ProcessFailure, digest, load_json, require, write_json
from ..core.files import inside, tree_manifest, verify_tree, read_json_at


def precheck(context, root, index, plan, proposal, original, warmed, cancelled):
    """A timed-out writer may have stopped midway through a Lean proof.

    Never check against an agent's binaries. Only try a single unfinished
    append with a complete controller baseline and no existing preflight.
    This can defer an addition, never promote, sign or complete it.
    """
    result, changes, error = proposal
    if (error or result.outcome != "blocked" or len(changes) != 1 or not warmed
            or cancelled() or (root / f"team-{index:02d}/section-preflight.json").exists()):
        return proposal
    relative, suffix = next(iter(changes.items()))
    if (not suffix or relative not in plan["editable"] or
            not re.fullmatch(r"PaperOrder/Section[0-9]+\.lean", relative)):
        return proposal
    from ..runtime.process import execute
    from .evidence_cache import seed
    from .evidence_recovery import failed_additions
    from .lean import prepare_project, tools_for
    folder = root / f"isolated-{index:02d}"
    project = folder / "project"
    try:
        if (prepare_project(root / "base", project, context.config) != original
                or not seed(root, project, original["sha256"], observed=warmed)):
            return proposal
        with inside(project, relative).open("ab") as stream:
            stream.write(suffix)
        files = tree_manifest(project)
        baseline = {"sha256": digest(files), "files": files}
        _, lake = tools_for(project)
        try:
            execute([str(lake), "build", "+" + relative[:-5].replace("/", ".")],
                    project, folder / "combined-build", cancelled=cancelled,
                    timeout=min(90, context.config["command_timeout_seconds"]))
        except ProcessFailure:
            verify_tree(project, baseline)
            if cancelled() or failed_additions(folder, [proposal]) != {relative}:
                return proposal
            record = {"team": index, "assignment": plan["basis_sha256"], "module": relative,
                      "source_sha256": baseline["sha256"], "candidate": digest(result.data),
                      "receipt_sha256": digest(load_json(folder / "combined-build/receipt.json")),
                      "advisory_only": True, "acceptance_inherited": False}
            write_json(folder / "deferred.json", record)
            context.emit("local_evidence_addition_failed", record)
            return result, changes, "Compiler error in an unfinished section addition. Inspect the deferred proposal."
    except (ValueError, OSError, KeyError, TypeError) as exc:
        context.emit("local_evidence_precheck_deferred", {"team": index, "reason": str(exc)[:240]})
    return proposal


def keep_text(root, plans, outcomes, questions):
    """Store the exact author text outside the Lean project, including the failed suffix.

    Only validated append-only proposals are eligible. Invalid payloads
    carry no edits out of the branch. Reusing the text requires the lead to
    edit and submit a fresh candidate against the current graph.
    """
    pending = {q["assignment"]: q for q in questions if not q["joined_as_text"]}
    for index, (plan, (result, changes, _)) in enumerate(zip(plans, outcomes, strict=True), 1):
        q = pending.get(plan["basis_sha256"])
        if not q or not changes or result.data.get("basis_sha256") != plan["basis_sha256"]:
            continue
        filename = f"deferred-{index:02d}.json"
        value = {"assignment": q["assignment"], "provisional_text_only": True,
                 "acceptance_inherited": False, "original_basis": plan["basis"],
                 "additions": {name: suffix.decode("utf-8") for name, suffix in changes.items()},
                 "candidate": result.data}
        write_json(root / filename, value)
        q["deferred_proposal"] = {"file": filename, "sha256": digest(value)}


def transfer_text(saved, work, questions):
    """Recheck the file, identity and scope before exposing any failed work to an author."""
    rows = []
    for q in questions:
        ref = q.get("deferred_proposal")
        if not ref:
            rows.append(q)
            continue
        name = ref["file"]
        require(not q["joined_as_text"] and q["acceptance_inherited"] is False
                and re.fullmatch(r"deferred-[0-9]{2,}\.json", name), "Invalid deferred evidence proposal.")
        value = read_json_at(Path(saved["artifact"]), "local-evidence/" + name)
        require(digest(value) == ref["sha256"] and value["provisional_text_only"] is True and
                value["acceptance_inherited"] is False and set(value["additions"]) <= set(q["editable"])
                and q["assignment"] == value["assignment"] == value["candidate"]["basis_sha256"],
                "The earlier author proposal or its scope has changed.")
        file = "pending-author-text/" + name
        write_json(inside(work, file, exists=False), value)
        rows.append({**q, "deferred_proposal": {**ref, "file": file}})
    return rows
