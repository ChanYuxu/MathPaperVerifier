"""Save an interrupted proof author's scoped source as editable, unaccepted material."""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import os

from ..core.traversal import reachable, source_parents
from ..core.contracts import digest, index_by_id, load_json, require, write_json
from ..core.environment import environment_fingerprint
from ..core.files import inside, read_json_at
from ..core.schemas import SCHEMAS, validate
from ..core.store import Store
from .proof_delta import FORMAT

EVENT = "interrupted_proof_draft_saved"


def scope_binding(task, provenance, inputs, plan, handoff, checklist):
    """Bind exactly what can influence this proof, using controller-supplied evidence."""
    options = task["options"]
    reviews = options.get("local_statement_reviews")
    targets = set(options.get("target_nodes", []))
    aliases = options.get("input_aliases", {})
    if (task["role"] != "proofs" or not targets or not plan or not reviews
            or set(aliases) != {"interface_checks", "statements"} or options.get("base_job") != aliases["statements"]):
        return None
    inventory = inputs["inventory"]["result"]["data"]
    nodes = index_by_id(inventory["nodes"])
    closure = reachable(targets, lambda key: source_parents(nodes[key]))
    audit = inputs["interface_checks"]["result"]["data"]
    compiled = audit["review_inputs"]
    if not audit["ok"] or compiled["schema"] != "compiled-review-inputs/1" or not compiled["build_config"]:
        return None
    fingerprints = {}
    for nid in sorted(closure):
        record = compiled["nodes"][nid]
        fields = {key: record[key] for key in ("interface", "context", "proof", "repairs", "status")}
        if (not all(fields[key] for key in ("interface", "context", "proof", "status"))
                or not isinstance(fields["repairs"], dict) or not all(fields["repairs"].values())):
            return None
        fields["environment"] = environment_fingerprint(audit["node_bindings"][nid]["environment"])
        fingerprints[nid] = fields
    decisions = {}
    for key in reviews:
        value = inputs[key]["result"]["data"]
        if value["verdict"] != "passed" or value["findings"] or not value["checks"]:
            return None
        decisions[key] = {field: sorted(digest(row) for row in value.get(field, []))
                          for field in ("checks", "proof_assessments", "repair_decisions")}
    controls = []
    for change in provenance["context"]["rework"]:
        review = change.get("review") or {}
        affected = set(review.get("mathematical_rework_nodes") or [])
        # Only an explicitly localized statement rework may be immaterial to this proof.
        known = {"artifact", "manifest_sha256", "mathematical_rework_nodes", "mathematical_rework_nodes_by_category",
                 "peer_reviews", "source_census_recheck", "task"}
        categories = review.get("mathematical_rework_nodes_by_category") or {}
        off_scope = (set(change) <= {"event", "reason", "review", "target"} and set(review) <= known
                     and change.get("target") == options["base_job"]
                     and set(categories) == {"statement"} and set(categories["statement"]) == affected
                     and affected and affected <= nodes.keys() and not affected.intersection(closure)
                     and not review.get("source_census_recheck"))
        if not off_scope:
            controls.append(change)
    fixed = set(inputs) - set(reviews) - aliases.keys() - set(aliases.values())
    if not {"intake", "inventory", "node_plan"} <= fixed:
        return None
    if set(handoff) != {"schema", "base_sha256", "interface_receipt_sha256", "carried_steps",
                        "checked_local_certificates", "open_premise_uses", "statement_files"}:
        return None
    if handoff["interface_receipt_sha256"] != inputs["interface_checks"]["manifest"]["sha256"]:
        return None
    protected = dict(handoff)
    del protected["interface_receipt_sha256"]  # Re-issued receipts are compared above on their checked local content.
    return digest({"schema": "proof-draft-scope/1", "task": task, "request": provenance["context"]["request_sha256"],
                   "fixed_inputs": {key: provenance["inputs"][key] for key in sorted(fixed)},
                   "author": {key: plan[key] for key in ("author_key", "previous_job", "request_sha256", "session_id")},
                   "controls": controls, "source_scope": sorted(closure), "checked": fingerprints,
                   "build": compiled["build_config"], "reviews": decisions, "checklist": checklist, "handoff": protected})


def file_bytes(root, name):
    """Read regular files beneath one fixed directory, rejecting symlinks at every component."""
    import stat
    parts = Path(name).parts
    require(parts and not Path(name).is_absolute() and all(part not in {".", ".."} for part in parts),
            "Invalid relative draft path.")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        with os.fdopen(os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd), "rb") as stream:
            before = os.fstat(stream.fileno())
            require(stat.S_ISREG(before.st_mode), "A draft source must be a regular file.")
            content = stream.read()
            after = os.fstat(stream.fileno())
            require((before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
                    (after.st_size, after.st_mtime_ns, after.st_ctime_ns), "A draft source changed while being read.")
            return content
    finally:
        os.close(fd)


def context_updates(work, template, handoff, temp):
    try:
        proposal = temp / "candidate.json"
        proposal.write_bytes(file_bytes(work, "candidate.json"))
        draft = load_json(proposal)
        if draft.get("schema") != FORMAT or draft.get("base_sha256") != handoff["base_sha256"]:
            return []
        allowed = {row["id"]: sorted(p["id"] for p in row["premises"]) for row in template["local_contexts"]}
        rows = draft["updates"].get("local_contexts", [])
        if len({row["id"] for row in rows}) != len(rows):
            return []
        result = []
        for row in rows:
            validate(row, SCHEMAS["proofs"]["properties"]["local_contexts"]["items"])
            if sorted(p["id"] for p in row["premises"]) != allowed.get(row["id"]):
                return []
            if any((p["mode"] == "established") != bool(p["certificate"]) or
                   (p["certificate"] and (p["certificate"]["id"] != p["id"] or p["certificate"]["outcome"] != "proved"))
                   for p in row["premises"]):
                return []
            result.append(row)
        return result
    except (OSError, ValueError, TypeError, KeyError):
        return []


def collect(work, template, handoff, planned, temp):
    """Snapshot only assigned Lean sources and current-template local premise proposals."""
    out = temp / "proposal"
    out.mkdir()
    files = {}
    for name in sorted(set(planned) & handoff["statement_files"].keys()):
        if (Path(name).is_absolute() or ".." in Path(name).parts or
                Path(name).suffix != ".lean" or Path(name).name == "lakefile.lean"):
            continue
        content = file_bytes(work, "project/" + name)
        sha = hashlib.sha256(content).hexdigest()
        if sha != handoff["statement_files"][name]:
            destination = out / "sources" / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
            files[name] = sha
    updates = context_updates(work, template, handoff, temp)
    return out, files, updates


def save(context, basis, task, handoff, template):
    """Called after the native process terminated. The ledger binds the frozen bytes."""
    if not basis:
        return
    try:
        # Include the checked exit of this particular writer; a stale 'running' directory is insufficient.
        receipt = read_json_at(context.work, "execution/receipt.json")
        if not receipt["interrupted"] or receipt["ended"] is None or receipt["exit_code"] is None:
            return
        parent = inside(context.run, "proof-draft-checkpoints", exists=False)
        parent.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=parent) as scratch:
            out, files, updates = collect(context.work, template, handoff, task.options["planned_files"].values(), Path(scratch))
            if not files and not updates:
                return
            manifest = {"scope_sha256": basis, "attempt": context.attempt, "files": files, "local_contexts": updates}
            write_json(out / "proposal.json", manifest)
            dest = parent / context.attempt
            require(not dest.exists(), "A saved proof draft already exists for this assignment.")
            out.rename(dest)
            context.emit(EVENT, {"scope_sha256": basis, "proposal_sha256": digest(manifest),
                                 "files": len(files), "contexts": len(updates)})
    except (OSError, ValueError, KeyError, TypeError) as exc:
        context.emit("interrupted_proof_draft_unavailable", {"reason": str(exc)})


def prepare(task, context, template, handoff, checklist):
    """Expose the latest settled interruption as reading material, never as a submitted result."""
    try:
        if digest(template) != handoff["base_sha256"]:
            return None, None
        basis = scope_binding(task.json(), load_json(context.work / "controller-context.json"), context.inputs,
                              context.config.get("author_continuation"), handoff, load_json(context.work / checklist))
        if not basis:
            return None, None
        store = Store(context.run)
        with store.transaction(write=False) as db:
            old = db.execute("""SELECT p.* FROM attempts c JOIN attempts p ON p.job=c.job AND p.started<c.started
                WHERE c.id=? AND c.job=? AND c.state='running' ORDER BY p.started DESC LIMIT 1""",
                             (context.attempt, task.id)).fetchone()
            if not old or old["state"] != "interrupted" or old["ended"] is None or old["artifact"] is not None:
                return basis, None
            marker = db.execute("""SELECT json_extract(payload,'$.proposal_sha256') FROM events WHERE kind=?
                AND json_extract(payload,'$.attempt')=? AND json_extract(payload,'$.job')=?
                AND json_extract(payload,'$.scope_sha256')=? ORDER BY seq DESC LIMIT 1""",
                                (EVENT, old["id"], task.id, basis)).fetchone()
        if not marker:
            return basis, None
        source = inside(context.run, "proof-draft-checkpoints/" + old["id"])
        with TemporaryDirectory(dir=context.work) as scratch:
            temp = Path(scratch)
            proposal = temp / "proposal.json"
            proposal.write_bytes(file_bytes(source, "proposal.json"))
            manifest = load_json(proposal)
            require(digest(manifest) == marker[0] and manifest["attempt"] == old["id"]
                    and manifest["scope_sha256"] == basis, "Interrupted proof draft manifest changed.")
            for name, expected in manifest["files"].items():
                require(name in task.options["planned_files"].values() and name in handoff["statement_files"],
                        "Interrupted source is outside the active proof files.")
                content = file_bytes(source, "sources/" + name)
                require(hashlib.sha256(content).hexdigest() == expected, "Interrupted proof source changed.")
                dest = temp / "sources" / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(content)
            target = context.work / "interrupted-proof-draft"
            require(not target.exists(), "Interrupted proof suggestions already exist.")
            temp.rename(target)
        result = {"attempt": old["id"], "proposal": "interrupted-proof-draft/proposal.json",
                  "sources": ["interrupted-proof-draft/sources/" + name for name in manifest["files"]],
                  "local_contexts": len(manifest["local_contexts"]), "publication": False}
        context.emit("interrupted_proof_draft_offered", result)
        return basis, result
    except (OSError, ValueError, KeyError, TypeError) as exc:
        context.emit("interrupted_proof_draft_unavailable", {"reason": str(exc)})
        return None, None
