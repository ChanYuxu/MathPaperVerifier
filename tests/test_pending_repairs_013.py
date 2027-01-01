"""A concrete return only defers new proof dispatch for its producer."""
from copy import deepcopy
from unittest import TestCase
from mathpaperverifier.core.pending_repairs import author_holds, proof_holds


def job(key, role, state="pending", deps=(), *, step=3, **opts):
    return {"id": key, "state": state, "spec": {"stage":step, "role":role,
            "options":opts, "dependencies":list(deps)}}


class RepairQueue(TestCase):
    def setUp(self):
        self.writer = job("author","statements","done",paper_batch=True,target_nodes=["T","U"])
        self.audit = job("typed","", "done", ["author"], project_job="author")
        self.bad = job("peer","statement_review","needs_revision",["typed"],
                       input_aliases={"interface_checks":"typed"}, review_partition=True,target_nodes=["T"])
        self.bad["result"] = {"outcome":"needs_revision", "rework_category":"proof", "retry_self":False}
        self.rows = [self.writer, self.audit, self.bad,
                     job("independent","statement_review",deps=["typed"]),
                     job("proof","proofs",deps=["typed"],step=4),
                     job("built","",deps=["proof"],step=4),
                     job("other","proofs",step=4),
                     job("second","proof_review",deps=["built"],step=4),
                     job("live","proof_review","running",["typed"],step=4),
                     job("prior","proofs","done",["typed"],step=4),
                     job("future","proofs",deps=["typed"],step=5)]

    def test_only_pending_downstream_proof_and_review_wait(self):
        before = deepcopy(self.rows)
        self.assertEqual(author_holds(self.rows),{"author":"peer"})
        self.assertEqual(proof_holds(self.rows),{"proof":"peer","second":"peer"})
        self.assertEqual(self.rows,before)
        self.bad["state"]="pending"
        self.assertFalse(proof_holds(self.rows))

    def test_failed_reader_or_other_route_does_not_hold_proofs(self):
        for changes in ({"retry_self":True},{"outcome":"approved"},
                        {"rework_category":"backtranslation"},{"rework_category":"inventory"},
                        {"rework_category":"citation"}):
            with self.subTest(changes=changes):
                row = dict(self.bad, result={**self.bad["result"],**changes})
                self.assertFalse(proof_holds([*self.rows[:2],row,*self.rows[3:]]))

    def test_partial_or_incorrect_ownership_is_insufficient(self):
        for changes in ({"target_nodes":[]},{"target_nodes":["Z"]},{"review_partition":False},
                        {"early_statement_section":"1"},{"input_aliases":{"interface_checks":"bad"}}):
            with self.subTest(changes=changes):
                rows=deepcopy(self.rows)
                rows[2]["spec"]["options"].update(changes)
                self.assertFalse(proof_holds(rows))
        for n, field in ((1,"project_job"),(0,"paper_batch")):
            rows=deepcopy(self.rows)
            del rows[n]["spec"]["options"][field]
            self.assertFalse(proof_holds(rows))
        for n in [1,2]:
            rows=deepcopy(self.rows)
            rows[n]["spec"]["dependencies"]=[]
            self.assertFalse(proof_holds(rows))
        self.audit["state"]="pending"
        self.assertFalse(proof_holds(self.rows))
