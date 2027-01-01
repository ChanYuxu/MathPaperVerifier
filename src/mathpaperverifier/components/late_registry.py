"""Resume a primary author who finished while the source register was unavailable.

No review, artifact, or previous job is changed. Only the same author's own
explicit Lean annotations are transferred to its one existing continuation.
"""
from pathlib import Path

from ..core.contracts import digest, load_json, require, write_json
from ..core.files import tree_manifest
from ..core.obligations import mandatory_goals
from ..core.policy import data
from . import author_capture, author_index


def _sources(manifest):
    return {name: row["sha256"] for name, row in manifest.items()
            if name.endswith(".lean") and name != "lakefile.lean"}


def missing(context):
    """Called after the normal intake, session, and primary-attempt checks."""
    cfg = context.config
    if (cfg.get("execution") != "pipelined" or cfg.get("author_mode") != "continuous"
            or not cfg.get("fresh_manuscript") or cfg.get("provisional_continuation")):
        return None
    lead = context.inputs["primary_draft"]
    packet = lead["result"]["data"]
    if (packet.get("explicit_mapping") is not False or packet.get("draft_recovered")
            or not packet.get("project_sha256") or not packet.get("native_response_complete")):
        return None
    root = Path(lead["artifact"])
    inventory = data(context.inputs, "inventory")
    manifest = tree_manifest(root / "project")
    if digest(manifest) != packet["project_sha256"]:
        return None
    files = _sources(manifest)
    reported = {}
    for row in packet["files"]:
        path = row["file"]
        name = path.removeprefix("draft-sources/")
        if (path == name or name in reported or
                lead["manifest"]["files"][path]["sha256"] != row["sha256"]):
            return None
        reported[name] = row["sha256"]
    if not files or files != reported:
        return None
    scan = author_capture.capture(root, inventory)
    index = scan["index"]
    if scan["project_sha256"] != packet["project_sha256"] or not index["nodes"]:
        return None
    # An absent tag is an open binding, never proof that a lemma is false.
    goals = mandatory_goals(inventory)
    open_goals = [key for key in goals if key not in index["goals"]]
    required = {(n["id"], t["id"]) for n in inventory["nodes"] if n["scope_role"] == "target"
                for t in n["proof_steps"]}
    steps = {(r["node"],r["step"]) for r in index["steps"]}
    if not open_goals and required <= steps:
        return None
    return {"source_sha256": digest(files), "inventory_sha256": digest(inventory),
            "index_sha256": scan["index_sha256"], "mapped_nodes": len(index["nodes"]),
            "missing_local_names": len(open_goals), "unmapped_steps": len(required - steps),
            "acceptance_inherited": False, "advisory_only": True}


def seed(context):
    """Restore annotations into an editable proposal only if the copy is exact."""
    path = context.work / "unfinished-source.json"
    if not path.is_file():
        return None
    record = load_json(path)
    link = record.get("late_registry")
    if not link:
        return None
    inventory = data(context.inputs, "inventory")
    lead = context.inputs["primary_draft"]
    require(lead["attempt"] == record["primary_attempt"]
            and context.inputs["inventory"]["attempt"] == record["provisional_source"]
            and context.inputs["inventory_checks"]["attempt"] == record["checks_attempt"]
            and digest(inventory) == link["inventory_sha256"], "The provisional author scope changed.")
    project = context.work / "project"
    require(not project.is_symlink() and digest(_sources(tree_manifest(project))) == link["source_sha256"],
            "The transferred Lean files changed.")
    scan = author_capture.capture(context.work, inventory)
    require(scan["index_sha256"] == link["index_sha256"], "The captured source markers changed.")
    _, receipt = author_index.expand(scan["index"], context.work, inventory)
    write_json(context.work / "continued-index.json", {
        "inventory_sha256": context.inputs["inventory"]["manifest"]["sha256"], "candidate":scan["index"]})
    write_json(context.work / "continued-index-handoff.json", record)
    context.emit("working_index_seeded", {**receipt, "source_attempt":lead["attempt"], "late_registry":link})
    return {"template":"continued-index.json", "handoff":"continued-index-handoff.json",
            "nodes":len(scan["index"]["nodes"]), "goals":len(scan["index"]["goals"]),
            "late_registry":link, "acceptance_inherited":False}

