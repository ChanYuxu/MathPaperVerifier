"""Synthetic two-item workspace exercising the real machine/review boundaries."""
import unittest
from unittest.mock import patch

import fixture_plugins
import test_engine
from mathpaperverifier.components import citation_sources
from mathpaperverifier.core.contracts import Result, write_json
from mathpaperverifier.core.store import Store


class PromptStreaming(unittest.TestCase):
    setUp = test_engine.EngineTests.setUp
    make = test_engine.EngineTests.make

    def test_rolling_archive_matches_real_clean_rebuild_and_keeps_independent_reviews(self):
        self.execute_fixture(keep_modules=True)

    def test_changed_module_inventory_forces_a_new_isolated_rebuild(self):
        self.execute_fixture(keep_modules=False)

    def execute_fixture(self, keep_modules):
        blank = self.root / "empty"
        blank.mkdir()
        (blank / "Main.lean").write_text("import FormalizationBase\n\nnamespace Main\n\nend Main\n")
        (blank / "lean-toolchain").write_text("leanprover/lean4:v4.32.0\n")
        (blank / "lakefile.toml").write_text('name = "fixture"\ndefaultTargets = ["Main"]\n[[lean_lib]]\nname = "Main"\n')
        write_json(blank / "task.json", {"module": "Main", "formalization_status": "not_started",
                                         "reused_modules": [], "reused_packages": []})
        plugin = {"factory": "fixture_plugins:agent", "options": {"section_files": keep_modules}}
        run, engine = self.make(lean_project=str(blank), plugins=[plugin], execution_granularity="paper", execution_profile="prompt-paced",
                                source_partition_count=0, workers=5, process_workers=5, incremental_checks=True)
        dispatch = fixture_plugins.SyntheticCodex.execute
        def no_draft(agent, task, context):
            if task.role in {"primary_draft", "working_draft"}:
                return Result({}, outcome="blocked", synthetic=True, message="No draft in this fixture.")
            return dispatch(agent, task, context)
        assemble = citation_sources.assemble
        def final_selection(task, context):
            # Empty citations now bind the checked proof project directly.
            # Change just the requested import-only index, keeping all source
            # files intact so the invalidation test isolates module selection.
            candidate = assemble(task, context)
            self.assertEqual(candidate.origin["kind"], "checked_empty_citations")
            self.assertTrue(candidate.synthetic)
            if not keep_modules:
                self.assertIn("PaperOrder.MainResults", candidate.data["modules"])
                candidate.data["modules"] = [m for m in candidate.data["modules"] if m != "PaperOrder.MainResults"]
            return candidate
        with (patch.object(fixture_plugins.SyntheticCodex, "execute", no_draft),
              patch.object(citation_sources, "assemble", final_selection)):
            status = engine.run_until_wait(max_actions=52)
        store = Store(run)
        problems = [(r["id"], r["state"], r["error"]) for r in store.jobs(with_results=False)
                    if r["state"] not in {"done", "pending"}]
        if status != "complete":
            problems += [(r["job"], r["error"], (r["result"] or {}).get("message")) for r in store.attempts(with_results=False)[-5:]]
        self.assertEqual(status, "complete", problems)
        saved = store.completed()
        self.assertEqual(saved["acceptance"]["result"]["data"]["status"], "interim")
        self.assertTrue(saved["archive_precheck"]["result"]["data"]["replay_ready"])
        self.assertEqual(len(store.events(kind="archive_candidate_ready")), 1)
        expected = sorted(saved["archive_precheck"]["result"]["data"]["binding"]["modules"])
        actual = sorted(saved["citations"]["result"]["data"]["modules"])
        self.assertEqual(expected == actual, keep_modules)
        self.assertEqual(len(store.events(kind="archive_replay_precheck_reused")), int(keep_modules))
        if not keep_modules:
            self.assertTrue(any(row["payload"].get("mode") == "build_new" and row["payload"]["job"] == "citation_checks"
                                for row in store.events(kind="lean_audit_phase")))
        self.assertEqual(len(store.events(kind="reader_links_checked")), 3)
        self.assertTrue(any("/written_review:" in key for key in saved))
        self.assertTrue(any("/proof_review:" in key for key in saved))
        self.assertIn("reader-links.json", saved["report_draft"]["manifest"]["files"])
        self.assertTrue(saved["citation_checks"]["result"]["data"]["kernel_replay"])
        if keep_modules:
            self.assertEqual(saved["archive_precheck"]["result"]["data"]["portable_archive"]["archive_sha256"],
                             saved["citation_checks"]["result"]["data"]["portable_archive"]["archive_sha256"])
