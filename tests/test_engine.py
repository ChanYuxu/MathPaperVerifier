from pathlib import Path
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mathpaperverifier.core.contracts import ContractError, Context, Result, Task, load_json
from mathpaperverifier.core.files import inside, tree_manifest
from mathpaperverifier.core.policy import validate_inventory, validate_candidate
from mathpaperverifier.core.store import Store
from mathpaperverifier.project import create, registry_for
from mathpaperverifier.runtime.engine import Engine, exclusive_engine
from fixture_support import PAPER, inventory, review


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mpv-v2-tests-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "paper.tex").write_text(PAPER)
        self.raw = {"title": "Synthetic runtime fixture", "source_root": str(self.source), "entrypoint": "paper.tex",
                    "prevent_idle_sleep": False,
                    "execution_granularity": "node", "incremental_checks": False,
                    "agent_component": "fixture.codex", "plugins": [{"factory": "fixture_plugins:agent", "options": {}}]}
        Path(__file__).with_name("fixture_codex.py").chmod(0o755)

    def make(self, *, fixture_workspace=None, **overrides):
        raw = {**self.raw, **overrides}
        root = self.root if fixture_workspace is None else fixture_workspace
        run = create(raw, root / ("run-" + str(len(list(root.glob('run-*'))))))
        return run, Engine(run, registry_for(load_json(run / "request.json")))

    def test_program_starts_and_dispatches_subprocess_agents_without_outer_agent_commands(self):
        from mathpaperverifier.readmodel import reader_data

        run, engine = self.make()
        self.assertEqual(engine.run_until_wait(max_actions=6), "ready")
        completed = Store(run).completed()
        self.assertEqual(set(completed), {"intake", "edition_review", "inventory", "independent_inventory", "inventory_checks", "graph_review"})
        sessions = {value["result"]["session_id"] for value in completed.values() if value["result"]["session_id"]}
        self.assertEqual(len(sessions), 3)
        self.assertTrue(completed["inventory"]["result"]["synthetic"])
        self.assertTrue((run / "progress.html").is_file())
        self.assertEqual(completed["inventory"]["result"]["usage"]["uncached_input_tokens"], 40)
        receipt = completed["inventory_checks"]
        reader = reader_data(run, include_media=False)
        self.assertEqual(reader["evidence_bindings"]["inventory_checks"]["attempt"], receipt["attempt"])
        self.assertEqual(reader["pdf_anchors"], receipt["result"]["data"]["pdf_anchors"])

    def test_failed_gate_freezes_dispatch_and_recovery_keeps_prior_receipts(self):
        from unittest.mock import patch

        run, engine = self.make(workers=1)
        execute = engine.execute

        def fail_edition(task, *args, **kwargs):
            if task.id == "edition_review":
                raise ValueError("Synthetic broken edition reader.")
            return execute(task, *args, **kwargs)

        with patch.object(engine, "execute", side_effect=fail_edition):
            self.assertEqual(engine.run_until_wait(max_actions=6), "failed")
        jobs = {row["id"]: row["state"] for row in Store(run).jobs(with_results=False)}
        self.assertEqual(jobs["edition_review"], "failed")
        store = Store(run)
        stop = store.events(kind="dispatch_stopped")[-1]
        self.assertEqual(stop["payload"]["job"], "edition_review")
        self.assertFalse(store.events(after=stop["seq"], kind="task_started"))
        first = store.completed()["intake"]["attempt"]
        self.assertEqual(jobs["acceptance"], "pending")
        self.assertEqual(jobs["delivery"], "pending")
        self.assertIn(engine.run_until_wait(max_actions=1), {"ready", "blocked"})
        self.assertEqual(store.completed()["intake"]["attempt"], first)

    def test_accounting_reads_nested_session_and_inactive_attempt_without_review_contents(self):
        run, engine = self.make(workers=1)
        self.assertEqual(engine.run_until_wait(max_actions=1), "ready")
        store = Store(run)
        meta = {"session_id":"parent", "additional_sessions":["child-1","child-2"],
                "usage":{"input_tokens":23,"cached_input_tokens":12,"output_tokens":5},
                "reused_items":["a","b"],"synthetic":False,"continuation":{"from":"0"},
                "origin":{"kind":"inherited"},"summary":{"checks":[{"reason":"private"}]}}
        with store.transaction() as db:
            db.execute("UPDATE attempts SET result_meta=? WHERE job='intake'", (json.dumps(meta),))
            db.execute("UPDATE jobs SET active=0 WHERE id='intake'")
        rows = list(store.accounting_attempts())
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["stage"], 1)
        self.assertEqual(row["usage"], meta["usage"])
        self.assertEqual(row["additional_sessions"], meta["additional_sessions"])
        self.assertEqual(row["session_id"], "parent")
        self.assertEqual(row["reused"], 2)
        self.assertTrue(row["inherited"] and row["continuation"] and not row["synthetic"])
        self.assertNotIn("private", repr(row))

    def test_component_can_be_swapped_by_configuration_without_consumer_changes(self):
        plugins = self.raw["plugins"] + [{"factory": "fixture_plugins:source", "options": {}}]
        run, engine = self.make(plugins=plugins, component_bindings={"source.frozen": "fixture.source"})
        self.assertEqual(engine.run_until_wait(max_actions=1), "ready")
        value = Store(run).completed()["intake"]["result"]["data"]
        self.assertIn("implementation_note", value)

    def test_one_agent_role_can_change_backend_without_changing_other_roles(self):
        plugins = self.raw["plugins"] + [{"factory": "fixture_plugins:second_agent", "options": {}}]
        run, engine = self.make(plugins=plugins, role_bindings={"graph_review": "fixture.second-codex"})
        self.assertEqual(engine.run_until_wait(max_actions=6), "ready")
        specs = {row["id"]: row["spec"] for row in Store(run).jobs()}
        self.assertEqual(specs["graph_review"]["component"], "fixture.second-codex")
        self.assertEqual(specs["inventory"]["component"], "fixture.codex")

    def test_frozen_source_tampering_is_rejected_before_dispatch(self):
        run, engine = self.make()
        (run / "inputs/manuscript/paper.tex").write_text("changed")
        with self.assertRaisesRegex(ContractError, "Frozen file manifest"):
            engine.run_until_wait(max_actions=1)
        self.assertFalse(Store(run).completed())

    def test_controller_is_exclusive_and_foreign_paths_are_rejected(self):
        run, engine = self.make()
        with exclusive_engine(run):
            with self.assertRaisesRegex(ValueError, "active engine"):
                engine.run_until_wait(max_actions=1)
        with self.assertRaises(ContractError):
            inside(run, "../source/paper.tex")

    def test_stale_attempt_cannot_publish_after_invalidation(self):
        run, engine = self.make()
        store = Store(run)
        task = Task("intake", "source.frozen", 1)
        aid = store.claim(task, {})
        affected = store.invalidate("intake", "Test upstream revision")
        self.assertIn("delivery", affected)
        with self.assertRaisesRegex(ContractError, "Stale"):
            store.commit(task, aid, Result({}), "artifacts/not-written", {"files": {}, "sha256": "x"})

    def test_inventory_rejects_cycles_and_mismatched_source(self):
        value = inventory()
        value["nodes"][0]["statement_dependencies"] = ["T"]
        with self.assertRaisesRegex(ContractError, "cycle"):
            validate_inventory(value, self.source)
        value = inventory()
        value["nodes"][0]["source"]["excerpt"] = "not present"
        with self.assertRaisesRegex(ContractError, "excerpt"):
            validate_inventory(value, self.source)

    def test_proof_binding_detects_changed_helpers_but_ignores_unused_additions(self):
        from mathpaperverifier.components.lean import proof_binding
        rows = {"p": {"module": "Main", "kind": "theorem", "dependencies": ["helper"], "body_expr_repr": "use helper"},
                "helper": {"module": "Main", "kind": "theorem", "dependencies": [], "body_expr_repr": "proof A"}}
        baseline = proof_binding(rows, ["p"], {"Main"})
        rows["unused"] = {"module": "Main", "kind": "theorem", "dependencies": [], "body_expr_repr": "new unrelated certificate"}
        self.assertEqual(proof_binding(rows, ["p"], {"Main"}), baseline)
        rows["helper"]["body_expr_repr"] = "proof B"
        self.assertNotEqual(proof_binding(rows, ["p"], {"Main"}), baseline)

    def test_blind_packet_contains_custom_alias_bodies_and_compiler_locations(self):
        from mathpaperverifier.components.lean import lean_support, normalized_mappings
        project = self.root / "lean-packet"
        project.mkdir()
        (project / "Main.lean").write_text("def HiddenAlias := Nat\ndef target : Prop := HiddenAlias = Nat\n")
        rows = {
            "HiddenAlias": {"module": "Main", "kind": "definition", "is_proof": False,
                            "type": "Type", "body_expr_repr": "Nat", "source_file": "Main.lean", "source_range": [1, 0, 1, 22]},
            "target": {"module": "Main", "kind": "definition", "is_proof": False,
                       "type": "Prop", "body_expr_repr": "HiddenAlias = Nat", "source_file": "Main.lean", "source_range": [2, 0, 2, 37]}}
        support = lean_support(project, rows, {"declarations": {"target": {}}}, {"Main"})
        self.assertEqual(support["HiddenAlias"]["body_expr_repr"], "Nat")
        self.assertIn("def HiddenAlias", support["HiddenAlias"]["lean"])
        candidate = {"mappings": [{"node": "T", "statement": "target", "proof": None,
                                   "file": "Main.lean", "start_line": 999, "end_line": 999}]}
        self.assertEqual(normalized_mappings(candidate, rows)[0]["start_line"], 2)

    def test_recovery_preserves_attempts_and_finishes_only_ready_work(self):
        run, engine = self.make()
        self.assertEqual(engine.run_until_wait(max_actions=1), "ready")
        self.assertEqual(engine.run_until_wait(max_actions=4), "ready")
        events = Store(run).events()
        self.assertEqual(len([event for event in events if event["kind"] == "task_finished"]), 5)
        self.assertEqual(len(Store(run).completed()), 5)

    def test_review_rework_is_program_routed_and_preserves_independent_census(self):
        plugins = [{"factory": "fixture_plugins:agent", "options": {"rework_once": "graph_review"}}]
        run, engine = self.make(plugins=plugins)
        self.assertEqual(engine.run_until_wait(max_actions=8), "ready")
        store = Store(run)
        attempts = store.attempts()
        self.assertEqual(len([row for row in attempts if row["job"] == "independent_inventory"]), 1)
        self.assertEqual(len([row for row in attempts if row["job"] == "inventory"]), 2)
        rework = [event["payload"] for event in store.events() if event["kind"] == "rework"]
        self.assertEqual(rework[0]["target"], "inventory")
        self.assertTrue(Path(rework[0]["review"]["artifact"]).is_dir())

    def test_explicit_registry_edits_require_a_new_independent_graph_review(self):
        plugins = [{"factory": "fixture_plugins:agent", "options": {"graph_edits_once": True}}]
        run, engine = self.make(plugins=plugins)
        self.assertEqual(engine.run_until_wait(max_actions=9), "ready")
        store = Store(run)
        graph = store.attempts(only="graph_review")
        self.assertEqual([row["state"] for row in graph], ["needs_revision", "done"])
        self.assertNotEqual(graph[0]["result"]["session_id"], graph[1]["result"]["session_id"])
        saved = store.completed(only={"inventory", "graph_review"})
        inventory = saved["inventory"]["result"]
        self.assertIsNone(inventory["session_id"])
        self.assertTrue(inventory["synthetic"])
        self.assertEqual(inventory["origin"]["attempt"], graph[0]["id"])
        self.assertEqual(inventory["origin"]["editors"], [graph[0]["result"]["session_id"]])
        original_author = store.attempts(only="inventory")[0]["result"]["session_id"]
        self.assertEqual(set(inventory["origin"]["producer_sessions"]), {original_author, graph[0]["result"]["session_id"]})
        self.assertEqual(inventory["data"]["nodes"][1]["context_dependencies"], ["D"])
        local = inventory["data"]["nodes"][1]["required_checks"][-1]
        self.assertEqual(local["id"], "local:explicit-scope")
        self.assertEqual(local["source"], graph[0]["result"]["data"]["findings"][0]["source"])
        self.assertEqual(saved["graph_review"]["result"]["data"]["verdict"], "passed")

    def test_inventory_self_return_keeps_the_graph_edits_and_all_prior_contributors(self):
        from fixture_plugins import SyntheticCodex
        from unittest.mock import patch
        from mathpaperverifier.components.registry_edits import returned_authors, repair_chain
        from mathpaperverifier.core.review_reuse import sessions
        run, engine = self.make(plugins=[{"factory": "fixture_plugins:agent",
                                        "options": {"graph_edits_with_pending": True}}])
        execute = SyntheticCodex.execute
        previews = []
        def send_back_once(agent, task, context):
            result = execute(agent, task, context)
            if task.role == "inventory" and context.config.get("rework"):
                preview = load_json(context.work / "registry-edit-preview.json")
                previews.append(preview)
                result.data = preview["candidate"]
                if len(previews) == 1:
                    result.outcome = "needs_revision"
                    result.message = "Synthetic partial source return."
                    result.retry_self = True
            return result
        with patch.object(SyntheticCodex, "execute", send_back_once):
            self.assertEqual(engine.run_until_wait(max_actions=10), "ready")
        store = Store(run)
        versions = store.attempts(only="inventory")
        self.assertEqual([a["state"] for a in versions], ["done", "needs_revision", "done"])
        self.assertEqual(len(previews), 2)
        self.assertEqual(previews[0], previews[1])
        first, retry, current = (a["result"] for a in versions)
        origin = store.attempts(only="graph_review")[0]["result"]
        self.assertEqual(set(retry["prior_producers"]), sessions(first) | sessions(origin))
        self.assertEqual(set(current["prior_producers"]), sessions(retry))
        self.assertEqual(current["data"], previews[1]["candidate"])
        intake = store.completed(only={"intake"})["intake"]
        phase = load_json(run / versions[2]["artifact"] / "controller-context.json")["context"]
        ctx = Context(run, run, "test", phase, {"intake": intake}, lambda: False, lambda *_: None)
        graph, chain = repair_chain("inventory", ctx)
        self.assertEqual(graph["task"], "graph_review")
        self.assertEqual(returned_authors("inventory", ctx, chain), sessions(retry))
        with self.assertRaisesRegex(ContractError, "archived revision"):
            returned_authors("inventory", ctx, [{**chain[0], "manifest_sha256": "stale"}])
        ctx.inputs["intake"] = {**intake, "attempt": "other"}
        with self.assertRaisesRegex(ContractError, "changed source"):
            returned_authors("inventory", ctx, chain)

    def test_pending_registry_edits_preserve_program_applied_changes_in_author_delta(self):
        from mathpaperverifier.components import inventory_delta, registry_edits
        from mathpaperverifier.components.source import preflight_candidate
        from mathpaperverifier.core import source_transport
        from mathpaperverifier.core.schemas import SCHEMAS

        plugins = [{"factory": "fixture_plugins:agent", "options": {"graph_edits_with_pending": True}}]
        run, engine = self.make(plugins=plugins)
        self.assertEqual(engine.run_until_wait(max_actions=6), "ready")
        run = run.resolve()
        store = Store(run)
        change = next(event["payload"] for event in store.events() if event["kind"] == "rework")
        review_ref = change["review"]
        change["review"] = {**review_ref, "manifest_sha256": review_ref["manifest"]["sha256"]}
        intake = store.completed(only={"intake"})["intake"]
        source = Path(intake["artifact"]) / intake["result"]["data"]["view"]
        task = Task("inventory", "fixture.codex", 2, role="inventory")
        work = run / "work" / "revision-candidate"
        work.mkdir()
        phase = {"rework": [change]}
        config = {**load_json(run / "request.json"), **phase}
        context = Context(run, work, work.name, config, {"intake": intake}, lambda: False, lambda *_: None)
        self.assertIsNone(registry_edits.prepared_revision(task, context))
        (work / "controller-context.json").write_text(json.dumps({"task": task.json(), "context": phase}))
        pointers, files = source_transport.prepare(source, intake["result"]["data"]["source_view"], work)
        (work / "source-index.json").write_text(json.dumps({"files": files}))

        original = inventory_delta.previous_inventory(run, intake)
        basis = registry_edits.rework_basis(task.id, context)
        self.assertNotEqual(original["sha256"], basis["sha256"])
        focus = load_json(work / registry_edits.PENDING_EDITS)
        preview_record = load_json(Path(basis["path"]))
        self.assertEqual(focus["base_sha256"], basis["sha256"])
        self.assertEqual(focus["applied_independent_edits"], len(preview_record["applied"]))
        self.assertEqual([row["finding"]["id"] for row in focus["pending"]],
                         [row["finding"] for row in preview_record["pending"]])
        self.assertTrue(focus["pending"][0]["finding"]["source"])
        revised_node = {**basis["data"]["nodes"][0], "label": "Independently requested label change"}
        patch = {"base_sha256": basis["sha256"], "edits": [{"field": "nodes", "row": 1, "record": revised_node}]}
        (work / "candidate.json").write_text(json.dumps(patch))
        checked = preflight_candidate(run, work.name, "candidate.json")
        self.assertTrue(checked["ok"])
        transport = source_transport.schema(SCHEMAS["inventory"], targets=[])
        contract = inventory_delta.schema(transport, basis["sha256"])
        record = inventory_delta.decode(patch, contract, basis, pointers, [])
        self.assertEqual(record["nodes"][0]["label"], revised_node["label"])
        self.assertEqual(record["nodes"][1]["context_dependencies"], ["D"])
        self.assertEqual(record["nodes"][1]["required_checks"][-1]["id"], "local:explicit-scope")

        preview = Path(basis["path"])
        damaged = load_json(preview)
        damaged["pending"] = []
        preview.write_text(json.dumps(damaged))
        with self.assertRaisesRegex(ContractError, "staged source-registry edits changed"):
            preflight_candidate(run, work.name, "candidate.json")

    def test_malformed_candidate_is_retried_by_program_with_original_evidence(self):
        plugins = [{"factory": "fixture_plugins:agent", "options": {"malformed_once": "graph_review"}}]
        run, engine = self.make(plugins=plugins)
        self.assertEqual(engine.run_until_wait(max_actions=7), "ready")
        attempts = [row for row in Store(run).attempts() if row["job"] == "graph_review"]
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0]["state"], "needs_revision")
        self.assertEqual(attempts[1]["state"], "done")
        self.assertNotEqual(attempts[0]["inputs_sha256"], attempts[1]["inputs_sha256"])

    def test_local_rework_does_not_cancel_unrelated_live_census(self):
        plugins = [{"factory": "fixture_plugins:agent", "options": {
            "malformed_once": "inventory", "delay_roles": {"independent_inventory": 1.8}}}]
        run, engine = self.make(plugins=plugins)
        self.assertEqual(engine.run_until_wait(max_actions=7), "ready")
        attempts = Store(run).attempts()
        census = [row for row in attempts if row["job"] == "independent_inventory"]
        self.assertEqual(len(census), 1)
        self.assertEqual(census[0]["state"], "done")
        self.assertEqual(len([row for row in attempts if row["job"] == "inventory"]), 2)

    def test_only_invalidated_attempts_are_cancelled(self):
        run, _ = self.make()
        store = Store(run)
        inventory = Task("inventory", "fixture.codex", 2, role="inventory")
        independent = Task("independent_inventory", "fixture.codex", 2, role="independent_inventory")
        a, b = store.claim(inventory, {}), store.claim(independent, {})
        self.assertTrue(store.attempt_current(inventory.id, a))
        store.invalidate("inventory", "Synthetic local rework")
        self.assertFalse(store.attempt_current(inventory.id, a))
        self.assertTrue(store.attempt_current(independent.id, b))
        with self.assertRaisesRegex(ContractError, "Stale"):
            store.commit(inventory, a, Result({}), "artifacts/stale", {})

    def test_status_and_cancellation_read_the_committed_state_during_writes(self):
        from concurrent.futures import ThreadPoolExecutor

        run, _ = self.make()
        store = Store(run)
        inventory = Task("inventory", "fixture.codex", 2, role="inventory")
        attempt = store.claim(inventory, {})
        with ThreadPoolExecutor(max_workers=1) as pool:
            with store.transaction() as mutation:
                mutation.execute("UPDATE settings SET value='paused' WHERE key='control'")
                pending = pool.submit(lambda: (store.control(), store.attempt_current(inventory.id, attempt, respect_control=True),
                                               len(store.jobs(with_results=False))))
                status, active, jobs = pending.result(timeout=2)
                self.assertEqual(status, "ready")
                self.assertTrue(active)
                self.assertGreater(jobs, 0)
        self.assertEqual(store.control(), "paused")
        self.assertFalse(store.attempt_current(inventory.id, attempt, respect_control=True))

    def test_changed_runtime_executable_is_rejected_before_start(self):
        executable = self.root / "fixture-worker"
        executable.write_bytes(Path(__file__).with_name("fixture_codex.py").read_bytes())
        executable.chmod(0o755)
        plugins = [{"factory": "fixture_plugins:agent", "options": {"executable": str(executable)}}]
        run, engine = self.make(plugins=plugins)
        executable.write_text(executable.read_text() + "\n# changed implementation\n")
        with self.assertRaisesRegex(ContractError, "component implementation changed"):
            engine.run_until_wait(max_actions=1)

    def test_reused_worker_session_cannot_claim_independent_evidence(self):
        plugins = [{"factory": "fixture_plugins:agent", "options": {"reuse_session": "synthetic-reused"}}]
        run, engine = self.make(plugins=plugins, workers=1)
        self.assertEqual(engine.run_until_wait(max_actions=5), "failed")
        failed = [row for row in Store(run).jobs() if row["state"] == "failed"]
        self.assertTrue(any("fresh actual session" in row["error"] for row in failed))

    def test_pause_stops_actual_process_and_freezes_observed_time(self):
        plugins = self.raw["plugins"] + [{"factory": "fixture_plugins:slow_source", "options": {}}]
        run, engine = self.make(plugins=plugins, component_bindings={"source.frozen": "fixture.slow-source"})
        thread = threading.Thread(target=engine.run_until_wait)
        thread.start()
        deadline = time.time() + 10
        receipt = None
        while time.time() < deadline:
            files = list((run / "work").glob("*/slow-execution/receipt.json"))
            if files and load_json(files[0]).get("pid"):
                receipt = files[0]
                break
            time.sleep(.02)
        self.assertIsNotNone(receipt)
        Store(run).control("pause_requested")
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(Store(run).control(), "paused")
        self.assertIsNotNone(load_json(receipt)["exit_code"])
        from mathpaperverifier.presentation import projection
        first = projection(run)["stages"]["1"]["seconds"]
        time.sleep(.05)
        self.assertEqual(first, projection(run)["stages"]["1"]["seconds"])

    def test_acceptance_kernel_cannot_be_swapped_as_a_worker(self):
        with self.assertRaisesRegex(ContractError, "acceptance kernel"):
            self.make(component_bindings={"policy.accept": "fixture.source"})

    def test_drift_before_publication_stops_new_dispatch_and_keeps_the_failure(self):
        from unittest.mock import patch
        run, engine = self.make()
        first = engine.verify_bindings
        checks = []
        def drift():
            if checks:
                raise ContractError("run-wide fixture drift")
            first()
            checks.append("startup")
        with patch.object(engine,"verify_bindings",side_effect=drift):
            self.assertEqual(engine.run_until_wait(),"failed")
        store = Store(run)
        self.assertEqual([(r["job"],r["state"]) for r in store.attempts()],[("intake","failed")])
        event, = store.events(kind="frozen_binding_failure")
        self.assertEqual(event["payload"]["reason"],"run-wide fixture drift")
        self.assertFalse(store.completed())

    def test_component_cannot_mutate_frozen_configuration(self):
        plugins = self.raw["plugins"] + [{"factory": "fixture_plugins:mutating_source", "options": {}}]
        run, engine = self.make(plugins=plugins, component_bindings={"source.frozen": "fixture.mutating-source"})
        self.assertEqual(engine.run_until_wait(max_actions=1), "failed")
        self.assertTrue(any("mutated its frozen configuration" in (row["error"] or "") for row in Store(run).jobs()))

    def test_dead_executor_is_not_displayed_as_running_and_timer_stops(self):
        run, engine = self.make()
        store = Store(run)
        store.control("running")
        store.claim(Task("intake", "source.frozen", 1), {})
        from mathpaperverifier.presentation import projection
        first = projection(run)
        time.sleep(.05)
        second = projection(run)
        self.assertEqual(first["control"], "interrupted")
        self.assertFalse(first["executor_alive"])
        self.assertEqual(first["stages"]["1"]["seconds"], second["stages"]["1"]["seconds"])

    def test_missing_token_counters_are_not_reported_as_zero(self):
        run, engine = self.make()
        store = Store(run)
        task = Task("intake", "source.frozen", 1)
        aid = store.claim(task, {})
        store.commit(task, aid, Result({}, usage={"input_tokens": None, "output_tokens": 7}),
                     "artifacts/software-counter-fixture", {"files": {}, "sha256": "unused-test-digest"})
        from mathpaperverifier.presentation import projection
        usage = projection(run)["usage"]
        self.assertIsNone(usage["input_tokens"])
        self.assertIsNone(usage["cached_input_tokens"])
        self.assertEqual(usage["output_tokens"], 7)

    def test_timed_out_native_session_marks_token_totals_as_incomplete(self):
        run, engine = self.make()
        store = Store(run)
        task = Task('intake','source.frozen',1)
        aid = store.claim(task,{})
        store.fail(task,aid,'Synthetic timeout',observation={'session_id':'observed-but-no-final-usage',
                   'usage':{},'synthetic':False,'origin':None})
        from mathpaperverifier.presentation import projection
        usage = projection(run)['usage']
        self.assertEqual(usage['observed_sessions'],1)
        self.assertEqual(usage['unreported_sessions'],1)
        self.assertEqual(usage['reported_sessions'],0)
        self.assertIsNone(usage['input_tokens'])

    def test_attempt_timing_reports_monotonic_worker_time_separately(self):
        run, engine = self.make()
        self.assertEqual(engine.run_until_wait(max_actions=1),'ready')
        events = Store(run).events(kind='attempt_timing')
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]['payload']['job'],'intake')
        from mathpaperverifier.presentation import projection
        stage = projection(run)['stages']['1']
        self.assertEqual(stage['measured_attempts'],1)
        self.assertGreaterEqual(stage['measured_worker_seconds'],0)

    @unittest.skipUnless(shutil.which("pdftotext") and shutil.which("pdftoppm"), "Requires Poppler")
    def test_intake_renders_each_real_pdf_page_and_binds_extracted_text(self):
        stream = b"BT /F1 12 Tf 30 100 Td (Synthetic source only) Tj ET"
        objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                   b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
                   b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
                   b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"]
        raw, offsets = b"%PDF-1.4\n", [0]
        for index, obj in enumerate(objects, 1):
            offsets.append(len(raw))
            raw += str(index).encode() + b" 0 obj\n" + obj + b"\nendobj\n"
        offset = len(raw)
        raw += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(f"{value:010} 00000 n \n".encode() for value in offsets[1:])
        raw += b"trailer\n<< /Root 1 0 R /Size 6 >>\nstartxref\n" + str(offset).encode() + b"\n%%EOF\n"
        (self.source / "paper.pdf").write_bytes(raw)
        run, engine = self.make(pdf="paper.pdf", source_mode="edition")
        self.assertEqual(engine.run_until_wait(max_actions=1), "ready")
        intake = Store(run).completed()["intake"]
        self.assertEqual(intake["result"]["data"]["pdfs"][0]["pages"], 1)
        text = Path(intake["artifact"]) / "view/paper.pdf.pages/0001.txt"
        self.assertIn("Synthetic source", text.read_text())
        from hashlib import sha256
        sidecar = text.with_name("print-order.raw")
        self.assertIn(b"Synthetic source", sidecar.read_bytes())
        self.assertEqual(intake["result"]["data"]["pdfs"][0]["print_order"],
                         {"pdf_sha256":sha256(raw).hexdigest(),
                          "sha256":sha256(sidecar.read_bytes()).hexdigest()})


@unittest.skipUnless((Path.home() / ".elan/toolchains/leanprover--lean4---v4.32.0/bin/lean").is_file(), "Pinned Lean fixture unavailable")
class FullExecutionTests(unittest.TestCase):
    setUp = EngineTests.setUp
    make = EngineTests.make
    def test_seven_stages_use_real_lean_and_synthetic_reviews_never_accept(self):
        run, engine = self.make()
        status = engine.run_until_wait(max_actions=80)
        jobs = Store(run).jobs()
        failures = [(row["id"], row["state"], row["error"]) for row in jobs if row["state"] != "done"]
        self.assertEqual(status, "complete", failures)
        completed = Store(run).completed()
        self.assertIsNotNone(completed["citation_checks"]["result"]["data"]["kernel_replay"])
        acceptance = completed["acceptance"]["result"]["data"]
        self.assertEqual(acceptance["status"], "interim")
        self.assertEqual(acceptance["dependency_fidelity"]["issues"], [])
        self.assertEqual(set(acceptance["dependency_fidelity"]["receipts"]), {"3", "4", "5"})
        self.assertEqual(acceptance["dependency_fidelity"]["status"], "explained")
        self.assertTrue(any("synthetic" in row for row in acceptance["blockers"]))
        self.assertEqual(completed["intake"]["result"]["data"]["source_mode"], "tex")
        self.assertEqual(completed["edition_review"]["result"]["data"]["pages"], [])
        self.assertFalse(any(row["kind"] == "missing_pdf" for row in acceptance["next_steps"]))
        report = Path(completed["delivery"]["artifact"]) / "report.html"
        self.assertIn("paperStatement", report.read_text())
        import re
        snapshot = json.loads(re.search(r"<script type='application/json' id='initial'>(.*?)</script>", report.read_text(), re.S).group(1))
        self.assertEqual(snapshot["control"], "complete")
        self.assertFalse(snapshot["executor_alive"])
        self.assertEqual(snapshot["stages"]["7"]["done"], snapshot["stages"]["7"]["total"])
        self.assertTrue(all(job["state"] == "done" for job in snapshot["jobs"]))
        self.assertTrue((report.parent / "lean-project.zip").is_file())
        metrics = load_json(report.parent / "phase-metrics.json")["timing"]
        self.assertGreater(metrics["processes"]["launched"], 0)
        self.assertLessEqual(metrics["processes"]["peak"], metrics["configured_processes"])
        self.assertIn("final_html", {row.get("phase") for row in metrics["phases"]})
        from mathpaperverifier.core.files import file_binding
        checked = completed["citation_checks"]
        archive = checked["result"]["data"]["portable_archive"]
        reproduction = load_json(report.parent / "reproduction.json")
        self.assertEqual(reproduction, load_json(Path(checked["artifact"]) / archive["receipt"]))
        self.assertEqual(reproduction["archive_sha256"], file_binding(report.parent / "lean-project.zip")["sha256"])
        self.assertFalse((report.parent / "reproduction-checks").exists())
        self.assertEqual(reproduction["kernel_replay"], checked["result"]["data"]["kernel_replay"])
        execution = load_json(report.parent / "checks/citation_checks/checks/replay/receipt.json")
        self.assertTrue(execution["cwd"].endswith("/checks/isolated-project"))
        self.assertEqual(execution["exit_code"], 0)
        prepared = load_json(report.parent / "checks/citation_checks/checks/isolated-build/prepared.json")
        self.assertEqual(prepared["process"]["exit_code"], 0)
        self.assertLessEqual(prepared["process"]["ended"], execution["started"])
        self.assertIn("isolated-build/receipt.json", reproduction["checks"])
