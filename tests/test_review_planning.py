"""Synthetic planning, exact evidence and fresh reassessment safeguards."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mathpaperverifier.components import graph_delta as delta, graph_author, reading_tables, review_transport
from mathpaperverifier.components.reading_partition import extent
from mathpaperverifier.core.contracts import ContractError, digest, write_json
from mathpaperverifier.runtime.process_slots import ProcessSlots


class ReviewPlanningTest(unittest.TestCase):
    def test_real_native_pressure_with_empty_or_occupied_proof_seats(self):
        slots = ProcessSlots(8)
        with slots.proof_window(3):
            for proofs in range(4):
                slots.native_active = 2 + proofs
                slots.core_active = proofs
                self.assertEqual(slots.graph_width(6), 2)
                self.assertEqual(slots.graph_width(1), 1)
                slots.active = slots.native_active + 1
                self.assertEqual(slots.graph_width(3), 2)
            slots.native_active, slots.core_active = 1, 0
            self.assertEqual(slots.graph_width(6), 3)
            slots.waiting = {(2,0,True,"peer",False), (1,1,False,"compile",False), (0,3,True,"proof",True)}
            self.assertEqual(slots.graph_width(6), 2)
            slots.reserve_translation("peer")
            self.assertEqual(slots.graph_width(6), 2)
            slots.reserve_author("lead")
            self.assertEqual(slots.graph_width(6), 1)
            slots.release_author("lead")
            slots.release_translation("peer")
            slots.waiting.clear()
            self.assertEqual(slots.graph_width(6), 3)
        self.assertEqual(slots.graph_width(6), 6)

    def test_source_union_is_per_file_and_does_not_double_count_nested_steps(self):
        self.assertEqual(extent([("a",3,10),("a",5,7),("a",8,12),("b",3,10),("a",3,10)]),16)

    def test_repeated_objections_are_shared_only_in_the_same_order(self):
        issues = [["T","one"],["U","two"]]
        parts = [{"group":n, "objections":v} for n,v in enumerate((issues,issues,issues[::-1]),1)]
        card = dict(context_lines=[3],source_lines=[])
        plain = [dict(cards=[[5,5]],common=[2,4]),*parts,card]
        book = reading_tables.compact(plain,[])
        self.assertEqual(book[2]["objections"],{"same_objections":2})
        self.assertEqual(book[3]["objections"],issues[::-1])
        self.assertEqual(reading_tables.restore(book,[]),plain[1:])
        chunks = reading_tables.reading_order(book)
        self.assertEqual(chunks[1],[2,3,5])
        self.assertEqual(sorted(sum(chunks,[])),list(range(1,6)))

    def packet(self):
        key=("T/ref","dependency_role")
        index=review_transport.checklist({key})
        finding=dict(id="a",node="T",source={"file":"paper.tex"},claim="Synthetic disputed use")
        refs=[dict(node="T",id="a",finding_sha256=digest(finding),content_sha256=delta.resolution_key(finding))]
        row=dict(previous=dict(item=key[0],aspect=key[1],reason="First reading",decision="valid"),
                 guards=["owner_objection"],change="one",previous_binding="a",current_binding="b",
                 handoff=True,previous_match=None,owner_review="T",origin=dict(session="reader"),
                 role_changes={"census-reference:1":dict(before={"role":"proof"},after={"role":"statement"})})
        plan=dict(candidates={key:row},changes={"one":[dict(occurrence_index=0,node="U",before={},after={})]},
                  contested={"one":refs})
        self.assertIsNone(delta.packet(plan,index,{},findings=[]))
        packet=delta.packet(plan,index,{},findings=[finding])
        self.assertIn("role_changes",row)
        return packet,index

    def test_reopened_use_requires_its_own_signed_response(self):
        packet,index=self.packet()
        vote=dict(id=1,decision="valid",local=dict(objections=["a"],reason="Independent owner assessment"),
                  roles=dict(references=["census-reference:1"],reason="Independent citation assessment"))
        def submit(v):
            answer=dict(checks=[],matches=[],context_sha256=packet["sha256"],context_reviews=[
                dict(group=1,rows=[v],reason="Fresh reading of the changed prerequisite")])
            return delta.expand(answer,packet,index)[0]["checks"][0]["reason"]
        reason=submit(vote)
        self.assertIn(vote["local"]["reason"],reason)
        self.assertIn(vote["roles"]["reason"],reason)
        for field,member in (("local","objections"),("roles","references")):
            for value in (None, {member:[], "reason":"Evidence"}, {member:["foreign"],"reason":"Evidence"},
                          {member:vote[field][member],"reason":"  "}):
                altered=deepcopy(vote)
                if value is None:
                    del altered[field]
                else:
                    altered[field]=value
                with self.assertRaises(ContractError):
                    submit(altered)
        with self.assertRaises(ContractError):
            submit(dict(vote,decision="consistent"))

    def test_recoverable_helper_error_preserves_all_pending_ids(self):
        packet,index=self.packet()
        with TemporaryDirectory() as work:
            r=graph_author.Review.__new__(graph_author.Review)
            r.root=Path(work)
            r.request={"graph_context_changes":delta.PACKET}
            r.data=dict(checks=[],matches=[])
            r.rows={1:index["rows"][0]}
            write_json(r.root/delta.PACKET,packet)
            kwargs=dict(local={1:(["a"],"Located owner review")},roles={1:(["census-reference:1"],"Rechecked role")})
            for invalid in (dict(kwargs,roles={}),dict(kwargs,local={1:(["other"],"wrong issue")})):
                with self.assertRaises(ValueError):
                    r.context(1,"Synthetic",[(1,"valid")],**invalid)
                self.assertIn(1,r.rows)
                self.assertNotIn("context_sha256",r.data)
            r.context(1,"Synthetic",[(1,"valid")],**kwargs)
            self.assertFalse(r.rows)
            self.assertEqual(len(delta.expand(r.data,packet,index)[0]["checks"]),1)

    def test_changed_context_rebinds_both_selections_without_inheriting_the_judge(self):
        import test_graph_witness
        from mathpaperverifier.components import graph_evidence, graph_witness
        fixture=test_graph_witness.WitnessReview()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        earlier=fixture.ev
        checks=earlier.nodes["T"]["required_checks"]
        checks.extend(dict(checks[0],id=name) for name in ("other","alternative"))
        new_inputs=deepcopy(fixture.f.inputs)
        current=graph_evidence.ReviewEvidence(new_inputs)
        current.nodes["D"]["label"]="Revised prerequisite"
        a=dict(observed="T",node="T",checks=["other","alternative"],reason="Independent original")
        b=dict(a,checks=a["checks"][::-1],reason="Editor submission")
        key=("census:T","coverage")
        pair=graph_witness.comparison_after_context(earlier,earlier,current,a,b)
        self.assertIsNotNone(pair)
        self.assertIsNone(graph_witness.authorize(earlier,current,a))
        altered=graph_evidence.ReviewEvidence(deepcopy(fixture.f.inputs))
        altered.nodes["T"]["required_checks"][0]["claim"]="Changed in the middle"
        self.assertIsNone(graph_witness.comparison_after_context(earlier,altered,current,a,b))
        self.assertIsNone(graph_witness.comparison_after_context(earlier,earlier,current,a,dict(b,node="D")))
        issue=dict(node="D",id="gap",claim="Prior objection",source=dict(file="paper.tex"))
        previous=dict(item=key[0],aspect=key[1],decision="valid",reason="Prior judgment")
        origin=dict(session="reader",attempt="test",artifact_sha256="source")
        index=review_transport.checklist({key})
        plan=delta.compare_reviews(earlier,current,{key:previous},{"T":a},{key:origin},{key:"T"},{key:"T"},
                                   {"editor"},{key},{},set(),True,{},{"T"},objections={"D":[issue]},handoff={key})
        item=plan["candidates"][key]
        item.update(witness_basis=pair["current"],context_pair=pair,alternative=dict(session="editor",match=b,check=previous))
        packet=delta.packet(plan,index,{},findings=[issue])
        vote=dict(id=1,decision="valid",local=dict(objections=["gap"],reason="Specific effect"),
                  witness=dict(checks=b["checks"],reason="Current independent selection"))
        def evaluate(vote,p=packet,inputs=new_inputs):
            data=dict(checks=[],matches=[],context_sha256=p["sha256"],context_reviews=[
                dict(group=1,reason="Fresh mathematical reading",rows=[vote])])
            return delta.expand(data,p,index,inputs=inputs)[0]
        result=evaluate(vote)
        self.assertEqual(result["matches"][0]["reason"],vote["witness"]["reason"])
        self.assertIn("Specific effect",result["checks"][0]["reason"])
        for member in ("witness","local"):
            with self.assertRaises(ContractError):
                evaluate({k:v for k,v in vote.items() if k!=member})
        broken=deepcopy(packet)
        broken["statement_changes"][0]["changed_fields"]=[]
        broken.pop("sha256")
        broken["sha256"]=digest(broken)
        with self.assertRaises(ContractError):
            evaluate(vote,broken)
        with self.assertRaises(ContractError):
            evaluate(vote,inputs=fixture.f.inputs)
