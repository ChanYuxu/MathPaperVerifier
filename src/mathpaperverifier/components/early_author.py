"""Observe authors' compiled, same-run Lean sources without publishing a verdict."""
from contextlib import contextmanager
from dataclasses import asdict, replace
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Event
import time

from ..runtime.usage import observed_usage
from .registry import AgentComponent
from ..core.contracts import (
    ComponentInfo, ContractError, DependencyUnavailable, Interrupted, ProcessFailure, Result, digest, load_json,
    require, write_json,
)
from ..core.files import freeze_files, inside, verify_tree, file_sha256
from ..core.store import Store
from ..runtime.process import background_monitor, execute


def primary_sources(project, relative):
    from .author_layout import EMPTY_SECTION
    from .draft_recovery import local_sources

    if inside(project, relative).read_text(encoding="utf-8").strip() in {"", EMPTY_SECTION.strip()}:
        return None
    files = {}
    for name in local_sources(project, [relative]):
        source = inside(project, name)
        files[name] = {"sha256": file_sha256(source), "bytes": source.stat().st_size}
    return files


def checkpoint_path(run, attempt, module, manifest):
    key = digest({"module": module, "files": manifest})
    return inside(run, f"author-source-checkpoints/{attempt}/{key}", exists=False)


def publish_source_checkpoint(run, attempt, module, project, manifest, intake_sha256, store, *, job="primary_draft"):
    """Snapshot exact Lean text after a local build. The receipt is advisory."""
    run = run.resolve()
    destination = checkpoint_path(run, attempt, module, manifest)
    if destination.exists():
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="checking-", dir=destination.parent) as staging:
        provisional = Path(staging) / "source"
        try:
            frozen = freeze_files(project, provisional, sorted(manifest))
        except (ContractError, FileNotFoundError):
            return
        if frozen["files"] != manifest or not store.attempt_current(job, attempt, respect_control=True):
            return
        try:
            provisional.rename(destination)
        except OSError:
            if destination.exists():
                return
            raise
    store.event("primary_author_source_checkpoint" if job == "primary_draft" else "author_source_checkpoint",
                {"job": job, "module": module, "root": destination.relative_to(run).as_posix(),
                 "intake_sha256": intake_sha256, "attempt": attempt, "manifest": frozen})
    return frozen


def confirm_draft_sources(context, project, lake, pending, names, seen, cancelled, store, job, cache=None, prefix=None):
    """Check raw Lean output in a disposable project, never in the writer's tree.

    An .olean only identifies a candidate. A local Lake build from these exact
    sources is required to publish even an advisory snapshot. A private
    build may later be rechecked as a cache hint. It supplies no verdict.
    """
    from .lean import link_packages
    if not names or cancelled() or context.config.get("author_mode") != "continuous":
        return
    controls = ["lakefile.toml", "lake-manifest.json", "lean-toolchain"]
    if any(not (project / f).is_file() for f in controls) or (project / "lakefile.lean").exists():
        return
    files = sorted({relative for name in names for relative in pending[name][3]})
    if any(not f.endswith(".lean") for f in files):
        return
    key = digest([(name, pending[name][2], pending[name][3]) for name in names])
    root = context.work / "isolated-source-observation" / key
    intake = context.inputs["intake"]["manifest"]["sha256"]
    with TemporaryDirectory(prefix="mpv-lean-preview-", dir=cache.folder if cache else None) as directory:
        shadow = Path(directory) / "project"
        captured = freeze_files(project, shadow, controls + files)
        link_packages(shadow, context.config)
        if any(captured["files"].get(f) != entry for name in names for f, entry in pending[name][3].items()):
            return
        # Reuse only *our* scratch products, and only if the new closure is
        # an exact extension of the previous snapshot. A changed local source
        # must not be satisfied by an old .olean left in a search path.
        seed = cache.seed(shadow, captured) if cache is not None else None
        successful, receipts = [], []
        def verify(batch):
            if cancelled():
                return
            try:
                receipt = execute([str(lake), "build", *("+" + name for name in batch)], shadow,
                                  root / digest(batch), timeout=min(120, context.config.get("command_timeout_seconds", 120)),
                                  cancelled=cancelled)
            except ProcessFailure:
                if len(batch) > 1:
                    half = len(batch) // 2
                    verify(batch[:half])
                    verify(batch[half:])
                return
            verify_tree(shadow, captured)
            successful.extend(batch)
            receipts.append(receipt)
            for module in batch:
                relative, artifact, stamp, snapshot = pending[module]
                if (cancelled() or artifact.stat().st_mtime_ns != stamp
                        or not (shadow / ".lake/build/lib/lean" / Path(relative).with_suffix(".olean")).is_file()
                        or any(file_sha256(inside(project, f)) != captured["files"][f]["sha256"]
                               for f in controls)
                        or primary_sources(project, relative) != snapshot):
                    continue
                if publish_source_checkpoint(context.run, context.attempt, module, project, snapshot, intake, store, job=job):
                    seen[module] = stamp
                    context.emit("author_module_built", {"module": module, "source_sha256": snapshot[relative]["sha256"],
                                 "ended": receipt["ended"], "mode": "isolated_draft_rebuild",
                                 "product_mtime": stamp / 1_000_000_000, "source_manifest": captured["sha256"],
                                 "observer_seed": seed})
        verify(names)
        build = shadow / ".lake/build"
        if prefix is not None and not cancelled() and successful == names and build.is_dir():
            try:
                prefix.poll(observed=(shadow, captured, receipts))
            except (DependencyUnavailable, ValueError, KeyError, TypeError, OSError) as error:
                context.emit("lead_prefix_deferred", {"reason": str(error)[:180]})
        if cache is not None and successful == names and build.is_dir() and not cancelled():
            cache.retain(shadow, captured, names)


def observe_lake_sources(context, seen, cancelled, *, job="primary_draft", cache=None, prefix=None):
    """Confirm existing products without writing to the working project."""
    from .draft_recovery import build_candidates
    from .lean import tools_for

    project = context.work / "project"
    if not (project / "lean-toolchain").is_file():
        return
    project = inside(context.work, "project")
    candidates = build_candidates(project)
    compiled_sources = set(candidates.values())
    store = Store(context.run)
    pending = {}
    for module, relative in candidates.items():
        if cancelled():
            return
        compiled = inside(project, ".lake/build/lib/lean/" + relative.removesuffix(".lean") + ".olean")
        stamp = compiled.stat().st_mtime_ns
        if seen.get(module) == stamp:
            continue
        snapshot = primary_sources(project, relative)
        if not snapshot or not snapshot.keys() <= compiled_sources:
            continue
        if checkpoint_path(context.run, context.attempt, module, snapshot).exists():
            seen[module] = stamp
            continue
        pending[module] = (relative, compiled, stamp, snapshot)
    if not pending:
        return
    _, lake = tools_for(project)

    unconfirmed = []
    def confirm(modules):
        if cancelled():
            return
        key = digest([(name, pending[name][2], pending[name][3]) for name in modules])
        log = context.work / "lake-source-observation" / key
        try:
            receipt = execute([str(lake), "build", "--no-build", *("+" + name for name in modules)],
                              project, log, timeout=15, cancelled=cancelled)
        except ProcessFailure:
            # One stale module must not withhold its unrelated siblings.
            if len(modules) > 1:
                mid = len(modules) // 2
                confirm(modules[:mid])
                confirm(modules[mid:])
            else:
                seen[modules[0]] = pending[modules[0]][2]
                unconfirmed.append(modules[0])
            return
        intake = context.inputs["intake"]["manifest"]["sha256"]
        for module in modules:
            relative, compiled, stamp, snapshot = pending[module]
            if cancelled() or compiled.stat().st_mtime_ns != stamp:
                continue
            if publish_source_checkpoint(context.run, context.attempt, module, project, snapshot, intake, store, job=job):
                seen[module] = stamp
                context.emit("author_module_built", {"module": module, "source_sha256": snapshot[relative]["sha256"],
                                                      "ended": receipt["ended"], "mode": "observed_local_lake_build",
                                                      "product_mtime": stamp / 1_000_000_000})

    traced = []
    for module, (_, product, stamp, _) in pending.items():
        if context.config.get("author_mode") == "continuous" and not product.with_suffix(".trace").is_file():
            unconfirmed.append(module)
            seen[module] = stamp
        else:
            traced.append(module)
    if traced:
        confirm(traced)
    confirm_draft_sources(context, project, lake, pending, unconfirmed, seen, cancelled, store, job, cache, prefix)


@contextmanager
def watch_primary_builds(context, enabled, *, job="primary_draft", prefix=None):
    if not enabled:
        yield
        return
    stop = Event()
    checks = set()
    complete_statement_return = Event()

    def telemetry():
        from .author_feedback import observe_file_checks
        try:
            observe_file_checks(context, checks)
        except (ContractError, OSError):
            pass

    def cancelled():
        return stop.is_set() or context.cancelled()

    def watch():
        from .lead_cache import ObservationHistory
        with TemporaryDirectory(prefix="mpv-author-preview-") as folder:
            cache = ObservationHistory(folder)
            try:
                monitor(cache)
            except Interrupted:
                pass
            finally:
                try:
                    if complete_statement_return.is_set():
                        from .author_prewarm import prime
                        prime(context,cache)
                finally:
                    cache.close()

    def monitor(cache):
        seen = {}
        while not stop.wait(6) and not cancelled():
            try:
                telemetry()
                observe_lake_sources(context, seen, cancelled, job=job, cache=cache, prefix=prefix)
            except Interrupted:
                return
            except (ContractError, DependencyUnavailable, OSError):
                # A development project can be between writes. Later builds
                # can still publish after a successful freshness check.
                continue

    with background_monitor("mpv-author-lake-observer", watch, stop,
                            finish=lambda: None if context.cancelled() else telemetry()):
        yield complete_statement_return


def available_source_checkpoints(run, intake_sha256, store, *, exclude_attempt=None, omit_primary=False):
    """Expose only exact same-edition code files, never an acceptance result."""
    checkpoints = {}
    kinds = ("author_source_checkpoint",) if omit_primary else ("author_source_checkpoint", "primary_author_source_checkpoint")
    for event in reversed(store.events(kinds=kinds)):
        row = event["payload"]
        module = row["module"]
        if module in checkpoints or row["intake_sha256"] != intake_sha256 or row["attempt"] == exclude_attempt:
            continue
        root = inside(run, row["root"])
        manifest = row["manifest"]
        verify_tree(root, manifest)
        checkpoints[module] = {"files_relative_to": str(root), "files": manifest["files"],
                               "attempt": row["attempt"], "job": row.get("job", "primary_draft"), "advisory_only": True}
    return checkpoints


def working_checkpoint(store, intake_sha256):
    """Read the newest source-facing checkpoint prior to dispatch, even on resume."""
    with store.transaction(write=False) as db:
        rows = db.execute(
            "SELECT payload FROM events WHERE kind='primary_author_source_checkpoint' ORDER BY seq DESC")
        for row in rows:
            record = json.loads(row[0])
            if record["intake_sha256"] == intake_sha256 and re.fullmatch(r"PaperOrder\.Section[0-9]+", record["module"]):
                return record
    return None


REVIEW_SLOTS = ("early_statement_review", *(f"early_statement_review/{i}" for i in range(2, 5)))
SETTLE_SECONDS = 8


def streaming_review_tasks(tasks):
    """Bound optional feedback separately from mandatory formal reviews.

    Give each observed reviewer its own normal controller attempt, immutable
    workspace, usage receipt and independent session. The slot order is a
    scheduling condition only. No reviewer receives a previous reviewer's work.
    """
    if not any(task.id == "primary_draft" for task in tasks):
        return tasks
    result = []
    for task in tasks:
        if task.id == REVIEW_SLOTS[0]:
            result.extend(replace(task, id=key, options={**task.options, "continuous": True})
                          for key in REVIEW_SLOTS)
        else:
            result.append(task)
    return result


def _matches(project, relative, files):
    """Check the actual local import closure too, including newly shadowed imports."""
    try:
        return bool(files) and primary_sources(project, relative) == files
    except (OSError, ValueError):
        return False  # Author may be replacing the source files.


def _working_snapshot(store, intake_sha256, completed):
    """Choose one settled, as-yet-unread module of the live primary attempt."""
    prior = [completed[key]["result"]["data"] for key in REVIEW_SLOTS if key in completed]
    observed = {row["snapshot_key"] for row in prior if row.get("snapshot_key")}
    discussed = {row["module"] for row in prior if row.get("module")}
    with store.transaction(write=False) as db:
        owner = db.execute("SELECT attempt FROM jobs WHERE id='primary_draft' AND state='running' AND active=1").fetchone()
        if not owner:
            return None
        latest = {}
        for t, payload in db.execute("SELECT at,payload FROM events WHERE kind='primary_author_source_checkpoint' "
                                     "AND json_extract(payload,'$.attempt')=? ORDER BY seq DESC", (owner[0],)):
            row = json.loads(payload)
            if row["intake_sha256"] == intake_sha256 and re.fullmatch(r"PaperOrder\.Section[0-9]+", row["module"]):
                latest.setdefault(row["module"], (t, row))
    # New modules before edits to previously discussed ones. Retain at most
    # one candidate for each module, even if Lake just emitted a rapid burst.
    now = time.time()
    for module in sorted(latest, key=lambda name: name in discussed):
        at, row = latest[module]
        key = digest([intake_sha256, module, row["manifest"]["sha256"]])
        if key in observed or now - at < SETTLE_SECONDS:
            continue
        relative = module.replace(".", "/") + ".lean"
        try:
            project = inside(store.run, f"work/{owner[0]}/project")
            root = inside(store.run, row["root"])
            if (root != checkpoint_path(store.run, owner[0], module, row["manifest"]["files"])
                    or not _matches(project, relative, row["manifest"]["files"])):
                continue
            verify_tree(root, row["manifest"])
        except (OSError, ContractError):
            continue
        return {**row, "snapshot_key": key}
    return None


def current_feedback(store, intake_sha256, project):
    """Return committed advisory observations matching the author's current files."""
    if not project or not project.is_dir():
        return []
    completed = store.completed(only=set(REVIEW_SLOTS), manifest_summary=True)
    result = []
    for key in reversed(REVIEW_SLOTS):
        if key not in completed:
            continue
        evidence = completed[key]
        row = evidence["result"]["data"]
        if (evidence["result"]["synthetic"] or not row.get("available")
                or row.get("intake_sha256") != intake_sha256):
            continue
        files = row.get("snapshot_files")
        if files:
            if not _matches(project, row["file"], files):
                continue
        else:  # Legacy single-module receipts.
            try:
                if file_sha256(inside(project, row["file"])) != row["source_sha256"]:
                    continue
            except (OSError, ContractError):
                continue
        result.append({**row, "artifact": evidence["artifact"], "attempt": evidence["attempt"],
                       "acceptance_inherited": False})
    return result


def early_review_ready(task, store, completed):
    if task.id not in REVIEW_SLOTS:
        return True
    if task.options.get("continuous"):
        if "primary_draft" in completed:
            return True  # Empty slots close without launching any more reviewers.
        if not all(name in completed for name in REVIEW_SLOTS[:REVIEW_SLOTS.index(task.id)]):
            return False
        return _working_snapshot(store, completed["intake"]["manifest"]["sha256"], completed) is not None
    # A draft that never produced a source-facing module should not hold delivery.
    return ("primary_draft" in completed or "graph_review" in completed
            or working_checkpoint(store, completed["intake"]["manifest"]["sha256"]) is not None)


def bind_early_observations(observations, declarations, view):
    """Bind advice one observation at a time, preserving exactly what the reviewer said."""
    from copy import deepcopy
    from ..core.policy import source_span
    from ..core.source_locators import normalize

    bound, receipts = [], []
    for index, submitted in enumerate(observations):
        row = deepcopy(submitted)
        receipt = {"index": index, "declaration": row["declaration"], "submitted_source": submitted["source"]}
        try:
            if len(declarations.get(row["declaration"], [])) != 1:
                raise ContractError("Declaration absent or ambiguous in the compiled module.")
            corrections = normalize(row["source"], view)
            binding = source_span(row["source"], view)
            receipt.update(status="bound", binding=binding, corrections=corrections)
            bound.append(row)
        except (ContractError, OSError, UnicodeError) as error:
            receipt.update(status="unresolved", reason=str(error))
        receipts.append(receipt)
    return bound, receipts


class EarlyStatementReview(AgentComponent):
    info = ComponentInfo("review.working-module", "4", ("review.working-module",))

    def execute(self, task, context):
        from ..core.policy import data, payload_path
        from ..core.review_reuse import sessions
        from ..core.schemas import SCHEMAS, validate
        from ..runtime.usage import native_events

        agent = self.agent_for(task)
        intake = context.inputs["intake"]
        store = Store(context.run)
        continuous = context.config.get("author_mode") == "continuous"
        advisory = {"source_only": True, "acceptance_inherited": False, "available": False,
                    "intake_sha256": intake["manifest"]["sha256"], "observations": []}
        if continuous:
            record = _working_snapshot(store, advisory["intake_sha256"], store.completed(only=set(REVIEW_SLOTS)))
        else:
            record = working_checkpoint(store, advisory["intake_sha256"])
        if not record or (not continuous and "graph_review" in store.completed(only={"graph_review"})):
            return Result(advisory)
        root = inside(context.run, record["root"])
        verify_tree(root, record["manifest"])
        relative = record["module"].replace(".", "/") + ".lean"
        checksum = record["manifest"]["files"][relative]["sha256"]
        view = payload_path(context.inputs, "intake", data(context.inputs, "intake")["view"])
        author_log = inside(context.run, "work/" + record["attempt"] + "/execution/stdout.jsonl", exists=False)
        author_id = next((event["thread_id"] for event in native_events(author_log)
                          if event.get("type") == "thread.started" and event.get("thread_id")), None)
        if continuous:
            advisory.update(snapshot_key=record["snapshot_key"], module=record["module"],
                            snapshot_files=record["manifest"]["files"], primary_attempt=record["attempt"])
            if not author_id or agent.info.synthetic:
                return Result({**advisory, "error": "No independent live author binding."}, synthetic=agent.info.synthetic)
        packet = {"module": record["module"], "source_sha256": checksum, "lean_file": str(inside(root, relative)),
                  "snapshot_files": record["manifest"]["files"], "manuscript_source_view": str(view),
                  "primary_author_attempt": record["attempt"]}
        if continuous:
            from .lean import source_display_tool
            declarations = source_display_tool().lean_declarations(inside(root, relative).read_text())
            proofs = [name for name, rows in declarations.items() if len(rows) == 1
                      and rows[0]["kind"] in {"theorem", "lemma"} and rows[0]["proof"] and not rows[0]["placeholders"]]
            if proofs:
                packet["proof_route_preview"] = {
                    "declarations": proofs, "advisory_only": True,
                    "instructions": "Check identifiable manuscript proofs against these Lean proof bodies now. "
                                    "Flag skipped inferences, changed hypotheses, new lemmas, missing premises and "
                                    "alternative routes, quoting the exact manuscript step. Keep observations separate "
                                    "from statement concerns. Never infer route fidelity from successful compilation."}
        write_json(context.work / "working-module.json", packet)

        def cancelled():
            return context.cancelled() or (continuous and not store.attempt_current("primary_draft", record["attempt"]))

        worker = replace(context, cancelled=cancelled,
                         config={**context.config, "agent_timeout_seconds":
                                 min(context.config["agent_timeout_seconds"], context.config["primary_draft_seconds"])})
        candidate = None
        rejected_session = False
        try:
            if cancelled():
                raise Interrupted("The primary author has finished.")
            candidate = agent.execute(replace(task, role="working_statement_review"), worker)
            candidate.validate()
            if candidate.outcome == "complete":
                validate(candidate.data, SCHEMAS["working_statement_review"])
                observed = sessions(asdict(candidate))
                occupied = {author_id}
                if continuous:
                    for row in store.attempts(with_results=False):
                        if row["id"] != context.attempt:
                            occupied.update(sessions(row["result"] or {}))
                rejected_session = (not author_id or not candidate.session_id or bool(observed & occupied)
                                    or candidate.origin is not None or candidate.continuation is not None
                                    or bool(candidate.reused_items) or (continuous and candidate.synthetic))
                require(not rejected_session, "Early source correspondence needs an observed independent reviewer.")
                require(candidate.data["module"] == record["module"] and candidate.data["source_sha256"] == checksum,
                        "The early reviewer used a different working snapshot.")
                if not continuous:
                    from .lean import source_display_tool
                    declarations = source_display_tool().lean_declarations(inside(root, relative).read_text())
                bound, receipts = bind_early_observations(candidate.data["observations"], declarations, view)
                verify_tree(root, record["manifest"])
                if continuous:
                    project = inside(context.run, "work/" + record["attempt"] + "/project")
                    require(not cancelled() and _matches(project, relative, record["manifest"]["files"]),
                            "The live author moved on before the independent observation returned.")
                write_json(context.work / "early-observation-bindings.json", {
                    "intake_sha256": advisory["intake_sha256"], "module_sha256": checksum, "reviewer": candidate.session_id,
                    "acceptance_inherited": False, "observations": receipts})
                advisory.update(available=bool(bound), module=record["module"], file=relative, source_sha256=checksum,
                                primary_attempt=record["attempt"], observations=bound,
                                observation_bindings="early-observation-bindings.json", unresolved=len(receipts) - len(bound))
        except Interrupted:
            if not continuous or context.cancelled():
                raise
            advisory["error"] = "Primary work ended. No new advisory review was published."
        except (ContractError, OSError) as error:
            advisory["error"] = str(error)
        observation = observed_usage(context.work)
        context.emit("early_statement_feedback", {"module": record["module"], "available": advisory["available"],
                                                 "observations": len(advisory["observations"]), "acceptance_inherited": False})
        session_id = candidate.session_id if candidate else observation.get("session_id")
        return Result(advisory, session_id=None if rejected_session else session_id,
                      usage=candidate.usage if candidate else observation.get("usage", {}),
                      additional_sessions=candidate.additional_sessions if candidate and not rejected_session else [],
                      synthetic=agent.info.synthetic or bool(candidate and candidate.synthetic))


def write_source_obligations(inventory_record, checked_record, work):
    from . import author_index
    from ..core.batches import paper_layout
    from ..core.schemas import SCHEMAS
    from .preflight import author_candidate_schema, author_checklist
    from .working_layout import source_files

    inventory = inventory_record["result"]["data"]
    checksum = inventory_record["manifest"]["sha256"]
    citation = {"attempt": inventory_record["attempt"], "manifest_sha256": checksum}
    path = work / "working-source-obligations" / (checksum + ".json")
    if not path.exists():
        layout = paper_layout(inventory)
        files = {node["id"]: layout[node["section"]] for node in inventory["nodes"]}
        empty = {"mappings": [], "local_goals": [], "local_contexts": [], "local_checks": [], "proof_steps": []}
        checklist = author_checklist(inventory, files, set(files), empty, "statement")
        by_id = {row["id"]: row for row in inventory["nodes"]}
        for row in checklist["nodes"]:
            row["proof_file"] = source_files(by_id[row["id"]], layout)[1]
            row["inference_sources"] = [{"step": step["id"], "source": step["source"],
                                          "premises": step["premises"]} for step in by_id[row["id"]]["proof_steps"]]
        write_json(path, {"inventory": citation,
                          "candidate_schema": {"anyOf": [author_index.schema(), author_candidate_schema(SCHEMAS["statements"])]},
                          "index_guide": author_index.GUIDE,
                          "working_template": {"inventory_sha256": checksum, "candidate": author_index.starter()},
                          "machine_check": checked_record["attempt"], "authoritative": False,
                          "checklist": checklist})
    return {"file": str(path), "nodes": len(inventory["nodes"]), "inventory": citation}


def live_working_evidence(run, attempt, inputs, work, store, *, layout_probe=None):
    """Supply current machine-checked source obligations and same-source feedback."""
    from .source_frontier import latest_author_brief

    saved = store.completed(only={"inventory", "inventory_checks", "node_plan"}, manifest_summary=True)
    output = {}
    if brief := latest_author_brief(run, inputs["intake"]["manifest_sha256"]):
        output["source_frontier"] = brief
    if {"inventory", "inventory_checks"} <= saved.keys():
        check = saved["inventory_checks"]
        provenance = load_json(Path(check["artifact"]) / "controller-context.json")
        citation = {"attempt": saved["inventory"]["attempt"], "manifest_sha256": saved["inventory"]["manifest"]["sha256"]}
        if provenance["inputs"]["inventory"] == citation and provenance["inputs"]["intake"] == inputs["intake"]:
            output["working_source_obligations"] = write_source_obligations(saved["inventory"], check, work)
            graph = next((row for row in store.jobs(only={"graph_review"}, with_results=False, manifest_summary=True)
                          if row["state"] == "done"), None)
            output["graph_approved"] = graph is not None
            from ..core.batches import paper_layout
            from .working_layout import working_layout_feedback

            inventory = saved["inventory"]["result"]["data"]
            layout, authority = paper_layout(inventory), "provisional"
            plan = saved.get("node_plan")
            if plan and graph:
                basis = load_json(Path(plan["artifact"]) / "controller-context.json")["inputs"]
                graph_ref = {"attempt": graph["attempt"], "manifest_sha256": graph["artifact_manifest"]["sha256"]}
                if (basis.get("inventory") == citation and basis.get("intake") == inputs["intake"]
                        and basis.get("graph_review") == graph_ref):
                    layout, authority = plan["result"]["data"]["module_layout"], "frozen_graph"
            output["working_layout"] = working_layout_feedback(work, inventory, layout, citation, authority, layout_probe)
    if layout_probe is not None and "working_layout" not in output:
        output["working_layout"] = {"advisory_only": True, "publication": False, "mapping_status": "awaiting_checked_inventory"}

    feedback = current_feedback(store, inputs["intake"]["manifest_sha256"], work / "project")
    if feedback:
        rows = [{key: row[key] for key in ("artifact", "module", "observations", "acceptance_inherited")}
                for row in feedback]
        output["early_statement_feedback"] = rows[0]
        if len(rows) > 1:
            output["working_module_feedback"] = rows
    return output
