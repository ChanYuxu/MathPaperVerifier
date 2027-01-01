"""Synthetic controls for ordered support, reselection and adjudicated repairs."""
from copy import deepcopy
import unittest

import test_graph_adjudication as fixture
from fixture_support import span
from mathpaperverifier.components import graph_adjudication as ga, graph_witness as gw
from mathpaperverifier.components import graph_author, graph_delta, review_transport
from mathpaperverifier.core.contracts import ContractError, digest, write_json


class WitnessReview(unittest.TestCase):
    def setUp(self):
        f = self.f = fixture.GraphJudge()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.ev = ga.gr.ReviewEvidence(f.inputs)
        self.goals = self.ev.nodes["D"]["required_checks"]
        for name in ("a", "b", "c"):
            self.goals.append(dict(id=name, step=None, kind="statement_clause", source=span(2),
                                   claim="The local condition " + name, allowed_dependencies=[]))
        self.row = f.packet["items"][2]
        self.m = self.row["match"]
        self.m["checks"] = ["b","a"]
        self.row["witness_basis"] = self.bound = gw.authorize(self.ev,self.ev,self.m)
        self.assertIsNotNone(self.bound)
        self.v = dict(id=3, checks=["a","b"], reason="The same clauses in printed order.")
        f.answer["witnesses"] = [self.v]
        f.packet.pop("sha256")
        f.answer["sha256"] = f.packet["sha256"] = digest(f.packet)
        write_json(f.root/ga.PACKET,f.packet)
        (f.root/ga.BRIEF).write_text("".join(ga.brief(f.packet)),encoding="utf-8")

    def certify(self):
        f = self.f
        write_json(f.root/ga.ANSWER,f.answer)
        return ga.certify(f.root,f.packet,f.data,f.inputs,"independent")

    def test_brief_references_only_exactly_repeated_rationale_in_its_row(self):
        import json
        self.row["check"]["reason"] = self.m["reason"]
        original = deepcopy(self.f.packet)
        line, = ga.brief(self.f.packet)
        *_, reason, witness = json.loads(line)[2][-1]
        self.assertEqual(witness[2],{"same_as":"decision reason"})
        self.assertEqual(reason,self.m["reason"])
        self.assertEqual(original,self.f.packet)
        self.m["reason"] += " under additional assumptions"
        line, = ga.brief(self.f.packet)
        self.assertEqual(json.loads(line)[2][-1][-1][2],self.m["reason"])

    def test_order_is_not_a_new_judgment_or_a_loss_of_original_order(self):
        data, receipt = self.certify()
        trace, = receipt["witnesses"]
        self.assertEqual((trace["mode"],trace["reader"]["session"]),("permutation","original"))
        for key in ("order","original"):
            self.assertNotEqual(trace["before"][key],trace["after"][key])
        for key in ("claim","selection"):
            self.assertEqual(trace["before"][key],trace["after"][key])
        self.assertEqual(trace["before"]["original"],digest(self.m))
        self.assertEqual(trace["after"]["original"],digest(data["matches"][-1]))
        self.assertEqual(self.m["checks"],["b","a"])
        self.assertEqual(data["matches"][-1]["checks"],["a","b"])
        self.assertEqual(receipt["counts"]["confirmed"],2)
        self.assertEqual(receipt["counts"]["reordered"],1)
        self.assertEqual(receipt["counts"]["reselected"],0)

    def test_reselection_retains_separate_reasons_and_all_goals(self):
        for chosen in (["c"],[]):
            self.v.update(checks=chosen,reason="Direct statement or its local certificate.")
            data, receipt = self.certify()
            self.assertEqual(data["checks"][-1]["reason"],"D is unaffected")
            self.assertEqual(data["matches"][-1]["reason"],self.v["reason"])
            self.assertEqual(receipt["counts"]["reselected"],1)
            self.assertEqual(receipt["counts"]["confirmed"],1)
            self.assertEqual(receipt["witnesses"][0]["mode"],"selection")
            self.assertEqual(len(self.goals),3)

    def test_reject_missing_confirmation_duplicate_exclusion_and_unknown(self):
        for edit in (dict(id=True),dict(id=2),dict(checks=["a","a"]),dict(checks=["x"]),
                     dict(reason=" "),dict(node=None),dict(observed="T"),dict(checks=[True])):
            with self.subTest(edit=edit), self.assertRaises(ContractError):
                self.f.answer["witnesses"] = [dict(self.v,**edit)]
                self.f.expand()
        self.f.answer["witnesses"] = [self.v,self.v]
        with self.assertRaises(ContractError):
            self.f.expand()
        self.f.answer["witnesses"] = [self.v]
        self.f.answer["affirm"][0]["ids"] = [1]
        with self.assertRaises(ContractError):
            self.f.expand()

    def test_bound_context_and_catalogue_are_mandatory(self):
        self.goals[-1]["allowed_dependencies"] = ["T"]
        new = gw.basis(self.ev,self.m)
        self.assertNotEqual(new["claim"],self.bound["claim"])
        with self.assertRaises(ContractError):
            self.f.expand()
        with self.assertRaisesRegex(ContractError,"context"):
            gw.assess(self.ev,self.m,new,dict(checks=["c"],reason="Changed context"))
        self.assertIsNone(gw.compare_readers(self.ev,self.ev,self.ev,self.m,{**self.m,"checks":["c"]}))

    def test_only_identical_owners_and_distinct_ids_compare(self):
        self.assertTrue(gw.same_selection(self.m,dict(self.m,checks=["a","b"],reason="Other reading")))
        for edit in (dict(node=None),dict(observed="T"),dict(checks=["a","b","b"]),dict(node="T"),
                     dict(checks=["a"]),dict(reason=""),dict(extra=True)):
            self.assertFalse(gw.same_selection(self.m,dict(self.m,**edit)))
        self.assertFalse(gw.same_selection(None,None))
        self.assertIsNone(gw.compare_readers(self.ev,self.ev,self.ev,self.m,dict(self.m,node="T")))

    def test_mandatory_and_unbound_correspondences(self):
        self.ev.observations["D"]["mandatory"] = True
        self.assertIsNone(gw.basis(self.ev,dict(self.m,checks=[])))
        with self.assertRaises(ContractError):
            gw.assess(self.ev,self.m,gw.basis(self.ev,self.m),dict(checks=[],reason="Not enough"))
        self.assertIsNone(gw.basis(self.ev,dict(self.m,node=None)))
        for change in (dict(observed="T"),dict(reason="altered"),dict(checks=["a","b"])):
            with self.assertRaises(ContractError):
                gw.assess(self.ev,dict(self.m,**change),self.bound,dict(checks=["c"],reason="Same?"))

    def test_compare_three_versions_never_skip_intermediate_change(self):
        other = dict(self.m,checks=["c"])
        self.assertEqual(gw.compare_readers(self.ev,self.ev,self.ev,self.m,other),"selection")
        ordered = dict(self.m,checks=["a","b"])
        self.assertEqual(gw.compare_readers(self.ev,self.ev,self.ev,self.m,ordered),"permutation")
        revised = ga.gr.ReviewEvidence(deepcopy(self.f.inputs))
        revised.nodes["D"]["required_checks"][0]["claim"] = "New content"
        self.assertIsNone(gw.compare_readers(self.ev,revised,self.ev,self.m,other))
        self.assertIsNone(gw.compare_readers(self.ev,self.ev,revised,self.m,ordered))

    def test_cannot_merge_open_selection_into_group_reason(self):
        index = review_transport.checklist({("census:D","coverage")})
        prior = dict(id=1, previous=self.row["check"], previous_match=self.m,
                     previous_binding="a", current_binding="a", guards=[], handoff=True,
                     origin=self.row["reviewer"], witness_basis=self.bound,
                     alternative=dict(session="editor",match=dict(self.m,checks=["c"]),check=self.row["check"]))
        group = dict(handoff=True,items=[prior],objections=[dict(id="old",node="D",finding_sha256="x")],
                     changes=[],group=1)
        packet = dict(checklist_sha256=index["sha256"],groups=[group])
        packet["sha256"] = digest(packet)
        choice = dict(id=1,decision="consistent")
        result = dict(checks=[],matches=[],context_sha256=packet["sha256"],
                      context_reviews=[dict(group=1,reason="No impact",rows=[choice])])
        with self.assertRaisesRegex(ContractError,"both selections"):
            graph_delta.expand(result,packet,index,inputs=self.f.inputs)
        choice["witness"] = dict(checks=["c"],reason="Chosen on independent comparison.")
        evidence = []
        data, _ = graph_delta.expand(result,packet,index,inputs=self.f.inputs,evidence=evidence)
        self.assertEqual(evidence[0]["alternative_sha256"],digest(prior["alternative"]))
        self.assertEqual(data["matches"][0]["checks"],["c"])
        self.assertIn("old",data["checks"][0]["reason"])
        with self.assertRaises(ContractError):
            graph_delta.expand(result,packet,index)
        choice["decision"] = "valid"
        with self.assertRaises(ContractError):
            graph_delta.expand(result,packet,index,inputs=self.f.inputs)

    def test_author_preserves_submission_not_catalogue_order(self):
        author = graph_author.Review.__new__(graph_author.Review)
        author.prior = {3:self.row}
        author.adjudication = dict(affirm=[])
        author.binding = dict(checks_by_node={"D":["a","b","c"]})
        author.affirm(1,[3],"Same mathematical claim.")
        author.witness(3,[3,1],"Printed evidence.")
        self.assertEqual(author.adjudication["witnesses"][0]["checks"],["c","a"])
        with self.assertRaises(ValueError):
            author.witness(3,[1,"a"],"Duplicate")
