"""Synthetic, disposable source reviews. Never publish an archived judgment."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import test_graph_delta as fixture
from mathpaperverifier.components import graph_author, graph_consequences as effects, graph_delta
from mathpaperverifier.components import reading_tables, review_transport
from mathpaperverifier.core.contracts import ContractError, digest, write_json


def node(*stmt, proof=(), context=()):
    return dict(statement_dependencies=list(stmt), proof_dependencies=list(proof),
                context_dependencies=list(context))


class RouteIntegrity(unittest.TestCase):
    def test_diamond_cycle_unreachable_and_unbound(self):
        nodes = {"T":node("A",proof=["B"]), "A":node("D"), "B":node(context=["D"]),
                 "D":node("A"), "else":node()}
        route = effects.routes(nodes,"T",{"D","else"})
        self.assertEqual(route["roots"],["D"])
        self.assertEqual(route["edges"],[["A","statement","D"],["B","context","D"],
                         ["D","statement","A"],["T","proof","B"],["T","statement","A"]])
        del nodes["A"]
        self.assertIsNone(effects.routes(nodes,"T",{"D"}))

    def test_prior_editor_is_never_a_comparison_witness(self):
        ev = SimpleNamespace(nodes={"T":node("D"),"D":node()},reference_occurrences={})
        k = ("D","dependencies")
        adverse = dict(item="D",aspect="dependencies",decision="gap",reason="private old reading")
        origins={k:dict(attempt="synthetic",artifact_sha256="test",session="former-reader")}
        trace = effects.Challenges(ev,ev,{k:adverse},{k:"D"},origins,[],{"D","T"},set(),
                    matches={},forbidden={"former-reader"},roots={"D"}).trace("T")
        self.assertIn("independent_read",trace["unresolved"][0])
        self.assertNotIn("private",str(trace))
        self.assertNotIn("gap",str(trace))

    def test_changed_target_unreachable_and_conflicting_selection(self):
        old=SimpleNamespace(nodes={"T":node("D"),"D":node()})
        now=SimpleNamespace(nodes={"T":node(),"D":node()})
        k=("T","inventory")
        for current,special in [(now,set()),(old,{k})]:
            plan=effects.Challenges(old,current,{}, {}, {}, [dict(node="D")],{"D","T"},special,
                                   matches={},forbidden=set(),roots={"D"})
            self.assertIsNone(plan.propose({"owner":"T"},None,k,[]))
        self.assertIsNone(plan.propose({"owner":"T","reference_owners":["U"]},None,k,[]))

    def test_slice_is_reversible_and_does_not_invent_a_locator(self):
        passage="One theorem. "*14
        rows=[{"cards":[],"common":[2,3]}, {"change":1,"before":{"source":["m.tex:1-4",passage]}},
              {"file":"m.tex","passages":[],"text":" "+passage+" after"}]
        packed=reading_tables.compact(rows,[])
        self.assertEqual(reading_tables.restore(packed,[]),rows[1:])
        self.assertIn("source_slice",str(packed[1]))
        rows[-1]["text"]+=passage
        packed=reading_tables.compact(rows,[])
        self.assertNotIn("source_slice",str(packed[1]))
        self.assertEqual(reading_tables.restore(packed,[]),rows[1:])


class ConsequenceContract(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.findings=[dict(id="F",node="D",source={"synthetic":1},claim="test only")]
        self.candidates={}
        trace=dict(owner="T",roots=["D"],before={"edges":[["T","statement","D"]]},
                   after={"edges":[["T","proof","D"]]},family=["registry","T"],
                   unresolved=[{"item":"D","aspect":"inventory","independent_read":"opaque"}])
        for aspect in ("inventory","dependencies"):
            k=("T",aspect)
            self.candidates[k]=dict(change="test",guards=["reconciliation","owner_objection"],
                sections=["S"],previous=dict(item="T",aspect=aspect,decision="consistent",reason=aspect),
                previous_binding="a",current_binding="b",previous_match=None,consequence=trace,
                prior_mandate=True,origin={"attempt":"synthetic"})
        self.analysis=dict(candidates=self.candidates,changes={"test":[dict(node="D",occurrence_index=0,
                 changed_fields=["label"],before=dict(label="old"),after=dict(label="current"))]},
                 contested={"test":[dict(id="F",node="D",content_sha256=graph_delta.resolution_key(self.findings[0]))]})
        self.index=review_transport.checklist(self.candidates)
        self.packet=graph_delta.packet(self.analysis,self.index,{},findings=self.findings)
        write_json(self.work/graph_delta.PACKET,self.packet)
        write_json(self.work/"prior-graph-findings.json",self.findings)
        self.r=object.__new__(graph_author.Review)
        self.r.root=self.work
        self.r.rows={v["id"]:v for v in self.index["rows"]}
        self.r.data={"checks":[],"matches":[]}
        self.r.request={"graph_context_changes":graph_delta.PACKET}
        self.parts=[(1,[1,2],"consistent","D is used at the displayed site.")]

    def answer(self):
        self.r.route("T",1,["D"],[1],["F"],"Both changed edges are explicit.",self.parts)
        return self.r.data

    def test_helper_expansion_preserves_distinct_prior_judgments(self):
        graph_delta.validate_objections(self.work,self.packet)
        answer=self.answer()
        got,votes=graph_delta.expand(answer,self.packet,self.index)
        self.assertEqual(len(votes),1)
        self.assertEqual(len(got["checks"]),2)
        for check in got["checks"]:
            self.assertTrue(check["reason"].endswith(check["aspect"]))
            self.assertIn("Both changed edges",check["reason"])
        self.assertFalse(self.r.rows)

    def test_missing_duplicate_or_foreign_member_and_edited_inputs(self):
        answer=self.answer()
        for k,v in [("owner","S"),("roots",[]),("path",2),("objections",[]),("adverse",[2])]:
            modified=deepcopy(answer)
            modified["context_reviews"][0]["consequence"][k]=v
            with self.assertRaises(ContractError):
                graph_delta.expand(modified,self.packet,self.index)
        for i in range(8):
            data=deepcopy(answer)
            group=data["context_reviews"][0]
            rows=group["rows"]
            if i==0: group.pop("consequence")
            if i==1: rows.pop()
            if i==2: rows[0]["id"]=rows[1]["id"]
            if i==3: rows[1]["id"]=3
            if i==4: group["reason"]=" "
            if i==5: rows[0]["decision"]="valid"
            if i==6: rows.reverse()
            if i==7: data["checks"]=[self.candidates["T","inventory"]["previous"]]
            with self.subTest(i=i),self.assertRaises(ContractError):
                graph_delta.expand(data,self.packet,self.index)
        poisoned=deepcopy(self.packet)
        poisoned["paths"][0]["before"]["edges"]=[]
        with self.assertRaises(ContractError):
            graph_delta.expand(answer,poisoned,self.index)

    def test_dissent_remains_available_and_ordinary_context_cannot_bypass(self):
        full={"checks":[{**v["previous"],"decision":"gap"} for v in self.candidates.values()],"matches":[]}
        self.assertEqual(graph_delta.expand(full,self.packet,self.index),(full,[]))
        with self.assertRaises(ValueError):
            self.r.context(1,"generic",[(1,"consistent"),(2,"consistent")])
        with self.assertRaises(ValueError):
            self.r.route("T",1,["D"],[1],["F"],"synthetic",self.parts*2)
        self.assertEqual(set(self.r.rows),{1,2})
        self.assertNotIn("context_reviews",self.r.data)

    def test_missing_duplicated_or_substituted_finding_cannot_shorten(self):
        for issues in ([],self.findings*2,[dict(self.findings[0],claim="other")]):
            self.assertIsNone(graph_delta.packet(self.analysis,self.index,{},findings=issues))
        write_json(self.work/"prior-graph-findings.json",[])
        with self.assertRaises(ContractError):
            graph_delta.validate_objections(self.work,self.packet)

    def test_upstream_repair_must_reopen_all_identical_local_support(self):
        example=fixture.ContextReviewTest()
        example.setUp()
        self.addCleanup(example.doCleanups)
        from mathpaperverifier.components.graph_evidence import ReviewEvidence
        old,new = ReviewEvidence(example.before),ReviewEvidence(example.after)
        checks = {(r["item"],r["aspect"]):r for r in example.prior["source-1"]["candidate"]["checks"]}
        origins = {k:dict(attempt="archive",session="synthetic",artifact_sha256="test") for k in checks}
        k = ("T","dependencies")
        targets = {k:"T"}
        veto = {"D","T"}
        challenges=effects.Challenges(old,new,checks,targets,origins,self.findings,veto,set(),
                                     matches={},forbidden=set(),roots={"D"})
        def plan(forbidden=(),reopened=True):
            return graph_delta.compare_reviews(old,new,checks,{},origins,targets,targets,set(forbidden),
                {k},{},{k},False,{},veto,objections={"D":self.findings},section_rows={k} if reopened else set(),
                sections={"S":self.findings},challenges=challenges)
        self.assertIn(k,plan()["candidates"])
        self.assertFalse(plan(["synthetic"])["candidates"])
        self.assertFalse(plan(reopened=False)["candidates"])
        checks[k]["decision"]="gap"
        self.assertFalse(plan()["candidates"])

    def test_preflight_and_archived_objections_bind_the_same_review(self):
        example=fixture.ContextReviewTest()
        example.setUp()
        self.addCleanup(example.doCleanups)
        write_json(self.work/"review-index.json",self.index)
        write_json(self.work/"review-template.json",dict(checks=self.index["rows"],matches=[]))
        write_json(self.work/"request.json",dict(task=dict(role="graph_review",options=dict(
                   graph_context_sha256=self.packet["sha256"],source_reader_only=True))))
        write_json(self.work/"census-matching.json",fixture.graph_match_binding(example.after,set()))
        response=self.answer()
        response.pop("matches")
        response.update(checklist_sha256=self.index["sha256"],census_matches=[],findings=[],
                        repair_decisions=[],proof_assessments=[],reason="Synthetic.",verdict="passed")
        write_json(self.work/"answer.json",response)
        preflight=review_transport.preflight_graph_candidate(self.work,"answer.json")
        self.assertEqual((preflight["ok"],preflight["checks"],preflight["publication"]),(True,2,False))
        response["context_reviews"][0]["consequence"]["roots"]=["unrelated"]
        write_json(self.work/"answer.json",response)
        with self.assertRaises(ContractError):
            review_transport.preflight_graph_candidate(self.work,"answer.json")

    def test_alternative_or_local_exceptions_must_be_reviewed_individually(self):
        answer=self.answer()
        for field,part in [("roles",dict(references=["ref"],reason="changed")),
                           ("witness",dict(checks=["k"],reason="different")),
                           ("local",dict(objections=["F"],reason="different"))]:
            trial=deepcopy(answer)
            trial["context_reviews"][0]["rows"][0][field]=part
            with self.subTest(field=field),self.assertRaises(ContractError):
                graph_delta.expand(trial,self.packet,self.index)


class ReadingIsolation(unittest.TestCase):
    def test_two_different_reference_roles_cannot_share_a_pair(self):
        def edition():
            ref=dict(node="T",candidate=dict(id="p",source="the site",target="D",command="ref"),
                     resolution=dict(node="T",role="proof",source="the site",target="D",command="ref"))
            return SimpleNamespace(reference_occurrences={"c":[ref]},view=True,exact_passage=lambda s:s,
                observed_references={"c":dict(target="D",source="the site",role="proof")})
        old,new=edition(),edition()
        plan=effects.Challenges(old,new,{}, {}, {}, [],{"D","T"},set(),matches={},forbidden=set(),roots={"D"})
        self.assertTrue(plan.exact_pair("c","T"))
        new.observed_references["c"]["role"]="background"
        self.assertFalse(plan.exact_pair("c","T"))
        new.reference_occurrences["c"][0]["resolution"]["role"]="background"
        self.assertFalse(plan.exact_pair("c","T"))
        new.reference_occurrences["d"]=new.reference_occurrences["c"]
        self.assertFalse(plan.exact_pair("c","T"))

    def test_balancing_keeps_distinct_owners_and_unchanged_writer_scope(self):
        from unittest.mock import patch
        from mathpaperverifier.components import reading_partition as rp
        a,b,c,d=[(x,"coverage")for x in "abcd"]
        groups={"source-1":{a,c},"source-2":{b,d},"writer":{("w","other")}}
        ev=SimpleNamespace(nodes={},inventory={"nodes":[]})
        arg=SimpleNamespace(inputs={},ev=ev,anchor=lambda k:("registry","X" if k in {a,b} else "Y"))
        proposals={k:{"consequence":{"owner":"X"}} for k in (a,b)}
        with patch("mathpaperverifier.components.graph_review.reading_packet",return_value=[]):
            result=rp.on_return(arg,groups,{},lambda rows:len(rows)==2,proposals,0)
            self.assertEqual(result,{"source-1":{a,b},"source-2":{c,d},"writer":{("w","other")}})
            self.assertEqual(rp.on_return(arg,groups,{},lambda rows:c in rows,proposals,0),groups)
            self.assertEqual(rp.on_return(arg,groups,{},lambda rows:True,{},0),groups)

    def test_claimed_nonpositive_without_origin_forces_full_read(self):
        ev=SimpleNamespace(nodes={"T":node("D"), "D":node()},reference_occurrences={})
        k=("D","inventory")
        facts={k:dict(decision="gap",reason="No bound reader")}
        plan=effects.Challenges(ev,ev,facts,{k:"D"},{},[],{"T","D"},set(),
                                matches={},forbidden=set(),roots={"D"})
        self.assertIsNone(plan.trace("T"))
