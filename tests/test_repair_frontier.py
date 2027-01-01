"""Regression tests for the source return loop. No external processes or workers."""
from copy import deepcopy
from pathlib import Path
from unittest import TestCase

from fixture_support import inventory, span
import test_graph_disputes
import test_step2_evidence
from mathpaperverifier.core import disputes
from mathpaperverifier.core.contracts import ContractError, Result, write_json
from mathpaperverifier.core.obligations import inference_gaps, inference_plan
from mathpaperverifier.core.policy import data, source_offsets
from mathpaperverifier.core.registry_disputes import registry_route, review_route
from mathpaperverifier.core.source_locators import normalize_findings
from mathpaperverifier.components.step_disposition import changed_steps
from mathpaperverifier.components.source_requests import inference_assignment
from mathpaperverifier.components import review_transport
from mathpaperverifier.components.graph_evidence import ReviewEvidence


class RepairFrontier(TestCase):
    def setUp(self):
        self.f = f = test_graph_disputes.GraphReturns()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.inputs = f.inputs
        self.inputs["intake"]["manifest"] = {"sha256":"paper"}
        self.inventory = data(f.inputs, "inventory")
        self.inventory["citation_uses"].append({"id":"cite","node":"T","role":"background"})
        self.node = self.inventory["nodes"][1]
        self.inventory_issue = dict(f.review["findings"][0],step="s1")
        self.citation = dict(id="B",kind="citation",scope="citation",use="cite",node="T",source=span(3))

    def test_exact_quotation_only(self):
        root = Path(self.inputs["intake"]["artifact"]) / "paper"
        offset = dict(start=24,end=14)
        bad = dict(span(4), excerpt="reflexivity", offsets=offset)
        findings = [dict(self.inventory_issue,source=bad,registry_edits=[dict(source=deepcopy(bad))])]
        changes = normalize_findings(findings,root)
        self.assertEqual(changes[0]["before"],offset)
        self.assertEqual(findings[0]["source"]["offsets"],dict(start=20,end=31))
        self.assertEqual(findings[0]["registry_edits"][0]["source"],bad)
        self.assertEqual(normalize_findings(findings,root),[])
        for excerpt in ("proof", "Every", "missing"):
            issue = dict(self.inventory_issue,source=dict(bad,excerpt=excerpt))
            self.assertEqual(normalize_findings([issue],root),[])
            self.assertEqual(issue["source"]["offsets"],offset)
        with self.assertRaises(ContractError):
            source_offsets(dict(span(1),excerpt="aa"),["aaa"])

    def test_mixed_repair_then_same_citation_plus_new_proof(self):
        earlier = dict(self.inventory_issue,scope="source",source=span(2),step=None)
        first = registry_route({},self.inputs,[earlier,self.citation])
        self.assertEqual([r["lane"] for r in first["registry_repairs"][0]["sites"]],["source","citation"])
        current = [self.inventory_issue,self.citation]
        second = registry_route(first,self.inputs,current)
        self.assertEqual(second["action"],"revise")
        self.assertEqual(len(second["registry_repairs"]),2)
        held = registry_route(second,self.inputs,[dict(self.inventory_issue,id="other",claim="reworded")])
        self.assertEqual(held["trigger"],"unresolved_site")
        self.assertEqual(len(held["local_registry_hold"]["repeated"]),1)
        missing = registry_route(first,self.inputs,[self.inventory_issue,dict(self.citation,use="other")])
        self.assertEqual(missing["trigger"],"unverified_scope")
        self.assertEqual(len(missing["registry_sites"]),1)
        self.assertNotIn("local_registry_hold",missing)

    def test_graph_preview_repairs_only_an_exact_match_without_publication(self):
        work = self.f.work
        index = review_transport.checklist({("T","dependencies")})
        write_json(work / "request.json", {"task":{"role":"graph_review"},
                   "inputs":{"intake":{"artifact":str(work)}}})
        write_json(work / "component-result.json", {"data":{"view":"paper"}})
        write_json(work / "review-index.json", index)
        write_json(work / "review-template.json", {"checks":index["rows"], "matches":[]})
        write_json(work / "census-matching.json", {"observations":{},"whole":False,"checks_by_node":{"T":[]}})
        source = dict(span(4), excerpt="reflexivity", offsets={"start":24,"end":14})
        issue = dict(self.inventory_issue,source=source,claim="Missing justification",certificate=None,
                     component=None, use=None, contribution=None)
        payload = {"verdict":"needs_revision","checklist_sha256":index["sha256"],
                   "checks":[[1,"gap","Missing justification"]],"matches":[],"findings":[issue],
                   "proof_assessments":[], "repair_decisions":[], "reason":"Synthetic evidence."}
        def preview():
            write_json(work/"candidate.json",payload)
            return review_transport.preflight_graph_candidate(work, "candidate.json")
        report = preview()
        self.assertTrue(report["ok"])
        self.assertEqual(len(report["automatic_locator_corrections"]),1)
        self.assertFalse(report["publication"])
        source["excerpt"] = "proof"
        bad = preview()
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["unbound_source_findings"][0]["id"],issue["id"])

    def test_independent_siblings_and_bounded_changed_basis(self):
        self.node["proof_steps"].append(dict(self.node["proof_steps"][0],id="s2"))
        a = self.inventory_issue
        b = dict(a,step="s2")
        first = registry_route({},self.inputs,[a])
        self.assertEqual(registry_route(first,self.inputs,[b])["action"],"revise")
        self.node["required_checks"][0]["claim"] = "A new local target"
        changed = registry_route(first,self.inputs,[a])
        self.assertEqual(changed["action"],"revise")
        self.node["required_checks"][0]["claim"] = "A third target"
        self.assertEqual(registry_route(changed,self.inputs,[a])["action"],"hold")
        self.node["proof_steps"][0]["id"]="renamed"
        self.node["required_checks"][0]["step"]="renamed"
        self.node["required_checks"][0]["claim"]="Reflexivity is available."
        self.assertEqual(registry_route(first,self.inputs,[dict(a,step="renamed")])["action"],"hold")

    def test_distinct_fourth_return_and_nonconsecutive_repeat(self):
        prior = {}
        for i in (1,2,3,4):
            f = dict(self.inventory_issue,scope="source",step=None,source=span(i))
            issues = disputes.issues("graph_review",dict(findings=[f]),evidence={"T":"base"})
            prior = {**review_route(prior,self.inputs,[f],issues),"returns":i}
            self.assertEqual(prior["action"],"revise")
        again = dict(f,source=span(1),id="new name")
        self.assertEqual(review_route(prior,self.inputs,[again],issues)["trigger"],"same_obligation")
        for j in range(3):
            prior = {**review_route(prior,self.inputs,[f],[dict(issues[0],basis=str(j))]),"returns":5+j}
        self.assertEqual(prior["trigger"],"review_checkpoint")

    def test_history_brief_and_conclusion_preserve_all_issues(self):
        self.inventory["citation_uses"] = []
        result = Result(self.f.review,session_id="independent")
        _, first = self.f.submit(result)
        second, record = self.f.submit(result,first)
        self.assertEqual(record["trigger"],"same_obligation")
        self.assertTrue(second.retry_self)
        brief = disputes.dispute_brief(record)
        self.assertNotIn("review_sites",brief)
        self.assertEqual(record["issues"],brief["issues"])
        self.assertEqual(brief["inputs"],record["inputs"])


class InferenceCoverage(TestCase):
    def test_changed_local_allocation_reopens_its_reader_and_preserves_independent_items(self):
        fixture = test_step2_evidence.StepTwoEvidenceTest()
        before = fixture.inputs(inventory())
        after = deepcopy(before)
        data(after, "inventory")["nodes"][1]["required_checks"].clear()
        for inputs in (before, after):
            data(inputs,"inventory_checks")["inference_plan"] = inference_plan(data(inputs,"inventory"))
        key = ("T","dependencies")
        self.assertNotEqual(ReviewEvidence(before).binding(key), ReviewEvidence(after).binding(key))
        carry = fixture.retained(before,after)
        self.assertNotIn(key,carry)
        self.assertIn(("D","dependencies"),carry)

    def test_pending_inferences_are_batched_with_the_assigned_reader(self):
        source = inventory()
        node = source["nodes"][1]
        for key in ("U","G","V"):
            node["proof_steps"].append(dict(node["proof_steps"][0],id=key))
        inputs = dict(inventory_checks=dict(result=dict(data=dict(inference_plan=inference_plan(source)))))
        request = {"instructions":""}
        inference_assignment(request, inputs, {("T","inventory")})
        self.assertNotIn("inference_coverage",request)
        inference_assignment(request, inputs, {("T","dependencies")})
        self.assertEqual(request["inference_coverage"],{"T":["U","G","V"]})

    def test_formula_not_proof_and_unmapped_target_cannot_pass(self):
        source = inventory()
        goal = source["nodes"][1]["required_checks"][0]
        goal["kind"] = "statement_clause"
        plan = inference_plan(source)
        self.assertFalse(plan["entries"][0]["checks"])
        self.assertIn(("T","s1"),changed_steps({"nodes":[]},source))
        graph = dict(checks=[dict(item="T",aspect="dependencies")])
        proof = dict(checks=[dict(item="T/s1",aspect="original_step")])
        actual = dict(node="T",step="s1",source_sha256="frozen",owner="Lean.T",mapping=dict(node="T",step="s1"))
        def gaps(bindings, p=proof):
            return inference_gaps(plan,source,graph,dict(proof_step_bindings=bindings),p)
        self.assertFalse(gaps([actual]))
        self.assertTrue(gaps([actual,actual]))
        self.assertTrue(gaps([actual],dict(checks=[])))
        self.assertTrue(gaps([]))
        self.assertTrue(gaps([dict(actual,mapping=dict(node="T",step="other"))]))
        goal["kind"]="proof_step"
        self.assertTrue(gaps([actual]))
        self.assertEqual(inference_plan(source)["entries"][0]["checks"],["local:reflexivity"])
