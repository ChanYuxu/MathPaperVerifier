"""Prepare primary evidence while source review is open. Publish no review verdict."""
from dataclasses import replace
from pathlib import Path

from ..runtime.usage import observed_usage
from .registry import AgentComponent
from ..core.contracts import (
    ComponentInfo, ContractError, Result, digest, load_json, require, write_json, receipt_pointer,
)
from ..core.files import inside, snapshot_copy, file_sha256
from ..core.policy import data, validate_candidate
from ..core.store import Store
from .literature_revision import document_names, evidence_references


def topics(inventory):
    return {group: {row["id"]: digest(row) for row in inventory[group]}
            for group in ("contributions", "problems", "nodes")}


def topic_changes(before, current):
    """Flag every different topic, including additions and removals. Never infer equivalence."""
    return {group: sorted(key for key in previous.keys() | current[group].keys()
                          if previous.get(key) != current[group].get(key))
            for group, previous in before.items()}


class LiteratureDraft(AgentComponent):
    info = ComponentInfo("history.dossier", "2", ("history.dossier",))

    def execute(self, task, context):
        # Both the early check and the later formal task use the same primary
        # evidence requirements. The source graph can change during the search.
        inventory = data(context.inputs, "inventory")
        boundary = {"inventory_sha256": context.inputs["inventory"]["manifest"]["sha256"],
                    "intake_sha256": context.inputs["intake"]["manifest"]["sha256"],
                    "acceptance_inherited": False, "ready": False}
        if (not context.config.get("check_novelty") or not (inventory["contributions"] or inventory["problems"])
                or Store(context.run).completed(only={"graph_review"})):
            return Result({**boundary, "reason": "No pending search before graph clearance."})
        agent = self.agent_for(task)
        draft = replace(task, component=task.options["agent"], role="literature",
                        options={"capability": "agent", "provisional_history": True})
        result = None
        try:
            result = agent.execute(draft, context)
            result.validate()
            require(result.outcome == "complete" and result.session_id and not result.synthetic
                    and not result.origin and not result.reused_items and not result.prior_producers,
                    "The early search did not produce a complete native candidate.")
            validate_candidate(draft, result, context)
            names = document_names(result.data)
            docs = {name: file_sha256(inside(context.work, name)) for name in names}
            write_json(context.work / "search-draft.json", result.data)
            context.emit("history_draft_prepared", {"documents": len(docs), "searches": len(result.data["searches"]),
                                                    "claims": len(result.data["claims"])})
            return Result({**boundary, "ready": True, "candidate_sha256": digest(result.data),
                           "documents": docs, "topics": topics(inventory)},
                          session_id=result.session_id, additional_sessions=result.additional_sessions, usage=result.usage)
        except (ContractError, FileNotFoundError) as error:
            # Only the optional draft fails. The ordinary literature job
            # remains obligatory and cannot be cleared by the missing draft.
            counters = observed_usage(context.work)
            context.emit("history_draft_unavailable", {"reason": str(error)})
            return Result({**boundary, "reason": str(error)},
                          session_id=result.session_id if result else counters.get("session_id"),
                          usage=result.usage if result else counters.get("usage", {}))


def _archive_reader(record, message, *, exact_path=False):
    root, files = Path(record["artifact"]), record["manifest"]["files"]

    def checked(name):
        path = inside(root, name)
        require(name in files and (not exact_path or path == root / name)
                and file_sha256(path) == files[name]["sha256"], message)
        return path

    return checked


def stage_dossier(context):
    """Copy only verified primary source bytes. No draft project enters a Lean build."""
    record = context.inputs["literature_draft"]
    packet = record["result"]["data"]
    if not packet["ready"]:
        return None
    checked_path = _archive_reader(record, "An archived literature draft file changed.")
    provenance = load_json(checked_path("controller-context.json"))
    require(provenance["task"]["id"] == "literature_draft" and not record["result"]["synthetic"]
            and record["result"]["session_id"] and packet["acceptance_inherited"] is False
            and provenance["inputs"]["inventory"]["manifest_sha256"] == packet["inventory_sha256"]
            and provenance["inputs"]["intake"]["manifest_sha256"] == packet["intake_sha256"]
            == context.inputs["intake"]["manifest"]["sha256"],
            "Draft history does not belong to this manuscript snapshot.")
    candidate = load_json(checked_path("search-draft.json"))
    require(digest(candidate) == packet["candidate_sha256"]
            and set(document_names(candidate)) == set(packet["documents"]), "Unbound literature draft.")
    return _offer(context, record, packet, candidate, checked_path)


def _offer(context, record, packet, candidate, checked_path, *, findings=None):
    files = record["manifest"]["files"]
    staged = {}
    for name, sha in packet["documents"].items():
        source = checked_path(name)
        require(files[name]["sha256"] == sha, "The primary source in the draft changed.")
        suffix = source.suffix.lower()
        if suffix not in {".pdf", ".txt", ".tex", ".html", ".htm", ".md", ".json"}:
            suffix = ".bin"
        relative = "history-documents/" + sha + suffix
        dest = inside(context.work, relative, exists=False)
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            snapshot_copy(source, dest)
        require(file_sha256(dest) == sha, "A staged primary document changed.")
        staged[name] = relative
    for row in evidence_references(candidate):
        row["file"] = staged[row["file"]]
    current = data(context.inputs, "inventory")
    updated = topic_changes(packet["topics"], _registry_topics(current) if findings is not None else topics(current))
    note = {"artifact": record["attempt"], "manifest_sha256": record["manifest"]["sha256"],
            "candidate": "editable-history.json", "changes": updated, "verdict_inherited": False,
            "comparison_projects_inherited": False}
    if findings is not None:
        note["registry_rebase"] = True
        note["queries"] = len(candidate["searches"])
        if findings:
            note["attention"] = "history-attention.json"
            write_json(context.work / note["attention"], findings)
    write_json(context.work / note["candidate"], candidate)
    write_json(context.work / "history-source-map.json", {"draft": note, "paths": staged})
    context.emit("history_draft_offered", {"documents": len(set(staged.values())),
                                          "changed": {k: len(v) for k, v in updated.items()}})
    return note


def _registry_topics(inventory):
    extra = ("citation_uses", "external_results", "materials")
    groups = {}
    for ref in inventory.get("references", []):
        groups.setdefault(ref.get("use") or ref.get("node") or "unassigned", []).append(digest(ref))
    return {**topics(inventory), **{key: {row["id"]: digest(row) for row in inventory.get(key, [])}
                                  for key in extra},
            "references": {key: digest(sorted(rows)) for key, rows in groups.items()}}


def _bound_archive(run, record, job):
    """Authenticate just the manifest and the files consumed, never the former verdict."""
    require(record and Path(record["artifact"]) == run / "artifacts" / record["attempt"]
            and not Path(record["artifact"]).is_symlink(), "Search archive is not local to this run.")
    files = record["manifest"]["files"]
    require(digest(files) == record["manifest"]["sha256"], "Archived search manifest changed.")
    checked = _archive_reader(record, "A registry-bound research file changed.", exact_path=True)
    meta = load_json(checked("controller-context.json"))
    require(meta["task"]["id"] == job and load_json(checked("component-result.json")) == record["result"],
            "Research archive does not match its original submission.")
    return meta, checked


def stage_rebased_search(context, *, store=None):
    """Recover same-run search work after a registry return, with zero review credit."""
    if (context.config.get("execution", "legacy") == "legacy" or not context.config.get("check_novelty")
            or context.config.get("novelty_mode") != "research"):
        return None
    store = store or Store(context.run)
    # The compact event projection omits full review responses and manifests.
    def archived(event):
        old = event.get("reopened", {}).get("literature", {})
        return old.get("state") == "done" or (old.get("state") == "running" and
               event.get("research_only") and event["research_only"] == old["attempt"])
    event = next((e["payload"] for e in reversed(store.rework_instructions()) if archived(e["payload"])), None)
    if not event or event["target"] != "inventory":
        return None
    old = event["reopened"]
    record = store.committed_attempt(old["literature"]["attempt"])
    if not record:
        return None
    result = record["result"]
    if (result.get("synthetic") or not result.get("session_id") or result.get("origin")
            or result["outcome"] != "complete" or result["data"].get("comparisons")):
        return None
    meta, checked = _bound_archive(context.run, record, "literature")
    current = context.inputs["intake"]
    intake = receipt_pointer(current)
    previous = meta["inputs"]
    if (meta["task"].get("role") != "literature" or previous.keys() != {"intake","inventory","inventory_checks"}
            or previous["intake"] != intake or previous["inventory"]["attempt"] == context.inputs["inventory"]["attempt"]):
        return None
    archives = {}
    for name in ("inventory", "inventory_checks"):
        ref = previous[name]
        require(old.get(name, {}).get("attempt") == ref["attempt"] and old[name]["state"] == "done",
                "Research and registry rework refer to different submissions.")
        item = store.committed_attempt(ref["attempt"])
        info, _ = _bound_archive(context.run, item, name)
        require(item["manifest"]["sha256"] == ref["manifest_sha256"] and info["inputs"]["intake"] == intake
                and (name != "inventory_checks" or info["inputs"]["inventory"] == previous["inventory"]),
                "Research archive changed scope.")
        archives[name] = item
    findings = []
    review = event.get("review") or {}
    if review.get("task") == "graph_review":
        receipt = store.revision_submission(Path(review["artifact"]).name, review["task"])
        info, _ = _bound_archive(context.run, receipt, review["task"])
        require(receipt["manifest"]["sha256"] == review["manifest"]["sha256"]
                and info["inputs"]["inventory"] == previous["inventory"],
                "Original research objections are not bound to this registry.")
        findings = [{k: row[k] for k in ("id","kind","node","use","contribution","claim") if row.get(k)}
                    for row in receipt["result"]["data"].get("findings", [])
                    if row["kind"] in {"literature", "citation"}]
    from copy import deepcopy
    candidate = deepcopy(result["data"])
    names = document_names(candidate)
    # Never surface controller files, agent transcripts or executable projects.
    if any(len(Path(name).parts) < 2 or Path(name).parts[0] in {"execution", "project", "inputs", "work"}
           or Path(name).suffix.lower() not in {".pdf", ".txt", ".tex", ".html", ".htm", ".md", ".json"}
           or any(part.startswith(".") for part in Path(name).parts) for name in names):
        return None
    packet = {"topics": _registry_topics(data(archives, "inventory")),
              "documents": {name: file_sha256(checked(name)) for name in names}}
    return _offer(context, record, packet, candidate, checked, findings=findings)
