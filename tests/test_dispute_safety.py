"""Synthetic historical disputes through the scheduler, actual receipts and the SQLite ledger."""
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from mathpaperverifier.components.scheduled_review import blank_review
from mathpaperverifier.core import disputes
from mathpaperverifier.core.contracts import ComponentInfo, Result, Task, load_json, write_json
from mathpaperverifier.runtime.engine import Engine


REVIEW = "final_review/literature"


class FixtureEngine(Engine):
    """No model, package resolution or paper. Keep the production review and commit paths."""
    def verify_bindings(self):
        # No installed plugins in this synthetic registry. Actual task manifests are still checked.
        pass

    def refresh(self):
        pass


class DisputeSafety(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        write_json(self.root / "request.json", {"workers": 1, "prevent_idle_sleep": False})
        self.mode = "valid"
        self.calls = []
        self.fixture = SimpleNamespace(info=ComponentInfo("fixture", "1", ("agent",), synthetic=True),
                                       execute=self.worker)
        self.registry = SimpleNamespace(components={}, get=lambda *_: self.fixture)
        self.store = FixtureEngine(self.root, self.registry).store
        self.store.initialize([
            Task("intake", "fixture", 1),
            Task("inventory", "fixture", 2, ("intake",)),
            Task("literature", "fixture", 5, ("inventory",)),
            Task("historical_checks", "fixture", 5, ("literature",)),
            Task(REVIEW, "fixture", 6, ("intake", "inventory", "literature", "historical_checks"),
                 role="final_review", options={"final_part": "literature"}),
            Task("sentinel", "fixture", 7, (REVIEW,)),
        ])

    def run_fixture(self, limit=18):
        return FixtureEngine(self.root, self.registry).run_until_wait(max_actions=limit)

    def worker(self, task, context):
        if task.id == "intake":
            (context.work / "view").mkdir()
            (context.work / "view/paper.tex").write_text("Synthetic source.\n")
            return Result({"view": "view", "files": ["paper.tex"]})
        if task.id == "inventory":
            return Result({"nodes": [{"id": "T"}, {"id": "U"}],
                           "contributions": [{"id": "C", "nodes": ["T"]}, {"id": "D", "nodes": ["U"]}]})
        if task.id == "literature":
            claims = []
            for author, name in (("C", "A"), ("D", "B")):
                (context.work / name).write_text("Original " + name)
                source = {"file": name, "locator": "p. 1", "excerpt": "Original " + name}
                claims.append({"id": author, "priors": [{"id": name, "date_source": source,
                                                         "statement_source": source, "proof_source": source}]})
            return Result({"claims": claims, "comparisons": []})
        if task.id == "historical_checks":
            return Result({"comparisons": {}})
        if task.id == "sentinel":
            return Result({"ran": True})
        self.assertEqual(task.id, REVIEW)
        rows = set(map(tuple, task.options["assigned_final_rows"]))
        prior = context.config.get("adjudication")
        self.calls.append((context.attempt, rows, prior))
        repeat = len(self.calls) <= 2
        verdict = "needs_revision" if repeat else "passed"
        data = blank_review()
        data.update(verdict=verdict, checks=[
            {"item": item, "aspect": aspect, "reason": "Synthetic observation on page 1.",
             "decision": "gap" if repeat and (item, aspect) == ("D/B", "prior_publication"
                         if self.mode == "publication_na" else "prior_proof") else "consistent"}
            for item, aspect in sorted(rows)])
        if prior:
            self.assertEqual(load_json(context.work / "dispute-request.json"), prior)
            answer = {"attempt": prior["attempt"], "decisions": [
                {"id": issue["id"], "decision": "resolved", "reason": "Synthetic proof checked.",
                 "evidence": "B, p. 1", "effect": "Synthetic prior proof only."} for issue in prior["issues"]]}
            if self.mode == "paused":
                self.store.control("pause_requested")
            elif self.mode == "wrong_attempt":
                answer["attempt"] = self.calls[0][0]
            elif self.mode == "duplicate":
                answer["decisions"] *= 2
            elif self.mode == "unresolved":
                answer["decisions"][0]["decision"] = "unresolved"
            elif self.mode == "partial":
                data["checks"].pop()
            elif self.mode == "altered_request":
                write_json(context.work / "dispute-request.json", {**prior, "issues": []})
            elif self.mode in {"proof_na", "publication_na"}:
                for check in data["checks"]:
                    if [check["item"], check["aspect"]] == prior["issues"][0]["target"]:
                        check["decision"] = "not_applicable"
            elif self.mode in {"unrelated", "confirmed", "conflicting", "wrong_node", "wrong_claim", "open_prior"}:
                answer["decisions"][0]["decision"] = "confirmed_finding"
                related = self.mode != "unrelated"
                for check in data["checks"]:
                    if self.mode != "conflicting" and (check["item"], check["aspect"]) == ("D/B", "prior_proof"):
                        check["decision"] = "gap"
                data.update(verdict="completed_with_findings", findings=[{
                    "id": "recorded-issue", "kind": "literature", "node": "U" if related else "T",
                    "scope": "contribution", "claim": "Gap on B p. 1." if related else "Unrelated issue about C.",
                    "contribution": "D" if related else "C", "certificate": None, "source": None,
                    "component": "prior:D/B" if related else "prior:C/A", "step": None, "use": None}])
                if self.mode == "wrong_node":
                    data["findings"][0]["node"] = "T"
                if self.mode == "wrong_claim":
                    data["findings"][0].update(contribution="C", node="T")
                if self.mode == "open_prior":
                    answer["decisions"][0]["decision"] = "resolved"
                    for check in data["checks"]:
                        check["decision"] = "consistent"
            if self.mode != "missing":
                write_json(context.work / disputes.ANSWER, answer)
        session = self.calls[0][0] if prior and self.mode == "same_reader" else context.attempt
        return Result(data, synthetic=True, session_id="fixture-" + session,
                      outcome="needs_revision" if repeat else "complete",
                      rework_category="literature" if repeat else None)

    def decisions(self):
        return [load_json(self.root / row["artifact"] / disputes.RECORD)
                for row in self.store.attempts(only=REVIEW) if row["artifact"]]

    def assert_stopped(self):
        self.assertEqual(self.run_fixture(), "blocked")
        self.assertEqual(self.decisions()[-1]["action"], "hold")
        self.assertFalse(self.store.attempts(only="sentinel"))
        self.assertNotIn(REVIEW, self.store.completed())

    def test_same_objection_reopens_only_disputed_work_on_exact_inputs(self):
        self.assertEqual(self.run_fixture(), "complete")
        self.assertEqual([record["action"] for record in self.decisions()], ["revise", "adjudicate", "adjudicated"])
        self.assertEqual(len(self.store.attempts(only="literature")), 2)
        first, second, final = self.calls
        self.assertEqual(len(first[1]), 6)
        self.assertEqual({item for item, _ in second[1]}, {"D/B"})
        self.assertEqual(second[1], final[1])
        self.assertEqual(second[0], final[2]["attempt"])
        self.assertEqual([issue["target"] for issue in final[2]["issues"]], [["D/B", "prior_proof"]])
        self.assertEqual(self.decisions()[-1]["inputs"], final[2]["inputs"])
        merged = self.store.completed()[REVIEW]["result"]
        self.assertEqual(len(merged["data"]["checks"]),6)
        self.assertEqual([(r["node"],r["attempt"]) for r in merged["reused_items"]],[("C/A",first[0])])
        self.assertEqual(self.decisions()[-1]["fresh_units"],["D/B"])
        self.assertEqual(len(self.store.attempts(only="sentinel")), 1)

    def test_unknown_dispute_or_changed_inputs_reopens_full_assignment(self):
        from mathpaperverifier.components.scheduled_review import local_history_dispute
        units = {k:{"rows":[(k,"prior_proof")],"nodes":["T"],
                    "evidence":{"prior":{"id":k},"files":{"proof_source":{"sha256":k},
                    "statement_source":{"sha256":k}}}} for k in ("A","B")}
        review = {"verdict":"needs_revision","checks":[dict(item="A",aspect="prior_proof",decision="gap")],"findings":[]}
        keys = {"A":"x","B":"y"}
        basis = {"localized_document_rework":True,"bindings":keys,"history_rechecks":["A"]}
        request = dict(action="adjudicate",attempt="prior",inputs={"evidence":"old"},current_inputs={"evidence":"old"},
                       issues=[dict(target=["A","prior_proof"])])
        def local(**changes):
            return local_history_dispute({**request,**changes},"prior",basis,units,keys,review)
        self.assertTrue(local())
        self.assertFalse(local(current_inputs={"evidence":"new"}))
        self.assertFalse(local(issues=[dict(target=["B","prior_proof"])]))
        self.assertFalse(local(issues=[dict(target=["unbound"])]))
        self.assertFalse(local(attempt="older"))
        self.assertFalse(local(action="hold"))

    def test_incomplete_normal_review_stays_blocked_even_with_a_valid_sidecar(self):
        self.mode = "partial"
        self.assert_stopped()

    def test_disputed_publication_cannot_be_discarded_as_not_applicable(self):
        self.mode = "publication_na"
        self.assert_stopped()

    def test_disputed_proof_cannot_be_discarded_as_not_applicable(self):
        self.mode = "proof_na"
        self.assert_stopped()

    def test_historical_finding_must_belong_to_the_contributions_actual_node(self):
        self.mode = "wrong_node"
        self.assert_stopped()

    def test_historical_finding_cannot_use_the_owner_of_another_contribution(self):
        self.mode = "wrong_claim"
        self.assert_stopped()

    def test_open_prior_finding_does_not_coexist_with_all_clear_rows(self):
        self.mode = "open_prior"
        self.assert_stopped()

    def test_answer_must_name_latest_return(self):
        self.mode = "wrong_attempt"
        self.assert_stopped()

    def test_one_decision_per_issue(self):
        self.mode = "duplicate"
        self.assert_stopped()

    def test_missing_answer_cannot_release_downstream(self):
        self.mode = "missing"
        self.assert_stopped()

    def test_unrelated_finding_cannot_discharge_adverse_decision(self):
        self.mode = "unrelated"
        self.assert_stopped()

    def test_confirmed_proof_gap_cannot_be_a_consistent_check_in_normal_review(self):
        self.mode = "conflicting"
        self.assert_stopped()

    def test_repeated_session_cannot_adjudicate_its_own_review(self):
        self.mode = "same_reader"
        # A rejected commit must release its read cursor before recording the
        # failure. The scratch ledger has only one worker, so a lock is a bug.
        connect = sqlite3.connect
        def short_wait(path, **kwargs):
            return connect(path, **{**kwargs, "timeout": 0.5})
        with patch.object(sqlite3, "connect", short_wait):
            self.assertIn(self.run_fixture(), {"blocked", "failed"})
        self.assertFalse(self.store.attempts(only="sentinel"))

    def test_confirmed_finding_remains_visible_in_the_ordinary_review(self):
        self.mode = "confirmed"
        self.assertEqual(self.run_fixture(), "complete")
        review = self.store.completed()[REVIEW]["result"]["data"]
        self.assertEqual(review["verdict"], "completed_with_findings")
        self.assertEqual(review["findings"][0]["component"], "prior:D/B")

    def test_worker_must_not_overwrite_the_dispute_request(self):
        self.mode = "altered_request"
        self.assertIn(self.run_fixture(), {"blocked", "failed"})
        self.assertFalse(self.store.attempts(only="sentinel"))

    def test_resume_after_unresolved_answer_cannot_skip_adjudication(self):
        self.mode = "unresolved"
        self.assert_stopped()
        self.assert_stopped()

    def test_reissuing_identical_history_receipts_cannot_erase_pending_dispute(self):
        self.mode = "unresolved"
        self.assert_stopped()
        # Only an uninteresting execution ID changes. The book, passage and historical
        # checks remain identical. The reviewer must still see the open objection.
        self.store.invalidate("historical_checks", "Synthetic repeat of the identical historical evidence.")
        self.assert_stopped()

    def test_uncommitted_adjudication_is_not_a_decision_when_resuming(self):
        self.mode = "paused"
        self.assertEqual(self.run_fixture(), "paused")
        self.assertEqual(self.store.attempts(only=REVIEW)[-1]["state"], "interrupted")
        self.assertEqual(self.decisions()[-1]["action"], "adjudicate")
        self.mode = "valid"
        self.assertEqual(self.run_fixture(), "complete")
        self.assertEqual(self.calls[2][2], self.calls[3][2])
        self.assertEqual(self.decisions()[-1]["action"], "adjudicated")

    def test_pause_after_committed_return_recovers_routing_and_rejects_tampering(self):
        commit = self.store.commit
        def pause_after_commit(task, *args, **kwargs):
            commit(task, *args, **kwargs)
            if task.id == REVIEW and len(self.calls) == 2:
                self.store.control("pause_requested")
        with patch.object(type(self.store), "commit", side_effect=pause_after_commit):
            self.assertEqual(self.run_fixture(), "paused")
        self.assertEqual(self.decisions()[-1]["action"], "adjudicate")
        receipt = self.root / "artifacts" / self.calls[-1][0] / disputes.RECORD
        write_json(receipt, {**load_json(receipt), "issues": []})
        self.assertEqual(self.run_fixture(), "failed")
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(self.store.attempts(only="sentinel"))
