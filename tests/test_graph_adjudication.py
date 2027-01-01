"""Synthetic controls for graph adjudication. No worker, Lean run or real verdict."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fixture_support import inventory, PAPER, span
import test_step2_evidence
from mathpaperverifier.components import graph_adjudication as ga, graph_author
from mathpaperverifier.core.contracts import ContractError, digest, load_json, write_json
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.core.policy import data


class GraphJudge(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        fixture = test_step2_evidence.StepTwoEvidenceTest()
        self.inputs = fixture.inputs(inventory())
        self.data = fixture.observed_review(self.inputs)["source-1"]["candidate"]
        self.data.update(proof_assessments=[], repair_decisions=[], reason="Synthetic checklist.")
        assignments = [("D","inventory"), ("T","inventory"), ("census:D","coverage")]
        items = []
        for i,(key,aspect) in enumerate(assignments,1):
            check = next(x for x in self.data["checks"] if (x["item"],x["aspect"])==(key,aspect))
            match = next((m for m in self.data["matches"] if "census:"+m["observed"]==key),None)
            self.data["checks"].remove(check)
            if match:
                self.data["matches"].remove(match)
            items.append(dict(id=i,key=[key,aspect],node="T" if i==2 else "D",check=check,match=match,
                              research_notes=[],mode="retain" if i==2 else "impact",support=["D","T"] if i==2 else [],
                              reviewer=dict(session="original",attempt="parent",artifact_sha256="fixture"),binding="fixture"))
        self.request = {"attempt":"parent"}
        self.packet = dict(items=items, groups=[dict(group=1,ids=[1,3],node="D")],
                           forbidden_sessions=["original","author"], owners={"D":"D","T":"T","D/clause:D:claim":"D",
                               "T/clause:T:claim":"T","T/step:s1":"T"}, request_sha256=digest(self.request),
                           fresh=[[c["item"],c["aspect"]] for c in self.data["checks"]])
        self.packet["sha256"] = digest(self.packet)
        self.answer = dict(sha256=self.packet["sha256"],affirm=[dict(group=1,ids=[1,3],reason="D is unaffected")],
                           replace=[])
        write_json(self.root/ga.PACKET,self.packet)
        write_json(self.root/ga.ANSWER,self.answer)
        write_json(self.root/"dispute-request.json",self.request)
        (self.root/ga.BRIEF).write_text("".join(ga.brief(self.packet)),encoding="utf-8")

    def expand(self):
        return ga.expand(self.packet,self.answer,self.data,self.inputs)

    def test_original_identity_and_complete_coverage(self):
        merged,kept = self.expand()
        self.assertEqual(len(merged["checks"]),10)
        self.assertEqual(len(merged["matches"]),5)
        self.assertEqual([r["reviewer"]["session"] for r in kept],["original"])
        self.assertEqual(kept[0]["check"]["reason"],"Confirmed")
        self.assertIn("D is unaffected",merged["checks"][-1]["reason"])
        self.assertEqual(len(self.data["checks"]),7)

    def test_no_missing_or_blanket_approval(self):
        for vote in ({"ids":[]},{"ids":[1]},{"ids":[1,1,3]},{"group":2},{"reason":" "},
                     {"ids":[True,3]},{"ids":[1,2,3]},{"ids":[1.0,3]}):
            with self.subTest(vote=vote), self.assertRaises(ContractError):
                ga.split_answers(self.packet,{**self.answer,"affirm":[{**self.answer["affirm"][0],**vote}]})
        for change in ({"sha256":"old"},{"default":"valid"},{"affirm":[]},{"affirm":self.answer["affirm"]*2}):
            with self.subTest(change=change), self.assertRaises(ContractError):
                ga.split_answers(self.packet,{**self.answer,**change})

    def test_no_silent_reassignment_or_duplicate_replacement(self):
        self.answer["affirm"][0]["ids"]=[1]
        entry=dict(id=3,decision="consistent",reason="new reading",match=self.packet["items"][2]["match"])
        for change in ({"id":True},{"id":1},{"match":None},{"reason":" "},
                       {"match":dict(entry["match"],observed="T")},{"match":dict(entry["match"],checks=["phantom"])}):
            self.answer["replace"]=[{**entry,**change}]
            with self.subTest(change=change), self.assertRaises(ContractError):
                self.expand()
        self.answer["replace"]=[entry,entry]
        with self.assertRaises(ContractError):
            self.expand()

    def test_reassigned_owner_reopens_consumers(self):
        self.answer["affirm"][0]["ids"]=[1]
        match = dict(self.packet["items"][2]["match"],node="T")
        self.answer["replace"]=[dict(id=3,decision="consistent",reason="A new witness",match=match)]
        with self.assertRaisesRegex(ContractError,"Reassess.*1, 2"):
            self.expand()

    def test_can_override_an_earlier_reader(self):
        self.answer["replace"]=[dict(id=2,decision="consistent",reason="Independent replacement",match=None)]
        merged,kept = self.expand()
        self.assertFalse(kept)
        self.assertEqual(merged["checks"][-2]["reason"],"Independent replacement")

    def test_cannot_clear_an_unresolved_impact(self):
        self.answer["replace"]=[dict(id=2,decision="unresolved",reason="Missing source",match=None)]
        with self.assertRaises(ContractError):
            self.expand()

    def test_no_cross_scope_or_missing_fresh_checks(self):
        for change in ({"checks":self.data["checks"][:-1]}, {"matches":self.data["matches"][:-1]},
                       {"checks":self.data["checks"]+[self.packet["items"][0]["check"]]}):
            with self.subTest(fields=list(change)), self.assertRaises(ContractError):
                ga.expand(self.packet,self.answer,{**self.data,**change},self.inputs)

    def test_changed_packet_or_reader_is_rejected(self):
        for reader in ("original","author",None):
            with self.subTest(reader=reader),self.assertRaises(ContractError):
                ga.certify(self.root,self.packet,self.data,self.inputs,reader)
        write_json(self.root/ga.PACKET,dict(self.packet,groups=[]))
        with self.assertRaises(ContractError):
            ga.certify(self.root,self.packet,self.data,self.inputs,"other")

    def test_recheck_receipt_before_next_revision(self):
        full, receipt = ga.certify(self.root,self.packet,self.data,self.inputs,"other")
        write_json(self.root/ga.RECEIPT,receipt)
        with patch.object(ga,"plan",return_value=self.packet):
            def recover():
                return ga.recover(None,self.root,"judge",self.request,self.inputs,"other",full)
            self.assertEqual(recover()[0]["reviewer"]["session"],"original")
            receipt = deepcopy(receipt)
            receipt["retained_checks"][0]["reviewer"]["session"]="other"
            write_json(self.root/ga.RECEIPT,receipt)
            with self.assertRaisesRegex(ContractError,"reconstruction"):
                recover()

    def test_helper_writes_indexed_responses(self):
        helper=graph_author.Review.__new__(graph_author.Review)
        helper.root=self.root
        helper.rows={}
        helper.data={}
        helper.prior={row["id"]:row for row in self.packet["items"]}
        helper.binding={"checks_by_node":{"D":[]}}
        helper.adjudication=dict(self.answer,affirm=[],replace=[])
        helper.affirm(1,[1],"Explicit scope comparison")
        with self.assertRaises(ValueError):
            helper.reassess(3,"consistent","missing witness")
        helper.reassess(3,"consistent","new reason","D",[],"the witness")
        helper.save("passed","fixture",preflight=False)
        votes=load_json(self.root/ga.ANSWER)
        confirmed,changed=ga.split_answers(self.packet,votes)
        self.assertEqual(set(confirmed),{1})
        self.assertEqual(changed[3]["match"]["observed"],"D")


class Planner(unittest.TestCase):
    """Exercise the live planner on a tiny synthetic in-memory store with sealed files."""
    def freeze(self, attempt, result, files=None):
        path=self.root/attempt
        write_json(path/"component-result.json",result)
        for name,value in (files or {}).items():
            write_json(path/name,value)
        entries=tree_manifest(path)
        return dict(attempt=attempt, artifact=str(path),result=result,manifest=dict(files=entries,sha256=digest(entries)))

    def revision_submission(self, attempt, job):
        return self.parent if attempt=="before" and job=="graph_review" else None

    def committed_attempt(self, attempt):
        return self.inputs[attempt]

    def setUp(self):
        directory=TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root=Path(directory.name)
        fixture=test_step2_evidence.StepTwoEvidenceTest()
        raw=fixture.inputs(inventory())
        raw["intake"]["result"]["data"]={"view":"paper"}
        (self.root/"intake/paper").mkdir(parents=True)
        (self.root/"intake/paper/paper.tex").write_text(PAPER)
        data(raw,"inventory_checks").update(ok=True,nodes=2)
        data(raw,"independent_inventory").update(census_kind="source-first/1")
        self.inputs={k:self.freeze(k,dict(r["result"],outcome="complete",synthetic=False,session_id="fixture-"+k))
                     for k,r in raw.items()}
        self.refs={k:ga.reference(v) for k,v in self.inputs.items()}
        wave=fixture.observed_review(self.inputs)
        reader=wave["source-1"]
        reader.update(outcome="needs_revision",session="fixture-reader",rows=list(map(list,reader["rows"])))
        candidate=reader["candidate"]
        candidate.update(verdict="needs_revision",
                         findings=[dict(id="T-gap",kind="inventory",node="T",scope="proof_step",
                                        claim="Synthetic missing premise",step="s1",source=span(4))])
        next(r for r in candidate["checks"] if r["item"]=="T" and r["aspect"]=="dependencies")["decision"]="gap"
        decision=dict(job="graph_review",attempt="before",inputs=self.refs,action="adjudicate",
                      issues=[dict(id="D1",target=["T","dependencies"])])
        self.request={**decision,"current_inputs":self.refs}
        files={"revision-decision.json":decision,ga.gr.OUTCOMES:wave,
               "usage-observation.json":dict(sessions=["fixture-reader"],synthetic=False,completed=True),
               "controller-context.json":dict(task=dict(id="graph_review",role="graph_review"),inputs=self.refs)}
        self.parent=self.freeze("before",dict(outcome="needs_revision",session_id="fixture-reader",synthetic=False,
                                              data=candidate),files)

    def plan(self,inputs=None):
        current=inputs or self.inputs
        return ga.plan(self,"now",{**self.request,"current_inputs":{k:ga.reference(v) for k,v in current.items()}},current)

    def test_only_undisputed_approved_items_survive(self):
        packet=self.plan()
        self.assertIsNotNone(packet)
        self.assertIn(["T","dependencies"],packet["fresh"])
        self.assertIn(["T","inventory"],packet["fresh"])
        self.assertIn(["task_scope","coverage"],packet["fresh"])
        self.assertTrue(all(r["node"]=="D" for r in packet["items"]))

    def test_edited_source_requires_fallback(self):
        revised={**self.inputs,"intake":self.freeze("new-intake",self.inputs["intake"]["result"])}
        self.assertIsNone(self.plan(revised))

    def test_registry_editor_cannot_supply_retained_authority(self):
        editor=dict(self.inputs["inventory"]["result"],session_id="fixture-reader")
        self.assertIsNone(self.plan({**self.inputs,"inventory":self.freeze("edited",editor)}))

    def test_tampered_prior_record_cannot_authorize_reuse(self):
        write_json(self.root/"before"/ga.gr.OUTCOMES,{})
        with self.assertRaisesRegex(ContractError,"manifest"):
            self.plan()

    def test_foreign_request_cannot_change_the_target(self):
        self.request["issues"][0]["target"]=["D","inventory"]
        with self.assertRaisesRegex(ContractError,"sealed parent"):
            self.plan()

    def relay(self, *, forged=False, guarded=False):
        """A second ordinary review carried a decision signed in the first wave."""
        first = self.plan()
        parent = Path(self.parent["artifact"])
        records = load_json(parent/ga.gr.OUTCOMES)
        selected = next(r for r in first["items"] if r["key"]==["D","inventory"])
        records["source-1"]["session"]="fixture-relay"
        records["source-1"]["retained_checks"]=[selected]
        if guarded:
            records["source-1"]["guarded_rows"]=[selected["key"]]
        candidate=records["source-1"]["candidate"]
        if forged:
            next(c for c in candidate["checks"] if c["item"]=="D" and c["aspect"]=="inventory")["reason"]="altered"
        decision=dict(load_json(parent/"revision-decision.json"),attempt="relay")
        files={"revision-decision.json":decision,ga.gr.OUTCOMES:records,
               "usage-observation.json":dict(sessions=["fixture-relay"],synthetic=False,completed=True),
               "controller-context.json":load_json(parent/"controller-context.json")}
        relay = self.freeze("relay",dict(self.parent["result"],session_id="fixture-relay",data=candidate),files)
        old = self.revision_submission
        with patch.object(self,"revision_submission",side_effect=lambda a,j:relay if a=="relay" else old(a,j)):
            return ga.plan(self,"now",{**decision,"current_inputs":self.refs},self.inputs)

    def test_trace_across_intermediate_reader(self):
        assigned = self.relay()
        row = next(r for r in assigned["items"] if r["key"]==["D","inventory"])
        self.assertEqual(row["reviewer"],dict(session="fixture-reader",attempt="before",
                                                artifact_sha256=self.parent["manifest"]["sha256"]))
        self.assertIn("fixture-reader",assigned["forbidden_sessions"])
        self.assertIn("fixture-relay",assigned["forbidden_sessions"])

    def test_relay_cannot_rewrite_an_original_rationale(self):
        with self.assertRaisesRegex(ContractError,"original"):
            self.relay(forged=True)

    def test_open_guard_cannot_become_an_approval(self):
        packet = self.relay(guarded=True)
        self.assertIn(["D","inventory"],packet["fresh"])

    def test_modified_antecedent_reopens_its_own_items(self):
        registry=deepcopy(self.inputs["inventory"]["result"])
        registry["data"]["nodes"][0]["label"]="Revised definition"
        changed=self.freeze("new-registry",registry)
        packet=self.plan({**self.inputs,"inventory":changed})
        if packet:
            self.assertIn(["D","inventory"],packet["fresh"])

    def test_local_skip_does_not_clear_a_returned_section(self):
        readers = load_json(self.root/"before"/ga.gr.OUTCOMES)
        original = readers["source-1"]
        earlier = self.plan()
        deferred = next(r for r in earlier["items"] if r["key"]==["D","inventory"])
        verdict = {**original, "session":"fixture-judge", "retained_checks":[
            {**deferred, "mode":"retain","compare_after_repair":True}]}
        analysis={}
        carry=ga.gr.retained_checks(self.inputs,self.inputs,{"adjudication":verdict},
             dict(attempt="judge",artifact_sha256="test"),analysis=analysis,section_guard=True)
        key=("D","inventory")
        self.assertNotIn(key,carry)
        self.assertTrue(analysis["candidates"][key]["handoff"])
        self.assertEqual(analysis["candidates"][key]["origin"],deferred["reviewer"])
