"""Regression probes with artificial readings only."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import test_argument_review
from mathpaperverifier.components import argument_review as ar, reading_tables as rt, source_questions as sq
from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.pdf_anchors import check_pdf_anchors


class Problem(TestCase):
    def setUp(self):
        self.fixture=f=test_argument_review.ArgumentReviewTest()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.problem=dict(problem=1,ids=[1,2,5,6],owner="T",decision="consistent",
            reason="Compare the two synthetic clauses with D.",
            parts=[dict(id=1,evidence="Uses D as input."),dict(id=2,evidence="Has both clauses."),
                   dict(id=5,checks=["another"],evidence="First clause.",mapping="Witness for the first clause."),
                   dict(id=6,checks=["local:reflexivity"],evidence="Second clause.")])
        self.packet=deepcopy(f.payload)
        self.packet.update(checks=[],argument_reviews=[self.problem,f.payload["argument_reviews"][0]])
        f.prepare()

    def test_exact_observation_witnesses_and_separate_registry_evidence(self):
        f=self.fixture
        self.assertTrue(f.preflight(self.packet)["ok"])
        back,rows=f.run_wire(self.packet)
        self.assertEqual(len(back["checks"]),6)
        self.assertEqual(back["matches"][0]["reason"],"Witness for the first clause.")
        self.assertEqual([m["checks"] for m in back["matches"]],[["another"],["local:reflexivity"]])
        receipt=ar.receipt(f.packet,rows,f.index,"synthetic")
        self.assertEqual(receipt["joint"][0]["answer"],self.problem)
        self.assertEqual([m["id"] for m in receipt["joint"][0]["members"]],self.problem["ids"])

    def test_reject_partial_spliced_dissenting_or_unjustified_groups(self):
        for change in [
            lambda p:p.update(owner="D"),lambda p:p.update(problem=2),lambda p:p.update(decision="invalid"),
            lambda p:p.update(reason="  "),lambda p:p["ids"].reverse(),lambda p:p["parts"].reverse(),
            lambda p:p["parts"].pop(),lambda p:p["parts"][0].update(evidence=" "),
            lambda p:p["parts"][1].update(checks=[]),lambda p:p["parts"][2].update(mapping=""),
            lambda p:p["parts"][2].pop("checks"),lambda p:p["parts"][2].update(checks=["missing"]),
            lambda p:p["parts"][2].update(checks=["another","another"]),
            lambda p:p["parts"][2].update(checks=["local:reflexivity"]),
            lambda p:p["parts"][3].update(id=5)]:
            clone=deepcopy(self.packet)
            change(clone["argument_reviews"][0])
            with self.subTest(value=clone["argument_reviews"][0]),self.assertRaises(ContractError):
                self.fixture.preflight(clone)

    def test_duplicate_spine_and_old_question_refused(self):
        for field,entry in [("checks",[2,"consistent","again"]),("argument_reviews",self.problem),
                            ("argument_reviews",self.fixture.payload["argument_reviews"][1])]:
            clone=deepcopy(self.packet)
            clone[field].append(entry)
            with self.assertRaises(ContractError):
                self.fixture.preflight(clone)
        self.packet["argument_sha256"]="old"
        with self.assertRaises(ContractError):
            self.fixture.preflight(self.packet)

    def test_no_problem_approval_for_dispute_or_risk(self):
        f=self.fixture
        builder=ar.Arguments(f.inputs)
        danger="T/clause:T:claim"
        builder.ev.observations[danger]["kind"]="risk"
        for scope in ("adjudication","source-1"):
            packet=builder.packet(f.index,None,f.reading,scope=scope,attempt="fixture",prior=[],impact=None)
            self.assertTrue(all(5 not in p["ids"] for p in packet["problems"]))
            if scope=="adjudication":
                self.assertFalse(packet["problems"])


class Reading(TestCase):
    def test_only_exact_wording_is_shared_and_rows_are_reversible(self):
        text="The lower bound obtained here is local to the left interval."
        records=[{"common":[],"cards":[]},
                 {"premises":dict(id="a",kind="earlier_result",source="P2",claim=text)},
                 {"proof_steps":[dict(id="s",claim=text,source="P1",premises=["a"])]},
                 {"proof_steps":[dict(id="t",claim=text+" ",source="P3",premises=["a"])]}]
        packed=rt.compact(records,[])
        self.assertEqual(packed[-1],dict(wording=text))
        self.assertEqual(rt.restore(packed,[]),records[1:])
        self.assertIn("columns",packed[0])
        self.assertEqual(len(list(rt.wording_lines(packed))),2)

    def test_prior_claim_must_be_identical_and_foreign_objects_cannot_mask_text(self):
        row=dict(id="X",node="A",claim="Different hypothesis.")
        original=[{},dict(prior_objections=[row])]
        packed=rt.compact(original,[dict(row,claim="Other statement.")])
        self.assertEqual(packed[1],original[1])
        packed=rt.compact(original,[row])
        self.assertIn("prior_rows",packed[1])
        self.assertEqual(rt.restore(packed,[row]),original[1:])
        foreign=[{},dict(same_text=450)]
        self.assertEqual(rt.compact(foreign,[]),foreign)

    def test_common_support_and_shared_sources_at_first_use(self):
        card=dict(source_lines=[6],context_lines=[2],premise_lines=[5])
        readings=[dict(common=[2,2],cards=[[3,3],[4,5]]),dict(group=1),card,card,dict(premises={}),dict(text="source")]
        self.assertEqual(rt.reading_order(readings),[[1],[2,3,5,6],[4]])

    def test_consumer_questions_and_resolution_preserve_source(self):
        with TemporaryDirectory() as t:
            v=Path(t)
            (v/"m.tex").write_text("producer\nstatement\nconsumer")
            def s(i):
                return dict(file="m.tex",start_line=i,end_line=i,excerpt=["producer","statement","consumer"][i-1])
            p=dict(id="x",node="B",kind="earlier_result",dependencies=["A"],source=s(2),
                   supporting_sources=[dict(source=s(2),role="specialization")])
            n=dict(id="B",required_checks=[],proof_steps=[dict(id="b",source=s(3),premises=["x"])])
            candidate=dict(nodes=[dict(id="A",required_checks=[],proof_steps=[dict(id="a",source=s(1),premises=[])]),n],
                           premises=[p])
            before=deepcopy(candidate)
            row,=sq.author_questions(candidate,v,targets={"B"})
            self.assertEqual(candidate,before)
            self.assertEqual(row["statement_or_construction"],[["x","A"]])
            self.assertTrue(row["no_local_goal"])
            self.assertEqual(row["check_use_site"],["x"])
            p["source"]=s(3)
            p["supporting_sources"].append(dict(source=s(1),role="earlier_result"))
            n["required_checks"].append(dict(step="b"))
            self.assertFalse(sq.author_questions(candidate,v,targets={"B"}))


class Boundary(TestCase):
    def examine(self,pages):
        with TemporaryDirectory() as t:
            v=Path(t)
            tex=r"""\begin{ex}\label{test}
Take $A=\{s,t,u\}$ and fix the following special order.
The resulting lower bound is then unique.
\end{ex}"""
            (v/"test.tex").write_text(tex)
            (v/"test.pdf").write_bytes(b"synthetic PDF")
            (v/"test.pdf.pages").mkdir()
            for i,page in enumerate(pages,1):
                (v/f"test.pdf.pages/{i:04}.txt").write_text(page)
            row=dict(id="A",tex_label="test",printed_number="3.1",proof_source=None,proof_pdf_location=None,
                source=dict(file="test.tex",start_line=1,end_line=4,excerpt=tex),
                pdf_location=dict(file="test.pdf",page=1,box=None))
            inv=dict(nodes=[row])
            bindings=check_pdf_anchors(inv,v,[dict(source="test.pdf",pages=len(pages))])["bindings"]
            return bindings["A"]["statement"],sq.incomplete_ranges(inv,bindings)

    def test_two_independent_boundaries(self):
        start="Example 3.1. Take A = {s,t,u} and fix the following special order."
        end="The resulting lower bound is then unique."
        row,issues=self.examine([start,end])
        self.assertEqual((row["start_page"],row["end_page"]),(1,2))
        self.assertFalse(issues)
        for pages in ([start,start,end],[start],[end,start],[start.replace("s,t,u","s,t,z"),end]):
            row,issues=self.examine(pages)
            self.assertEqual(row["status"],"unresolved")
            self.assertEqual(issues[0]["pointer"],1)
