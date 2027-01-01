"""Synthetic cross-registry checks and bounded routing. No model invocations."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import test_step2_evidence
from fixture_support import inventory, span, PAPER
from mathpaperverifier.components.graph_sections import _intervals
from mathpaperverifier.core import disputes
from mathpaperverifier.core.contracts import ContractError, Result, load_json, write_json
from mathpaperverifier.core.graph_disputes import GraphSubjects
from mathpaperverifier.core.policy import data
from mathpaperverifier.core.source import span_binding


class GraphReturns(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        root = self.work / "paper"
        root.mkdir()
        (root / "paper.tex").write_text(PAPER)
        fixture = test_step2_evidence.StepTwoEvidenceTest()
        self.inputs = fixture.inputs(inventory())
        self.inputs["intake"].update(artifact=temp.name, result={"data": {"view": "paper"}})
        self.review = fixture.observed_review(self.inputs)["source-1"]["candidate"]
        self.census = data(self.inputs, "independent_inventory")
        self.census["nodes"][1]["id"] = "blind"
        for match in self.review["matches"]:
            if match["node"] == "T":
                match["observed"] = "blind" + match["observed"][1:]
        self.target = ["census:blind/step:s1", "coverage"]
        self.review.update(verdict="completed_with_findings",
                           checks=[dict(item=self.target[0], aspect="coverage",decision="gap")],
                           findings=[dict(id="f", kind="inventory", scope="proof_step", node="T",source=span(4))])
        self.prior = dict(job="graph_review", attempt="old", inputs={}, returns=2,
                          issues=[dict(id="issue",target=self.target,consecutive=2,basis="basis")])
        self.answer = dict(attempt="old",decisions=[dict(id="issue",decision="confirmed_finding",
                           evidence="paper.tex line 4",reason="No step recorded.",effect="Register the step.")])
        self.task = SimpleNamespace(role="graph_review", id="graph_review", options={})

    def check(self):
        disputes.validate_decisions(self.answer, self.prior, self.review, inputs=self.inputs)

    def test_observation_id_is_not_registered_id(self):
        self.check()
        for owner in ("blind", "D"):
            self.review["findings"][0]["node"] = owner
            with self.assertRaisesRegex(ContractError,"blind/step:s1"):
                self.check()

    def test_unmatched_step_needs_exact_parent_and_same_occurrence(self):
        next(r for r in self.review["matches"] if r["observed"] == "blind/step:s1")["node"] = None
        self.check()
        self.review["findings"][0]["source"] = span(3)
        with self.assertRaisesRegex(ContractError,"paper.tex"):
            self.check()

    def test_frozen_correspondence_is_required(self):
        self.review["matches"].pop()
        with self.assertRaisesRegex(ContractError,"every census observation"):
            self.check()

    def test_grouped_citation_needs_exact_use_and_unique_occurrence(self):
        pos = span_binding(span(3), self.work / "paper")
        row = dict(candidate=dict(id="ref:1",source=span(3),target="A",start_offset=pos["start_offset"],
                                  end_offset=pos["end_offset"]),node="T",resolution={"use":"A1"})
        refs = data(self.inputs, "inventory_checks")["cross_references"]
        refs.append(row)
        self.census.update(references=[dict(source=span(3),target="A")])
        subjects = GraphSubjects(self.inputs,self.review)
        for item in ("T/ref:1", "census-reference:1"):
            for use, valid in (("A1",True),("B1",False)):
                self.assertEqual(subjects.covers(item,"dependency_role",dict(node="T",source=span(3),use=use)),valid)
        refs.append({**row,"candidate":{**row["candidate"],"target":"B","id":"ref:B"},"resolution":{"use":"B1"}})
        grouped = GraphSubjects(self.inputs,self.review)
        self.assertFalse(grouped.covers("T/ref:1","dependency_role",dict(node="T",source=span(3))))
        self.assertTrue(grouped.covers("T/ref:1","dependency_role",dict(node="T",source=span(3),use="A1")))
        refs.append({**row,"candidate":{**row["candidate"],"id":"ref:2"}})
        self.assertFalse(GraphSubjects(self.inputs,self.review).covers("census-reference:1","dependency_role",
                                                                       dict(node="T",source=span(3))))

    def test_repeated_dependency_requires_unchanged_prerequisites(self):
        def basis():
            rows = [dict(target=["T","dependencies"],basis="unchanged local theorem")]
            disputes.bind_graph_returns(rows, self.inputs)
            self.assertEqual(rows[0]["basis_kind"], "graph_evidence")
            return rows[0]["basis"]
        initial = basis()
        self.assertEqual(initial, basis())
        data(self.inputs,"inventory")["nodes"][0]["label"] = "Different definition"
        self.assertNotEqual(initial, basis())

    def submit(self, result, last=None, adjudicate=False):
        folder = self.work / str(len(list(self.work.iterdir())))
        folder.mkdir()
        context = SimpleNamespace(config={}, attempt=folder.name, work=folder, inputs=self.inputs)
        if adjudicate:
            context.config["adjudication"] = {**last,"current_inputs":{}}
            write_json(folder / "dispute-request.json", context.config["adjudication"])
            write_json(folder / disputes.ANSWER, self.answer)
        result = disputes.conclude(self.task, context, result, last or {}, {})
        return result, load_json(folder / disputes.RECORD)

    def test_preflight_has_separate_hard_limit_and_preserves_history(self):
        previous = self.prior
        for i in range(1,5):
            result, previous = self.submit(Result(dict(reason="Missing",
                source_census_recheck=dict(scope_sha256=str(i))),outcome="needs_revision"),previous)
            self.assertEqual(previous["issues"],self.prior["issues"])
            self.assertEqual(previous["returns"],2)
            self.assertEqual(previous["census_preflights"],i)
            self.assertEqual(result.outcome,"blocked" if i == 4 else "needs_revision")

    def test_confirmed_registration_defect_never_freezes(self):
        result, record = self.submit(Result(self.review,session_id="synthetic"))
        self.assertEqual((result.outcome,result.rework_category),("needs_revision","inventory"))
        self.assertEqual((record["submitted"],record["action"]),("complete","revise"))
        self.assertEqual(self.review["verdict"],"completed_with_findings")

    def test_preflight_checks_new_adverse_occurrences_outside_prior_disputes(self):
        from mathpaperverifier.components.review_transport import preview_decisions
        refs = {}
        for key, item in self.inputs.items():
            root = self.work if key == "intake" else self.work / key
            write_json(root / "component-result.json", item["result"])
            refs[key] = {"artifact": str(root), "manifest_sha256": item["manifest"]["sha256"]}
        request = {"adjudication": True, "inputs": refs}
        write_json(self.work / "dispute-request.json", {**self.prior, "current_inputs": refs})
        write_json(self.work / disputes.ANSWER, self.answer)
        def preview():
            return preview_decisions(self.work, request, self.review, {"ok": True, "publication": False})

        self.assertTrue(preview()["ok"])
        self.review["checks"].append(dict(item="census:D", aspect="coverage", decision="gap"))
        self.check()  # The previous dispute alone is fully answered.
        result = preview()
        self.assertFalse(result["ok"])
        self.assertEqual(result["unbound_graph_judgments"], [
            dict(item="census:D", aspect="coverage", owner="D", file="paper.tex", lines=[2, 2])])
        self.assertEqual(len(self.review["findings"]), 1)
        self.review["findings"].append(dict(id="new", kind="inventory", node="D", source=span(2)))
        self.assertEqual(preview(), {"ok": True, "publication": False})
        refs["inventory"]["manifest_sha256"] = "another edition"
        self.assertIn("different frozen evidence", preview()["adjudication_error"])

    def test_controller_rejection_is_not_an_adjudication_candidate(self):
        why = "Missing matching findings for adverse judgments: census:blind/step:s1"
        rejected = Result({"controller_error": why, "candidate": self.review}, outcome="needs_revision",
                          retry_self=True, message=why, session_id="synthetic")
        result, record = self.submit(rejected, self.prior, True)
        self.assertEqual((result.outcome, result.retry_self, result.message), ("blocked", False, why))
        self.assertEqual(record["reason"], why)
        self.assertTrue(record["adjudication_required"])
        self.assertNotIn("decisions", record)
        self.assertEqual(result.data["candidate"], self.review)

    def test_adjudication_requires_valid_evidence_before_one_bounded_repair(self):
        result, record = self.submit(Result(self.review,session_id="synthetic"),self.prior,True)
        self.assertEqual(result.outcome,"needs_revision")
        self.assertEqual(record["decisions"],self.answer["decisions"])
        self.assertEqual(record["adjudicated_repairs"],1)
        result, _ = self.submit(Result(self.review,session_id="synthetic"),
                                {**self.prior,"adjudicated_repairs":1},True)
        self.assertEqual(result.outcome,"blocked")
        self.review["findings"][0]["source"]=span(2)
        result,record=self.submit(Result(self.review,session_id="synthetic"),self.prior,True)
        self.assertEqual(result.outcome,"blocked")
        self.assertTrue(record["adjudication_required"])


class SectionRanges(unittest.TestCase):
    def setUp(self):
        headings = [r"\begin{document}",r"\section{A}",r"\subsection{B}",r"\subsection{C}",r"\section{D}"]
        def point(i, raw):
            return dict(file="p.tex",start_line=i,end_line=i,excerpt=raw)
        sections = [dict(id=str(i),source=point(i,raw)) for i,raw in enumerate(headings,1)]
        self.evidence = SimpleNamespace(inventory=dict(sections=sections),census=dict(sections=deepcopy(sections)),
            exact_passage=lambda span:("p.tex",span["start_line"],span["end_line"]+1),
            nodes={"T":{"source":point(3,"B")}})
        self.evidence.census["sections"][1]["source"]["end_line"]=4
        self.objection = [dict(node="T",source=point(3,"B"))]

    def test_parent_includes_children_but_not_peers(self):
        self.assertEqual(_intervals(self.evidence,{"2":self.objection}),[("p.tex",2,5)])
        self.assertEqual(_intervals(self.evidence,{"3":self.objection}),[("p.tex",3,4)])

    def test_crossing_a_peer_or_inconsistent_heading_is_ambiguous(self):
        row = self.evidence.census["sections"][2]["source"]
        row["end_line"]=4
        with self.assertRaises(ContractError):
            _intervals(self.evidence,{"3":self.objection})
        row.update(end_line=3,excerpt=r"\section{B}")
        with self.assertRaises(ContractError):
            _intervals(self.evidence,{"3":self.objection})
