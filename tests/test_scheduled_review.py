"""The controller advances and rebinds only exact independent review evidence."""
from dataclasses import asdict
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mathpaperverifier.components.scheduled_review import (PACKET, blank_review, execute_part, rows_for, validate_part)
from mathpaperverifier.core.contracts import Context, ContractError, Result, digest, load_json, write_json
from mathpaperverifier.core.files import freeze_tree, tree_manifest
from mathpaperverifier.core.policy import review_requirements
from mathpaperverifier.core.store import Store
from mathpaperverifier.workflow import FINAL_REVIEW_PARTS, final_part_id, paper_tasks, terminal_parts


def reference(root, value):
    files = tree_manifest(root)
    return {"artifact": str(root), "manifest": {"files": files, "sha256": digest(files)}, "result": {"data": value}}


class ScheduledReviewTests(unittest.TestCase):
    def test_indexed_units_expand_to_the_frozen_evidence_and_reject_changes(self):
        from mathpaperverifier.components.review_reading import INDEX, check_reading_index, reading_index
        with TemporaryDirectory() as directory:
            root = Path(directory)
            unit = {"nodes": ["T"], "rows": [["T", "route"]],
                    "evidence": {"original": "T" * 70000, "owner": {"shared_evidence": "S"}}}
            packet = {"part": "report", "units": {"T/unsafe-name": unit}, "shared_evidence": {"S": {"edition": "first"}},
                      "report": {"html": "exact-version"}}
            files = reading_index(root, packet)
            index = load_json(root / INDEX)
            selected = index["units"]["T/unsafe-name"]
            self.assertEqual(load_json(root / selected["evidence_file"]), unit["evidence"])
            self.assertEqual(selected["rows"], unit["rows"])
            self.assertEqual(load_json(root / index["shared_evidence"]["S"]), packet["shared_evidence"]["S"])
            self.assertEqual(index["report"], packet["report"])
            check_reading_index(root, files)
            write_json(root / selected["evidence_file"], {"original": "changed"})
            with self.assertRaisesRegex(ContractError, "reading material changed"):
                check_reading_index(root, files)

    def test_indexed_history_keeps_current_finding_inline_and_all_earlier_records(self):
        from mathpaperverifier.components.review_reading import index_previous_work
        with TemporaryDirectory() as directory:
            root = Path(directory)
            rows = [{"event": 1, "target": "other", "reason": "a" * 9000},
                    {"event": 2, "target": "branch", "reason": "previous dispute"},
                    {"event": 3, "target": "branch", "reason": "current dispute"}]
            request = {"previous_attempts": rows, "task": {"id": "branch"}, "instructions": ""}
            index_previous_work(root, request)
            listed = request["previous_attempts"]
            self.assertEqual(listed[-1], rows[-1])
            self.assertEqual([load_json(root / row["record_file"]) for row in listed[:-1]], rows[:-1])
            blind = {"previous_attempts": [], "task": {"id": "blind"}, "instructions": ""}
            index_previous_work(root, blind)
            self.assertEqual(blind["previous_attempts"], [])

    def test_dag_does_not_make_the_ready_reviews_wait_for_the_report(self):
        jobs = {task.id: task for task in paper_tasks(scheduled_reviews=True)}
        lead = jobs[final_part_id("report")]
        joinder = jobs["final_review"]
        self.assertIn("report_draft", lead.dependencies)
        for part in FINAL_REVIEW_PARTS:
            key = final_part_id(part)
            self.assertIn(key, joinder.dependencies)
            self.assertNotIn(key, lead.dependencies)
        self.assertNotIn("citation_checks", jobs[final_part_id("literature")].dependencies)
        self.assertNotIn("citation_checks", jobs[final_part_id("citation_sources")].dependencies)
        self.assertIn("citation_checks", jobs[final_part_id("citation_application")].dependencies)

    def test_partitions_cover_the_unchanged_full_checklist(self):
        inputs = {key: {"result": {"data": value}} for key, value in {
            "inventory": {"nodes": [{"id": "N"}], "citation_uses": [{"id": "bg", "role": "background"}, {"id": "use", "role": "proof"}],
                          "contributions": [{"id": "C"}], "problems": []},
            "citations": {"uses": [{"id": "bg", "decision": "background"}, {"id": "use", "decision": "applicable"}]},
            "citation_checks": {}, "report_draft": {"interface_revisions": [{"id": "R"}]},
            "literature": {"comparisons": [{"id": "old"}], "claims": [{"id": "C", "priors": [{"id": "P"}]}]},
        }.items()}
        slices = {part: rows_for(part, inputs) for part in FINAL_REVIEW_PARTS}
        self.assertEqual({pair for pairs in slices.values() for pair in pairs}, review_requirements("final_review", inputs))
        self.assertEqual(sum(map(len, slices.values())), len(review_requirements("final_review", inputs)))
        self.assertIn(("use", "citation_source"), slices["citation_sources"])
        self.assertIn(("use", "citation_premises"), slices["citation_application"])
        self.assertIn(("bg", "citation_premises"), slices["citation_sources"])
        self.assertIn(("R", "interface_revision"), slices["report"])
        divided = {part: rows_for(part, inputs, True) for part in terminal_parts(True)}
        self.assertEqual(divided["correspondence"], {("N", "final")})
        self.assertEqual({pair for pairs in divided.values() for pair in pairs}, set().union(*slices.values()))
        self.assertEqual(sum(map(len, divided.values())), sum(map(len, slices.values())))
        jobs = {task.id: task for task in paper_tasks(scheduled_reviews=True, split_correspondence=True)}
        self.assertNotIn("report_draft", jobs[final_part_id("correspondence")].dependencies)
        self.assertIn("citation_checks", jobs[final_part_id("correspondence")].dependencies)
        self.assertNotIn(final_part_id("correspondence"), jobs[final_part_id("report")].dependencies)
        self.assertIn(final_part_id("correspondence"), jobs["final_review"].dependencies)

    def test_only_a_changed_prior_document_reopens_and_receipt_tampering_fails(self):
        self._check_rebinding(failed_initial=False)

    def test_localized_document_rework_keeps_positive_units_even_if_its_part_needs_revision(self):
        self._check_rebinding(failed_initial=True)

    def _check_rebinding(self, *, failed_initial):
        task = next(row for row in paper_tasks(scheduled_reviews=True) if row.id == final_part_id("literature"))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            store = Store(root)
            store.initialize([task])
            originals = root / "source"
            (originals / "view").mkdir(parents=True)
            author = {"id": "C", "nodes": ["N"], "claim": "Author contribution."}

            def inputs(revised=False):
                history = root / ("history-after" if revised else "history-before")
                history.mkdir()
                priors = []
                for name in ("A", "B"):
                    text = "Changed proof." if revised and name == "B" else "Original proof " + name
                    (history / name).write_text(text)
                    source = {"file": name, "locator": "p. 1", "excerpt": text}
                    priors.append({"id": name, "statement_source": source, "proof_source": source, "date_source": source})
                return {"intake": reference(originals, {"files": ["paper.tex"], "view": "view"}),
                        "inventory": reference(originals, {"nodes": [{"id": "N"}], "contributions": [author]}),
                        "literature": reference(history, {"comparisons": [], "claims": [{"id": "C", "priors": priors}]}),
                        "historical_checks": reference(history, {"comparisons": {}})}

            def run(current, session, *, request_revision=False):
                attempt = store.claim(task, {})
                work = root / "work" / attempt
                work.mkdir(parents=True)
                context = Context(root, work, attempt, {}, current, lambda: False, lambda *_: None)
                def fixture(dispatched, ctx):
                    expected = {tuple(pair) for pair in dispatched.options["assigned_final_rows"]}
                    assert expected == {tuple(pair) for unit in load_json(ctx.work / PACKET)["units"].values() for pair in unit["rows"]}
                    checks = [{"item": item, "aspect": aspect,
                               "decision": "gap" if request_revision and (item, aspect) == ("C/B", "prior_proof") else "consistent",
                               "reason": "Synthetic fixture, p. 1."} for item, aspect in sorted(expected)]
                    verdict = "needs_revision" if request_revision else "passed"
                    return Result({**blank_review(), "verdict": verdict, "checks": checks}, session_id=session, synthetic=True,
                                  outcome="needs_revision" if request_revision else "complete",
                                  rework_category="literature" if request_revision else None)
                result = execute_part(task, context, fixture, synthetic=True)
                validate_part(task, result, context)
                basis = load_json(work / "checks/review-basis.json")
                self.assertEqual(basis["history_source"], current["literature"]["manifest"]["sha256"])
                self.assertEqual(basis["history_rechecks"], ["C/B"] if request_revision else [])
                self.assertFalse(basis["history_scope"]["C/A"]["recheck"])
                self.assertEqual(basis["history_scope"]["C/B"]["recheck"], request_revision)
                if request_revision:
                    self.assertEqual(basis["history_scope"]["C/B"]["aspects"], ["prior_proof"])
                write_json(work / "component-result.json", asdict(result))
                destination = root / "artifacts" / attempt
                manifest = freeze_tree(work, destination)
                store.commit(task, attempt, result, destination.relative_to(root).as_posix(), manifest)
                return result, destination

            initial = inputs()
            if failed_initial:
                run(initial, "synthetic-older-positive-review")
                store.invalidate(task.id, "Fixture intentionally requests a fresh review of the same documentary evidence.")
                with patch("mathpaperverifier.components.scheduled_review.retained_rows", return_value=({}, {})):
                    original, _ = run(initial, "synthetic-review-1", request_revision=True)
            else:
                original, _ = run(initial, "synthetic-review-1")
            self.assertEqual(original.outcome, "needs_revision" if failed_initial else "complete")
            self.assertEqual(len(original.data["checks"]), 6)
            store.invalidate(task.id, "The bound source for prior B changed.")
            current = initial if failed_initial else inputs(revised=True)
            revised, destination = run(current, "synthetic-review-2")
            self.assertEqual(len(revised.data["checks"]), 6)
            self.assertEqual([(record["node"], record["session_id"]) for record in revised.reused_items], [("C/A", "synthetic-review-1")])
            (destination / "checks/review-basis.json").write_text("{}")
            store.invalidate(task.id, "Synthetic receipt tampering.")
            with self.assertRaisesRegex(ContractError, "Previous review basis changed"):
                run(current, "synthetic-review-3")
