from copy import deepcopy
from unittest import TestCase

from mathpaperverifier.core.contracts import Task
from mathpaperverifier.runtime.review_queue import ReviewQueue


class Readers(TestCase):
    def setUp(self):
        self.queue = ReviewQueue()
        binding = {"statement": "a", "statement_code": "b", "environment": {}, "local_goals": [],
                   "proof": "p", "proof_code": "c"}
        audit = {"result": {"data": {"node_bindings": {"A": binding}}}}
        self.done = {"inventory": {"attempt": "i", "manifest": {"sha256": "m"}},
                     "old": audit, "new": deepcopy(audit)}

    def task(self, name, early=True, nodes=("A",), role="statement_review", part="direct", **more):
        data = {"target_nodes": list(nodes), "input_aliases": {"interface_checks": "old" if early else "new"}}
        if role == "statement_review" and part:
            data["statement_review_part"] = part
        if early:
            data.update(early_statement_section="2", pinned_inputs={"inventory": {"attempt": "i", "manifest_sha256": "m"}})
        return Task(name, "reader", 3, role=role, options={**data, **more})

    def select(self, ready, active=(), t=1):
        rows = [{"id": item.id, "state": "running" if item in active else "pending"} for item in [*ready, *active]]
        return [item.id for item in self.queue.select(ready, {t.id: t for t in [*ready, *active]}, rows, self.done, t)]

    def test_only_matching_live_reader_yields_and_deadline_cannot_slide(self):
        before, after = self.task("quick"), self.task("required", False)
        self.assertEqual(self.select([after], [before]), [])
        self.assertEqual(self.select([after], [before], t=4), [])
        self.assertEqual(self.select([after], [before], t=10), ["required"])
        self.assertEqual(self.select([after], [before], t=13), ["required"])
        self.assertEqual(self.select([after]), ["required"])

    def test_fresh_code_inventory_uncovered_target_or_role_never_waits(self):
        before, after = self.task("quick"), self.task("required", False)
        self.assertEqual(self.select([self.task("other", False, part="round_trip")], [before]), ["other"])
        self.assertEqual(self.select([self.task("both", False, nodes=("A","B"))], [before]), ["both"])
        self.done["inventory"]["attempt"] = "next"
        self.assertEqual(self.select([after], [before]), ["required"])
        self.done["inventory"]["attempt"] = "i"
        self.done["new"]["result"]["data"]["node_bindings"]["A"]["statement_code"] = "new"
        self.assertEqual(self.select([after], [before]), ["required"])

    def test_joined_review_covers_both_parts_but_not_a_mixed_batch(self):
        ready = [self.task("direct"), self.task("compare", part="round_trip"),
                 self.task("both", nodes=("A","B")), self.task("normal", False, part=None)]
        self.assertEqual(self.select(ready), ["both","normal"])

    def test_required_early_translation_and_review_remain_until_proof_has_an_owner(self):
        check = self.task("round", part="round_trip")
        check = Task(check.id, check.component, 3, ("blind",), check.role, check.options)
        ready = [self.task("blind", role="backtranslation"), check,
                 self.task("formal", False, role="backtranslation"), self.task("normal", False, part=None),
                 self.task("capture", role="proofs", nodes=("B",), early_proof=True, local_statement_reviews=["round"])]
        self.assertEqual(self.select(ready), [t.id for t in ready])
        ready.append(self.task("route", False, role="proof_review", nodes=("B",)))
        self.assertEqual(self.select(ready), ["formal","normal","route"])

    def test_round_trip_requires_same_actual_translation(self):
        a, b = (self.task(label, early, part="round_trip") for label, early in (("first", True), ("next", False)))
        for item in (a,b):
            item.options["input_aliases"]["backtranslation"] = item.id
            self.done[item.id] = {"result": {"data": {"translations": [{"node": "A", "text": item.id}],
                                                      "local_translations": []}}}
        self.assertEqual(self.select([b], [a]), ["next"])
        self.done[b.id] = self.done[a.id]
        self.assertEqual(self.select([b], [a]), [])
