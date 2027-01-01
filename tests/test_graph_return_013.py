"""Adjudication and manuscript revision are independent dimensions."""
from copy import deepcopy
from dataclasses import replace
from unittest import TestCase
import test_graph_disputes
from mathpaperverifier.components import graph_adjudication as ga
from mathpaperverifier.core import disputes
from mathpaperverifier.core.contracts import ContractError, Result, write_json
from mathpaperverifier.core.policy import review_requirements


class CompletedAdverseReview(TestCase):
    def setUp(self):
        self.case = f = test_graph_disputes.GraphReturns()
        f.setUp()
        self.addCleanup(f.doCleanups)
        for r in f.review["matches"]:
            if r["observed"].startswith("blind/clause:"):
                r["observed"] = r["observed"].replace("clause:blind","clause:T")
        f.review.update(proof_assessments=[],repair_decisions=[],reason="Test adverse scope.")
        f.review["findings"][0].update(step="s1",claim="A witness is missing.",component=None,certificate=None,
                                        use=None,contribution=None)
        f.review["checks"] = [dict(item=item,aspect=aspect,decision="gap" if [item,aspect]==f.target else "consistent",
                                   reason="Inspected the source.")
                              for item,aspect in sorted(review_requirements("graph_review", f.inputs))]
        self.req = {**f.prior,"current_inputs":{}}
        self.original = Result(f.review,session_id="fixture-judge", outcome="needs_revision", rework_category="inventory")
        write_json(f.work/"dispute-request.json", self.req)
        write_json(f.work/"response.json", {"outcome":"needs_revision","rework_category":"inventory"})
        write_json(f.work/"adjudication.json", f.answer)

    def assemble(self, value):
        return ga.assembled_return(value,self.case.work,self.req,self.case.inputs)

    def test_adjudication_complete_but_never_clear(self):
        f = self.case
        submitted=self.assemble(self.original)
        self.assertEqual(submitted.outcome,"complete")
        self.assertEqual(submitted.data["verdict"],"completed_with_findings")
        self.assertEqual(self.original.outcome,"needs_revision")
        repaired, record=f.submit(submitted,f.prior,True)
        self.assertEqual((repaired.outcome,record["action"]),("needs_revision","revise"))
        self.assertEqual(repaired.data["findings"],self.original.data["findings"])
        self.assertEqual(repaired.rework_category,"inventory")

    def test_partial_foreign_and_unresolved_stay_blocked(self):
        initial=self.original
        for bad in (replace(initial,synthetic=True),replace(initial,prior_producers=["author"]),
                    replace(initial,data=dict(initial.data,matches=initial.data["matches"][:-1])),
                    replace(initial,data=dict(initial.data,checks=initial.data["checks"][:-1]))):
            with self.assertRaises(ContractError):
                self.assemble(bad)
        answer=deepcopy(self.case.answer)
        answer["decisions"][0]["decision"]="unresolved"
        write_json(self.case.work/disputes.ANSWER,answer)
        with self.assertRaises(ContractError):
            self.assemble(initial)

    def test_no_guessing_from_text(self):
        for bad in (replace(self.original,outcome="blocked",rework_category=None),
                    replace(self.original,rework_category="proof"), replace(self.original,retry_self=True),
                    replace(self.original,data=dict(self.original.data,verdict="passed")),
                    replace(self.original,data=dict(self.original.data,findings=[]))):
            self.assertIs(self.assemble(bad),bad)


class IntervalBoundaries(TestCase):
    def test_interruption_not_counted_as_active_work(self):
        from mathpaperverifier.runtime.timing import recovery_intervals
        attempts=[{"started":4,"ended":22},{"started":9,"ended":25},{"started":35,"ended":None}]
        events=[{"kind":"adverse_graph_recovery","at":31}]
        self.assertIsNone(recovery_intervals(attempts,[],51))
        self.assertIsNone(recovery_intervals(attempts[:-1],events,51))
        row=recovery_intervals(attempts,events,51)
        self.assertEqual(row, dict(before_seconds=21,between_seconds=10,continued_seconds=16,
                                   wall_excluding_recovery_seconds=37,epochs=2))
        attempts.append({"started":20,"ended":34})
        self.assertIsNone(recovery_intervals(attempts,events,51))

    def test_separate_report_recovery(self):
        from mathpaperverifier.runtime.timing import recovery_intervals
        attempts=[{"started":1,"ended":9},{"started":16,"ended":18},{"started":24,"ended":35}]
        events=[{"kind":"adverse_graph_recovery","at":14},{"kind":"report_recovery","at":19}]
        row=recovery_intervals(attempts,events,35)
        self.assertEqual((row["epochs"],row["before_seconds"],row["continued_seconds"]),(3,8,13))
        self.assertEqual(row["between_seconds"],13)

