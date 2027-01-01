"""Compiled development feedback is reuseable only for an exact guarded source."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mathpaperverifier.components.author_build import WORKSPACES, author_build_binding, checked_retry_build, seed_author_project
from mathpaperverifier.components.early_author import (
    available_source_checkpoints, observe_lake_sources, primary_sources, publish_source_checkpoint,
)
from mathpaperverifier.core.contracts import Context, ContractError, Task, write_json
from mathpaperverifier.core.files import file_binding, tree_manifest
from mathpaperverifier.core.store import Store
from mathpaperverifier.project import normalized_request


class AuthorBuildSeed(unittest.TestCase):
    def test_ordinary_lake_outputs_trigger_exact_source_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory).resolve()
            store = Store(run)
            task = Task("primary_draft", "lean.support-draft", 2)
            store.initialize([task])
            store.control("running")
            attempt = store.claim(task, {})
            work = run / "work" / attempt
            project = work / "project"
            products = project / ".lake/build/lib/lean"
            products.mkdir(parents=True)
            (project / "lean-toolchain").write_text("lean-pin")
            source = project / "Example.lean"
            source.write_text("def initial : Nat := 5\n")
            (products / "Example.olean").write_bytes(b"existing product from author")
            context = Context(run, work, attempt, {}, {"intake": {"manifest": {"sha256": "same-source"}}},
                              lambda: False, store.event)
            seen = {}
            with patch("mathpaperverifier.components.lean.tools_for", return_value=("lean", "lake")), \
                 patch("mathpaperverifier.components.early_author.execute", return_value={"ended": 1.5}) as lake:
                observe_lake_sources(context, seen, lambda: False)
                self.assertEqual(lake.call_args.args[0], ["lake", "build", "--no-build", "+Example"])
                checkpoint = available_source_checkpoints(run, "same-source", store)["Example"]
                self.assertEqual(checkpoint["files"]["Example.lean"]["sha256"], file_binding(source)["sha256"])
                observe_lake_sources(context, seen, lambda: False)
                self.assertEqual(lake.call_count, 1)

    def test_prompt_paced_request_starts_one_early_author_and_reserves_slots(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "paper.tex").write_text("manuscript")
            raw = {"title": "paper", "source_root": directory, "entrypoint": "paper.tex", "lean_project": directory}
            standard = normalized_request(raw)
            profile = normalized_request({**raw, "execution_profile": "prompt-paced", "workers": 9, "process_workers": 6})
            self.assertEqual(standard["primary_draft_seconds"], 0)
            with patch("mathpaperverifier.project.fresh_capacity", return_value=3):
                automatic = normalized_request({**raw, "fresh_manuscript": True})
            self.assertEqual((automatic["execution_profile"], automatic["workers"]), ("prompt-paced", 3))
            for options in ({"workers": 2}, {"execution_profile": "standard"}, {"primary_draft_seconds": 0}):
                conventional = normalized_request({**raw, "fresh_manuscript": True, **options})
                self.assertEqual(conventional["execution_profile"], "standard")
            self.assertTrue(profile["fresh_manuscript"] and profile["continuous_authors"])
            self.assertTrue(profile["parallel_statement_review"] and profile["early_citation_sources"])
            self.assertGreater(profile["primary_draft_seconds"], 0)
            self.assertEqual((profile["support_draft_seconds"], profile["interface_draft_seconds"]), (0, 0))
            self.assertEqual((profile["execution_granularity"], profile["review_parallelism"]), ("paper", 4))
            self.assertEqual(profile["source_partition_count"], 3)
            self.assertEqual(profile["proof_route"], "required")
            self.assertTrue(profile["check_novelty"])
            with self.assertRaisesRegex(ContractError, "fresh whole-paper"):
                normalized_request({**raw, "execution_profile": "prompt-paced", "execution_granularity": "node"})

    def test_early_checkpoint_exposes_only_unchanged_dependency_closure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "editable"
            project.mkdir()
            (project / "First.lean").write_text("import Helper\ndef first := x\n")
            (project / "Helper.lean").write_text("def x := 7\n")
            (project / "Unrelated.lean").write_text("def unrelated := 1\n")
            snapshot = primary_sources(project, "First.lean")
            self.assertEqual(set(snapshot), {"First.lean", "Helper.lean"})
            with patch("mathpaperverifier.core.store.Store") as mock_store:
                store = mock_store()
                store.attempt_current.return_value = True
                (project / "Helper.lean").write_text("def x := 8\n")
                publish_source_checkpoint(root, "author", "First", project, snapshot, "edition", store)
                store.event.assert_not_called()
                (project / "Helper.lean").write_text("def x := 7\n")
                publish_source_checkpoint(root, "author", "First", project, snapshot, "edition", store)
                kind, payload = store.event.call_args.args
                self.assertEqual(kind, "primary_author_source_checkpoint")
                store.events.return_value = [{"payload": payload}]
                self.assertEqual(available_source_checkpoints(root, "different-edition", store), {})
                checkpoint = available_source_checkpoints(root, "edition", store)["First"]
                self.assertTrue(checkpoint["advisory_only"])
                self.assertEqual(checkpoint["files"], snapshot)
                archived = root / payload["root"] / "Helper.lean"
                (project / "Helper.lean").write_text("def x := 9\n")
                self.assertEqual(archived.read_text(), "def x := 7\n")
                archived.write_text("def corrupted := true\n")
                with self.assertRaisesRegex(ContractError, "manifest changed"):
                    available_source_checkpoints(root, "edition", store)

    def test_retry_compiler_receipt_belongs_to_the_exact_author_submission(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            draft = {"attempt": "paper-author", "artifact_sha256": "submission", "source_sha256": "lean-source"}
            record = {"attempt": "proof-audit", "artifact": str(root), "result": {"outcome": "complete", "data": {
                "ok": True, "author_build": {"source_sha256": "lean-source"}}}}
            source = root / "controller-context.json"
            write_json(source, {"inputs": {"author": {"attempt": "paper-author", "manifest_sha256": "submission"}}})
            record["manifest"] = {"files": {source.name: file_binding(source)}}
            with patch("mathpaperverifier.core.store.Store") as store:
                store.return_value.jobs.return_value = [{"id": "proof-check", "spec": {
                    "options": {"project_job": "author", "capability": "lean.audit"}}}]
                store.return_value.attempts.return_value = [{"id": "proof-audit", "state": "done", "ended": 5.0}]
                store.return_value.committed_attempt.return_value = record
                self.assertIs(checked_retry_build(root, "author", draft), record)
                self.assertIsNone(checked_retry_build(root, "author", {**draft, "attempt": "another-author"}))
                self.assertIsNone(checked_retry_build(root, "author", {**draft, "source_sha256": "another-source"}))
                write_json(source, {"inputs": {"author": {}}})
                self.assertIsNone(checked_retry_build(root, "author", draft))

    def test_source_and_products_must_match(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            work = root / "work"
            work.mkdir()
            workspace = root / WORKSPACES / ("a" * 64)
            approved = workspace / "project"
            products = approved / ".lake/build"
            products.mkdir(parents=True)
            (workspace / "lease.lock").touch()
            (approved / "Example.lean").write_text("def x := 7\n")
            object_file = products / "Example.olean"
            object_file.write_bytes(b"committed machine object")
            write_json(workspace / "compiled-products.json", tree_manifest(products))
            source = tree_manifest(approved)
            binding = author_build_binding(root, approved, source)
            self.assertIsNotNone(binding)
            record = {"attempt": "actual-check", "result": {"data": {"ok": True, "author_build": binding, "source_manifest": source}}}
            context = Context(root, work, "active", {}, {}, lambda: False, lambda *_: None)
            project = work / "project"
            project.mkdir()
            module = project / "Example.lean"
            module.write_text("def x := 8\n")
            self.assertIsNone(seed_author_project(context, project, record))
            self.assertFalse((project / ".lake/build").exists())
            module.write_text("def x := 7\n")
            result = seed_author_project(context, project, record)
            self.assertTrue(result["advisory_only"])
            copied = project / ".lake/build/Example.olean"
            self.assertEqual(copied.read_bytes(), object_file.read_bytes())
            copied.write_bytes(b"editable author object")
            self.assertEqual(object_file.read_bytes(), b"committed machine object")
            object_file.write_bytes(b"changed controller object")
            self.assertIsNone(author_build_binding(root, approved, source))
