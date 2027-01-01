"""The synthetic local proof contains two uses and an unrelated sibling."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import test_graph_adjudication as fixture
from mathpaperverifier.components import graph_author, graph_local as gl
from mathpaperverifier.core.contracts import ContractError, digest, write_json


def site(n):
    return {"file":"p","offsets":{"start":n,"end":n+1}}


def position(s):
    return s["file"],s["offsets"]["start"],s["offsets"]["end"]


def graph():
    steps=[dict(id="A",premises=["h"],source=site(10)),
           dict(id="B",premises=["p"],source=site(20)),
           dict(id="C",premises=[],source=site(30))]
    goals=[dict(id="g"+s["id"],step=s["id"],allowed_dependencies=[],source=s["source"]) for s in steps]
    node=dict(id="T",proof_steps=steps,required_checks=goals,clauses=[])
    premise=dict(id="p",step="A",node="T",dependencies=[],source=site(12))
    h=dict(id="h",step=None,node="T",dependencies=["Lemma"],source=site(2))
    refs=[dict(node="T",candidate=dict(source=site(i),id="ref"+n),
               resolution=dict(source=site(i),role="proof",local_step=n,resolved_node="Lemma"))
          for n,i in (("A",10),("B",20),("C",30))]
    return SimpleNamespace(nodes={"T":node,"Lemma":{}},uses={},references={r["candidate"]["id"]:r for r in refs},
              by_node={"T":refs},premises={"h":h,"p":premise},premise_origins={"p":[],"h":[dict(origin_source=site(1))]},
              exact_passage=position,intersects=lambda a,b:position(a)==position(b),passages={},
              observations={},reference_occurrences={})


def finding(n=10,**kw):
    return dict(id="F",node="T",source=site(n),**kw)


class Routes(TestCase):
    def setUp(self):
        self.e=graph()
        self.route=gl.footprint(self.e,"T","refB",None)
        self.other=gl.footprint(self.e,"T","refC",None)

    def test_producer_chain_and_shared_target_do_not_merge_occurrences(self):
        self.assertEqual(self.route["steps"],["A","B"])
        self.assertEqual(self.route["premises"],["h","p"])
        self.assertEqual(self.route["occurrences"],["refA","refB"])
        self.assertEqual(self.other["occurrences"],["refC"])
        self.assertEqual(self.route["direct"],["gB"])
        self.assertEqual(self.route["checks"],["gA","gB"])
        self.assertEqual(self.route["upstream"],["Lemma"])

    def test_unrelated_site_does_not_exonerate_a_named_producer(self):
        impact=gl.Impact(self.e,[finding(99,scope="proof_step",step="A")],[],{}, {})
        self.assertEqual(impact.collision("T",self.route),"step")
        self.assertIsNone(impact.collision("T",self.other))

    def test_origin_and_premise_sources_are_checked(self):
        for i in (1,2,10,12,20):
            impact=gl.Impact(self.e,[finding(i,scope="source")],[],{}, {})
            self.assertEqual(impact.collision("T",self.route),"source")
            self.assertIsNone(impact.collision("T",self.other))

    def test_unlocated_step_never_guessed(self):
        for v in [finding(scope="proof_step",step="almost-A"),finding(scope="proof_step"),
                  finding(scope="unknown"),finding(scope="source",contribution="claim")]:
            self.assertEqual(gl.Impact(self.e,[v],[],{},{}).collision("T",self.other),"unlocated")

    def test_missing_proof_location_and_unsupported_risk(self):
        ref=self.e.references["refB"]
        ref["resolution"].pop("local_step")
        ref["candidate"]["source"]=site(70)
        self.assertIsNone(gl.footprint(self.e,"T","refB",None))
        self.e.observations["x"]={"kind":"risk"}
        self.assertIsNone(gl.footprint(self.e,"T","census:x",dict(observed="x",node="T")))

    def test_new_citation_use_with_unrelated_position(self):
        self.e.uses["U"]=dict(source=site(88),node="T",step="A",context=[])
        path=gl.footprint(self.e,"T","refB",None)
        impact=gl.Impact(self.e,[finding(90,scope="citation",use="U")],[],{}, {})
        self.assertEqual(impact.collision("T",path),"citation")
        self.assertIsNone(impact.collision("T",self.other))

    def test_movement_checks_both_allocations_and_not_an_unrelated_use(self):
        self.e.observations={"x":dict(kind="step",mandatory=True,node="n")}
        self.e.observed_item=lambda iid:dict(source=site(90))
        packet=dict(owners={"x":"T"},prior_goals={"x":["gB"]},local_scopes=[{}],
                    items=[dict(id=i,node="T",path=r,mode="local",match=None,contested=[])
                           for i,r in enumerate([self.route,self.other],1)])
        partial=dict(findings=[],checks=[],matches=[dict(observed="x",node="Lemma",checks=[])])
        with patch.object(gl,"ReviewEvidence",return_value=self.e):
            self.assertEqual(gl.reopen(packet,partial,[],{},[]),{1})
            packet["owners"]["x"]="Lemma"
            partial["matches"][0].update(node="T",checks=["gC"])
            self.assertEqual(gl.reopen(packet,partial,[],{},[]),{2})

    def test_stale_repeat_page_requires_exact_prior_and_new_confirmation(self):
        prior=finding(scope="source",kind="inventory",pdf_locator_parts=["statement"],
                      pdf_locator_ranges=[dict(part="statement",file="p.pdf",start_page=2,end_page=2)])
        packet=dict(sha256="test",page_objections=gl.locator_register(self.e,[prior]))
        current=finding(scope="source",kind="inventory")
        vote=dict(id="F",node="T",reason="same physical page",stamp=graph_author.page_stamp(packet,current))
        self.assertEqual(gl.page_votes(packet,self.e,[current],[]),[current])
        self.assertEqual(gl.page_votes(packet,self.e,[current],[vote]),[])
        for change in (dict(claim="different"),dict(source=site(11)),dict(step="A"),dict(scope="statement")):
            with self.assertRaises(ContractError):
                gl.page_votes(packet,self.e,[{**current,**change}],[vote])
        with self.assertRaises(ContractError):
            gl.page_votes(packet,self.e,[current,current],[vote])


class Boundaries(TestCase):
    def setUp(self):
        f=self.f=fixture.GraphJudge()
        f.setUp()
        self.addCleanup(f.doCleanups)
        packet=f.packet
        f.answer["affirm"][0]["ids"]=[1]
        member=packet["items"][2]
        path=gl.footprint(graph(),"T","refC",None)
        member.update(mode="local",path=path,contested=["Lemma"],support=["D","Lemma"])
        packet["local_scopes"]=gl.scopes(packet["items"],f.request,[])
        packet["prior_goals"]={}
        packet.pop("sha256")
        packet["sha256"]=f.answer["sha256"]=digest(packet)
        write_json(f.root/fixture.ga.PACKET,packet)
        write_json(f.root/"review-index.json",dict(rows=[]))
        self.author=a=graph_author.Review.__new__(graph_author.Review)
        a.root=f.root
        a.adjudication=f.answer
        a.data=dict(findings=[],census_matches=[])
        a.boundary("D","Separate argument",upstream=["Lemma"])

    def test_each_member_keeps_the_original_reader(self):
        data,kept=self.f.expand()
        self.assertEqual(len(data["checks"]),10)
        self.assertEqual(kept[-1]["reviewer"]["session"],"original")
        self.assertEqual(kept[-1]["check"],self.f.packet["items"][2]["check"])

    def test_no_implicit_group_approval(self):
        self.f.answer.pop("boundaries")
        with self.assertRaisesRegex(ContractError,"individually"):
            self.f.expand()
        self.author.affirm(1,[3],"Read separately")
        self.assertEqual(len(self.f.expand()[1]),1)

    def test_foreign_missing_or_stale_scope(self):
        old=deepcopy(self.f.answer["boundaries"][0])
        for change in (dict(reason=" "),dict(effects="different"),dict(sha256="old"),
                       dict(node="foreign"),dict(upstream=[])):
            self.f.answer["boundaries"]=[{**old,**change}]
            with self.assertRaises(ContractError):
                self.f.expand()
        self.f.answer["boundaries"]=[old,old]
        with self.assertRaises(ContractError):
            self.f.expand()

    def test_unrelated_findings_leave_the_scope_digest_alone(self):
        run=lambda node:graph_author.local_evidence(self.f.packet,[dict(node=node)],[],[],[])
        self.assertEqual(run("x"),run("y"))
        self.assertNotEqual(run("D"),run("x"))
        self.assertNotEqual(run("Lemma"),run("x"))

    def test_bad_upstream_names_and_overlapping_authority(self):
        with self.assertRaises(ValueError):
            self.author.boundary("D","Missing input")
        self.f.packet["local_scopes"][0]["members"].append(3)
        with self.assertRaisesRegex(ContractError,"membership"):
            self.f.expand()

    def test_new_local_conflict_cannot_be_affirmed(self):
        self.f.answer["boundaries"]=[]
        self.author.affirm(1,[3],"stale positive")
        with patch.object(gl,"reopen",return_value={3}):
            with self.assertRaisesRegex(ContractError,"Reassess"):
                self.f.expand()
