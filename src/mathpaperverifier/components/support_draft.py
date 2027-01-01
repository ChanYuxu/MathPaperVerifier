"""Optional Lean source exploration, isolated from accepted paper evidence."""
from dataclasses import replace
from pathlib import Path
import shutil

from ..core.continuity import proof_return, proof_return_binding
from ..runtime.usage import observed_usage
from .registry import AgentComponent
from ..core.contracts import (
    ComponentInfo, Context, ContractError, Interrupted, Result, Task, digest, load_json, require, write_json,
)
from ..core.files import inside, tree_manifest, file_sha256
from ..core.policy import data, payload_path
from ..core.schemas import SCHEMAS, validate

DRAFT_ROLES = ("support_draft", "primary_draft", "interface_draft", "working_draft")


def provisional_continuation(run, task, completed, config):
    """During inventory repair only, use a verified in-run snapshot for unfinished work."""
    if (task.id != "working_draft" or not task.options.get("resume_unfinished")
            or not task.options.get("snapshot_inventory") or config.get("author_mode") != "continuous"
            or config.get("execution_profile") != "prompt-paced"
            or {"inventory","inventory_checks","graph_review"} & completed.keys()
            or not {"intake","primary_draft"} <= completed.keys()):
        return {}
    lead = completed["primary_draft"]["result"]
    draft = lead["data"]
    working, evidence = draft.get("working_statements") or {}, draft.get("local_evidence") or {}
    if (not lead.get("session_id") or lead.get("synthetic") or lead.get("origin")
            or not (draft.get("native_response_complete") or proof_return(lead)) or not draft.get("available")
            or not draft.get("continuous") or not draft.get("source_only")
            or draft.get("acceptance_inherited") is not False
            or draft.get("intake_sha256") != completed["intake"]["manifest"]["sha256"]
            or not ((working and working.get("complete") is not True) or working.get("pending_proofs")
                    or evidence.get("requires_author_confirmation") or proof_return(lead))):
        return {}
    from .evidence_work import latest_basis
    from .lead_cache import UNAVAILABLE
    context = Context(run,run,"working_draft",config,{"intake":completed["intake"]},
                      lambda:False,lambda *_:None)
    try:
        if pair := latest_basis(context):
            return {"inventory":pair[0],"inventory_checks":pair[1]}
    except UNAVAILABLE:
        # A missing snapshot must never be treated as a ready assignment.
        pass
    return {}


def open_work(context):
    """The same writer can finish a partial join during independent graph review.

    Do not schedule an optional new turn once the actual handoff is ready.
    Only an in-run committed writer with substantive unfinished work qualifies.
    """
    from ..core.store import Store
    pending = unfinished(context)
    if pending and not Store(context.run).completed(only={"graph_review"}):
        return pending
    return None


def unfinished(context):
    """Eligibility on the exact output of the lead, independent of scheduling."""
    saved = context.inputs["primary_draft"]
    result, continuation = saved["result"], context.config.get("author_continuation") or {}
    draft = result["data"]
    if (not result.get("session_id") or result.get("origin") or result.get("synthetic")
            or not draft.get("available") or not (draft.get("native_response_complete") or proof_return(result))
            or not draft.get("source_only") or draft.get("acceptance_inherited") is not False
            or not draft.get("continuous") or not draft.get("files")
            or draft.get("intake_sha256") != context.inputs["intake"]["manifest"]["sha256"]
            or continuation.get("session_id") != result["session_id"]
            or continuation.get("previous_attempt") != saved["attempt"]
            or continuation.get("primary_draft_sha256") != saved["manifest"]["sha256"]):
        return None
    source = context.inputs["inventory"]
    checked = data(context.inputs,"inventory_checks")
    if not checked.get("ok"):
        return None
    binding, evidence = draft.get("working_statements") or {}, draft.get("local_evidence") or {}
    returned = proof_return(result)
    late = None
    if not evidence and not binding and not returned:
        from .late_registry import missing
        try:
            late = missing(context)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            # No optional work from incomplete, changed, or ambiguous evidence.
            return None
        if not late:
            return None
    reasons = ["open_proof_return"] if returned else []
    if evidence.get("requires_author_confirmation"):
        reasons.append("author_questions")
    if late:
        reasons.append("late_registry")
    elif binding.get("complete") is not True:
        reasons.append("unfinished")
    elif binding.get("pending_proofs"):
        reasons.append("unfinished_proofs")
    if binding and binding.get("inventory") != digest(source["result"]["data"]):
        reasons.append("updated_registry")
    if not reasons:
        return None
    return {"primary_attempt":saved["attempt"], "provisional_source": source["attempt"],
            "checks_attempt":context.inputs["inventory_checks"]["attempt"], "reasons":reasons,
            **({"late_registry":late} if late else {}),
            "acceptance_inherited":False}


def submitted_sources(project, names):
    """Bind each reported source to one real, exact draft-project path."""
    files, corrections = {}, []
    for name in names:
        path = Path(name)
        require(name == path.as_posix() and not path.is_absolute() and path.suffix == ".lean"
                and all(not part.startswith(".") for part in path.parts),
                "Draft sources need canonical relative .lean paths.")
        variants = [name]
        if path.parts[0] == "project" and len(path.parts) > 1:
            variants.append(Path(*path.parts[1:]).as_posix())
        found = {}
        for variant in variants:
            item = inside(project, variant, exists=False)
            if item.is_file() and item.relative_to(project).as_posix() == variant:
                found[variant] = item
        require(len(found) == 1, "Draft source is missing or ambiguous: " + name)
        relative, source = next(iter(found.items()))
        require(relative not in files, "A scratch source file was listed twice.")
        files[relative] = source
        if relative != name:
            corrections.append({"submitted": name, "project_relative": relative})
    return files, corrections


class SupportDraft(AgentComponent):
    info = ComponentInfo("lean.support-draft", "14", ("lean.support-draft",))
    supports_author_continuation = True

    def execute(self, task: Task, context: Context) -> Result:
        agent = self.agent_for(task)
        require(task.id in DRAFT_ROLES, "Unknown source exploration role.")
        from .draft_handoff import DraftHandoff
        handoff = DraftHandoff(task, context)
        from .continuous import active, collect_during_turn
        continuous = task.id == "primary_draft" and active(context.config)
        pending = None
        if handoff.ready():
            return Result({"available": False, "files": [], "source_only": True, "acceptance_inherited": False,
                           "intake_sha256": context.inputs["intake"]["manifest"]["sha256"],
                           "guide": "The registered author already has its frozen source graph."})
        if task.id == "working_draft":
            primary = data(context.inputs, "primary_draft")
            mapped = primary.get("working_statements") or {}
            early_complete = mapped.get("complete", True) and mapped.get("inventory") == digest(data(context.inputs, "inventory"))
            if task.options.get("resume_unfinished"):
                pending = open_work(context)
                early_complete = pending is None
            if not context.config.get("author_continuation") or early_complete:
                return Result({"available": False, "files": [], "source_only": True, "acceptance_inherited": False,
                               "intake_sha256": context.inputs["intake"]["manifest"]["sha256"],
                               "guide": "The formal author can take the available source directly."})
            if pending:
                if context.config.get("provisional_continuation"):
                    pending["during_registry_repair"] = True
                context.emit("author_continued_during_review", pending)
                write_json(context.work / "unfinished-source.json", pending)
            from .early_author import write_source_obligations
            write_json(context.work / "working-evidence.json", write_source_obligations(context.inputs["inventory"],
                       context.inputs["inventory_checks"], context.work))
        deadline_key = "primary_draft_seconds" if task.id == "working_draft" else task.id + "_seconds"
        deadline = min(context.config["agent_timeout_seconds"], context.config[deadline_key])
        role = replace(task, role=task.id)
        worker = replace(context, config={**context.config, "agent_timeout_seconds": deadline},
                         cancelled=handoff.cancelled)
        candidate = None
        evidence = None
        advance = None
        crew = None
        failure = None
        files = {}
        try:
            from .early_author import watch_primary_builds

            observe = (task.id in {"primary_draft", "working_draft"} and not agent.info.synthetic
                       and context.config.get("execution_profile") == "prompt-paced")
            from .lead_cache import preparing
            from .advance_evidence import preparing as advancing
            from ..pipeline.controller import isolated_draft
            live_registry = continuous and observe and not (task.id=="primary_draft" and isolated_draft(worker.config))
            background = (live_registry and context.config.get("local_evidence_workers")
                          and getattr(agent, "supports_local_evidence", False))
            from .core_team import collaborating
            with (collaborating(worker,agent,continuous and observe) as crew,
                  preparing(worker, background) as prefix, advancing(worker, prefix, agent) as advance):
                with collect_during_turn(worker, live_registry), watch_primary_builds(
                        worker, observe, job=task.id, prefix=prefix):
                    candidate = agent.execute(role, worker)
                    if crew:
                        if candidate.outcome=="complete":
                            crew.finish()
                        else:
                            crew.close()
                        if candidate.outcome=="complete" and crew.unresolved():
                            candidate = replace(candidate,outcome="needs_revision",rework_category="proof",
                                message="Unsettled core proofs. Review core-status.json and the saved source before continuing.")
                prefixes = prefix.finish() if prefix else ()
                if advance:
                    advance.stop_launching()
                candidate.validate()
                if candidate.outcome == "complete":
                    validate(candidate.data, SCHEMAS[task.id])
                    require(candidate.session_id and not candidate.origin, "A draft needs an actual, same-run author session.")
                    project = inside(context.work, "project")
                    files, corrected = submitted_sources(project, candidate.data["files"])
                    if continuous:
                        from .evidence_work import collect
                        from .draft_handoff import current_lean_sources
                        if observe and files and context.config.get("local_evidence_workers"):
                            evidence = collect(worker, agent, candidate, prefixes=prefixes, advance=advance)
                        files.update(current_lean_sources(context))
                    if corrected:
                        write_json(context.work / "draft-path-normalization.json", corrected)
                        context.emit("draft_path_normalized", {"files": len(corrected), "role": task.id})
                else:
                    failure = candidate.message
        except Interrupted:
            if context.cancelled() or not handoff.graph:
                raise
            failure = "The frozen graph is ready for the formal author."
        except (ContractError, FileNotFoundError) as error:
            failure = str(error)
            files.clear()
            candidate = None

        meta = observed_usage(context.work)
        receipt = context.work / "execution/receipt.json"
        timeout = receipt.is_file() and load_json(receipt).get("timeout", False)
        recovered = None
        if not files and timeout and meta.get("session_id") and not handoff.cancelled():
            from .draft_recovery import recover

            try:
                files, recovered = recover(worker, task.id)
            except Interrupted:
                if context.cancelled() or not handoff.graph:
                    raise
            except (ValueError, OSError) as error:
                write_json(context.work / "draft-recovery-error.json", {"error": str(error)})
        # A genuine continuation can return a source defect without relinquishing
        # its saved Lean files. Carry them only as editable source. No automatic
        # adoption, release or clearance for a non-complete native response.
        returned = bool(pending and candidate and not timeout and not handoff.graph
                        and not agent.info.synthetic and not candidate.synthetic and not candidate.origin
                        and candidate.outcome == "needs_revision" and not candidate.retry_self
                        and candidate.rework_category in {"statement", "proof", "inventory"}
                        and candidate.session_id == context.config["author_continuation"]["session_id"]
                        and meta.get("completed") and meta.get("session_id") == candidate.session_id
                        and meta.get("synthetic") is False and (candidate.message or "").strip())
        if (handoff.graph or continuous or returned) and not files and not context.cancelled():
            from .draft_handoff import current_lean_sources
            try:
                files = current_lean_sources(context)
            except (ContractError, OSError) as error:
                write_json(context.work / "draft-handoff-error.json", {"error": str(error)})
        snippets = []
        for name, item in files.items():
            relative = "draft-sources/" + name
            copy = context.work / relative
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, copy)
            snippets.append({"file": relative, "sha256": file_sha256(copy)})
        session = candidate.session_id if candidate else meta.get("session_id")
        lead_usage = candidate.usage if candidate else meta.get("usage", {})
        if advance:
            evidence = advance.account(evidence, session, lead_usage)
        record = {"available": bool(snippets), "files": snippets,
                  "intake_sha256": context.inputs["intake"]["manifest"]["sha256"],
                  "guide": (candidate.data["guide"] if snippets and candidate and candidate.outcome == "complete" else recovered or failure
                            or "Saved working Lean source requires the ordinary formal checks."),
                  "draft_recovered": bool(recovered),
                  "native_response_complete": bool(candidate and candidate.outcome == "complete" and not timeout),
                  "source_only": True, "acceptance_inherited": False}
        if pending:
            from ..core.review_reuse import sessions
            record["draft_continuation"] = pending
            record["producer_sessions"] = sorted(sessions(context.inputs["primary_draft"]["result"]))
            # A re-mapped draft cannot make a coauthor's open questions
            # disappear. Only the actual formal handoff can resolve these.
            record["formal_author_required"] = returned or "author_questions" in pending["reasons"]
            if returned and snippets:
                record["open_continuation"] = {"category": candidate.rework_category,
                    "attempt": context.attempt, "source": pending["provisional_source"],
                    "checks": pending["checks_attempt"], "acceptance_inherited": False}
                context.emit("continuation_source_saved", {**record["open_continuation"], "files": len(snippets)})
        if continuous and snippets:
            record.update(continuous=True, project_sha256=digest(tree_manifest(inside(context.work, "project"))),
                          explicit_mapping=(context.work / "working-statements.json").is_file())
        if evidence:
            record.update(local_evidence=evidence["summary"], primary_usage=lead_usage,
                          producer_sessions=([session] if session else []) + evidence["sessions"])
        if handoff.graph:
            record["graph_handoff"] = {"graph_attempt": handoff.graph, "source_only": True}
            context.emit("draft_yielded_to_frozen_graph", {"graph_attempt": handoff.graph, "saved_sources": len(snippets),
                                                          "native_response_complete": record["native_response_complete"]})
        if task.id in {"primary_draft", "working_draft"} and snippets and not agent.info.synthetic:
            from .working_statements import record_primary_candidate
            try:
                retained = {item["file"].removeprefix("draft-sources/"): item["sha256"] for item in snippets}
                if mapped := record_primary_candidate(context, retained_sources=retained):
                    record["working_statements"] = mapped
            except (ContractError, OSError, ValueError) as error:
                write_json(context.work / "working-statements-feedback.json", {"error": str(error)})
        if task.id == "primary_draft" and (outline := primary_outline(context)):
            from .author_layout import section_bindings

            layout, packet = outline
            record["section_bindings"] = section_bindings(packet, layout)
        if task.id in {"interface_draft", "working_draft"}:
            from ..core.batches import paper_layout
            from .author_layout import section_bindings

            role = "inventory" if "inventory" in context.inputs else "independent_inventory"
            source = data(context.inputs, role)
            layout = paper_layout(source) if role == "inventory" else census_outline(source)[0]
            record["section_bindings"] = section_bindings(source, layout)
            record["provisional_source"] = {"role": role, "sha256": context.inputs[role]["manifest"]["sha256"]}
            if role == "inventory":
                record["provisional_inventory_sha256"] = record["provisional_source"]["sha256"]
        partial = bool(timeout and meta.get("session_id") or evidence and evidence.get("partial_native_usage"))
        usage = evidence["usage"] if evidence else lead_usage
        additional = evidence["sessions"] if evidence else []
        if crew and (crew.jobs or crew.rejected or crew.problem):
            summary, additional, totals = crew.account(session,usage,additional,partial)
            record.update(core_proofs=summary,primary_usage=lead_usage,
                          producer_sessions=([session] if session else [])+additional)
            usage, partial = totals["usage"], totals["partial_native_usage"]
        if (continuous and observe and session and snippets and not timeout and not recovered
                and not handoff.graph and not context.cancelled() and candidate
                and candidate.outcome == "needs_revision" and candidate.rework_category == "proof"
                and not candidate.retry_self and not candidate.origin and not candidate.synthetic
                and (candidate.message or "").strip() and not (crew and crew.unresolved())):
            record["open_proof_return"] = proof_return_binding(record, session)
            context.emit("open_proof_draft_saved", {"files":len(snippets), "acceptance_inherited":False})
        context.emit("support_draft_finished", {"role": task.id, "available": record["available"], "files": len(snippets),
                                              "recovered": bool(recovered), "partial_native_usage": partial})
        return Result(record, session_id=session, usage=usage, additional_sessions=additional,
                      synthetic=agent.info.synthetic or bool(candidate and candidate.synthetic))


def interface_source(completed):
    if {"inventory", "inventory_checks"} <= completed.keys():
        return "inventory"
    if "independent_inventory" in completed and data(completed, "independent_inventory").get("census_kind") == "source-first/1":
        return "independent_inventory"
    return None


def primary_outline(context):
    """Give the first Lean author the checked TeX heading locations at intake."""
    if not context.config.get("fresh_manuscript"):
        return None
    from .inventory_assembly import source_sections, source_windows

    entrypoint = context.config.get("entrypoint", "")
    intake = data(context.inputs, "intake")
    if [file for file in intake["source_view"] if file.endswith(".tex")] != [entrypoint]:
        return None
    view = payload_path(context.inputs, "intake", intake["view"])
    windows = source_windows(view, entrypoint, 2)
    if not windows:
        return None
    headings = source_sections(view, entrypoint, windows[0]["start_line"], windows[-1]["end_line"])
    sections = [row for row in headings if row["level"] != "document"]
    from ..core.batches import heading_layout
    layout = heading_layout(sections)
    packet = {"phase": "provisional_primary", "authoritative": False,
              "sections": [{**row, "lean_file": layout[row["id"]]} for row in sections]}
    from .foundation_plan import plan
    packet["early_foundations"] = plan(view, entrypoint, packet["sections"])
    return layout, packet


def census_outline(census):
    """Use committed source observations to arrange a draft's Lean work."""
    sections = {node["section"] for node in census["nodes"]}
    ordered = sorted((row for row in census["sections"] if row["id"] in sections),
                     key=lambda row: (row["source"]["file"], row["source"]["start_line"], row["id"]))
    layout = {row["id"]: f"PaperOrder/Section{index:02}.lean" for index, row in enumerate(ordered, 1)}
    nodes = [{**node, "file": layout[node["section"]]} for node in census["nodes"]]
    return layout, {"phase": "provisional_statement", "source": "source-first/1",
                    "assigned_count": len(nodes), "nodes": nodes, "authoritative": False}


def draft_ready(task, completed):
    """Snapshot advisory inputs when available, independently of graph acceptance."""
    if task.options.get("snapshot_inventory"):
        return {"inventory", "inventory_checks"} <= completed.keys()
    return task.id != "interface_draft" or interface_source(completed) is not None


def author_drafts(run, attempt, *, layout_probe=None):
    """Expose a newly committed same-run draft without changing the author assignment."""
    from ..core.store import Store

    work = inside(run / "work", attempt)
    context = load_json(work / "controller-context.json")
    task = context["task"]
    require(task.get("role") in {"statements", "proofs"} or task.get("id") in {"interface_draft", "primary_draft", "working_draft"},
            "Select an active Lean statement, proof or provisional interface author.")
    store = Store(run)
    require(store.attempt_current(task["id"], attempt, respect_control=True), "The author assignment is no longer active.")
    known = context["inputs"]
    require("intake" in known, "The Lean author has no frozen manuscript binding.")
    binding = known["intake"]["manifest_sha256"]
    completed = store.completed(only=set(DRAFT_ROLES))
    drafts = {}
    for name in DRAFT_ROLES:
        if name not in completed or name in known or name == task["id"]:
            continue
        item = completed[name]
        result = item["result"]
        draft = result["data"]
        if not draft["available"]:
            continue
        require(result["session_id"] and not result.get("origin") and not result.get("synthetic"),
                "A late draft requires its own actual same-run native session.")
        require(draft["intake_sha256"] == binding and draft["source_only"] and not draft["acceptance_inherited"],
                "A late Lean draft belongs to another source or carries an invalid ruling.")
        root = Path(item["artifact"])
        for file in draft["files"]:
            name_in_artifact = file["file"]
            expected = item["manifest"]["files"][name_in_artifact]
            require(expected["sha256"] == file["sha256"] == file_sha256(inside(root, name_in_artifact)),
                    "A late draft's committed Lean source changed.")
        drafts[name] = {"source_candidate": draft, "files_relative_to": str(root)}
    from .early_author import available_source_checkpoints

    checkpoints = available_source_checkpoints(run, binding, store, exclude_attempt=attempt,
                                              omit_primary="primary_draft" in (drafts.keys() | known.keys()))
    answer = {"source_drafts": drafts, "source_checkpoints": checkpoints, "publication": False}
    if layout_probe is not None or task.get("id") in {"primary_draft", "working_draft"} or task.get("options", {}).get("rolling_author") or (
            (run / "request.json").is_file() and load_json(run / "request.json").get("execution_profile") == "prompt-paced"):
        from .early_author import live_working_evidence
        answer.update(live_working_evidence(run, attempt, known, work, store, layout_probe=layout_probe))
    return answer


def author_input(task, inputs, completed):
    """Use finished intake-bound drafts when dispatching a fresh author."""
    if task.options.get("snapshot_inventory"):
        return {**inputs, "inventory": completed["inventory"], "inventory_checks": completed["inventory_checks"]}
    if task.id == "interface_draft":
        source = interface_source(completed)
        require(source, "A provisional interface draft needs committed source observations.")
        inputs = {**inputs, source: completed[source]}
        if source == "inventory":
            inputs["inventory_checks"] = completed["inventory_checks"]
    elif task.role not in {"statements", "proofs"} or "intake" not in inputs:
        return inputs
    intake = inputs["intake"]["manifest"]["sha256"]
    return {**inputs, **{name: completed[name] for name in DRAFT_ROLES if name != task.id and name in completed
                        and data(completed, name)["available"] and data(completed, name)["intake_sha256"] == intake}}
