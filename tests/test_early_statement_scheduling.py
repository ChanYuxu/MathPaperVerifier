"""Local Step 3 receipt integration."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from mathpaperverifier.components import section_statements as sections
from mathpaperverifier.core.contracts import Context, Result, Task
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.core.store import Store
from mathpaperverifier.workflow import early_statement_tasks, paper_tasks


CONFIG = {"execution_profile": "prompt-paced", "agent_component": "codex.exec",
          "role_bindings": {}, "component_bindings": {}}


def clearance(section, version):
    return {"section": section, "targets": [section], "closure": [section], "ready": True,
            "fingerprint": version, "planned_files": {section: "PaperOrder/Section01.lean"}}


class EarlyStatementScheduling(TestCase):
    def test_frozen_graph_releases_only_complete_subset_while_main_repairs_are_pending(self):
        with TemporaryDirectory() as directory:
            store=Store(Path(directory))
            author=Task("primary_draft","lean.support-draft",2)
            later=Task("full-statement","codex.exec",3,role="statements")
            store.initialize([author,later])
            attempt=store.claim(author,{})
            store.commit(author,attempt,Result({}),"unused",{"files":{},"sha256":"unused"})
            graph={"attempt":"wave","manifest":{"sha256":"h","files":{sections.OUTCOMES:{}}}}
            inputs={name:{"attempt":name,"manifest":{"sha256":name}}for name in sections.SOURCE_INPUTS}
            scopes=[clearance("a","v1"),clearance("b","v1")]
            config={**CONFIG,"author_mode":"continuous"}
            def partial(*args,rolling,targets=None):
                return [row for row in scopes if targets is None or set(row["targets"])<=targets]
            with (patch.object(store,"committed_attempt",return_value=graph),
                  patch.object(sections,"wave_inputs",return_value=inputs),
                  patch.object(sections,"admitted_sections",side_effect=partial),
                  patch("mathpaperverifier.components.author_scope.ready_for_early_checks",return_value={"a"}) as ready):
                sections.sync_wave(store,config,"wave",Result({}))
                tasks=[q for q in store.jobs(with_results=False) if q["id"].startswith(sections.PREFIX)]
                self.assertEqual(len(tasks),6)
                self.assertTrue(all(q["spec"]["options"]["target_nodes"]==["a"]for q in tasks))
                self.assertEqual(ready.call_count,1)
                store.claim(later,{})
                sections.sync_wave(store,config,"wave",Result({}))
                self.assertEqual(ready.call_count,1)
                self.assertFalse([q for q in store.jobs(with_results=False) if q["id"].startswith(sections.PREFIX)])

    def test_graph_finish_keeps_stream_open_until_writer_finishes(self):
        with TemporaryDirectory() as directory:
            store = Store(Path(directory))
            author = Task("primary_draft", "lean.support-draft", 2)
            store.initialize([author])
            attempt = store.claim(author, {})
            graph = {"attempt": "wave", "manifest": {"sha256": "h", "files": {sections.OUTCOMES: {}}}}
            inputs = {name: {"attempt": name, "manifest": {"sha256": name}} for name in sections.SOURCE_INPUTS}
            scope = {**clearance("a", "v1"), "statement_fingerprints": {"a": "stable"}}
            config = {**CONFIG, "author_mode": "continuous"}
            with (patch.object(store, "committed_attempt", return_value=graph),
                  patch.object(sections, "wave_inputs", return_value=inputs),
                  patch.object(sections, "admitted_sections", return_value=[scope])):
                sections.sync_wave(store, config, "wave", Result({}))
                self.assertEqual(len(store.jobs(with_results=False)), 7)
                sections.sync_wave(store, config, "wave", Result({}))
                self.assertEqual(len(store.jobs(with_results=False)), 7)
                store.commit(author, attempt, Result({}, synthetic=True), "unused", {"files": {}, "sha256": "unused"})
                sections.sync_wave(store, config, "wave", Result({}))
                self.assertEqual([r["id"] for r in store.jobs(with_results=False)], ["primary_draft"])
                self.assertEqual(len(store.jobs(with_results=False, include_inactive=True)), 7)

    def test_local_chain_runs_the_normal_components_without_the_global_gate(self):
        refs = {name: {"attempt": name, "manifest_sha256": name}
                for name in (*sections.SOURCE_INPUTS, "graph_review")}
        group = early_statement_tasks(clearance("a", "v1"), refs, CONFIG)
        plan, author, check, translation, direct, compare = group
        self.assertEqual(author.dependencies, (plan.id,))
        self.assertEqual(check.component, "lean.audit")
        self.assertEqual(check.options["pinned_inputs"]["intake"], refs["intake"])
        self.assertEqual(check.options["project_job"], author.id)
        self.assertEqual(translation.options["input_aliases"]["interface_checks"], check.id)
        self.assertEqual(direct.options["statement_review_part"], "direct")
        self.assertEqual(compare.options["statement_review_part"], "round_trip")
        self.assertIn(translation.id, compare.dependencies)
        self.assertNotIn("graph_review", {dep for task in group for dep in task.dependencies})
        self.assertIn("graph_review", next(task for task in paper_tasks() if task.id == "acceptance").dependencies)

    def test_new_wave_keeps_unaffected_branches(self):
        with TemporaryDirectory() as directory:
            store = Store(Path(directory))
            store.initialize([Task("graph_review", "codex.exec", 2, role="graph_review")])
            graph = {"attempt": "wave", "manifest": {"sha256": "h", "files": {sections.OUTCOMES: {}}}}
            inputs = {name: {"attempt": name, "manifest": {"sha256": name}} for name in sections.SOURCE_INPUTS}
            first = [clearance("a", "v1"), clearance("b", "v1")]
            second = [clearance("a", "v1"), clearance("b", "v2")]
            adverse = Result({}, outcome="needs_revision", rework_category="inventory")
            with (patch.object(store, "revision_submission", return_value=graph),
                  patch.object(sections, "wave_inputs", return_value=inputs),
                  patch.object(sections, "admitted_sections", side_effect=[first, second])):
                sections.sync_wave(store, CONFIG, "wave", adverse)
                before = {row["id"] for row in store.jobs(with_results=False)}
                sections.sync_wave(store, CONFIG, "wave", adverse)
                after = {row["id"] for row in store.jobs(with_results=False)}
            self.assertEqual((len(before - after), len(after - before), len(after & before)), (6, 6, 7))
            self.assertEqual(len(store.jobs(with_results=False, include_inactive=True)), 19)

    def test_staging_does_not_overwrite_unrelated_author_edits(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            current, incoming = root / "current", root / "incoming"
            for project in (current, incoming):
                project.mkdir()
                (project / "Main.lean").write_text("def before : Nat := 1\n")
            base = tree_manifest(incoming)
            (incoming / "Main.lean").write_text("def after : Nat := 2\n")
            checked = tree_manifest(incoming)
            self.assertEqual(sections.accept_source_delta(current, incoming, base, checked), ["Main.lean"])
            self.assertEqual(tree_manifest(current), checked)
            (current / "Main.lean").write_text("def other : Nat := 3\n")
            self.assertIsNone(sections.accept_source_delta(current, incoming, base, checked))
            self.assertEqual((current / "Main.lean").read_text(), "def other : Nat := 3\n")

    def test_complete_draft_can_skip_only_the_author_call(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            work, artifact = root / "work", root / "draft"
            work.mkdir()
            (artifact / "project").mkdir(parents=True)
            (artifact / "project" / "Main.lean").write_text("def witness : Nat := 1\n")
            draft = {"attempt": "committed-draft", "artifact": str(artifact), "manifest": {"sha256": "bound"},
                     "result": {"session_id": "draft-session", "data": {"native_response_complete": True}}}
            task = Task("early-statement/a/author", "codex.exec", 3, role="statements",
                        options={"early_statement_section": "a", "target_nodes": ["a"]})
            context = Context(root, work, "author", {}, {"primary_draft": draft}, lambda: False, lambda *_: None)
            handoff = {"nodes": ["a"], "remaining": [], "missing_local_goals": [],
                       "missing_local_contexts": [], "statement_layout_repairs": []}
            with (patch("mathpaperverifier.components.working_statements.seed_working_mappings", return_value={
                        **handoff, "missing_local_goals": ["missing-goal"]}) as seed,
                  patch("mathpaperverifier.core.schemas.validate"),
                  patch("mathpaperverifier.components.section_statements.validate_project_candidate")):
                self.assertIsNone(sections.prepared_section_candidate(task, context))
                self.assertFalse((work / "project").exists())
                seed.return_value = handoff
                draft["result"]["data"]["local_evidence"] = {"requires_author_confirmation": ["pending"]}
                self.assertIsNone(sections.prepared_section_candidate(task, context))
                draft["result"]["data"].pop("local_evidence")
                result = sections.prepared_section_candidate(task, context)
            self.assertEqual(result.origin["session_id"], "draft-session")
            self.assertEqual(result.origin["attempt"], "committed-draft")
            self.assertTrue((work / "project" / "Main.lean").is_file())
