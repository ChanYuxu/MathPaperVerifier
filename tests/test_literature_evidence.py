from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mathpaperverifier.components.literature_revision import prepare_literature_revision, stage_primary_documents
from mathpaperverifier.core.contracts import Context, ContractError, Result, Task, digest, write_json
from mathpaperverifier.core.evidence_dates import validate_evidence_date
from mathpaperverifier.core.files import file_binding, tree_manifest
from mathpaperverifier.core.policy import validate_literature_evidence
from mathpaperverifier.core.schemas import SCHEMAS, validate
from mathpaperverifier.core.store import Store


class LiteratureEvidence(unittest.TestCase):
    def test_search_draft_stages_documents_and_changed_topics_without_a_verdict(self):
        from unittest.mock import Mock, patch
        from mathpaperverifier.components.literature_draft import LiteratureDraft, stage_dossier
        from mathpaperverifier.core.contracts import load_json
        from mathpaperverifier.core.review_reuse import sessions
        from mathpaperverifier.workflow import paper_tasks
        from mathpaperverifier.components.support_draft import author_input, draft_ready

        with TemporaryDirectory() as directory:
            run = Path(directory)
            work, target = run / "search", run / "formal"
            work.mkdir()
            target.mkdir()
            tasks = {t.id: t for t in paper_tasks(documentary_author="doc", literature_drafter="agent")}
            task = tasks["literature_draft"]
            self.assertEqual(tasks["literature"].dependencies, ("intake", "inventory", "graph_review", "literature_draft"))
            self.assertNotIn("graph_review", task.dependencies)
            doc = {"file": "prior.txt", "locator": "p. 3", "excerpt": "printed theorem"}
            prior = {"id": "old", "title": "Earlier work", "edition": "original", "publication_date": "1976",
                     "date_source": doc, "statement_source": doc, "proof_source": None, "relation": "unclear",
                     "url": "https://example.invalid/prior", "statement_status": "partial", "proof_status": "not_available"}
            record = {"searches": [{"date": "2026-12-09", "query": "prior result", "source": "archive",
                                    "url": "https://example.invalid/search"}],
                      "claims": [{"id": "C", "decision": "not_found", "reason": "Limited primary search.",
                                  "limits": "One archive.", "comparison": None, "priors": [prior], "adequacy": "unresolved"}],
                      "problem_reviews": [], "comparisons": []}
            inputs = {"intake": {"manifest": {"sha256": "frozen"}},
                      "citation_sources": {"result": {"data": {}, "session_id": "collector"}}}
            inventory = {"contributions": [{"id": "C", "kind": "result"}], "nodes": [{"id": "N"}], "problems": []}
            completed = {**inputs, "inventory": {"result": {"data": inventory}, "manifest": {"sha256": "old"}},
                         "inventory_checks": {}}
            self.assertFalse(draft_ready(task, inputs))
            self.assertTrue(draft_ready(task, completed))
            context = Context(run, work, "preparation", {"check_novelty": True},
                              author_input(task, inputs, completed), lambda: False, lambda *_: None)
            write_json(work / "controller-context.json", {"task": task.json(), "inputs": {
                "inventory": {"manifest_sha256": "old"}, "intake": {"manifest_sha256": "frozen"}}})
            registry = Mock()
            registry.get.return_value.execute.return_value = Result(record, session_id="searcher")
            draft = LiteratureDraft(registry)
            with patch.object(Store, "completed", return_value={}):
                self.assertFalse(draft.execute(task, context).data["ready"])
                (work / doc["file"]).write_text(doc["excerpt"])
                result = draft.execute(task, context)
            self.assertTrue(result.data["ready"])
            from mathpaperverifier.runtime.engine import bind_dossier_producers
            self.assertEqual(result.prior_producers, [])
            with self.assertRaisesRegex(ContractError, "Only the controller"):
                bind_dossier_producers(task, replace(result, prior_producers=["invented"]), context.inputs)
            bind_dossier_producers(task, result, context.inputs)
            self.assertEqual(sessions(asdict(result)), {"searcher", "collector"})
            with patch.object(Store, "completed", return_value={"graph_review": {}}):
                self.assertFalse(draft.execute(task, context).data["ready"])
            files = tree_manifest(work)
            current = {**inventory, "nodes": [{"id": "M"}]}
            formal = replace(context, work=target, inputs={**inputs, "inventory": {"result": {"data": current}},
                "literature_draft": {"attempt": "preparation", "artifact": str(work), "result": asdict(result),
                                     "manifest": {"sha256": digest(files), "files": files}}})
            note = stage_dossier(formal)
            self.assertFalse(note["verdict_inherited"])
            self.assertEqual(note["changes"]["nodes"], ["M", "N"])
            candidate = load_json(target / note["candidate"])
            validate_literature_evidence(candidate, formal)
            self.assertEqual(len(list((target / "history-documents").iterdir())), 1)
            with self.assertRaisesRegex(ContractError, "manuscript snapshot"):
                stage_dossier(replace(formal, inputs={**formal.inputs, "intake": {"manifest": {"sha256": "other"}}}))
            (work / "prior.txt").write_text("different")
            with self.assertRaisesRegex(ContractError, "file changed"):
                stage_dossier(formal)

    def test_parallel_comparisons_use_independent_workspaces_and_no_manuscript_packages(self):
        from threading import Barrier
        from unittest.mock import patch
        from mathpaperverifier.components.history import HistoricalChecks
        from mathpaperverifier.core.contracts import Task

        barrier = Barrier(2)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            candidate = {"comparisons": [{"id": "one"}, {"id": "two"}], "claims": [], "searches": []}
            context = Context(root, root, "history", {"process_workers": 2, "packages_dir": "/manuscript"},
                              {"literature": {"result": {"data": candidate}}}, lambda: False, lambda *_: None)

            def verify(isolated, _, row):
                self.assertTrue(isolated.config["isolated_history"])
                self.assertIsNone(isolated.config["packages_dir"])
                barrier.wait(timeout=5)
                self.assertFalse(isolated.cancelled())
                (isolated.work / "owner").write_text(row["id"])
                return {"workspace": isolated.work}

            with patch("mathpaperverifier.components.history.check_comparison", side_effect=verify):
                result = HistoricalChecks().execute(Task("history", "history.isolated", 5), context)
            for name, receipt in result.data["comparisons"].items():
                self.assertEqual((receipt["workspace"] / "owner").read_text(), name)
            self.assertEqual(context.config["packages_dir"], "/manuscript")

    def test_document_acquisition_and_literature_revision_share_only_identical_primary_bytes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            store = Store(root)
            jobs = {key: Task(key, "fixture", 4) for key in ("citation_sources", "literature", "review")}
            store.initialize(list(jobs.values()))
            context = Context(root, root / "retry", "test", {"check_novelty": True}, {
                "intake": {"attempt": "source", "manifest": {"sha256": "edition"}},
                "inventory": {"attempt": "graph", "manifest": {"sha256": "graph"}, "result": {"data": {
                    "contributions": [], "nodes": [{"id": "T"}],
                    "problems": [{"id": "question", "parts": [{"id": "one"}]}]}}}}, lambda: False, lambda *_: None)
            refs = {key: {"attempt": row["attempt"], "manifest_sha256": row["manifest"]["sha256"]}
                    for key, row in context.inputs.items()}

            def archive(job, result, files):
                task = jobs[job]
                attempt = store.claim(task, refs)
                folder = root / "artifacts" / attempt
                write_json(folder / "controller-context.json", {"task": task.json(), "inputs": refs})
                write_json(folder / "component-result.json", asdict(result))
                for name, content in files.items():
                    target = folder / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(content)
                checked = tree_manifest(folder)
                manifest = {"files": checked, "sha256": digest(checked)}
                store.commit(task, attempt, result, str(folder.relative_to(root)), manifest)
                return {"task": job, "artifact": str(folder), "manifest_sha256": manifest["sha256"]}

            actual = b"The published open question.\n"
            original = root / "document.txt"
            original.write_bytes(actual)
            sha = file_binding(original)["sha256"]
            relative = "source-documents/" + sha + ".txt"
            collected = "citation-sources/paper.txt"
            archive("citation_sources", Result({"documents": {collected: sha},
                    "uses": [{"source_file": collected, "external": "book"}]}), {collected: actual})
            source = {"file": relative, "locator": "p. 7", "excerpt": actual.decode().strip()}
            prior = {"searches": [], "claims": [], "comparisons": [], "problem_reviews": [
                {"id": "question", "source": source, "version": "printed", "parts": [
                    {"id": "one", "decision": "covered", "nodes": ["T"], "reason": "Test record."}]}]}
            archived = archive("literature", Result(prior, session_id="test-author"), {relative: actual})
            review = archive("review", Result({"findings": [{"kind": "literature", "contribution": "C"}]},
                             outcome="needs_revision", rework_category="literature", session_id="test-review"), {})
            context.config["rework"] = [{"target": "literature", "review": review}]
            staged = stage_primary_documents(context)
            self.assertEqual(staged, [{"file": relative, "sha256": sha, "citation_keys": ["book"]}])
            self.assertEqual(stage_primary_documents(context), staged)
            note = prepare_literature_revision(context)
            self.assertEqual(note["document_sha256"], {relative: sha})
            self.assertEqual(note["recorded_findings"], ["C"])
            self.assertEqual(note["original_archive_sha256"], archived["manifest_sha256"])

            changed = replace(context, work=root / "changed-work")
            stage_primary_documents(changed)
            (changed.work / relative).write_bytes(b"Different edition")
            self.assertIsNone(prepare_literature_revision(changed))
            self.assertFalse((changed.work / "prior-literature-candidate.json").exists())
            with self.assertRaisesRegex(ContractError, "staged source document changed"):
                stage_primary_documents(changed)
            self.assertEqual((changed.work / relative).read_bytes(), b"Different edition")
            self.assertEqual((Path(archived["artifact"]) / relative).read_bytes(), actual)

    def test_dates_keep_source_precision_without_relaxing_search_dates(self):
        for recorded in ("1967", "1976-04", "2000-10", "2000-02-29"):
            validate_evidence_date(recorded, publication=True)
        for invalid in ("0000", "1976-13", "1976-02-30", "1976-4", "1976-W01-1", "1976-04-12\n"):
            with self.subTest(invalid=invalid), self.assertRaises(ContractError):
                validate_evidence_date(invalid, publication=True)
        for incomplete in ("2026", "2026-12"):
            with self.assertRaises(ContractError):
                validate_evidence_date(incomplete)

    def test_literature_candidate_requires_archived_primary_evidence(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            doc = {"file": "prior.txt", "locator": "Masthead", "excerpt": "April 1976"}
            prior = {"id": "prior", "title": "Prior result", "url": "https://example.invalid/prior",
                     "edition": "printed", "publication_date": "1976-04", "date_source": doc,
                     "statement_source": doc, "proof_source": None, "relation": "unclear",
                     "statement_status": "partial", "proof_status": "not_available"}
            record = {"searches": [{"date": "2026-12-09", "query": "prior result", "source": "archive",
                                    "url": "https://example.invalid/search"}],
                      "claims": [{"id": "contribution", "decision": "not_found", "reason": "Limited primary search.",
                                  "limits": "One archive.", "comparison": None, "priors": [prior], "adequacy": "unresolved"}],
                      "problem_reviews": [], "comparisons": []}
            inventory = {"contributions": [{"id": "contribution", "kind": "result"}], "nodes": [], "problems": []}
            context = Context(root, root, "literature", {"check_novelty": True},
                              {"inventory": {"result": {"data": inventory}}}, lambda: False, lambda *_: None)
            validate(record, SCHEMAS["literature"])
            with self.assertRaisesRegex(ContractError, "missing or empty"):
                validate_literature_evidence(record, context)
            (root / doc["file"]).write_text(doc["excerpt"])
            validate_literature_evidence(record, context)
            self.assertEqual(prior["publication_date"], "1976-04")
            doc["file"] = "https://example.invalid/prior"
            with self.assertRaises(ContractError):
                validate(record, SCHEMAS["literature"])
            with self.assertRaisesRegex(ContractError, "local artifact"):
                validate_literature_evidence(record, context)

    def test_reviewed_problem_parts_refer_to_the_frozen_inventory(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            doc = {"file": "problem.txt", "locator": "Question 1", "excerpt": "The original question."}
            (root / doc["file"]).write_text(doc["excerpt"])
            inventory = {"contributions": [], "nodes": [{"id": "thm-main"}],
                         "problems": [{"id": "problem", "parts": [{"id": "one"}]}]}
            part = {"id": "one", "decision": "covered", "nodes": ["thm-main"], "reason": "The theorem covers this part."}
            record = {"searches": [], "claims": [], "comparisons": [],
                      "problem_reviews": [{"id": "problem", "source": doc, "version": "first", "parts": [part]}]}
            context = Context(root, root, "literature", {"check_novelty": True},
                              {"inventory": {"result": {"data": inventory}}}, lambda: False, lambda *_: None)
            validate(record, SCHEMAS["literature"])
            validate_literature_evidence(record, context)
            part["nodes"] = ["unregistered-theorem"]
            with self.assertRaisesRegex(ContractError, "unknown formalized item"):
                validate_literature_evidence(record, context)
