from unittest import TestCase

from mathpaperverifier.readmodel import node_progress


class EarlyProgress(TestCase):
    nodes = [{"id": nid, "kind":"theorem", "scope_role":"target", "proof_steps":[{"id":"s"}]}
             for nid in ("T","T/x")]

    @staticmethod
    def job(action, state, ids, checks=()):
        options = {"target_nodes":ids}
        if action=="written_review":
            options["capability"]="review.written-proofs"
        return {"id":"node/1/"+action+":"+ids[0],"spec":{"role":action,"options":options},
                "state":state,"result":{"summary":{"checks":list(checks)}}}

    def test_draft_feedback_never_sets_proof_route_or_statement_semantics(self):
        rows = [{"item":"T/x", "aspect":"original_proof", "decision":"unresolved"},
                {"item":"T/x/s", "aspect":"original_step", "decision":"gap"}]
        p = node_progress(self.nodes,[self.job("statement","running",["T","T/x"]),
                                       self.job("written_review","done",["T"],[]),
                                       self.job("written_review","done",["T/x"],rows)])
        self.assertEqual(p["T"]["active_axes"],["statement_code"])
        self.assertEqual(p["T"]["written_preview"]["state"],"deferred")
        self.assertEqual(p["T"]["written_preview"]["reported"],0)
        self.assertEqual(p["T/x"]["written_preview"],{"state":"reported","reported":2,"expected":2,"attention":2})
        self.assertEqual(p["T/x"]["proof_semantics"],"pending")
        self.assertFalse(p["T/x"]["merged"])

    def test_slash_in_node_id_cannot_promote_another_statement_or_step(self):
        rows = [{"item":"T/x", "aspect":"direct", "decision":"consistent"}]
        p = node_progress(self.nodes,[self.job("statement_review","done",["T","T/x"],rows),
                                       self.job("proof_review","done",["T","T/x"],[
                                           {"item":"T/x/s", "aspect":"original_step", "decision":"invalid"}])])
        self.assertEqual(p["T"]["statement_semantics"],"pending")
        self.assertEqual(p["T"]["proof_semantics"],"pending")
        self.assertEqual(p["T/x"]["proof_semantics"],"review_required")
        self.assertEqual(p["T/x"]["statement_semantics"],"passed")

