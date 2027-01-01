from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import Mock, patch

from mathpaperverifier.components.support_draft import SupportDraft, author_input, draft_ready, submitted_sources
from mathpaperverifier.core.contracts import ComponentInfo, Context, ContractError, ProcessFailure, Result, Task
from mathpaperverifier.core.contracts import write_json
from mathpaperverifier.workflow import paper_tasks


class ScratchDraft(unittest.TestCase):
    def test_interface_sources_fill_only_empty_sections_at_the_same_original_locations(self):
        from mathpaperverifier.components.author_layout import EMPTY_SECTION, section_bindings, stage_interface_sources
        from mathpaperverifier.core.contracts import digest
        from mathpaperverifier.core.files import tree_manifest

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project, artifact = root / "project", root / "artifact"
            (project / "PaperOrder").mkdir(parents=True)
            (artifact / "draft-sources/PaperOrder").mkdir(parents=True)
            section = "PaperOrder/Section01.lean"
            (project / "Example.lean").write_text("import PaperOrder\n")
            (project / section).write_text(EMPTY_SECTION)
            original = artifact / "draft-sources" / section
            original.write_text("import PaperOrder.Support\ndef specimen := 42\n")
            helper = artifact / "draft-sources/PaperOrder/Support.lean"
            helper.write_text("def helper := 0\n")
            inventory = {"sections": [{"id": "S", "source": {"file": "paper.tex", "start_line": 2}}]}
            layout = {"S": section}
            files = tree_manifest(artifact)
            record = {"available": True, "source_only": True, "acceptance_inherited": False,
                      "section_bindings": section_bindings(inventory, layout),
                      "files": [{"file": name, "sha256": row["sha256"]} for name, row in files.items() if name.endswith("Section01.lean")]}
            draft = {"artifact": str(artifact), "manifest": {"sha256": digest(files), "files": files},
                     "result": {"data": record, "session_id": "observed", "synthetic": False, "origin": None}}
            scaffold = {"entrypoint": "Example.lean"}
            self.assertIsNone(stage_interface_sources(project, scaffold, draft, inventory, layout))
            self.assertEqual((project / section).read_text(), EMPTY_SECTION)
            record["files"] = [{"file": name, "sha256": row["sha256"]} for name, row in files.items()]
            inventory["sections"][0]["source"]["start_line"] = 3
            self.assertIsNone(stage_interface_sources(project, scaffold, draft, inventory, layout))
            inventory["sections"][0]["source"]["start_line"] = 2
            extra = artifact / "draft-sources/PaperOrder/Section99.lean"
            extra.write_text("def outOfScope := 0\n")
            binding = tree_manifest(artifact)["draft-sources/PaperOrder/Section99.lean"]
            record["files"].append({"file": "draft-sources/PaperOrder/Section99.lean", "sha256": binding["sha256"]})
            self.assertIsNone(stage_interface_sources(project, scaffold, draft, inventory, layout))
            self.assertEqual((project / section).read_text(), EMPTY_SECTION)
            expanded = tree_manifest(artifact)
            draft["manifest"] = {"sha256": digest(expanded), "files": expanded}
            result = stage_interface_sources(project, scaffold, draft, inventory, layout)
            self.assertTrue(result["advisory_only"])
            self.assertEqual(result["deferred"], {"PaperOrder/Section99.lean": "missing_source_anchor"})
            self.assertFalse((project / "PaperOrder/Section99.lean").exists())
            self.assertEqual((project / section).read_bytes(), original.read_bytes())
            self.assertEqual((project / "PaperOrder/Support.lean").read_bytes(), helper.read_bytes())
            self.assertEqual((project / "Example.lean").read_text(), "import PaperOrder\n")
            self.assertIsNone(stage_interface_sources(project, scaffold, draft, inventory, layout))

    def test_first_author_gets_heading_only_layout_from_frozen_single_tex(self):
        from mathpaperverifier.components.support_draft import primary_outline

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            view = root / "view"
            view.mkdir()
            lines = [r"\begin{document}", r"% \section{Comment}", r"\section{Definitions}",
                     r"\subsection{Models}", "Model text.", r"\section{Proof}", "Proof text.", r"\end{document}"]
            (view / "paper.tex").write_text("\n".join(lines) + "\n")
            record = {"source_view": {"paper.tex": {}}, "view": "view"}
            inputs = {"intake": {"result": {"data": record}, "artifact": str(root)}}
            config = {"fresh_manuscript": True, "entrypoint": "paper.tex"}
            context = Context(root, root, "initial-draft", config, inputs, lambda: False, lambda *_: None)
            layout, packet = primary_outline(context)
            self.assertEqual(list(layout), ["section:3", "section:4", "section:6"])
            self.assertEqual(packet["sections"][-1]["lean_file"], "PaperOrder/Section03.lean")
            self.assertFalse(packet["authoritative"])
            record["source_view"]["include.tex"] = {}
            self.assertIsNone(primary_outline(context))

    def test_earlier_section_is_staged_at_its_original_anchor_after_front_matter_is_registered(self):
        from mathpaperverifier.components.author_layout import EMPTY_SECTION, stage_interface_sources
        from mathpaperverifier.core.contracts import digest
        from mathpaperverifier.core.files import tree_manifest

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project, artifact = root / "project", root / "artifact"
            (project / "PaperOrder").mkdir(parents=True)
            old = artifact / "draft-sources/PaperOrder"
            old.mkdir(parents=True)
            (old / "Section01.lean").write_text("def draftDef := 1\n")
            (old / "Section02.lean").write_text("import PaperOrder.Section01 -- keep this comment\n\nexample : draftDef = 1 := rfl\n")
            for i in range(1, 4):
                (project / f"PaperOrder/Section{i:02}.lean").write_text(EMPTY_SECTION)
            files = tree_manifest(artifact)
            record = {"available": True, "source_only": True, "acceptance_inherited": False,
                      "section_bindings": {f"PaperOrder/Section{i:02}.lean": {"file": "paper.tex", "line": i + 1} for i in (1, 2)},
                      "files": [{"file": name, "sha256": row["sha256"]} for name, row in files.items()]}
            draft = {"artifact": str(artifact), "manifest": {"sha256": digest(files), "files": files},
                     "result": {"data": record, "session_id": "observed", "synthetic": False, "origin": None}}
            inventory = {"sections": [{"id": str(i), "source": {"file": "paper.tex", "start_line": i}} for i in range(1, 4)]}
            layout = {str(i): f"PaperOrder/Section{i:02}.lean" for i in range(1, 4)}
            staged = stage_interface_sources(project, {"entrypoint": "Example.lean"}, draft, inventory, layout)
            self.assertTrue(staged["advisory_only"])
            self.assertEqual(staged["relocated_sections"], {"PaperOrder/Section01.lean": "PaperOrder/Section02.lean",
                                                            "PaperOrder/Section02.lean": "PaperOrder/Section03.lean"})
            self.assertEqual((project / "PaperOrder/Section01.lean").read_text(), EMPTY_SECTION)
            self.assertEqual((project / "PaperOrder/Section02.lean").read_bytes(), (old / "Section01.lean").read_bytes())
            expected = "import PaperOrder.Section02 -- keep this comment\n\nexample : draftDef = 1 := rfl\n"
            self.assertEqual((project / "PaperOrder/Section03.lean").read_text(), expected)
            self.assertEqual(tree_manifest(artifact), files)

    def test_fresh_managed_scaffold_uses_the_planned_library_without_changing_math(self):
        from mathpaperverifier.components.author_layout import initialize_paper_modules

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "lakefile.toml"
            config.write_text('name = "example"\ndefaultTargets = ["Example"]\n\n[[lean_lib]]\nname = "Example"\n')
            module = root / "Example.lean"
            source = "import FormalizationBase\n\nnamespace Example\n\nend Example\n"
            module.write_text(source + "def existing := 42\n")
            layout = {"intro": "PaperOrder/Section01.lean", "proof": "PaperOrder/Section02.lean"}
            self.assertIsNone(initialize_paper_modules(root, layout))
            self.assertTrue(module.read_text().endswith("def existing := 42\n"))
            module.write_text(source)
            receipt = initialize_paper_modules(root, layout)
            self.assertFalse(receipt["mathematics_included"])
            self.assertEqual(receipt["section_files"], list(layout.values()))
            self.assertEqual(module.read_text(), "import PaperOrder\n")
            self.assertEqual([lib["name"] for lib in tomllib.loads(config.read_text())["lean_lib"]],
                             ["Example", "PaperOrder", "Support"])
            self.assertEqual((root / "PaperOrder.lean").read_text(),
                             "import PaperOrder.Section01\nimport PaperOrder.Section02\n")
            self.assertIsNone(initialize_paper_modules(root, layout))

    def test_support_library_is_never_duplicated_or_injected_into_custom_layouts(self):
        from mathpaperverifier.components.author_layout import initialize_paper_modules

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "lakefile.toml"
            original = 'name = "example"\ndefaultTargets = ["Support"]\n[[lean_lib]]\nname = "Support"\n'
            custom = original + '[[lean_lib]]\nname = "Other"\n'
            (root / "Support.lean").write_text("import FormalizationBase\n\nnamespace Support\n\nend Support\n")
            layout = {"intro": "PaperOrder/Section01.lean"}
            config.write_text(custom)
            self.assertIsNone(initialize_paper_modules(root, layout))
            self.assertEqual(config.read_text(), custom)
            config.write_text(original)
            self.assertTrue(initialize_paper_modules(root, layout))
            self.assertEqual([lib["name"] for lib in tomllib.loads(config.read_text())["lean_lib"]],
                             ["Support", "PaperOrder"])

    def test_same_run_draft_staging_preserves_the_managed_entrypoint(self):
        from mathpaperverifier.components.author_layout import stage_primary_sources
        from mathpaperverifier.core.contracts import digest
        from mathpaperverifier.core.files import tree_manifest

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            project.mkdir()
            entry = project / "Example.lean"
            entry.write_text("import PaperOrder\n")
            artifact = root / "artifact"
            sources = artifact / "draft-sources"
            (sources / "Example").mkdir(parents=True)
            (sources / "Example.lean").write_text("import Example.Support\n")
            original = sources / "Example/Support.lean"
            original.write_text("def sample := 42\n")
            files = tree_manifest(artifact)
            binding = digest(files)
            draft = {"artifact": str(artifact), "manifest": {"sha256": binding, "files": files},
                     "result": {"data": {"files": [{"file": name, "sha256": row["sha256"]} for name, row in files.items()]}}}
            scaffold = {"entrypoint": "Example.lean"}
            plan = {"primary_draft_sha256": binding}
            self.assertIsNone(stage_primary_sources(project, scaffold, draft, None))
            with self.assertRaisesRegex(ContractError, "committed draft changed"):
                stage_primary_sources(project, scaffold, draft, {"primary_draft_sha256": "wrong"})
            staged = stage_primary_sources(project, scaffold, draft, plan)
            self.assertTrue(staged["advisory_only"])
            self.assertEqual(list(staged["files"]), ["Example/Support.lean"])
            self.assertEqual(entry.read_text(), "import PaperOrder\n")
            working = project / "Example/Support.lean"
            self.assertEqual(working.read_bytes(), original.read_bytes())
            working.write_text("def sample := 43\n")
            self.assertEqual(original.read_text(), "def sample := 42\n")
            self.assertIsNone(stage_primary_sources(project, scaffold, draft, plan))
            self.assertEqual(working.read_text(), "def sample := 43\n")

    def test_draft_accepts_unambiguous_project_prefixes_and_keeps_strict_locations(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory).resolve()
            (project / "Draft.lean").write_text("def draft := 0\n")
            actual, corrected = submitted_sources(project, ["project/Draft.lean"])
            self.assertEqual(actual, {"Draft.lean": project / "Draft.lean"})
            self.assertEqual(corrected, [{"submitted": "project/Draft.lean", "project_relative": "Draft.lean"}])
            for invalid in ("../Draft.lean", "project/../Draft.lean", "Draft.lean/", "./Draft.lean"):
                with self.assertRaises(ContractError):
                    submitted_sources(project, [invalid])
            with self.assertRaisesRegex(ContractError, "listed twice"):
                submitted_sources(project, ["project/Draft.lean", "Draft.lean"])
            (project / "project").mkdir()
            (project / "project/Draft.lean").touch()
            with self.assertRaisesRegex(ContractError, "ambiguous"):
                submitted_sources(project, ["project/Draft.lean"])

    def test_only_a_published_matching_intake_candidate_reaches_an_author(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            project.mkdir()
            (project / "Hints.lean").write_text("def demo := 0\n")
            fixture = Mock(info=ComponentInfo("fixture", "1", ("agent",), synthetic=True))
            fixture.execute.return_value = Result({"files": ["Hints.lean"], "guide": "A test guide."}, session_id="draft-session")
            runner = SupportDraft(Mock(**{"get.return_value": fixture}))
            task = Task("support_draft", "lean.support-draft", 2, ("intake",), options={"agent": "fixture"})
            intake = {"manifest": {"sha256": "paper-a"}}
            inputs = {"intake": intake}
            context = Context(root, root, "run", {"support_draft_seconds": 40, "agent_timeout_seconds": 180},
                              inputs, lambda: False, lambda *_: None)
            result = runner.execute(task, context)
            self.assertEqual(fixture.execute.call_args.args[1].config["agent_timeout_seconds"], 40)
            self.assertTrue(result.synthetic)
            self.assertTrue(result.data["available"])
            self.assertFalse(result.data["acceptance_inherited"])
            self.assertEqual((root / result.data["files"][0]["file"]).read_text(), "def demo := 0\n")
            completed = {"support_draft": {"result": {"data": result.data}}}
            author = Task("statement", "codex.exec", 3, role="statements")
            self.assertIn("support_draft", author_input(author, inputs, completed))
            self.assertEqual(author_input(author, {"intake": {"manifest": {"sha256": "paper-b"}}}, completed),
                             {"intake": {"manifest": {"sha256": "paper-b"}}})
            self.assertEqual(author_input(Task("review", "codex.exec", 3, role="statement_review"), inputs, completed), inputs)

            fixture.execute.return_value = Result({"files": ["../Hints.lean"], "guide": "Invalid path."}, session_id="second")
            self.assertFalse(runner.execute(task, context).data["available"])
            fixture.execute.side_effect = ProcessFailure("Timeout")
            skipped = runner.execute(task, context)
            self.assertEqual(skipped.outcome, "complete")
            self.assertFalse(skipped.data["available"])

    def test_late_draft_is_available_only_to_its_matching_active_author(self):
        from mathpaperverifier.components.support_draft import author_drafts
        from mathpaperverifier.core.files import file_binding

        with tempfile.TemporaryDirectory() as scratch:
            run = Path(scratch).resolve()
            work = run / "work" / "author"
            work.mkdir(parents=True)
            artifact = run / "artifacts" / "late-draft"
            lean = artifact / "draft-sources" / "Paper.lean"
            lean.parent.mkdir(parents=True)
            lean.write_text("def fixture := 0\n")
            name = lean.relative_to(artifact).as_posix()
            sha = file_binding(lean)["sha256"]
            context = {"task": {"id": "statements", "role": "statements"},
                       "inputs": {"intake": {"manifest_sha256": "this-paper"}}}
            write_json(work / "controller-context.json", context)
            candidate = {"available": True, "intake_sha256": "this-paper", "source_only": True,
                         "acceptance_inherited": False, "files": [{"file": name, "sha256": sha}]}
            completed = {"interface_draft": {"artifact": str(artifact), "result": {"data": candidate, "session_id": "observed"},
                                            "manifest": {"files": {name: {"sha256": sha}}}}}
            with patch("mathpaperverifier.core.store.Store") as store:
                store.return_value.attempt_current.return_value = True
                store.return_value.completed.return_value = completed
                self.assertEqual(author_drafts(run, "author")["source_drafts"]["interface_draft"]["source_candidate"], candidate)
                context["task"] = {"id": "interface_draft", "role": None}
                write_json(work / "controller-context.json", context)
                completed["primary_draft"] = completed["interface_draft"]
                self.assertEqual(list(author_drafts(run, "author")["source_drafts"]), ["primary_draft"])
                lean.write_text("def fixture := 1\n")
                with self.assertRaisesRegex(ContractError, "committed Lean source changed"):
                    author_drafts(run, "author")
                store.return_value.attempt_current.return_value = False
                with self.assertRaisesRegex(ContractError, "no longer active"):
                    author_drafts(run, "author")

    def test_provisional_interface_draft_can_overlap_independent_graph_review(self):
        from mathpaperverifier.core.batches import paper_layout
        from fixture_support import inventory

        tasks = {task.id: task for task in paper_tasks(primary_author="fixture", interface_author="fixture")}
        provisional = tasks["interface_draft"]
        self.assertEqual(provisional.dependencies, ("intake",))
        self.assertFalse(any("interface_draft" in task.dependencies for task in tasks.values()))
        registry = inventory()
        inputs = {"intake": {"manifest": {"sha256": "original"}}}
        ready = {**inputs, "inventory": {"result": {"data": registry}},
                 "inventory_checks": {"result": {"data": {"ok": True}}}}
        self.assertFalse(draft_ready(provisional, {**inputs, "inventory": ready["inventory"]}))
        self.assertTrue(draft_ready(provisional, ready))
        self.assertEqual(set(author_input(provisional, inputs, ready)), {"intake", "inventory", "inventory_checks"})
        ready["primary_draft"] = {"result": {"data": {"available": True, "intake_sha256": "original"}}}
        self.assertTrue(draft_ready(provisional, ready))
        dispatched = author_input(provisional, inputs, ready)
        self.assertEqual(set(dispatched), {"intake", "inventory", "inventory_checks", "primary_draft"})
        self.assertEqual(paper_layout(registry), {"1": "PaperOrder/Section01.lean"})
        self.assertIn("graph_review", tasks["node_plan"].dependencies)

    def test_committed_census_starts_optional_lean_work_before_inventory_is_ready(self):
        from mathpaperverifier.components.support_draft import census_outline
        from fixture_support import span

        draft = next(task for task in paper_tasks(interface_author="fixture") if task.id == "interface_draft")
        source = {"census_kind": "source-first/1",
                  "sections": [{"id": "second", "source": span(4)}, {"id": "first", "source": span(1)}],
                  "nodes": [{"id": "D", "section": "first"}, {"id": "T", "section": "second"}]}
        intake = {"intake": {"manifest": {"sha256": "original"}}}
        committed = {**intake, "independent_inventory": {"result": {"data": source}}}
        self.assertTrue(draft_ready(draft, committed))
        self.assertEqual(set(author_input(draft, intake, committed)), {"intake", "independent_inventory"})
        files, checklist = census_outline(source)
        self.assertEqual(list(files), ["first", "second"])
        self.assertEqual(checklist["nodes"][1]["file"], "PaperOrder/Section02.lean")
        self.assertFalse(checklist["authoritative"])

    def test_primary_draft_has_an_independent_work_slot_and_no_gate(self):
        tasks = {task.id: task for task in paper_tasks(support_author="support", primary_author="main")}
        primary = tasks["primary_draft"]
        self.assertEqual(primary.dependencies, ("intake",))
        self.assertEqual(primary.options["agent"], "main")
        self.assertFalse(any("primary_draft" in task.dependencies for task in tasks.values()))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "project").mkdir()
            (root / "project/MainDraft.lean").write_text("def draft := 0\n")
            fixture = Mock(info=ComponentInfo("main", "1", ("agent",), synthetic=True))
            fixture.execute.return_value = Result({"files": ["MainDraft.lean"], "guide": "An original proof segment."},
                                                  session_id="main-session")
            inputs = {"intake": {"manifest": {"sha256": "a"}}}
            context = Context(root, root, "primary", {"primary_draft_seconds": 300, "agent_timeout_seconds": 180},
                              inputs, lambda: False, lambda *_: None)
            result = SupportDraft(Mock(**{"get.return_value": fixture})).execute(primary, context)
            dispatched, isolated = fixture.execute.call_args.args
            self.assertEqual(dispatched.role, "primary_draft")
            self.assertEqual(isolated.config["agent_timeout_seconds"], 180)
            completed = {"primary_draft": {"result": {"data": result.data}}}
            for role in ("statements", "proofs"):
                self.assertEqual(author_input(Task(role, "main", 3, role=role), inputs, completed),
                                 {**inputs, **completed})
            self.assertEqual(author_input(tasks["independent_inventory"], inputs, completed), inputs)
            self.assertTrue(result.data["source_only"])
            self.assertFalse(result.data["acceptance_inherited"])

    def test_recovery_rejects_executable_lake_files_aliases_and_path_traversal(self):
        from mathpaperverifier.components.draft_recovery import copy_recovery_sources
        from mathpaperverifier.core.contracts import ContractError

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"; project.mkdir()
            clean = root / "clean"; clean.mkdir()
            (project / "Ordinary.lean").write_text("def x := 0")
            (project / "Alias.lean").symlink_to(project / "Ordinary.lean")
            for name in ("lakefile.lean", "LakeFile.lean", "Alias.lean", "../escape.lean", "lakefile.toml"):
                with self.subTest(name=name), self.assertRaises(ContractError):
                    copy_recovery_sources(project, clean, [name])
            copy_recovery_sources(project, clean, ["Ordinary.lean"])
            self.assertEqual([p.name for p in clean.iterdir()], ["Ordinary.lean"])

    def test_working_recovery_uses_only_same_edition_manifest_and_regenerated_lake_layout(self):
        from types import SimpleNamespace
        from mathpaperverifier.components.draft_recovery import recovery_scaffold
        from mathpaperverifier.core.contracts import ContractError, digest
        from mathpaperverifier.core.files import tree_manifest

        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            primary = run / "artifacts/primary"
            work = run / "work/working"
            work.mkdir(parents=True)
            layout = {"s": "PaperOrder/Section01.lean"}
            receipt = {"module": "PaperOrder", "mathematics_included": False, "entrypoint": "Example.lean",
                       "section_files": list(layout.values())}
            write_json(primary / "author-layout-scaffold.json", receipt)
            write_json(primary / "controller-context.json", {"task": {"id": "primary_draft"}, "inputs": {
                "intake": {"attempt": "intake", "manifest_sha256": "edition"}}})
            (primary / "lakefile.lean").write_text("This executable configuration must never be copied.")
            write_json(work / "author-layout-scaffold.json", {"section_files": ["../escape"]})
            inputs = {"intake": {"attempt": "intake", "manifest": {"sha256": "edition"}},
                      "primary_draft": {"attempt": "primary", "artifact": str(primary)}}
            def freeze():
                files = tree_manifest(primary)
                inputs["primary_draft"]["manifest"] = {"files": files, "sha256": digest(files)}
            def clean(name):
                project = run / name
                project.mkdir()
                (project / "lakefile.toml").write_text('name = "example"\ndefaultTargets = ["Example"]\n'
                                                        '[[lean_lib]]\nname = "Example"\n')
                (project / "Example.lean").write_text("import FormalizationBase\n\nnamespace Example\n\nend Example\n")
                return project
            context = SimpleNamespace(run=run, work=work, config={"fresh_manuscript": True}, inputs=inputs)
            freeze()
            with patch("mathpaperverifier.components.support_draft.primary_outline", return_value=(layout, {})):
                clean_root = clean("valid")
                self.assertEqual(recovery_scaffold(context, "working_draft", clean_root), receipt)
                self.assertIn('name = "PaperOrder"', (clean_root / "lakefile.toml").read_text())
                self.assertIn('name = "Support"', (clean_root / "lakefile.toml").read_text())
                self.assertFalse((clean_root / "lakefile.lean").exists())
                inputs["intake"]["manifest"]["sha256"] = "other"
                with self.assertRaisesRegex(ContractError, "edition"):
                    recovery_scaffold(context, "working_draft", clean("wrong-edition"))
                inputs["intake"]["manifest"]["sha256"] = "edition"
                write_json(primary / "author-layout-scaffold.json", {**receipt, "section_files": ["../escape"]})
                with self.assertRaisesRegex(ContractError, "changed"):
                    recovery_scaffold(context, "working_draft", clean("tampered"))
                freeze()
                with self.assertRaisesRegex(ContractError, "deterministic scaffold"):
                    recovery_scaffold(context, "working_draft", clean("wrong-layout"))
                self.assertFalse((run / "escape").exists())

    def test_timed_out_draft_recovery_keeps_its_observed_session_and_has_no_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hint = root / "recovery.lean"
            hint.write_text("def draft := 0\n")
            write_json(root / "usage-observation.json", {"session_id": "timed-out-author", "usage": {"output_tokens": 10}})
            write_json(root / "execution/receipt.json", {"timeout": True})
            fixture = Mock(info=ComponentInfo("agent", "1", ("agent",), synthetic=True))
            fixture.execute.side_effect = ProcessFailure("Scratch author reached its deadline")
            record = {"manifest": {"sha256": "paper-a"}}
            events = Mock()
            context = Context(root, root, "author", {"support_draft_seconds": 20, "agent_timeout_seconds": 120},
                              {"intake": record}, lambda: False, events)
            task = Task("support_draft", "lean.support-draft", 2, ("intake",), options={"agent": "fixture"})
            with patch("mathpaperverifier.components.draft_recovery.recover", return_value=({"Hint.lean": hint}, "recovery guide")):
                outcome = SupportDraft(Mock(**{"get.return_value": fixture})).execute(task, context)
            self.assertTrue(outcome.data["draft_recovered"])
            self.assertFalse(outcome.data["native_response_complete"])
            self.assertTrue(outcome.data["source_only"])
            self.assertFalse(outcome.data["acceptance_inherited"])
            self.assertEqual(outcome.session_id, "timed-out-author")
            self.assertEqual(outcome.usage, {"output_tokens": 10})
            self.assertTrue(events.call_args.args[1]["partial_native_usage"])
