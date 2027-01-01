"""Regression of the single-writer path. A synthetic worker cannot confer acceptance."""
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import fixture_plugins
import test_engine
from fixture_support import inventory
from mathpaperverifier.components import continuous
from mathpaperverifier.components.author_layout import initialize_paper_modules
from mathpaperverifier.core.contracts import Context, ContractError, Result, Task, load_json, write_json
from mathpaperverifier.core.files import freeze_tree
from mathpaperverifier.core.store import Store
from mathpaperverifier.project import normalized_request


CODE = """-- mpv:node D
def admissible (n : Nat) : Prop := n = n
-- mpv:node T
def paperStatement : Prop := ∀ n : Nat, admissible n
-- mpv:goal local:reflexivity
def stepGoal : Prop := ∀ n : Nat, n = n
-- mpv:proof T
-- mpv:step T s1 Reflexivity.
theorem paperProof : paperStatement := by
  intro n; rfl
-- mpv:certificate local:reflexivity
theorem stepCertificate : stepGoal := by intro n; rfl
"""
LAYOUT = {"1": "PaperOrder/Section01.lean"}


class Writer(unittest.TestCase):
    setUp = test_engine.EngineTests.setUp
    make = test_engine.EngineTests.make

    def blank(self):
        blank = self.root / "empty"
        blank.mkdir()
        (blank / "Main.lean").write_text("import FormalizationBase\n\nnamespace Main\n\nend Main\n")
        (blank / "lean-toolchain").write_text("leanprover/lean4:v4.32.0\n")
        write_json(blank / "lake-manifest.json", {"version":"1.1.0", "packagesDir":".lake/packages",
                   "packages":[], "name":"fixture", "lakeDir":".lake"})
        (blank / "lakefile.toml").write_text('name = "fixture"\ndefaultTargets = ["Main"]\n[[lean_lib]]\nname = "Main"\n')
        write_json(blank / "task.json", {"module": "Main", "formalization_status": "not_started",
                                         "reused_modules": [], "reused_packages": []})
        return blank

    def test_profile_and_legacy_opt_out(self):
        raw = {**self.raw, "execution_granularity": "paper", "lean_project": str(self.blank())}
        self.assertEqual(normalized_request(raw)["author_mode"], "staged")
        fresh = normalized_request(dict(raw, fresh_manuscript=True))
        self.assertEqual((fresh["author_mode"], fresh["primary_draft_seconds"]), ("continuous", 3600))
        explicit = normalized_request(dict(raw, author_mode="continuous"))
        self.assertEqual(explicit["execution_profile"], "prompt-paced")
        self.assertEqual(normalized_request(dict(raw, execution_profile="prompt-paced",
                         author_mode="staged"))["primary_draft_seconds"], 1500)
        with self.assertRaises(ContractError):
            normalized_request(dict(raw, execution_profile="standard", author_mode="continuous"))

    def test_complete_in_one_mathematical_turn(self):
        blank = self.blank()
        run, engine = self.make(lean_project=str(blank), execution_granularity="paper", author_mode="continuous",
                                source_partition_count=0, workers=5, process_workers=5, incremental_checks=True)
        dispatch = fixture_plugins.SyntheticCodex.execute
        store = Store(run)
        turns = []
        def author(agent, task, context):
            if task.role in {"primary_draft", "working_draft", "statements", "proofs"}:
                turns.append(task.role)
                if task.role != "primary_draft":
                    raise AssertionError("Unexpected mathematical rewrite: " + task.role)
                project = context.work / "project"
                freeze_tree(blank, project)
                initialize_paper_modules(project, LAYOUT)
                (project / LAYOUT["1"]).write_text(CODE)
                # Let the graph finish before the author yields. It must not interrupt this turn.
                start = time.monotonic()
                while not store.completed(only={"graph_review"}) and time.monotonic() - start < 15:
                    time.sleep(.05)
                self.assertTrue(store.completed(only={"graph_review"}))
                self.assertFalse(context.cancelled())
                return Result({"files": [LAYOUT["1"]], "guide": "Synthetic test only."},
                              session_id="fixture-only-primary", synthetic=True)
            return dispatch(agent, task, context)
        with patch.object(fixture_plugins.SyntheticCodex, "execute", author):
            status = engine.run_until_wait(max_actions=55)
        self.assertEqual(status, "complete", [(r["id"],r["error"],(r["result"] or {}).get("message"))
                         for r in store.jobs() if r["state"] not in ("pending","done")])
        self.assertEqual(turns, ["primary_draft"])
        saved = store.completed()
        self.assertNotIn("working_draft", saved)
        self.assertEqual(len(store.events(kind="continuous_source_adopted")), 1)
        self.assertEqual(len(store.events(kind="prepared_proof_candidate")), 1)
        for key in ("interface_checks", "proof_checks", "proof_review", "statement_review", "backtranslation",
                    "citation_checks", "final_review", "acceptance", "delivery"):
            self.assertIn(key, saved)
        self.assertTrue(saved["citation_checks"]["result"]["data"]["kernel_replay"])
        self.assertEqual(saved["acceptance"]["result"]["data"]["status"], "interim")
        self.assertTrue(any("/direct" in key for key in saved))
        self.assertTrue(any("/compare" in key or "/round_trip" in key or "/round-trip" in key for key in saved))
        self.assertTrue(any("/proof_review:" in key for key in saved))
        from mathpaperverifier.runtime.timing import timeline
        flow = timeline(run, alive=False)["author_flow"]
        self.assertEqual(flow["candidate_events"]["continuous_source_adopted"], 1)
        self.assertEqual(sum(flow["native_launches"].values()), 0)
        self.assertIsNone(flow["first_section_lead_seconds"])

    def test_live_board_and_incomplete_context_seed(self):
        work = self.root / "live"
        work.mkdir()
        freeze_tree(self.blank(), work / "project")
        initialize_paper_modules(work / "project", LAYOUT)
        (work / "project" / LAYOUT["1"]).write_text(CODE.split("-- mpv:node T")[0])
        inputs = {"intake": {"manifest": {"sha256": "edition"}}, "inventory": {"result": {"data": inventory()}},
                  "primary_draft": {"attempt": "draft"}}
        notifications = []
        context = Context(self.root, work, "fixture", {"execution_profile": "prompt-paced", "author_mode": "continuous"},
                          inputs, lambda: False, lambda key, value: notifications.append(key))
        board = continuous.LiveBoard(context)
        source = {"inventory": {"attempt": "registry", "manifest_sha256": "abc"}}
        with patch("mathpaperverifier.components.author_inbox.snapshot", return_value=source), patch.object(
                board.store, "committed_attempt", return_value={"manifest": {"sha256": "abc"}, **inputs["inventory"]}):
            board.refresh()
            write_json(work / "author-inbox.json", {"inventory": {"attempt": "forged"}})
            board.refresh()
        self.assertEqual(load_json(work / "author-inbox.json"), source)
        self.assertEqual(len(load_json(work / "author-board.json")["nodes"]), 2)
        self.assertEqual(notifications, ["continuous_author_capture"])
        index = work / "binding-frontier.json"
        self.assertTrue(load_json(index)["batches"])
        self.assertEqual(load_json(index)["project_sha256"], load_json(work/"author-board.json")["project_sha256"])
        with patch("mathpaperverifier.components.author_inbox.snapshot", return_value={"inventory": None}):
            board.poll()
        for state in ("awaiting_registry", "retrying"):
            if state == "retrying":
                with patch.object(board, "refresh", side_effect=OSError("between writes")):
                    board.poll()
            self.assertEqual(load_json(index)["state"], state)
            self.assertEqual(load_json(index)["batches"], {})
            self.assertEqual(load_json(index)["files"], {})
        task = Task("writer", "fixture", 3, role="statements", options={"target_nodes": ["D","T"], "paper_batch": True})
        template = {"mappings": []}
        self.assertTrue(continuous.seed_missing(task, context, template))
        self.assertEqual([row["id"] for row in template["local_contexts"]], ["local:reflexivity"])
        self.assertEqual([row["node"] for row in template["mappings"]], ["D"])
        (work / "project" / LAYOUT["1"]).write_text(CODE.replace("-- mpv:node D", "-- bound manually"))
        self.assertTrue(continuous.seed_missing(task, context, template))
        self.assertEqual({row["node"] for row in template["mappings"]}, {"D", "T"})
        self.assertEqual(load_json(work / "captured-bindings.json")["explicit_nodes"], ["D"])
        self.assertEqual(len(template["local_contexts"]), 1)
        self.assertEqual(len(template["local_checks"]), 1)

    def test_retain_clean_sections_but_quarantine_scratch_and_dependents(self):
        from mathpaperverifier.components.author_layout import stage_interface_sources
        project = self.blank()
        layout = initialize_paper_modules(project, LAYOUT)
        sources = self.root / "saved" / "draft-sources"
        (sources / "PaperOrder").mkdir(parents=True)
        (sources / "Support").mkdir()
        (sources / "Scratch.lean").write_text("def x := 1\n")
        (sources / "Support/Keep.lean").write_text("def y := 1\n")
        (sources / "Support/Unsafe.lean").write_text("import Scratch\n")
        (sources / LAYOUT["1"]).write_text("import Support.Keep\n" + CODE)
        artifact = self.root / "immutable"
        manifest = freeze_tree(sources.parent, artifact)
        draft = {"artifact": str(artifact), "manifest": manifest, "result": {
                 "session_id": "test-only", "origin": None, "synthetic": False,
                 "data": {"continuous": True, "available": True, "source_only": True, "acceptance_inherited": False,
                          "files": [{"file": name, "sha256": row["sha256"]} for name, row in manifest["files"].items()]}}}
        staged = stage_interface_sources(project, layout, draft, inventory(), LAYOUT)
        self.assertEqual(set(staged["files"]), {LAYOUT["1"], "Support/Keep.lean"})
        self.assertEqual(set(staged["deferred"]), {"Scratch.lean", "Support/Unsafe.lean"})
        self.assertTrue(staged["advisory_only"])

    def test_count_observed_calls_separately_from_automatic_jobs(self):
        from collections import defaultdict
        from mathpaperverifier.runtime.timing import author_flow
        events = defaultdict(list)
        for proc, key, name in [(1, "main", "execution"), (2, "main", "lake"),
                                (3, "read", "execution"), (4, "fix", "execution"),
                                (5, "main", "local-evidence/team-01/execution"),
                                (6, "main", "early-local-evidence/team-02/execution")]:
            events["managed_process_started"].append({"payload": {"id": proc, "job": key,
                "attempt": key, "name": "work/" + name}})
        events["managed_process_finished"] = [{"payload": {"id": 1, "monotonic_seconds": 12}}]
        events["continuous_section_adopted"].append({"at": 42})
        flow = author_flow({"author_mode": "continuous"}, events,
                           {"main": {"role": "primary_draft"}, "read": {"role": "statement_review"},
                            "fix": {"role": "proofs"}}, {"graph_review": {"at": 70}})
        self.assertEqual(sum(flow["native_launches"].values()), 4)
        self.assertEqual(flow["native_launches"]["primary_draft"], 1)
        self.assertEqual(flow["native_launches"]["evidence_draft"], 2)
        self.assertEqual(flow["native_finished"], 1)
        self.assertEqual(flow["finished_process_seconds"], 12)
        self.assertEqual(flow["first_section_lead_seconds"], 28)

    def test_cli_request_contains_one_primary_brief_and_live_tools_without_launch(self):
        from mathpaperverifier.components import codex
        blank = self.blank()
        run, engine = self.make(lean_project=str(blank), execution_granularity="paper", author_mode="continuous",
                                source_partition_count=0, workers=5, process_workers=5, incremental_checks=True)
        self.assertEqual(engine.run_until_wait(max_actions=1), "ready")
        inputs = Store(run).completed()
        self.assertEqual(set(inputs), {"intake"})
        work = self.root / "mock-execution"
        work.mkdir()
        config = load_json(run / "request.json")
        context = Context(run, work, "no-launch", config, inputs, lambda: False, lambda *_: None)
        task = Task("primary_draft", "lean.support-draft", 2, ("intake",), role="primary_draft")
        class EndOfProbe(Exception):
            pass
        adapter = codex.CodexExec({**config["codex"], "executable": "/usr/bin/false"})
        with patch.object(codex, "execute", side_effect=EndOfProbe) as launch:
            with self.assertRaises(EndOfProbe):
                adapter.execute(task, context)
        launch.assert_called_once()
        argv = launch.call_args.args[0]
        self.assertEqual(argv[argv.index("--model")+1], "gpt-6.2-sol")
        self.assertIn('model_reasoning_effort="high"', argv)
        self.assertNotIn('model_reasoning_effort="high"', launch.call_args.kwargs["receipt_argv"])
        request = load_json(work / "request.json")
        self.assertEqual(request["instructions"], continuous.author_brief())
        self.assertEqual(request["live_evidence"]["coverage"], "author-board.json")
        self.assertIn("author-drafts", request["working_evidence"])
        self.assertIn("check-author-file", request["incremental_lean_check"]["command"])
        self.assertIn("find-author-declarations", request["lean_libraries"]["lookup"])
        self.assertEqual(request["lean_libraries"]["imports"], [*request["lean_libraries"]["lookup"], "--imports"])
        self.assertIn("targeted library imports", request["instructions"])
        self.assertIn("lean_libraries.imports", continuous.author_brief(delegated=True))
        self.assertNotIn("resume", launch.call_args.args[0])
        self.assertFalse((work / "execution").exists())

    def test_isolated_evidence_receives_bound_plan_and_no_author_session(self):
        from mathpaperverifier.components import author_index, codex, evidence_work
        blank = self.blank()
        run, engine = self.make(lean_project=str(blank), execution_granularity="paper", author_mode="continuous",
                                source_partition_count=0, workers=8, process_workers=8, incremental_checks=True)
        self.assertEqual(engine.run_until_wait(max_actions=1), "ready")
        inputs = Store(run).completed()
        config = load_json(run / "request.json")
        self.assertGreater(config["local_evidence_workers"], 0)
        basis = inventory()
        packet = self.root / "inventory"
        packet.mkdir()
        write_json(packet / "component-result.json", {"data": basis})
        source = {"result": {"data": basis}, "manifest": {"sha256": "a" * 64}, "artifact": str(packet)}
        work = self.root / "evidence"
        work.mkdir()
        from mathpaperverifier.core.contracts import digest
        frozen = freeze_tree(blank, work / "base")
        files, targets = evidence_work.partition(basis, 2)[0]
        key = {"lean_sha256": frozen["sha256"], "inventory_sha256": digest(basis)}
        plan = evidence_work.plan_for(basis, files, targets, key, author_index.starter())
        context = Context(run, work, "no-launch", config, inputs, lambda: False, lambda *_: None)
        class EndOfProbe(Exception):
            pass
        adapter = codex.CodexExec({"executable": "/usr/bin/false"})
        with patch.object(codex, "execute", side_effect=EndOfProbe) as launch:
            with self.assertRaises(EndOfProbe):
                evidence_work._branch(context, plan, work, 1, source, adapter, lambda: False)
        launch.assert_called_once()
        branch = work / "team-01"
        req = load_json(branch / "request.json")
        self.assertEqual(load_json(branch / req["evidence_plan"]), plan)
        self.assertTrue((branch / "mpv_bind.py").is_file())
        self.assertIn("preflight-evidence-draft", req["evidence_preflight"])
        self.assertEqual(load_json(Path(req["inputs"]["inventory"]["result_file"]))["data"], basis)
        self.assertFalse(req["author_continuation"])
        self.assertNotIn("resume", launch.call_args.args[0])

    def test_local_snapshot_requires_observed_event_session_and_unchanged_closure(self):
        from mathpaperverifier.components import passive_sections as passive
        from mathpaperverifier.components.early_author import primary_sources, publish_source_checkpoint
        from mathpaperverifier.workflow import early_statement_tasks
        run = self.root / "isolated"
        store = Store(run)
        main = Task("primary_draft", "lean.support-draft", 2)
        store.initialize([main])
        aid = store.claim(main, {})
        project = run / "work" / aid / "project"
        blank = self.blank()
        dependency = self.root / "LocalBase"
        dependency.mkdir()
        with (blank / "lakefile.toml").open("a") as lake:
            lake.write('[[require]]\nname = "LocalBase"\npath = "../LocalBase"\n')
        project.parent.mkdir(parents=True)
        freeze_tree(blank, project)
        initialize_paper_modules(project, LAYOUT)
        (project / "Support").mkdir(exist_ok=True)
        support = project / "Support" / "Basic.lean"
        support.write_text("def auxiliary := 1\n")
        (project / LAYOUT["1"]).write_text("import Support.Basic\n" + CODE)
        write_json(project.parent / "execution/stdout.jsonl", {"type": "thread.started", "thread_id": "unit-only"})
        files = primary_sources(project, LAYOUT["1"])
        self.assertIn("Support/Basic.lean", files)
        publish_source_checkpoint(run, aid, "PaperOrder.Section01", project, files, "edition", store)
        inputs = {"intake": {"manifest": {"sha256": "edition"}, "artifact": str(blank.parent),
                             "result": {"data": {"baseline": "empty"}}}, "inventory": {"result": {"data": inventory()}}}
        plan, task, *_ = early_statement_tasks({"section": "1", "fingerprint": "abc", "targets": ["D", "T"],
                                              "planned_files": LAYOUT}, dict.fromkeys(
                                              ("intake", "inventory", "inventory_checks", "graph_review"), {}),
                                              {"role_bindings": {}, "component_bindings": {}, "agent_component": "fixture"})
        completed = {plan.id: {"result": {"data": {"module_layout": LAYOUT}}}}
        config = {"lean_project": str(blank)}
        service = passive.PassiveSections(store, config)
        with patch("mathpaperverifier.components.section_statements.pinned_inputs", return_value=inputs), patch.object(
                passive, "SETTLE_SECONDS", 0):
            choices = service.select([task], completed)
            self.assertIn(task.id, choices, store.events(kind="local_capture_deferred"))
            proof = choices[task.id]
            work = self.root / "preview"
            work.mkdir()
            context = Context(run, work, "test", config, inputs, lambda: False, lambda *_: None)
            for bad in (dict(proof, event=0), dict(proof, author="another-thread")):
                with self.assertRaises(ContractError):
                    passive.candidate_from_checkpoint(task, context, bad)
            candidate = passive.candidate_from_checkpoint(task, context, proof)
            self.assertEqual(candidate.data["modules"], ["PaperOrder.Section01"])
            self.assertEqual(candidate.origin["producer_sessions"], ["unit-only"])
            self.assertIn(str(dependency.resolve()), (work / "project/lakefile.toml").read_text())
            support.write_text("def auxiliary := 2\n")
            self.assertFalse(service.select([task], completed))
            self.assertNotEqual(support.read_bytes(), (work / "project/Support/Basic.lean").read_bytes())

    def test_absent_or_stale_evidence_cannot_become_a_green_check(self):
        root = self.root / "draft"
        root.mkdir()
        freeze_tree(self.blank(), root / "project")
        initialize_paper_modules(root / "project", LAYOUT)
        lean = root / "project" / LAYOUT["1"]
        lean.write_text(CODE.replace("-- mpv:goal", "-- skipped:goal"))
        write_json(root / "author-board.json", {"captured": {"goals": 123}})
        manifest = freeze_tree(root, self.root / "sealed")
        from mathpaperverifier.core.contracts import digest
        from mathpaperverifier.core.files import tree_manifest
        info = {"continuous": True, "available": True, "source_only": True, "acceptance_inherited": False,
                "project_sha256": digest(tree_manifest(root / "project")), "intake_sha256": "edition",
                "native_response_complete": True}
        record = {"manifest": manifest, "attempt": "fixture", "artifact": str(self.root / "sealed"),
                  "result": {"synthetic": True, "session_id": "test", "data": info}}
        inputs = {"primary_draft": record, "intake": {"manifest": {"sha256": "edition"}},
                  "inventory": {"result": {"data": inventory()}},
                  "node_plan": {"result": {"data": {"module_layout": LAYOUT}}}}
        work = self.root / "integration"
        work.mkdir()
        context = Context(self.root, work, "fixture", {"execution_profile": "prompt-paced", "author_mode": "continuous"},
                          inputs, lambda: False, lambda *_: None)
        task = Task("writer", "fixture", 3, role="statements", options={"target_nodes": ["D","T"], "paper_batch": True})
        self.assertIsNone(continuous.adopt_source(task, context))
        self.assertFalse((work / "project").exists())
        self.assertTrue(load_json(work / "author-capture.json")["unresolved"])
        (self.root / "sealed/project" / LAYOUT["1"]).write_text(CODE)
        with self.assertRaisesRegex(ContractError, "differs"):
            continuous.adopt_source(task, context)
