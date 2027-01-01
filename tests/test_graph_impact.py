"""No real judge, manuscript or acceptance. Exercise the signed-scope protocol."""
from copy import deepcopy
import unittest

import test_graph_adjudication as fixture
from fixture_support import span
from mathpaperverifier.components import graph_adjudication as ga, graph_author, graph_impact as impact
from mathpaperverifier.core.contracts import ContractError, digest, write_json


class ScopedImpact(unittest.TestCase):
    def setUp(self):
        self.f = f = fixture.GraphJudge()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.packet, self.answer = f.packet, f.answer
        one,two,member = f.packet["items"]
        f.data["checks"].append(two["check"])
        dep = next(c for c in f.data["checks"] if (c["item"],c["aspect"])==("D","dependencies"))
        f.data["checks"].remove(dep)
        two.update(check=dep,node="D",key=["D","dependencies"],mode="impact",support=[])
        for row in (one,two):
            row["impact_scope"]="bound"
        member.update(mode="linked",parents=[1,2],support=["D","T"],compare_after_repair=True)
        self.scope = dict(node="D",members=[3],parents=[1,2],anchors=[1,2],support=["T"],
                          challenges=[],sha256="bound")
        f.packet.update(groups=[dict(group=1,ids=[1,2,3],node="D")],interfaces=[self.scope],
                        fresh=[[c["item"],c["aspect"]] for c in f.data["checks"]])
        f.packet.pop("sha256")
        f.packet["sha256"] = digest(f.packet)
        f.answer.update(sha256=f.packet["sha256"],affirm=[])
        write_json(f.root/ga.PACKET,f.packet)
        write_json(f.root/"review-index.json",dict(rows=[]))
        (f.root/ga.BRIEF).write_text("".join(ga.brief(f.packet)),encoding="utf-8")
        self.member = member
        self.author = a = graph_author.Review.__new__(graph_author.Review)
        a.root=f.root
        a.prior={r["id"]:r for r in f.packet["items"]}
        a.data=dict(findings=[],census_matches=[])
        a.adjudication=f.answer
        for i in (1,2):
            a.cover(i,"Independent impact on interface "+str(i))

    def test_complete_coverage_keeps_the_original_independent_reader(self):
        f = self.f
        write_json(f.root/ga.ANSWER,f.answer)
        projected, receipt = ga.certify(f.root,f.packet,f.data,f.inputs,"current")
        prior, = receipt["retained_checks"]
        self.assertEqual(prior["reviewer"]["session"],"original")
        self.assertEqual(prior["check"],self.member["check"])
        self.assertEqual(projected["matches"][-1],self.member["match"])
        self.assertEqual(receipt["counts"]["linked"],1)
        self.assertEqual(receipt["counts"]["interfaces"],2)
        self.assertEqual(receipt["counts"]["retained"],0)
        self.assertEqual(len(projected["checks"]),len(f.data["checks"])+3)
        self.assertEqual(receipt["session"],"current")

    def test_normal_affirm_is_not_a_scope_authorization(self):
        self.answer.pop("covers")
        self.author.affirm(1,[1,2],"Only these two")
        with self.assertRaisesRegex(ContractError,"affected IDs"):
            self.f.expand()
        self.author.affirm(1,[3],"Separate decision")
        self.assertFalse(self.f.expand()[1])

    def test_updated_parent_reopens_only_the_linked_decision(self):
        self.answer["covers"].pop()
        self.author.reassess(2,"consistent","Replaced proof reading")
        with self.assertRaisesRegex(ContractError,"affected IDs"):
            self.f.expand()
        self.author.affirm(1,[3],"Checked this new situation")
        self.assertFalse(self.f.expand()[1])

    def test_forged_duplicated_or_incomplete_vote(self):
        for update in (dict(id=True),dict(id=3),dict(reason=" "),dict(sha256="other"),
                       dict(evidence_sha256="old"),dict(upstream=["T"]),dict(upstream=["T","T"])):
            with self.subTest(update=update),self.assertRaises(ContractError):
                votes=deepcopy(self.answer)
                votes["covers"][0].update(update)
                ga.expand(self.packet,votes,self.f.data,self.f.inputs)
        self.author.affirm(1,[2],"Duplicate")
        with self.assertRaises(ContractError):
            self.f.expand()

    def test_new_upstream_finding_requires_fresh_bound_effect(self):
        a=self.author
        a.data["findings"].append(dict(id="A",node="T",claim="Changed inference",source=span(4)))
        self.assertEqual(a.exposures(),{1:["T"],2:["T"]})
        trial=dict(self.f.data,findings=a.data["findings"])
        def pending():
            return impact.required_rechecks(self.packet,trial,[],self.answer["covers"],self.f.inputs)
        with self.assertRaisesRegex(ContractError,"Stale"):
            pending()
        self.answer["covers"]=[]
        with self.assertRaises(ValueError):
            a.cover(1,"Missing T")
        for n in (1,2):
            a.cover(n,"T does not affect the local binding",upstream=["T"])
        self.assertFalse(pending())
        a.data["findings"][0]["claim"]="Changed again with the same ID"
        with self.assertRaisesRegex(ContractError,"Stale"):
            pending()

    def test_new_local_collision_never_hidden_by_upstream_answer(self):
        a = self.author
        key = ga.gr.ReviewEvidence(self.f.inputs).observed_item("D")["source"]
        a.data["findings"].append(dict(id="A",node="T",claim="Overlap",source=key))
        self.answer["covers"]=[]
        for i in (1,2):
            a.cover(i,"Checked T",upstream=["T"])
        trial=dict(self.f.data,findings=a.data["findings"])
        self.assertEqual(impact.required_rechecks(self.packet,trial,[],self.answer["covers"],self.f.inputs),{3})

    def test_missing_parent_and_duplicated_members(self):
        self.scope["members"].append(3)
        with self.assertRaisesRegex(ContractError,"overlapping"):
            self.f.expand()
        self.scope.update(members=[3],parents=[1,1])
        with self.assertRaisesRegex(ContractError,"two parent"):
            self.f.expand()

    def test_changed_owner_fingerprint_includes_both_ends(self):
        self.scope["support"]=["T","U"]
        def signature(owner):
            return impact.impact_evidence(self.packet,[],[("T",owner)],[])[1]
        self.assertEqual(signature("U")["upstream"],["T","U"])
        self.assertNotEqual(signature("Z"),signature("Y"))
        self.assertEqual(signature("T")["upstream"],[])

    def test_disjoint_pair_cannot_hide_new_dispute(self):
        self.scope["anchors"]=[]
        for r in self.packet["items"][:2]:
            r.update(mode="retain")
        self.assertFalse(impact.exceptions(self.packet,set(),set(),set(),[]))
        self.assertEqual(impact.exceptions(self.packet,{"T"},set(),set(),[]),{3})
        self.assertEqual(impact.exceptions(self.packet,set(),{"D"},set(),[]),{3})
