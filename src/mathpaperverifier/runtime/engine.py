"""A resumable executor: components return candidates; policy owns transitions."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextlib import contextmanager
from dataclasses import asdict, replace
from copy import deepcopy
from pathlib import Path
import fcntl
import os
import signal
import threading
import time
import uuid

from ..core.contracts import (
    Context, ContractError, DependencyUnavailable, Interrupted, MergeConflict, Result, RevisionRequired, Task,
    digest, load_json, require, write_json, index_by_id, receipt_pointer,
)
from ..core.files import freeze_tree, tree_manifest, verify_tree
from ..core.store import Store
from ..workflow import REWORK, expand_nodes
from .process_slots import ProcessSlots, launch_scope
from .recovery import routing as recovery


@contextmanager
def exclusive_engine(run):
    with (run / "engine.lock").open("a+") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("This run already has an active engine.") from error
        stream.seek(0)
        stream.truncate()
        stream.write(str(os.getpid()))
        stream.flush()
        try:
            yield
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def tasks_from_store(store, rows=None):
    return {row["id"]: Task(**{**row["spec"], "dependencies": tuple(row["spec"]["dependencies"])}) for row in (rows if rows is not None else store.jobs(with_results=False, manifest_summary=True))}


def engine_alive(run):
    path = run / "engine.lock"
    if not path.is_file():
        return False
    with path.open("r") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        return False


@contextmanager
def termination_is_pause(store):
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGINT):
            previous[sig] = signal.getsignal(sig)
            signal.signal(sig, lambda *_: store.control("pause_requested"))
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


class FrozenBindingError(ContractError):
    """A drifted run-wide input makes every new receipt inadmissible."""


def bind_dossier_producers(task, result, inputs):
    """Only the controller may derive contributor identities from frozen evidence."""
    if task.id != "literature_draft" or result.origin or result.outcome != "complete" or not result.data.get("ready"):
        return
    from ..core.review_reuse import sessions
    require(not result.prior_producers, "Only the controller can bind prior registry producers.")
    producers = sessions(inputs["citation_sources"]["result"])
    result.prior_producers = sorted(producers - {result.session_id, *result.additional_sessions})
    result.validate()


def verify_task_inputs(inputs):
    """Drift of the common intake invalidates every role, including active ones."""
    for value in {id(v): v for v in inputs.values()}.values():
        try:
            verify_tree(Path(value["artifact"]), value["manifest"])
        except (ContractError, OSError) as error:
            if value is inputs.get("intake"):
                raise FrozenBindingError(str(error)) from error
            raise


class Engine:
    def __init__(self, run: Path, registry):
        self.run = run.resolve()
        self.store = Store(self.run)
        self.registry = registry
        self.config = load_json(self.run / "request.json")
        # Thin adapters can implement only get() and manifest(). Optional
        # scheduling features are opt-in, never prerequisites for checking.
        if setup := getattr(self.registry, "configure", None):
            setup(self.run)
        self.supports = getattr(self.registry, "supports", lambda _name, _feature: False)

    def verify_bindings(self):
        binding = load_json(self.run / "bindings.json")
        require(binding["request_sha256"] == digest(self.config), "The frozen request changed.")
        actual = self.registry.manifest()
        if binding["components"] != actual:
            before, after = binding["components"]["components"], actual["components"]
            changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
            raise FrozenBindingError("A frozen component implementation changed. Create a new run. "
                                     "Changed components: " + ", ".join(changed))
        from ..project import checked_controller_snapshot
        checked_controller_snapshot(self.run, binding)
        if binding.get("plan"):
            require(digest(load_json(self.run/"plan.json"))==binding["plan"], "Initial execution plan changed.")
        if binding.get("backbone"):
            require(digest(load_json(self.run/"graphs/initial.json"))==binding["backbone"], "Initial graph changed.")
        verify_tree(self.run / "inputs/manuscript", binding["source"])
        if binding.get("handoff"):
            verify_tree(self.run / "inputs/handoff", binding["handoff"])
        if binding.get("baseline"):
            verify_tree(self.run / "inputs/lean-baseline", binding["baseline"])
        if binding.get("revision_baseline"):
            verify_tree(self.run / "inputs/baseline", binding["revision_baseline"])

    def execute(self, task, aid, inputs, phase_context=None):
        started, monotonic_started = time.time(), time.monotonic()
        work = self.run / "work" / aid
        # In continuous mode the long-running primary is the mathematical
        # producer. Don't queue it behind a burst of inventory readers.
        from ..core.continuity import main_lean_writer
        lead = main_lean_writer(task) and self.config.get("author_mode") == "continuous"
        reading = task.role == "backtranslation" and self.config.get("execution_profile") == "prompt-paced"
        priority = 0 if lead else 2 if task.id.endswith("_draft") and task.id != "report_draft" else (1 if task.role else 0)
        if reading:
            priority = .5
        if task.id == "edition_review" and self.config.get("author_mode") == "continuous":
            priority = 3
        def emit(kind, row):
            self.store.event(kind, {"job": task.id, "attempt": aid, **row})
        slots = getattr(self, "process_slots", None)
        token = launch_scope.set((slots, priority, work, emit) if slots is not None else None)
        try:
            return self._execute(task, aid, inputs, phase_context)
        except (KeyError, IndexError, AttributeError, TypeError, RuntimeError) as error:
            recovery.diagnose_component(self, task, aid, error, emit)
            raise
        finally:
            launch_scope.reset(token)
            if lead and slots is not None:
                slots.release_author(work)
            if reading and slots is not None:
                slots.release_translation(work)
            self.store.event("attempt_timing", {"job":task.id, "attempt":aid, "started":started, "ended":time.time(),
                                               "monotonic_seconds":time.monotonic()-monotonic_started})

    def _execute(self, task, aid, inputs, phase_context=None):
        inputs = {**inputs, **{alias: inputs[key] for alias, key in task.options.get("input_aliases", {}).items()}}
        capability = task.capability
        component = self.registry.get(task.component, capability)
        work = self.run / "work" / aid
        work.mkdir(parents=True)
        phase_context = phase_context or {"request_sha256": digest(self.config), "rework": []}
        references = {key: receipt_pointer(value) for key, value in inputs.items()}
        source_context = {"task": task.json(), "inputs": references, "context": phase_context}
        if task.options.get("node") and task.role in {"statements", "proofs"} and not task.options.get("base_job"):
            from ..components.nodes import base_reference
            reference, base = base_reference(task, Context(self.run, work, aid, self.config, inputs, lambda: False, lambda *_: None))
            if base:
                from ..core.policy import payload_path
                path = payload_path({"base": reference}, "base", base["project"])
                manifest = tree_manifest(path)
                source_context["branch_base"] = {"path": path.relative_to(self.run).as_posix(), "manifest": {"files": manifest, "sha256": digest(manifest)}}
        write_json(work / "controller-context.json", source_context)
        verify_task_inputs(inputs)
        cancelled = lambda: not self.store.attempt_current(task.id, aid, respect_control=True)
        task_config = {**self.config, "rework": phase_context["rework"]}
        if task.id=="primary_draft" and phase_context.get("author_only"):
            task_config["author_only"] = True
        if task.options.get("final_part"):
            task_config["supports_review_shards"] = self.supports(task.component,"review_shards")
        if task.role == "proof_review":
            task_config["supports_written_carry"] = self.supports(task.component, "written_carry")
        from ..core import disputes
        last = disputes.previous(self.store, task)
        if task.id == "graph_review" and last.get("pending_registry"):
            task_config["pending_registry"] = last["pending_registry"]
        if disputes.adjudication_request(last):
            task_config["adjudication"] = {**last,"current_inputs":references}
            if references != last["inputs"]:
                self.store.event("dispute_inputs_rebound", {"job":task.id, "attempt":aid,
                    "prior":last["attempt"],"before":digest(last["inputs"]),"after":digest(references)})
            write_json(work / "dispute-request.json", task_config["adjudication"])
        if task.id == "working_draft" and phase_context.get("provisional_continuation"):
            task_config["provisional_continuation"] = True
        from ..core.continuity import continuation_plan
        continuation_component = self.registry.get(task.options["agent"], "agent") if task.id == "working_draft" else component
        author_plan = (continuation_plan(self.store, task, self.config, inputs=inputs)
                       if getattr(continuation_component, "supports_author_continuation", False) else None)
        if author_plan:
            task_config["author_continuation"] = author_plan
            write_json(work / "author-continuation.json", author_plan)
        context = Context(self.run, work, aid, deepcopy(task_config), deepcopy(inputs), cancelled,
                          lambda kind, payload: self.store.event(kind, {"job": task.id, "attempt": aid, **payload}))
        repairable = {"inventory_checks": "inventory", "interface_checks": "statement", "proof_checks": "proof",
                      "citation_checks": "citation", "historical_checks": "literature"}
        if task.options.get("node") and not task.role:
            repairable[task.id] = "statement" if task.stage == 3 else "proof"
        citation_packet = None
        protected_inventory_passages = {}
        inventory_producers = set()
        try:
            if task.options.get("material_guards"):
                raise DependencyUnavailable("Unavailable source material blocks this node: " + "; ".join(row["material"] + " via " + " → ".join(step["node"] for step in row["path"]) for row in task.options["material_guards"]))
            from ..core.inheritance import inherited_result
            result = None if task_config.get("adjudication") or task_config.get("pending_registry") else inherited_result(task, context)
            if result is None and task.role == "inventory":
                from ..components.registry_edits import prepared_revision

                result = prepared_revision(task, context, protected_passages=protected_inventory_passages,
                                           producer_lineage=inventory_producers)
            if result is None and (task.role == "statements" or task.role == "proofs" and task.options.get("early_proof")):
                from ..components.section_statements import prepared_external_candidate, prepared_section_candidate
                from ..components.working_statements import adopt_primary_candidate

                from ..components.continuous import adopt_source
                if self.config.get("author_mode") == "continuous" and task.options.get("early_statement_section"):
                    from ..components.passive_sections import candidate_from_checkpoint
                    require(phase_context.get("author_checkpoint"), "Local capture needs a published author checkpoint.")
                    result = candidate_from_checkpoint(task, context, phase_context["author_checkpoint"])
                    context.emit("continuous_proof_adopted" if task.options.get("early_proof") else "continuous_section_adopted",
                                 {"nodes": task.options["target_nodes"],
                                 "checkpoint": phase_context["author_checkpoint"]["event"]})
                else:
                    result = (prepared_external_candidate(task, context, source_context.get("branch_base"))
                              or prepared_section_candidate(task, context) or adopt_primary_candidate(task, context)
                              or adopt_source(task, context))
            if result is None:
                from ..core.author_reuse import prepared_paper_proofs

                result = prepared_paper_proofs(task, context)
            if result is None and task.id == "citations" and self.config.get("early_citation_sources"):
                from ..components.citation_sources import assemble, prepare_partial_packet

                result = assemble(task, context)
                if result is None:
                    citation_packet = prepare_partial_packet(context)
            if result is None and task.options.get("final_part"):
                from ..components.scheduled_review import execute_part
                result = execute_part(task, context, component.execute, synthetic=component.info.synthetic)
            elif result is None:
                from ..core import review_reuse
                reuse = None if task_config.get("adjudication") or task_config.get("pending_registry") else review_reuse.plan(task, context)
                if reuse and not reuse["fresh"]:
                    result = review_reuse.combine(task, None, reuse)
                else:
                    dispatched, worker_context = review_reuse.dispatch(task, context, reuse) if reuse else (task, context)
                    from ..components.written_proofs import join_route_review, route_task

                    dispatched, original = ((dispatched, {}) if task_config.get("adjudication") else route_task(dispatched, worker_context))
                    input_fingerprint = digest(worker_context.inputs)
                    result = component.execute(dispatched, worker_context)
                    require(digest(worker_context.inputs) == input_fingerprint, "A component mutated its dispatched evidence.")
                    require(result.origin is None, "A component cannot manufacture evidence inheritance.")
                    require(not result.prior_producers, "Only the controller can bind prior registry producers.")
                    require(result.continuation is None and not result.reused_items, "Only the controller can assign continuation/reuse provenance.")
                    result = join_route_review(dispatched, worker_context, result, original)
                    if reuse and result.outcome == "complete":
                        from ..core.policy import validate_candidate
                        validate_candidate(dispatched, result, worker_context)
                    if reuse and (result.outcome == "complete" or review_reuse.checked_revision(dispatched, result, worker_context)):
                        result = review_reuse.combine(task, result, reuse)
                    elif reuse:
                        result.reused_items = [{k: v for k, v in row.items() if k != "payload"} for row in reuse["reused"]]
                if reuse:
                    context.emit("item_evidence_reuse", {"role": task.role, "reused_nodes": [row["node"] for row in reuse["reused"]],
                                                       "fresh_nodes": reuse["fresh"]})
            if task.id in {"interface_checks", "proof_checks", "citation_checks"} and isinstance(result, Result) and result.outcome == "complete":
                from ..core.bindings import validate_integrated_interfaces
                validate_integrated_interfaces(task, result, context)
        except DependencyUnavailable as error:
            result = Result({"ok": False, "controller_error": str(error)}, outcome="blocked", message=str(error))
        except ContractError as error:
            observation = self.failure_observation(aid)
            if task.role and observation and observation.get("completed") and observation.get("session_id"):
                result = Result({"controller_error": str(error), **(error.details if isinstance(error, RevisionRequired) else {})},
                                outcome="needs_revision", message=str(error), retry_self=True,
                                session_id=observation["session_id"], usage=observation.get("usage", {}), synthetic=component.info.synthetic,
                                additional_sessions=observation.get("additional_sessions", []))
            else:
                if task.id not in repairable:
                    raise
                category = error.category if isinstance(error, RevisionRequired) else repairable[task.id]
                result = Result({"ok": False, "controller_error": str(error), "merge_conflict": isinstance(error, MergeConflict),
                                 **(error.details if isinstance(error, RevisionRequired) else {})}, outcome="needs_revision", message=str(error), rework_category=category)
                from .branch_reviews import proof_context_routing
                routing = proof_context_routing(task, error, work, self.store)
                if routing:
                    result.data["proof_context_routing"] = routing
                    if not routing["repairable_nodes"]:
                        reason = "controller_scope: no proof author upstream of this check owns the open premise contexts for " + ", ".join(routing["unreachable_nodes"])
                        result = Result({**result.data, "controller_error": reason}, outcome="blocked", message=reason)
        require(isinstance(result, Result), "Components must return the public Result contract.")
        if author_plan and result.session_id:
            require(result.session_id == author_plan["session_id"], "The runtime did not continue the assigned mathematical author.")
            from ..core.continuity import observed_increment
            raw_usage = dict(result.usage)
            result.usage, counter_scope = observed_increment(raw_usage, author_plan["reported_totals_before"])
            result.continuation = {**author_plan, "reported_totals": raw_usage, "counter_scope": counter_scope}
        result.synthetic = result.synthetic or component.info.synthetic
        result.validate()
        require(context.inputs == inputs, "A component mutated a frozen input in memory.")
        require(context.config == task_config, "A component mutated its frozen configuration.")
        if task.id == "acceptance":
            from ..core.policy import final_decision
            require(result.data == final_decision(inputs, proof_route=self.config["proof_route"], proof_route_nodes=self.config["proof_route_nodes"],
                                                 review_request=self.config.get("review_request")), "A component cannot override the core acceptance decision.")
        if citation_packet and result.rework_category == "citation" and not result.retry_self and "uses" in result.data:
            # Preserve the unchanged documentary rows even when another source
            # is unavailable. The attempt still requests revision.
            from ..components.citation_sources import join_partial_packet

            try:
                join_partial_packet(result, citation_packet, context)
            except ContractError as error:
                result = Result({"controller_error": str(error), "candidate": result.data}, outcome="needs_revision",
                                session_id=result.session_id, usage=result.usage, synthetic=result.synthetic,
                                message=str(error), retry_self=True, additional_sessions=result.additional_sessions)
        if result.rework_category=="backtranslation":
            from .branch_reviews import reading_owner
            require(reading_owner(task),"Unexpected request to supersede a blind reading.")
        if task.role and (result.outcome == "complete" or result.rework_category=="backtranslation"):
            from ..core.policy import validate_candidate
            try:
                if task.role in {"inventory", "independent_inventory"}:
                    from ..core.source_locators import normalize
                    from ..core.policy import data, payload_path
                    view = payload_path(inputs, "intake", data(inputs, "intake")["view"])
                    if protected_inventory_passages:
                        from ..components.inventory_delta import check_locator_scope
                        check_locator_scope(result.data, protected_inventory_passages, view)
                    corrections = normalize(result.data, view)
                    if corrections:
                        write_json(work / "source-locator-normalization.json", corrections)
                        context.emit("source_locator_normalization", {"corrected": len(corrections)})
                    if task.role == "inventory":
                        from ..components.source import publish_inventory
                        publish_inventory(result, replace(context, inputs=inputs, work=work), view)
                if task.role in {"backtranslation", "graph_review", "statement_review", "proof_review", "final_review"}:
                    from ..core.review_reuse import independent_review_inputs
                    require(independent_review_inputs(task, result, context),
                            "Review session must differ from every actual candidate author and translator, including inherited items.")
                if task.role == "citations":
                    # Repair provenance is frozen proof evidence. Carry it by
                    # program, rather than asking a citation worker to recopy it.
                    from ..core.policy import data
                    if citation_packet:
                        from ..components.citation_sources import join_partial_packet

                        join_partial_packet(result, citation_packet, context)
                    previous = index_by_id(data(inputs, "proofs")["repairs"])
                    submitted = index_by_id(result.data["repairs"])
                    require(all(key not in submitted or submitted[key] == value for key, value in previous.items()), "Citation work changed a frozen repair record; request proof rework.")
                    result.data["repairs"] = list(previous.values()) + [row for key, row in submitted.items() if key not in previous]
                if task.options.get("final_part"):
                    from ..components.scheduled_review import validate_part
                    validate_part(task, result, context)
                else:
                    validate_candidate(task, result, context)
                    if result.rework_category=="backtranslation":
                        from .branch_reviews import check_reading_return
                        check_reading_return(task,result)
                    if task.role == "independent_inventory":
                        from ..components.census_recheck import bind_supplement

                        bind_supplement(result, context)
            except ContractError as error:
                result = Result({"controller_error": str(error), "candidate": result.data}, outcome="needs_revision",
                                session_id=result.session_id, usage=result.usage, synthetic=result.synthetic,
                                message=str(error), retry_self=True, continuation=result.continuation, reused_items=result.reused_items,
                                additional_sessions=result.additional_sessions)
        # A rejected candidate also becomes input to the next author. Bind
        # lineage after all retry/validation rewrites of the Result object.
        if task.role == "inventory" and inventory_producers and not result.origin:
            result.prior_producers = sorted(inventory_producers)
            result.validate()
            context.emit("registry_contributors_bound", {"prior_sessions": len(inventory_producers),
                                                         "outcome": result.outcome})
        bind_dossier_producers(task, result, inputs)
        if task.role == "literature" and not result.origin and (
                "literature_draft" in inputs or context.config.get("novelty_mode") == "research"):
            from ..core.review_reuse import sessions
            # A revised registry cannot turn any prior search author into an
            # independent reviewer. Preserve lineage without rebilling usage.
            producers = set(result.prior_producers)
            if "literature_draft" in inputs:
                producers.update(sessions(inputs["literature_draft"]["result"]))
            for attempt in self.store.attempts(only=task.id):
                if attempt["state"] == "done" and attempt["result"]:
                    producers.update(sessions(attempt["result"]))
            result.prior_producers = sorted(producers - {result.session_id, *result.additional_sessions})
            result.validate()
        if task.role in {"statements","proofs"} and not result.origin:
            # Resuming the native lead does not turn its section writers
            # into fresh observers. Preserve identities without re-counting
            # their CLI invocations or their tokens in this new receipt.
            from ..core.review_reuse import sessions
            producers = set().union(*(sessions(inputs[key]["result"])
                                      for key in ("primary_draft","working_draft") if key in inputs))
            from ..components.section_statements import external_writer, external_contributors
            if external_writer(task, context.config):
                producers.update(external_contributors(self.store, task))
            previous = context.config.get("author_continuation") or {}
            if task.role == "statements" and previous.get("previous_job") != task.id and previous.get("previous_attempt"):
                prior = self.store.committed_attempt(previous["previous_attempt"])
                if prior and prior["result"].get("session_id") == result.session_id:
                    producers.update(sessions(prior["result"]))
            producers.difference_update({result.session_id, *result.additional_sessions})
            if producers:
                result.prior_producers = sorted(producers)
                result.validate()
                context.emit("local_authors_bound", {"prior_sessions":len(producers)})
        if result.outcome == "complete":
            from ..core.bindings import validate_review_aggregation, validate_delivery, validate_source_contract
            validate_source_contract(task, result, context)
            validate_review_aggregation(task, result, context)
            validate_delivery(task, result, context)
        if task.id == "graph_review" and result.outcome == "complete":
            plan = inputs.get("inventory_checks", {}).get("result", {}).get("data", {}).get("inference_plan")
            if plan:
                from ..core.obligations import inference_receipt
                path = work / "inference-review.json"
                require(not path.exists() and not path.is_symlink(), "Only the controller binds grouped reviews.")
                write_json(path, inference_receipt(plan, result.data["checks"]))
        result = disputes.conclude(task, context, result, last, references)
        if cancelled():
            raise Interrupted("Run paused or this branch was superseded before publication.")
        verify_task_inputs(inputs)
        try:
            self.verify_bindings()
        except (OSError,ContractError) as error:
            raise FrozenBindingError(str(error)) from error
        # A complete attempt is committed only after its candidate and actual logs are frozen.
        write_json(work / "component-result.json", asdict(result))
        destination = self.run / "artifacts" / aid
        manifest = freeze_tree(work, destination)
        return result, destination.relative_to(self.run).as_posix(), manifest

    def rework(self, task, result, review=None):
        if review and task.capability == "nodes.merge":
            from .branch_reviews import prior_proof_conflicts
            if prior_conflicts := prior_proof_conflicts(task, result, review):
                # The writer must still rebase on the previous merge. Only
                # subsequent review eligibility consumes this narrower scope.
                review["prior_proof_conflicts"] = prior_conflicts
        if review is not None and "mathematical_rework_nodes" not in review and task.role in {"statement_review", "proof_review", "backtranslation"}:
            from .branch_reviews import affected_nodes

            review["mathematical_rework_nodes"] = sorted(affected_nodes(task, result, self.store))
        if task.id == "graph_review" and review and (recheck := result.data.get("source_census_recheck")):
            from ..components.census_recheck import recheck_scope

            evidence = self.store.completed(only={"intake", "inventory", "independent_inventory", "inventory_checks"})
            selected = {row["node"] for row in recheck["passages"]}
            key = recheck["scope_sha256"]
            numbers = [r["number"] for r in recheck.get("reference_targets",[])]
            if numbers:
                from ..components.census_references import contested
                from ..core.review_reuse import sessions
                require(set(numbers) <= set(contested(evidence,result.data)),
                        "Reference re-reading needs a located independent disagreement.")
                producers = sessions(asdict(result)) | sessions(evidence["inventory"]["result"])
                review["census_conflict_sessions"] = sorted(digest(s) for s in producers if s)
            require(recheck_scope(evidence, selected, references=numbers) == recheck,
                    "The census recheck no longer binds to the exact source.")
            if not any(event["payload"]["scope_sha256"] == key for event in self.store.events(kind="source_census_recheck_routed")):
                review["source_census_recheck"] = recheck
                reason = "Recheck the assigned original material in a fresh independent census session."
                if (result.data.get("parallel_inventory_revision") and result.data.get("findings")
                        and result.rework_category == "inventory" and not result.retry_self):
                    from ..components.revision import capture_rework_checkpoint
                    capture_rework_checkpoint(self.run, self.store)
                    self.store.invalidate_many({"independent_inventory": reason, "inventory": "Apply independently reviewed registry findings."},
                                               review=review)
                else:
                    self.store.invalidate("independent_inventory", reason, review=review)
                self.store.event("source_census_recheck_routed", {"scope_sha256": key, "nodes": sorted(selected),
                                                                  "references":numbers})
                return True
        categories = {"inventory": "inventory", "statement": "statements", "proof": "proofs", "citation": "citations", "literature": "literature"}
        allowed = {
            "edition_review": {"inventory"}, "revision_review": set(categories),
            "inventory": {"inventory"}, "independent_inventory": {"inventory"}, "graph_review": {"inventory"},
            "statements": {"inventory", "statement"}, "backtranslation": {"statement"}, "statement_review": {"inventory", "statement"},
            "proofs": {"inventory", "statement", "proof"}, "proof_review": {"inventory", "statement", "proof"},
            "citations": {"inventory", "statement", "proof", "citation"}, "literature": {"inventory", "literature"},
            "final_review": set(categories)}
        machine_allowed = {"inventory_checks": {"inventory"}, "interface_checks": {"statement"}, "proof_checks": {"statement", "proof"},
                           "citation_checks": {"statement", "proof", "citation"}, "historical_checks": {"literature"}}
        if task.options.get("node"):
            rebases = []
            category = result.rework_category or ("statement" if task.stage == 3 else "proof")
            # A failed certificate submitted with the main statement must be
            # addressed before its independent review can release the proof job.
            if task.stage == 3 and category == "proof":
                category = "statement"
            if category=="backtranslation":
                from .branch_reviews import check_reading_return, reading_owner
                check_reading_return(task,result)
                reader = reading_owner(task)
                jobs = self.store.jobs(only={reader},with_results=False)
                require(len(jobs)==1 and jobs[0]["spec"]["role"]=="backtranslation"
                        and jobs[0]["state"]=="done" and set(jobs[0]["spec"]["options"]["target_nodes"])
                        ==set(task.options["target_nodes"]),"Blind reading owner changed before rework.")
                targets = [reader]
            elif category in {"inventory", "citation", "literature"}:
                targets = [categories[category]]
            elif result.retry_self:
                targets = [task.id]
            else:
                require(category in {"statement", "proof"}, "Unknown mathematical rework category.")
                diagnosis = review or {}
                by_category = diagnosis.get("mathematical_rework_nodes_by_category", {})
                confirmed = by_category.get(category, diagnosis.get("mathematical_rework_nodes", []))
                machine_scope = result.data.get("proof_context_routing") if task.role is None and category == "proof" else None
                wanted = set(machine_scope["repairable_nodes"] if machine_scope else
                             confirmed or task.options.get("target_nodes", [task.options["node"]]))
                if category not in by_category and not machine_scope:
                    wanted |= {row["node"] for row in result.data.get("findings", [])}
                if category == "statement" and task.stage >= 4 and not confirmed and not machine_scope:
                    # Search ancestors only when the return lacks an exact owner.
                    # A scoped defect already names its own statement.
                    saved = self.store.completed(only={"node_plan"})
                    graph = index_by_id(saved.get("node_plan", {}).get("result", {}).get("data", {}).get("nodes", []))
                    pending = list(wanted)
                    while pending:
                        node = graph.get(pending.pop(), {})
                        parents = set(node.get("statement_dependencies", []) + node.get("context_dependencies", []) + node.get("proof_dependencies", [])) - wanted
                        wanted |= parents; pending.extend(parents)
                if review is not None and (confirmed or machine_scope):
                    review["mathematical_rework_nodes"] = sorted(wanted)
                owners = [row for row in self.store.jobs(with_results=False) if row["spec"]["role"] == categories[category]
                          and not row["id"].startswith("early-statement/") and row["spec"]["options"].get("node") and
                          wanted & set(row["spec"]["options"].get("target_nodes", [row["spec"]["options"]["node"]]))]
                require(owners, "No actual batch owner matches the requested node phase.")
                targets = [row["id"] for row in owners]
                if result.data.get("merge_conflict") and task.options.get("previous_merge"):
                    for owner in owners:
                        if owner["spec"]["stage"] == task.stage:
                            rebases.append((owner["id"], task.options["previous_merge"]))
            if category in {"statement", "proof"} and not result.retry_self:
                from ..components.revision import capture_rework_checkpoint
                capture_rework_checkpoint(self.run, self.store, include_completed=True)
                if category == "proof" and review is not None:
                    from ..core.proof_impact import proof_targets
                    targets = proof_targets(self.store, self.store.jobs(with_results=False), wanted, targets, review)
            for owner, baseline in rebases:
                self.store.rebase_branch(owner, baseline)
            if "inventory" in targets:
                from ..components.revision import capture_rework_checkpoint
                capture_rework_checkpoint(self.run, self.store)
            reason = result.message or result.data.get("reason", "Node review requested revision")
            affected = (self.store.invalidate(targets[0], reason, review=review) if len(targets) == 1 else
                        self.store.invalidate_many(dict.fromkeys(targets, reason), review=review))
            require(task.id in affected, "The requested revision would leave the originating review waiting on itself.")
            return True
        if result.retry_self:
            target = task.id
        elif result.rework_category:
            require(result.rework_category in allowed.get(task.role, machine_allowed.get(task.id, set())), "This role cannot reroute that part of the workflow.")
            target = categories[result.rework_category]
        else:
            target = REWORK.get("final_review" if task.options.get("final_part") else task.id)
            if task.role == "revision_review":
                decisions = [row for row in result.data["decisions"] if row["decision"] == "needs_revision"]
                priority = {"statement": 0, "proof": 1, "citation": 2, "contribution": 3}
                dimension = min(decisions, key=lambda row: priority[row["dimension"]])["dimension"] if decisions else None
                target = {"statement": "statements", "proof": "proofs", "citation": "citations", "contribution": "literature"}.get(dimension)
        if isinstance(target, dict):
            kinds = [item["kind"] for item in result.data.get("findings", [])]
            order = {"inventory": 0, "statement": 1, "proof": 2, "citation": 3, "literature": 4}
            target = target[min(kinds, key=lambda kind: order.get(kind, 100))] if kinds else None
        if target is None:
            return False
        if review is None:
            saved = self.store.jobs(only={task.id})[0]
            review = {"task": task.id, "artifact": str(self.run / saved["artifact"]),
                      "manifest": saved["artifact_manifest"], "result": saved["result"]}
        if target in {"statements", "proofs"}:
            from ..components.revision import capture_rework_checkpoint
            capture_rework_checkpoint(self.run, self.store, include_completed=True)
            category = "statement" if target == "statements" else "proof"
            selected = {row["node"] for row in result.data.get("findings", [])}
            selected |= {row["node"] for row in result.data.get("decisions", []) if row["decision"] == "needs_revision"}
            branches = [row["id"] for row in self.store.jobs() if row["spec"]["role"] == target and not row["id"].startswith("early-statement/")
                        and row["spec"]["options"].get("node") and (not selected or selected & set(row["spec"]["options"].get("target_nodes", [row["spec"]["options"]["node"]])))]
            require(branches, "No node branch matches the requested mathematical rework.")
            if selected and review is not None:
                review["mathematical_rework_nodes"] = sorted(selected)
                review["mathematical_rework_nodes_by_category"] = {category: sorted(selected)}
            if target == "proofs":
                from ..core.proof_impact import proof_targets
                branches = proof_targets(self.store, self.store.jobs(with_results=False), selected, branches, review)
            reason = result.message or result.data.get("reason", "Review requested revision")
            self.store.invalidate_many(dict.fromkeys(branches, reason), review=review)
        else:
            if target == "inventory":
                from ..components.revision import capture_rework_checkpoint
                capture_rework_checkpoint(self.run, self.store)
            self.store.invalidate(target, result.message or result.data.get("reason", "Review requested revision"), review=review)
        return True

    def run_until_wait(self, *, max_actions=None, until="delivery"):
        """No implicit total-round or token cap. max_actions is an explicit operational checkpoint."""
        from ..pipeline import controller
        controller.check_target(self.config,until)
        from .power import keep_awake
        from .timing import sleep_clock
        from . import branch_reviews
        from ..components.support_draft import author_input, draft_ready, provisional_continuation
        from ..components.early_author import early_review_ready
        from ..components.section_statements import PREFIX, pinned_inputs, sync_wave
        from ..components.passive_sections import PassiveSections
        from .review_queue import ReviewQueue
        readers = ReviewQueue()
        from ..core.continuity import main_lean_writer
        passive = PassiveSections(self.store, self.config) if self.config.get("author_mode") == "continuous" else None
        with exclusive_engine(self.run), termination_is_pause(self.store), keep_awake(self.run, self.config.get("prevent_idle_sleep", True), self.store.event):
            self.verify_bindings()
            from . import literature_hold, pending_evidence
            shared_sources = []
            literature_hold.check_parked(self.store)
            self.store.recover()
            self.store.control("running")
            # A stop may coincide with a committed return in another branch.
            # Recover the routing decision without rerunning its reviewer.
            for prior in self.store.jobs(with_results=False):
                if prior["state"] != "needs_revision" or prior["id"].startswith(PREFIX):
                    continue
                row = self.store.jobs(only={prior["id"]})[0]
                if row["state"] != "needs_revision":
                    continue
                task = Task(**row["spec"])
                result = Result(**row["result"])
                if not branch_reviews.deferred(task, result):
                    try:
                        self.rework(task, result, branch_reviews.receipt(self.run, row))
                    except Exception as error:
                        self.store.routing_failure(task.id, row["attempt"], f"{type(error).__name__}: {error}")
                        break
            graph = self.store.jobs(only={"graph_review"})
            if graph and graph[0]["state"] in {"done", "needs_revision", "blocked"} and graph[0]["result"]:
                self.sync_early_graph(sync_wave, graph[0]["attempt"], Result(**graph[0]["result"]))
            self.process_slots = ProcessSlots(self.config.get("process_workers", self.config["workers"]),
                                              expect_lead=self.config.get("author_mode") == "continuous")
            tasks = tasks_from_store(self.store)
            active, actions, last_heartbeat, frontier = {}, 0, 0, None
            completed, installed, rework_log = {}, None, []
            ready_since = {}
            proof_holds = {}
            last_offer = 0
            clock_session = uuid.uuid4().hex
            publish_key, published_at = None, 0.0
            with ThreadPoolExecutor(max_workers=self.config["workers"]) as pool:
                while True:
                    now = time.monotonic()
                    if now - last_heartbeat >= 5:
                        self.store.event("heartbeat", {"active": sorted(task.id for task, _ in active.values()),
                                                       "clock_session": clock_session, "clock": sleep_clock()})
                        last_heartbeat = now
                    if self.store.control() == "pause_requested" and not active:
                        self.store.control("paused")
                        break
                    if self.store.control() in {"failed", "blocked"} and not active:
                        break
                    if passive is not None and any(t.id == "primary_draft" for t, _ in active.values()):
                        offers = self.store.events(last_offer, kind="local_statement_offer")
                        if offers:
                            last_offer = offers[-1]["seq"]
                            if "graph_review" in completed:
                                frozen = completed["graph_review"]
                                self.sync_early_graph(sync_wave, frozen["attempt"], Result(**frozen["result"]))
                            else:
                                self.refresh_waiting_author(sync_wave)
                    current = self.store.frontier_state()
                    if current != frontier:
                        completed = self.store.current_receipts(current, completed)
                        rework_log.extend(self.store.rework_instructions(rework_log[-1]["seq"] if rework_log else 0))
                        if "node_plan" in completed:
                            plan = completed["node_plan"]["result"]["data"]
                            if installed != plan["binding"]:
                                namespace = self.store.plan_namespace(plan["binding"], completed["node_plan"]["attempt"])
                                scheduling = {**self.config, "_node_namespace": namespace,
                                    "_archive_precheck":all(self.supports(
                                        self.config["component_bindings"].get(cap,cap),"archive_precheck")
                                        for cap in ("lean.audit","nodes.merge","nodes.aggregate"))}
                                children, gates = expand_nodes(plan, scheduling)
                                self.store.install_plan(plan["binding"], children, gates, namespace=namespace)
                                installed = plan["binding"]
                                current = self.store.frontier_state()
                            from ..core.rolling import rebatch
                            if rebatch(self.store, plan, scheduling, completed):
                                current = self.store.frontier_state()
                        if "acceptance" in completed and self.store.update_early_statement_jobs([]):
                            current = self.store.frontier_state()
                        rows = self.store.jobs(with_results=False, manifest_summary=True)
                        tasks = tasks_from_store(self.store, rows)
                        frontier = current
                        if self.store.control() == "running":
                            routed = False
                            joined = list(branch_reviews.pending(self.run, self.store, rows, tasks))
                            for task, result, review in joined:
                                current_review = self.store.jobs(only={task.id}, with_results=False)[0]
                                if current_review["state"] != "needs_revision" or current_review["attempt"] != Path(review["artifact"]).name:
                                    continue
                                try:
                                    self.store.event("branch_reviews_joined", {"job": task.id, "attempts": review["peer_reviews"],
                                                                               "findings": len(result.data.get("findings", []))})
                                    routed |= bool(self.rework(task, result, review))
                                except Exception as error:
                                    self.store.routing_failure(task.id, current_review["attempt"], f"{type(error).__name__}: {error}")
                                    routed = True
                            if routed:
                                continue
                        from ..core.pending_repairs import proof_holds as holds_for
                        held = holds_for(rows)
                        if held and held != proof_holds:
                            self.store.event("proof_dispatch_deferred", {"awaiting_peer_return":held})
                        proof_holds = held
                        shared = pending_evidence.report_dependency(self.store, rows, completed)
                        if shared and shared != shared_sources:
                            self.store.event("report_shares_open_source", {"uses":shared})
                        shared_sources = shared
                    live_jobs = {task.id for task, _ in active.values()}
                    # Only this optional author may consult a previously checked
                    # registry during a repair. Do not add it to the scheduler's
                    # completed inputs, even momentarily.
                    advisory = {}
                    if ("inventory" in live_jobs and "working_draft" not in live_jobs
                            and len(active) < self.config["workers"]
                            and any(row["id"] == "working_draft" and row["state"] == "pending" for row in rows)):
                        advisory = provisional_continuation(self.run,tasks["working_draft"],completed,self.config)
                    ready = [tasks[row["id"]] for row in rows if row["state"] == "pending" and row["id"] not in live_jobs
                             and row["id"] not in proof_holds
                             and set(tasks[row["id"]].dependencies) <= completed.keys()
                             and ((row["id"] == "working_draft" and bool(advisory))
                                  or draft_ready(tasks[row["id"]], completed))
                             and early_review_ready(tasks[row["id"]], self.store, completed)]
                    generations = {row["id"]:row["generation"] for row in rows}
                    ready=controller.select(ready,self.config,completed,until,generations=generations,
                                            live_jobs=live_jobs)
                    if (any(t.options.get("candidate_only") and t.id.startswith(PREFIX) and t.id in tasks
                            for t, _ in active.values())
                            or any(t.id.startswith(PREFIX) and t.id.endswith("/check")
                                   and t.options.get("candidate_only") for t in ready)):
                        # Let an already claimed mapping finish before asking
                        # the full author for the same declarations. Failed or
                        # retired early work never becomes a dependency.
                        ready = [t for t in ready if not (t.role == "statements" and t.id.startswith("node/"))]
                    if "graph_review" in completed and self.config.get("execution_profile") == "prompt-paced":
                        # Keep the single author and its compiler feedback ahead of
                        # opportunistic reading jobs in a saturated worker pool.
                        ready.sort(key=lambda task: (task.id in {"primary_draft", "working_draft"},
                                                     not main_lean_writer(task),
                                                     task.role != "backtranslation",
                                                     task.capability == "review.written-proofs"))
                    if passive is not None:
                        from ..components.passive_sections import current_proof
                        ready = readers.select(ready, tasks, rows, completed, now)
                        ready = [task for task in ready if not task.options.get("early_proof") or
                                 task.role != "proof_review" or
                                 current_proof(self.store, completed[task.options["input_aliases"]["proofs"]])]
                        checkpoints = passive.select(ready, completed)
                        ready = [task for task in ready if task.role not in {"statements", "proofs"} or
                                 not task.options.get("early_statement_section") or task.id in checkpoints]
                        ready.sort(key=lambda task: (task.id != "primary_draft", bool(task.options.get("early_proof")),
                                                     task.id == "edition_review"))
                    ready_since = {task.id: ready_since.get(task.id, now) for task in ready}
                    if passive is not None:
                        from .review_queue import unlock_order
                        ready = unlock_order(ready, tasks, rows, completed, ready_since, now, main_lean_writer)
                    # Queue selection only removes or ranks already eligible jobs.
                    ready = pending_evidence.wait_for_readers(ready, live_jobs)
                    if self.store.control() == "running":
                        for task in ready:
                            if len(active) >= self.config["workers"] or max_actions is not None and actions >= max_actions:
                                break
                            if (self.config.get("execution_profile") == "prompt-paced" and main_lean_writer(task)
                                    and any(main_lean_writer(live) for live, _ in active.values())):
                                continue  # Invalidated workers may still be unwinding the same native session.
                            if (task.role == "statements" and task.id.startswith(PREFIX)
                                    and any(live.role == "statements" and live.id.startswith(PREFIX) for live, _ in active.values())):
                                continue
                            inputs = {**{key: completed[key] for key in task.dependencies}, **pinned_inputs(task, self.store)}
                            advisory_author = task.id == "working_draft" and bool(advisory)
                            inputs = author_input(task, inputs, {**completed,**advisory} if advisory_author else completed)
                            changes = branch_reviews.rework_feedback(rework_log, task.id)
                            phase_context = {"request_sha256": digest(self.config), "rework": changes}
                            if task.id=="primary_draft" and controller.author_only(self.config,completed,until):
                                phase_context["author_only"] = True
                            if advisory_author:
                                phase_context["provisional_continuation"] = True
                            if passive is not None and task.id in checkpoints:
                                phase_context["author_checkpoint"] = checkpoints[task.id]
                            references = {key: receipt_pointer(value) for key, value in inputs.items()}
                            aid = self.store.claim(task, references, context=phase_context,
                                                   ready_seconds=now - ready_since.pop(task.id))
                            if (self.config.get("author_mode") == "continuous" and main_lean_writer(task)
                                    and task.id != "primary_draft"):
                                self.process_slots.reserve_author(self.run / "work" / aid)
                            if task.role == "backtranslation" and self.config.get("execution_profile") == "prompt-paced":
                                self.process_slots.reserve_translation(self.run / "work" / aid)
                            active[pool.submit(self.execute, task, aid, inputs, phase_context)] = (task, aid)
                            actions += 1
                    next_publish = (current, actions)
                    monotonic_now = time.monotonic()
                    if next_publish != publish_key or monotonic_now - published_at >= 1.5:
                        self.refresh()
                        publish_key, published_at = next_publish, monotonic_now
                    if not active:
                        rows = [row for row in self.store.jobs(with_results=False) if not row["id"].startswith(PREFIX)]
                        if all(row["state"] == "done" for row in rows):
                            self.store.control("complete")
                        elif self.store.control()=="running" and until!="delivery" and controller.reached(completed,until):
                            from ..pipeline.checkpoints import describe
                            self.store.event("phase_checkpoint",describe(completed,until))
                            self.store.control("paused")
                        elif self.store.control() == "running":
                            if any(row["state"] == "failed" for row in rows):
                                self.store.control("failed")
                            else:
                                if max_actions is not None and actions >= max_actions:
                                    self.store.control("ready")
                                else:
                                    from ..presentation import waiting_on
                                    self.store.event("scheduler_no_progress", waiting_on(rows))
                                    self.store.control("blocked")
                        break
                    done, _ = wait(active, timeout=.5, return_when=FIRST_COMPLETED)
                    rework = []
                    for future in done:
                        task, aid = active.pop(future)
                        try:
                            result, artifact, manifest = future.result()
                            if self.store.commit(task, aid, result, artifact, manifest) is False:
                                # The frozen search is now a dossier, never an active judgment.
                                continue
                            if task.id=="inventory" and result.outcome=="complete" and (self.run/"graphs/initial.json").is_file():
                                from ..pipeline.backbone import record
                                delta=record(self.run,aid,result.data["nodes"])
                                self.store.event("graph_version",{"attempt":aid,**delta})
                            local_hold, decision, parked = None, {}, False
                            if "revision-decision.json" in manifest["files"]:
                                decision = load_json(self.run / artifact / "revision-decision.json")
                                self.store.event("revision_decided", {"job": task.id, "attempt":aid,
                                    "action":decision["action"], "returns":decision["returns"],
                                    "issues":len(decision["issues"]), "previous_attempt":decision["previous_attempt"],
                                    "details":decision["issues"],"decisions":decision.get("decisions",[]),
                                    "trigger":decision.get("trigger"), "site_changes":decision.get("site_changes"),
                                    "unlocated":len(decision.get("unlocated_findings", [])),
                                    "deferred":len(decision.get("pending_registry", [])),
                                    "rechecked":len(decision.get("rechecked_registry", [])),
                                    "sites":[{k:s.get(k) for k in ("owner","lane","step","use","file","first","last")}
                                             for s in decision.get("registry_sites", [])],
                                    "reason":decision.get("reason") or result.message})
                                if task.id == task.role == "graph_review" and decision["action"] == "hold":
                                    local_hold = decision.get("local_registry_hold")
                            if result.outcome == "blocked" and not task.id.startswith(PREFIX):
                                if local_hold and not result.synthetic:
                                    from ..components.graph_continuity import validated_adjudication
                                    require(validated_adjudication(self.store, aid, local_hold=True),
                                            "A bounded hold needs a verified independent adjudication.")
                                    # The graph remains blocked and absent from completed. Drain
                                    # independent work only. Quiescence still stops before acceptance.
                                    self.store.event("registry_quarantined", {"attempt":aid, **local_hold})
                                elif task.id == literature_hold.JOB and literature_hold.park_if_verified(self.store, aid):
                                    # A quarantined partition stays blocked. Its dependents
                                    # cannot run, while the mathematical branches can finish.
                                    self.refresh()
                                elif (self.config.get("recovery_mode", "off") != "off"
                                      and recovery.park_review(self.store, task, aid, result, decision)):
                                    parked = True
                                else:
                                    self.store.halt_dispatch(task, aid, "blocked", result.message or result.data.get("reason", ""))
                            if task.id == "graph_review" and not parked:
                                self.sync_early_graph(sync_wave, aid, result)
                            elif task.id in {"primary_draft", "working_draft"} and passive is not None:
                                graph = self.store.jobs(only={"graph_review"})
                                if graph and (graph[0]["state"] == "done" or graph[0]["state"] == "blocked" and graph[0]["result"]):
                                    self.sync_early_graph(sync_wave, graph[0]["attempt"], Result(**graph[0]["result"]))
                                elif (graph and graph[0]["state"] == "pending" and result.outcome == "complete"
                                      and result.data.get("working_statements")):
                                    self.refresh_waiting_author(sync_wave)
                            if result.outcome == "needs_revision" and not task.id.startswith(PREFIX) and not branch_reviews.deferred(task, result):
                                rework.append((task, result, {"task": task.id, "artifact": str(self.run / artifact),
                                                            "manifest": manifest, "result": asdict(result)}))
                        except Interrupted as error:
                            self.store.fail(task, aid, str(error), interrupted=True, observation=self.failure_observation(aid, interval=True))
                        except Exception as error:
                            import traceback
                            failed_work = self.run / "work" / aid
                            failed_work.mkdir(parents=True, exist_ok=True)
                            (failed_work / "controller-error.txt").write_text(traceback.format_exc())
                            detail = f"{type(error).__name__}: {error}"
                            current_failure = self.store.fail(task, aid, detail, observation=self.failure_observation(aid, interval=True))
                            if current_failure and not task.id.startswith(PREFIX):
                                if (self.config.get("recovery_mode", "off") != "off"
                                        and recovery.retry_machine(self.store, task, aid, error)):
                                    continue
                                self.store.halt_dispatch(task, aid, "failed", detail)
                            if isinstance(error,FrozenBindingError):
                                # No remaining author may publish against a changed
                                # global snapshot. Preserve already completed work.
                                self.store.event("frozen_binding_failure",{"job":task.id,"attempt":aid,"reason":str(error)})
                                self.store.control("failed")
                    # Invalidate the exact dependency cone. Unrelated live work
                    # keeps its session and can publish against unchanged inputs.
                    # Generation guards cancel/reject only superseded attempts.
                    if rework and self.store.control() == "running":
                        for task, result, review in rework:
                            if self.store.control() != "running":
                                break
                            aid = Path(review["artifact"]).name
                            current = self.store.jobs(only={task.id}, with_results=False)[0]
                            if current["attempt"] != aid or current["state"] != "needs_revision":
                                continue
                            try:
                                self.rework(task, result, review)
                            except Exception as error:
                                self.store.routing_failure(task.id, aid, f"{type(error).__name__}: {error}")
        self.refresh()
        return self.store.control()

    def refresh_waiting_author(self, sync_wave):
        from ..components.section_statements import waiting_author_wave
        try:
            if wave := waiting_author_wave(self.store):
                self.sync_early_graph(sync_wave, wave["attempt"], Result(**wave["result"]))
        except (ContractError, KeyError, OSError, TypeError, ValueError) as error:
            self.store.event("joined_scope_deferred", {"reason":str(error)[:240]})

    def sync_early_graph(self, sync_wave, attempt, result):
        if result.outcome == "blocked" and (result.data.get("unbound_graph_judgments") or result.data.get("recovery_hold")):
            self.store.update_early_statement_jobs([])
            return
        try:
            sync_wave(self.store, self.config, attempt, result)
        except (ContractError, OSError, KeyError, TypeError, ValueError) as error:
            if result.outcome == "blocked":
                self.store.update_early_statement_jobs([])
                self.store.control("blocked")
            self.store.event("early_statement_dispatch_failed", {"graph_attempt": attempt, "error": str(error)})

    def refresh(self):
        from ..presentation import write_live
        write_live(self.run)

    def failure_observation(self, aid, *, interval=False):
        path = self.run / "work" / aid / "usage-observation.json"
        if not path.is_file():
            return None
        value = load_json(path)
        author = path.with_name("author-continuation.json")
        if interval and author.is_file():
            plan = load_json(author)
            if value.get("session_id") == plan["session_id"]:
                from ..core.continuity import observed_increment
                raw = dict(value["usage"])
                value["usage"], scope = observed_increment(raw, plan["reported_totals_before"])
                value["continuation"] = {**plan, "reported_totals": raw, "counter_scope": scope}
        return value
