"""Exercise the policy independently of model judgments or database mutation."""
from copy import deepcopy
import unittest

from fixture_support import inventory
from mathpaperverifier.components.dependency_alignment import align_dependencies, align_steps
from mathpaperverifier.components.review_packets import dependency_focus
from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.fidelity import (dependency_receipt, fidelity_status, interface_edges, needs_review,
                                             review_slice, unresolved_coverage)
from mathpaperverifier.core.policy import review_requirements, validate_review_disposition
from test_dependency_alignment import decl


def saved(value):
    return {"result": {"data": value}}


class DependencyAcceptance(unittest.TestCase):
    def setUp(self):
        self.paper = inventory()
        self.paper["premises"] = [{"id": "p", "dependencies": ["D"]}]
        self.paper["nodes"][1]["proof_steps"][0]["premises"] = ["p"]
        self.mapping = {"D": {"node": "D", "statement": "P", "proof": None, "status": "defined"},
                        "T": {"node": "T", "statement": "S", "proof": "thm", "status": "proved"}}
        self.rows = {"P": decl(), "S": decl("P"), "thm": decl("P", types=["S"], proof=True)}
        self.bindings = [{"owner": "thm", "node": "T", "step": "s1",
                          "mapping": {"node": "T", "step": "s1", "declarations": ["thm"]}}]
        self.reviews = {}
        for role, aspect in (("graph_review", "dependencies"), ("statement_review", "direct"),
                             ("proof_review", "proof_route"), ("final_review", "final")):
            self.reviews[role] = {"checks": [self.row(nid, aspect) for nid in self.mapping]}
        self.assessment = {"nodes": [{"node": nid, "original_proof": "valid" if nid == "T" else "not_applicable",
                                      "lean_route": "faithful", "closed": True, "original_route_formalized": True,
                                      "repairs": [], "confirmed_findings": []} for nid in self.mapping]}

    def row(self, item, aspect):
        return {"item": item, "aspect": aspect, "decision": "consistent", "reason": "Test fixture."}

    def audit(self, stage):
        bindings = self.bindings if stage != 3 else []
        uses = self.paper["citation_uses"] if stage == 5 else []
        nodes = align_dependencies(self.paper, self.mapping, self.rows, external_uses=uses)
        steps = align_steps(self.paper, self.mapping, self.rows, bindings, external_uses=uses)
        mappings = list(self.mapping.values())
        return {"mappings": mappings, "proof_step_bindings": bindings, "source_dependency_comparison": nodes,
                "step_dependency_comparison": steps,
                "dependency_receipt": dependency_receipt(self.paper, nodes, steps, bindings, mappings)}

    def verdict(self):
        return fidelity_status(self.paper, {s: self.audit(s) for s in (3, 4, 5)}, self.reviews, self.assessment)

    def test_matching_and_changed_route_are_distinct_even_when_graph_equals(self):
        self.assertEqual(self.verdict()["status"], "reviewed")
        self.assessment["nodes"][1].update(lean_route="alternative", original_route_formalized=False)
        self.assertEqual(self.verdict()["status"], "different")
        self.assertEqual(self.verdict()["different_routes"], ["T"])

    def test_changed_proof_requires_both_reviews_but_preserves_interface(self):
        first = self.audit(4)
        self.rows["thm"] = decl(types=["S"], annotations=["P"], proof=True)
        new = self.audit(4)
        self.assertEqual(interface_edges(first, "T"), interface_edges(new, "T"))
        self.assertNotEqual(review_slice(first, "T", "proof_review"), review_slice(new, "T", "proof_review"))
        self.assertEqual(review_slice(first, "D", "proof_review"), review_slice(new, "D", "proof_review"))
        self.assertEqual(self.verdict()["status"], "open")
        for role in ("proof_review", "final_review"):
            for item, aspect in (("T/D", "dependency_difference"), ("T/s1/D", "step_dependency_difference")):
                self.reviews[role]["checks"].append(self.row(item, ("final_" if role == "final_review" else "") + aspect))
            self.assertEqual(self.verdict()["status"], "open" if role == "proof_review" else "explained")
        self.reviews["final_review"]["checks"][-1]["reason"] = " "
        self.assertEqual(self.verdict()["status"], "open")

    def test_statement_focus_stays_out_of_blind_and_source_reading(self):
        self.rows["S"] = decl()
        inputs = {"inventory": saved(self.paper), "interface_checks": saved(self.audit(3))}
        row = ("T/D", "statement_dependency_difference")
        assigned = review_requirements("statement_review", inputs, statement_part="direct")
        self.assertIn(row, assigned)
        self.assertNotIn(row, review_requirements("statement_review", inputs, statement_part="round_trip"))
        self.assertNotIn(row, review_requirements("statement_review", inputs, ["D"]))
        for role in ("graph_review", "written_proof_review", "backtranslation"):
            self.assertIsNone(dependency_focus(role, assigned, inputs))
        packet = dependency_focus("statement_review", assigned, inputs)
        self.assertEqual(packet["groups"][0]["edges"]["D"][0], sorted(assigned).index(row) + 1)
        self.assertEqual(len(packet["passages"]), 2)
        self.assertFalse(packet["paths"])
        self.assertEqual(self.verdict()["status"], "open")

    def test_stale_missing_and_wrong_role_are_rejected_even_with_fresh_digest(self):
        current = self.audit(5)
        for mutation, issue in (("stale", "missing_or_stale"), ("wrong", "unsupported_trace"),
                                ("outside", "outside_branch"), ("remove", "source_roles_or_evidence_missing")):
            checked = deepcopy(current)
            edge = checked["source_dependency_comparison"]["T"]["D"]
            if mutation == "stale":
                checked["mappings"][0]["statement"] = "other"
            elif mutation == "wrong":
                detail = edge["alignment"]
                detail["observed"] = ["proof"]
                detail["paths"] = {"proof": ["thm", "P"]}
            elif mutation == "outside":
                edge.update(status="outside_branch")
            else:
                checked["step_dependency_comparison"]["T/s1"].clear()
            if mutation != "stale":
                checked["dependency_receipt"] = dependency_receipt(self.paper, checked["source_dependency_comparison"],
                    checked["step_dependency_comparison"], checked["proof_step_bindings"], checked["mappings"])
            self.assertIn(issue, {r for _, r in unresolved_coverage(self.paper, checked, 5)})

    def test_missing_operative_citation_records_its_step_too(self):
        self.paper["citation_uses"] = [{"id": "u", "node": "T", "step": "s1", "role": "proof"}]
        before, final = self.audit(4), self.audit(5)
        self.assertNotIn("external:u", before["step_dependency_comparison"]["T/s1"])
        self.assertTrue(needs_review(final["step_dependency_comparison"]["T/s1"]["external:u"]))
        self.assertEqual(list(unresolved_coverage(self.paper, final, 5)), [])
        self.assertEqual(self.verdict()["status"], "open")

    def test_step_judgment_cannot_borrow_a_different_steps_finding_or_repair(self):
        self.rows["thm"] = decl(types=["S"], annotations=["P"], proof=True)
        for role in ("proof_review", "final_review"):
            for item, aspect in (("T/D", "dependency_difference"), ("T/s1/D", "step_dependency_difference")):
                self.reviews[role]["checks"].append(self.row(item, ("final_" if role == "final_review" else "") + aspect))
        final = self.reviews["final_review"]
        final["checks"][-1]["decision"] = "gap"
        target = self.assessment["nodes"][1]
        target["confirmed_findings"] = ["f"]
        final["findings"] = [dict(node="T", id="f", scope="proof_step", step="other")]
        self.assertEqual(self.verdict()["status"], "open")
        final["findings"][0]["step"] = "s1"
        self.assertNotEqual(self.verdict()["status"], "open")
        final["checks"][-1]["decision"] = "minor_completion"
        target["repairs"] = [dict(kind="routine_completion", verified=True, steps=["other"])]
        self.assertEqual(self.verdict()["status"], "open")
        target["repairs"][0]["steps"] = ["s1"]
        self.assertNotEqual(self.verdict()["status"], "open")

    def test_context_only_with_an_actual_path_is_not_silently_accepted(self):
        self.paper["nodes"][1].update(statement_dependencies=[], proof_dependencies=[], context_dependencies=["D"])
        checked = self.audit(3)
        edge = checked["source_dependency_comparison"]["T"]["D"]
        edge.update(status="context_only", path=["thm", "P"],
                    alignment=dict(expected=["context"], observed=[], paths={}, issues=[]))
        checked["dependency_receipt"] = dependency_receipt(self.paper, checked["source_dependency_comparison"],
            checked["step_dependency_comparison"], checked["proof_step_bindings"], checked["mappings"])
        self.assertIn(("T/D", "incorrect_context"), list(unresolved_coverage(self.paper, checked, 3)))

    def test_distinct_dependencies_and_citation_goals_must_not_share_review_keys(self):
        from mathpaperverifier.core.obligations import mandatory_goals
        from mathpaperverifier.core.policy import final_correspondence_requirements
        edge = {"status": "review_required"}
        for field in ("source_dependency_comparison", "step_dependency_comparison"):
            with self.assertRaisesRegex(ContractError, "Ambiguous"):
                final_correspondence_requirements(["a", "a/b"], {field: {"a": {"b/c": edge}, "a/b": {"c": edge}}})
            result = final_correspondence_requirements(["a", "a/b"], {field: {"a": {"x/c": edge}, "a/b": {"c": edge}}})
            self.assertEqual(len(result), 4)
        self.paper["citation_uses"] = [
            dict(id=uid, node="T", role="proof", step="s1", source=None, premises=[pid], context=[])
            for uid, pid in (("A", "B:premise:C"), ("A:premise:B", "C"))]
        with self.assertRaisesRegex(ContractError, "Ambiguous citation obligation"):
            mandatory_goals(self.paper)

    def test_positive_review_cannot_discard_differences(self):
        for aspect in ("dependency_difference", "statement_dependency_difference", "final_step_dependency_difference"):
            for decision, reason in (("not_applicable", "Omit."), ("alternative", "Other route."),
                                     ("minor_completion", "Assume."), ("valid", "  ")):
                value = {"verdict": "passed", "findings": [], "checks": [
                    dict(self.row("T/D", aspect), decision=decision, reason=reason)]}
                with self.assertRaises(ContractError):
                    validate_review_disposition("proof_review", value)
