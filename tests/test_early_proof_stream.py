"""No Lean or model launches. Exercise the local proof queue on frozen unit fixtures."""
import unittest
from copy import deepcopy
from unittest.mock import patch

import test_continuous_author as author
from fixture_support import inventory
from test_early_statement_scheduling import CONFIG
from test_section_clearance import packet, ready_by_section
from mathpaperverifier.components import passive_sections as passive, proof_stream, section_statements
from mathpaperverifier.components.author_layout import initialize_paper_modules
from mathpaperverifier.components.early_author import primary_sources, publish_source_checkpoint
from mathpaperverifier.components.section_clearance import scope_fingerprints
from mathpaperverifier.core.contracts import Context, ContractError, Result, Task, write_json
from mathpaperverifier.core.files import freeze_tree
from mathpaperverifier.core.store import Store
from mathpaperverifier.workflow import early_proof_tasks


class EarlyProofStream(unittest.TestCase):
    setUp = author.Writer.setUp
    blank = author.Writer.blank

    def test_full_dependencies_and_proof_only_objections(self):
        inputs, outcomes, origin = packet()
        scope = proof_stream.proof_windows(inputs, outcomes, origin)
        clearance = proof_stream.approval(scope, ["T"])
        self.assertEqual(clearance["closure"], ["D", "T", "U"])
        inputs["graph_review"] = {"result": {"data": {"matches": [
            m for part in outcomes.values() for m in part["candidate"]["matches"]]}}}
        self.assertEqual(clearance["node_fingerprints"], scope_fingerprints(inputs, ["T"]))
        inputs["inventory"]["result"]["data"]["nodes"][2]["label"] = "changed"
        revised = proof_stream.proof_windows(inputs, outcomes, origin)
        self.assertNotEqual(clearance["fingerprint"], proof_stream.approval(revised, ["T"])["fingerprint"])
        rejected = outcomes["independent-later"]
        rejected["outcome"] = rejected["candidate"]["verdict"] = "needs_revision"
        source = inputs["inventory"]["result"]["data"]["nodes"][2]["source"]
        rejected["candidate"]["findings"] = [{"node": "U", "id": "gap", "source": source}]
        self.assertTrue(ready_by_section(inputs, outcomes, origin)["2"]["ready"])
        self.assertFalse(proof_stream.proof_windows(inputs, outcomes, origin)[0])

    def test_no_synthetic_incomplete_or_nonindependent_source_review(self):
        inputs, outcomes, origin = packet()
        inputs["inventory"]["result"]["synthetic"] = True
        self.assertFalse(proof_stream.proof_windows(inputs, outcomes, origin)[0])
        inputs["inventory"]["result"]["synthetic"] = False
        outcomes["independent-first"]["session"] = "inventory"
        with self.assertRaises(ContractError):
            proof_stream.proof_windows(inputs, outcomes, origin)
        del outcomes["independent-first"]
        with self.assertRaises(ContractError):
            proof_stream.proof_windows(inputs, outcomes, origin)

    def test_live_scheduler_binds_reviewed_closure_and_retires_revised_scope(self):
        store = Store(self.root / "live")
        primary = Task("primary_draft", "lean.support-draft", 2)
        store.initialize([primary])
        store.claim(primary, {})
        inputs, outcomes, origin = packet()
        config = dict(CONFIG, author_mode="continuous")
        graph = {"attempt": "wave", "result": {"synthetic": False},
                 "manifest": {"sha256": "h", "files": {section_statements.OUTCOMES: {}}}}
        def sync():
            with (patch.object(store, "committed_attempt", return_value=graph),
                  patch.object(section_statements, "wave_inputs", return_value=inputs),
                  patch("mathpaperverifier.components.section_clearance.load_graph_wave", return_value=(outcomes, origin)),
                  patch.object(proof_stream, "load_graph_wave", return_value=(outcomes, origin))):
                section_statements.sync_wave(store, config, "wave", Result({}))
            return {job["id"]: Task(**job["spec"]) for job in store.jobs(with_results=False)}
        tasks = sync()
        early = {job.id.split("/")[-1]: job for job in tasks.values() if job.options.get("early_proof")}
        self.assertEqual(set(early), {"plan", "capture", "proof-check", "proof-review"})
        capture, audit, review = early["capture"], early["proof-check"], early["proof-review"]
        self.assertEqual(set(capture.options["statement_owners"]), {"D", "T", "U"})
        for branch in capture.options["statement_owners"].values():
            self.assertIn(branch + "direct", capture.dependencies)
            self.assertIn(branch + "compare", capture.dependencies)
            self.assertIn(branch + "check", audit.dependencies)
        self.assertNotIn("graph_review", review.dependencies)
        self.assertEqual(review.role, "proof_review")
        self.assertEqual(review.options["input_aliases"]["proof_checks"], audit.id)
        self.assertEqual(tasks.keys(), sync().keys())
        inputs["inventory"]["result"]["data"]["nodes"][1]["proof_steps"][0]["claim"] = "Different proof"
        revised = sync()
        self.assertNotIn(capture.id, revised)
        self.assertEqual([key for key in tasks if key.endswith("/author")],
                         [key for key in revised if key.endswith("/author")])
        # The primary turning in the project should not cancel an already
        # eligible proof handoff from branches that have begun work.
        for job in [primary, *(t for t in revised.values() if t.role == "statements")]:
            aid = store.jobs(only={primary.id})[0]["attempt"] if job == primary else store.claim(job, {})
            store.commit(job, aid, Result({}, synthetic=True, session_id=job.id), "stub", {"files": {}, "sha256": "unit"})
        self.assertEqual(sync().keys(), revised.keys())

    def test_passive_proof_needs_exact_goal_steps_and_current_source(self):
        store = Store(self.root / "stream")
        main = Task("primary_draft", "lean.support-draft", 2)
        store.initialize([main])
        aid = store.claim(main, {})
        project = store.run / "work" / aid / "project"
        blank = self.blank()
        project.parent.mkdir(parents=True)
        freeze_tree(blank, project)
        initialize_paper_modules(project, author.LAYOUT)
        write_json(project.parent / "execution/stdout.jsonl", {"type": "thread.started", "thread_id": "unit-only"})
        source = project / author.LAYOUT["1"]
        def publish(text):
            source.write_text(text)
            publish_source_checkpoint(store.run, aid, "PaperOrder.Section01", project,
                                      primary_sources(project, author.LAYOUT["1"]), "edition", store)
        inputs = {"intake": {"manifest": {"sha256": "edition"}, "artifact": str(blank.parent),
                             "result": {"data": {"baseline": "empty"}}}, "inventory": {"result": {"data": inventory()}}}
        refs = dict.fromkeys(("intake", "inventory", "inventory_checks", "graph_review"), {})
        plan, capture, _, _ = early_proof_tasks({"section": "1", "proof_section": "1", "fingerprint": "abc",
                                               "targets": ["T"], "planned_files": author.LAYOUT}, refs, CONFIG, {"T": "x/"})
        def record(data):
            return {"result": {"data": data}, "attempt": "mock"}
        completed = {plan.id: record({"module_layout": author.LAYOUT}),
                     "x/direct": record({"verdict": "passed"}), "x/compare": record({"verdict": "passed"}),
                     "x/check": record({"ok": True, "mappings": [{"node": "T", "statement": "paperStatement",
                                                                  "construction": None}]})}
        service = passive.PassiveSections(store, {})
        with (patch.object(section_statements, "pinned_inputs", side_effect=lambda *_: dict(inputs)),
              patch.object(passive, "SETTLE_SECONDS", 0)):
            publish(author.CODE.replace("-- mpv:step T s1 Reflexivity.", ""))
            self.assertFalse(service.select([capture], completed))
            publish(author.CODE.split("-- mpv:certificate")[0])
            self.assertFalse(service.select([capture], completed))
            publish(author.CODE)
            adverse = deepcopy(completed)
            adverse["x/direct"] = {"result": {"data": {"verdict": "needs_revision"}}, "attempt": "other"}
            self.assertFalse(service.select([capture], adverse))
            selected = service.select([capture], completed)
            self.assertIn(capture.id, selected, store.events(kind="local_capture_deferred"))
            work = self.root / "preview"
            work.mkdir()
            inputs.update(completed)
            inputs.update({alias: completed[key] for alias, key in capture.options["input_aliases"].items()})
            ctx = Context(store.run, work, "test", {}, inputs, lambda: False, lambda *_: None)
            candidate = passive.candidate_from_checkpoint(capture, ctx, selected[capture.id])
            self.assertEqual(candidate.origin["role"], "proofs")
            self.assertEqual(candidate.data["proof_steps"][0]["step"], "s1")
            record = {"result": {"origin": candidate.origin}}
            self.assertTrue(passive.current_proof(store, record))
            store.commit(main, aid, Result({}, session_id="unit-only", synthetic=True), "stub", {"files": {}, "sha256": "unit"})
            self.assertTrue(passive.current_proof(store, record))
            source.write_text(author.CODE + "-- changed\n")
            self.assertFalse(passive.current_proof(store, record))
            self.assertFalse(service.select([capture], completed))

    def test_final_reuse_requires_source_compilation_steps_and_dependency_diagnostics(self):
        from dataclasses import asdict
        from fixture_support import review
        from mathpaperverifier.core.contracts import digest
        from mathpaperverifier.core.files import tree_manifest
        from mathpaperverifier.core.review_reuse import plan, receipt_pointer
        from mathpaperverifier.project import code_manifest

        run = self.root / "retained"
        store = Store(run)
        config = {"pdf": None}
        write_json(run / "request.json", config)
        write_json(run / "bindings.json", {"controller": code_manifest()})
        intake = Task("intake", "unit", 1)
        inv = Task("inventory", "unit", 2)
        census = Task("independent_inventory", "unit", 2)
        checked = Task("inventory_checks", "unit", 2)
        graph = Task("graph_review", "unit", 2, section_statements.SOURCE_INPUTS)
        refs = dict.fromkeys((*section_statements.SOURCE_INPUTS, "graph_review"), {})
        clearance = {"section": "1", "proof_section": "1", "targets": ["T"], "fingerprint": "compiled",
                     "node_fingerprints": {"T": "full-proof-source"}, "planned_files": author.LAYOUT}
        scope, capture, audit, reader = early_proof_tasks(clearance, refs, CONFIG, {"T": "x/"})
        current = Task("final-check", "unit", 4)
        store.initialize([intake, inv, census, checked, graph, scope, capture, audit, reader, current])

        def publish(task, data, *dependencies, session=None):
            finished = store.completed()
            inputs = {key: receipt_pointer(finished[key]) for key in dependencies}
            attempt = store.claim(task, inputs)
            relative = "artifacts/" + attempt
            root = run / relative
            result = Result(data, session_id=session, synthetic=True)
            write_json(root / "controller-context.json", {"task": task.json(), "inputs": inputs})
            write_json(root / "component-result.json", asdict(result))
            files = tree_manifest(root)
            store.commit(task, attempt, result, relative, {"files": files, "sha256": digest(files)})

        publish(intake, {})
        publish(inv, inventory())
        publish(census, inventory())
        publish(checked, {})
        publish(graph, {"verdict": "passed"}, *graph.dependencies)
        publish(scope, {"early_clearance": clearance}, inv.id)
        publish(capture, {"repairs": []}, scope.id, inv.id, session="unit-primary")
        compiled = {"ok": True, "producer_session": "unit-primary",
                    "node_bindings": {"T": {"statement": "a", "statement_code": "b", "proof": "c", "proof_code": "d",
                                            "local_goals": {}, "environment": {"sha256": "e"}}},
                    "proof_step_bindings": [{"node": "T", "step": "s1", "owner": "T", "source_sha256": "step",
                                             "start_offset": 1, "end_offset": 2, "mapping": {
                                                 "file": "X.lean", "declarations": ["x"], "explanation": "Reflexivity"}}],
                    "review_inputs": {"schema": "compiled-review-inputs/1", "build_config": "build",
                                      "nodes": {"T": {"interface": "i", "context": "c", "proof": "p", "status": "proved"}}}}
        publish(audit, compiled, scope.id, inv.id, capture.id)
        publish(reader, review("proof_review"), scope.id, inv.id, capture.id, audit.id, session="unit-reader")
        publish(current, compiled, inv.id)
        done = store.completed()
        inputs = {"inventory": done[inv.id], "proofs": done[capture.id], "proof_checks": done[current.id]}
        ctx = Context(run, run, "final-review", config, inputs, lambda: False, lambda *_: None)
        task = Task("formal", "unit", 4, role="proof_review", options={"target_nodes": ["T"]})
        with patch("mathpaperverifier.components.section_clearance.scope_fingerprints",
                   return_value=clearance["node_fingerprints"]) as fingers:
            reuse = plan(task, ctx)
            self.assertEqual(reuse["fresh"], [])
            self.assertTrue(reuse["reused"][0]["synthetic"])
            self.assertEqual(reuse["reused"][0]["early_source_clearance"]["node_sha256"], "full-proof-source")
            for change in (lambda d: d["node_bindings"]["T"].update(proof_code="new"),
                           lambda d: d["review_inputs"]["nodes"]["T"].update(proof="new"),
                           lambda d: d["proof_step_bindings"][0].update(end_offset=9),
                           lambda d: d.update(source_dependency_comparison={"T": {"D": {"status": "traced"}}})):
                new = deepcopy(compiled)
                change(new)
                inputs["proof_checks"]["result"]["data"] = new
                self.assertIsNone(plan(task, ctx))
            inputs["proof_checks"]["result"]["data"] = compiled
            fingers.return_value = {"T": "different-source"}
            self.assertIsNone(plan(task, ctx))

    def test_live_preview_includes_proof_bodies_without_granting_approval(self):
        import test_continuous_review
        from mathpaperverifier.core.contracts import load_json

        fixture = test_continuous_review.ContinuousReview()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.publish(1, imports="theorem statementAlreadyProved : True := by trivial\n")
        result = fixture.read(0)
        self.assertFalse(result.data["acceptance_inherited"])
        job = fixture.store.jobs(only={fixture.slots[0].id})[0]
        packet = load_json(fixture.run / "work" / job["attempt"] / "working-module.json")
        self.assertEqual(packet["proof_route_preview"]["declarations"], ["statementAlreadyProved"])
        self.assertTrue(packet["proof_route_preview"]["advisory_only"])
