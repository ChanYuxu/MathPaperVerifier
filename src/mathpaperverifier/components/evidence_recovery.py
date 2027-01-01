"""Salvage unaccepted draft *text* without turning interruptions into approvals."""
import re
from pathlib import Path

from ..core.contracts import ProcessFailure, Result, digest, load_json, require, write_json
from ..core.files import inside, read_json_at


def timed_proposal(context, plan, source, record, cancelled):
    """A timeout may leave a saved proposal. Never override a worker verdict.

    The controller rechecks every byte and binding. A process failure, manual
    pause, missing provenance, an unassigned edit or a changed plan cannot be
    reinterpreted as an author decision. A usable draft stays marked blocked.
    """
    from .evidence_work import additions
    work = context.work
    # Codex creates the output-last-message file when starting exec. Empty
    # and absent mean there is no final response. Even a partial response
    # with bytes is ambiguous and must never be replaced here.
    response = work / "response.json"
    if (cancelled() or record.get("synthetic") is not False or not record.get("session_id")
            or record.get("sessions") != [record["session_id"]]
            or response.is_symlink() or response.exists() and (not response.is_file() or response.stat().st_size != 0)
            or not (work / "candidate.json").is_file()):
        return None
    execution = read_json_at(work, "execution/receipt.json")
    if (execution.get("timeout") is not True or execution.get("interrupted") is not False
            or execution.get("ended") is None or execution.get("cwd") != str(work)):
        return None
    require(read_json_at(work, "evidence-plan.json") == plan, "Changed evidence scope after a timeout.")
    candidate = read_json_at(work, "candidate.json")
    edits = additions(work, work.parent / "base", plan)
    original = digest(candidate)
    candidate, value, pending = surviving_bindings(work, plan, source["result"]["data"], candidate)
    if cancelled():
        return None
    data = {"basis": plan["basis_sha256"], "candidate": digest(candidate), "files": sorted(edits),
            "nodes": len(value["mappings"]), "acceptance_inherited": False, "author_complete": False}
    if pending:
        data.update(original_candidate=original, unresolved_fragments=pending)
    write_json(work / "draft-only-recovery.json", data)
    context.emit("local_evidence_recovered", data)
    note = "Timeout. Saved draft text only."
    if pending:
        note += " Author must locate the omitted fragments: " + " | ".join(r["reason"] for r in pending)
    return Result(candidate, outcome="blocked", message=note,
                  session_id=record["session_id"], usage=record.get("usage", {})), edits, None


def surviving_bindings(work, plan, inventory, candidate):
    """Validate surviving selections. Never change the submitted record."""
    from . import author_index
    from .evidence_work import check_payload
    pending = []
    try:
        value = check_payload(work, plan, inventory, candidate)
    except author_index.FragmentLocationError:
        # The timed-out author may have saved an ambiguous quote. Never
        # choose an occurrence. Keep every unaffected explicit selection,
        # identify the open rows individually and rerun the ordinary gate.
        names = author_index.catalogue(inside(work, "project"))
        allowed = {(n["id"], s["id"]) for n in inventory["nodes"]
                   if n["id"] in candidate["index"]["nodes"] for s in n["proof_steps"]}
        selected = []
        for step in candidate["index"]["steps"]:
            key = (step["node"], step["step"])
            require(key in allowed, "Duplicate or unassigned inference in a timed-out draft.")
            allowed.remove(key)
            for name in step.get("declarations", []):
                author_index._one(names, name)
            try:
                author_index._step(names, step)
            except author_index.FragmentLocationError as error:
                pending.append({"node": key[0], "step": key[1], "original": step, "reason": str(error)})
            else:
                selected.append(step)
        require(pending, "An invalid fragment could not be localized.")
        candidate = {**candidate, "index": {**candidate["index"], "steps": selected}}
        value = check_payload(work, plan, inventory, candidate)
    return candidate, value, pending


def failed_additions(folder, candidates, *, plans=None):
    """Localize only Lean compiler errors inside an appended region.

    This selects proposals to omit on a NEW full build. It cannot approve an
    unaffected module or reinterpret an infrastructure error as a Lean error.
    """
    build = folder / "combined-build"
    if not (build / "receipt.json").is_file():
        return set()
    receipt = load_json(build / "receipt.json")
    if (receipt.get("timeout") is not False or receipt.get("interrupted") is not False
            or receipt.get("ended") is None or receipt.get("cwd") != str(folder / "project")
            or not receipt.get("exit_code")):
        return set()
    edits = {name: suffix for _, changes, err in candidates if err is None for name, suffix in changes.items()}
    bad = set()
    for log in ("stdout.jsonl", "stderr.txt"):
        with inside(build, log).open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                line = re.sub(r"\x1b\[[0-9;]*m", "", line)
                match = re.match(r"^(?:error: )?(.+?\.lean):(\d+):\d+:\s*(.*)", line)
                if not match or not (line.startswith("error: ") or match[3].startswith("error:")):
                    continue
                relative = Path(match[1])
                if relative.is_absolute():
                    if not relative.is_relative_to(folder / "project"):
                        continue
                    relative = relative.relative_to(folder / "project")
                name = relative.as_posix()
                if name not in edits:
                    continue
                if plans is not None:
                    from .evidence_parts import owner_at
                    owner = owner_at(folder,name,int(match[2]),plans,candidates)
                    if owner is not None:
                        bad.add((name,owner))
                    continue
                raw = inside(folder / "project", name).read_bytes()
                suffix = edits[name]
                if not suffix or not raw.endswith(suffix):
                    continue
                prefix = raw[:-len(suffix)]
                if len(prefix.splitlines()) < int(match[2]) <= len(raw.splitlines()) + 1:
                    bad.add(name)
    return bad


def draft_questions(plans, outcomes, summary):
    """Preserve the coauthor's instructions and the meaning of every short alias."""
    from .author_scope import partial_question
    pending = []
    for plan, (result, _, error) in zip(plans, outcomes, strict=True):
        if result.outcome == "complete" and not error and plan["basis_sha256"] not in summary.get("deferred_branches", []):
            continue
        joined = bool(summary.get("available") and not error and
                      plan["basis_sha256"] not in summary.get("deferred_branches", []))
        pending.append({"assignment": plan["basis_sha256"], "editable": plan["editable"],
                        **partial_question(plan,result,joined),
                        "outcome": result.outcome, "category": result.rework_category,
                        "reason": result.message, "guide": result.data.get("guide"), "validation_error": error,
                        "joined_as_text": joined, "acceptance_inherited": False,
                        "items": {e["key"]: e["id"] for k in ("nodes", "goals", "steps", "premises")
                                  for e in plan[k]}})
    return pending


def assemble(context, root, source, plans, outcomes, frozen, *, warmed=None):
    """Keep valid sibling proposals after a localized build failure."""
    from .evidence_work import _assemble
    from .evidence_parts import BlockConflict
    current = list(outcomes)
    excluded = []
    for attempt in range(len(plans)):
        folder = root / ("joined" if not attempt else f"joined-retry-{attempt:02d}")
        try:
            result = _assemble(context, root, source, plans, current, frozen, warmed=warmed, folder=folder)
            incomplete = [p["basis_sha256"] for p, (r, _, err) in zip(plans, current, strict=True)
                          if not err and r.outcome != "complete"]
            return {**result, "deferred_branches": excluded, "build_folder": folder.name,
                    "requires_author_confirmation": incomplete}
        except (ProcessFailure,BlockConflict) as error:
            if context.cancelled() or attempt + 1 == len(plans):
                raise
            collision = isinstance(error,BlockConflict)
            located = ({(error.file,i) for i in error.indices} if collision else
                       failed_additions(folder,current,plans=plans))
            failed = {file for file,_ in located}
            remove = sorted({i for _,i in located})
            if not remove or not any(i not in remove and not row[2] for i, row in enumerate(current)):
                raise
            for i in remove:
                result, _, _ = current[i]
                current[i] = (result, {}, str(error) if collision else
                              "Deferred after a compiler error in the appended Lean text.")
                excluded.append(plans[i]["basis_sha256"])
            reason = {"files": sorted(failed), "assignments": [plans[i]["basis_sha256"] for i in remove],
                      "failed_build": folder.name, "acceptance_inherited": False}
            if collision:
                reason.update(stage="index_expansion", duplicate_name=error.name, compiler_invoked=False)
            write_json(folder / "deferred-branches.json", reason)
            context.emit("local_evidence_build_retry", reason)
    raise ValueError("Empty evidence scopes cannot supply a proposal.")
