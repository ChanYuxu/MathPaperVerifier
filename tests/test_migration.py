"""Evidence-bound migration regressions; no model calls or paper claims."""
from copy import deepcopy
from pathlib import Path
import hashlib
import sys
import tempfile
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "src")]
from mathpaperverifier.core.contracts import ContractError, MergeConflict
from mathpaperverifier.core.dispositions import assess_manuscript, validate_repair_review
from mathpaperverifier.core.merge import merge_text, merge_trees
from mathpaperverifier.core.policy import source_span, validate_inventory
from mathpaperverifier.core.revision import impact
from mathpaperverifier.core.source import residual_source, tex_references, verify_references
from fixture_support import PAPER, inventory, span


class MigrationContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mpv-migration-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "paper.tex").write_text(PAPER)

    def test_ambiguous_quote_needs_offsets_and_hashes_actual_utf8_bytes(self):
        text = "α α\n"; (self.root / "x.tex").write_text(text)
        selected = {"file": "x.tex", "start_line": 1, "end_line": 1, "excerpt": "α"}
        with self.assertRaises(ContractError):
            source_span(selected, self.root)
        selected["offsets"] = {"start": 2, "end": 3}
        evidence = source_span(selected, self.root)
        self.assertEqual(evidence["source_sha256"], hashlib.sha256(text.encode()).hexdigest())
        self.assertEqual(evidence["excerpt_sha256"], hashlib.sha256("α".encode()).hexdigest())

    def test_compound_claim_cannot_omit_second_local_goal(self):
        value = inventory(); node = value["nodes"][1]
        node["clauses"].append({**node["clauses"][0], "id": "second-component"})
        with self.assertRaisesRegex(ContractError, "compound"):
            validate_inventory(value, self.root)

    def test_identified_nonvacuity_risk_requires_the_right_check(self):
        value = inventory(); node = value["nodes"][1]
        node["risks"] = [{"id": "r", "kind": "vacuity", "source": span(3), "claim": "Synthetic boundary risk", "checks": ["local:reflexivity"]}]
        with self.assertRaisesRegex(ContractError, "risk kind"):
            validate_inventory(value, self.root)

    def test_missing_source_premise_is_rejected_before_lean(self):
        value = inventory(); value["nodes"][1]["proof_steps"][0]["premises"] = ["unknown-hypothesis"]
        with self.assertRaisesRegex(ContractError, "unregistered local premise"):
            validate_inventory(value, self.root)

    def test_proof_change_preserves_statement_review_candidates(self):
        old, new = inventory(), inventory()
        new["nodes"][1]["proof_source"]["excerpt"] = "A different written argument."
        result = impact(old, new)
        self.assertEqual(result["statement"], [])
        self.assertEqual({row["node"] for row in result["proof"]}, {"T"})

    def test_same_name_definition_change_propagates_to_dependent_statement(self):
        old, new = inventory(), inventory()
        new["nodes"][0]["source"]["excerpt"] = "A changed notion of admissibility."
        result = impact(old, new)
        dependent = next(row for row in result["statement"] if row["node"] == "T")
        self.assertEqual(dependent["path"][0]["node"], "D")
        self.assertIn("T", {row["node"] for row in result["proof"]})

    def test_locator_only_move_does_not_invalidate_semantic_dimensions(self):
        old, new = inventory(), inventory()
        for node in new["nodes"]:
            node["source"]["start_line"] += 2; node["source"]["end_line"] += 2
        result = impact(old, new)
        self.assertEqual(result["statement"], [])
        self.assertEqual(result["proof"], [])
        self.assertEqual(result["locator_changes"], ["D", "T"])

    def test_unbound_convention_change_is_not_hidden_by_item_fingerprints(self):
        before = residual_source(self.root, inventory())
        (self.root / "paper.tex").write_text(PAPER.replace("\\documentclass{article}", "\\documentclass{article}\nAll sets are assumed finite."))
        self.assertNotEqual(before, residual_source(self.root, inventory()))

    def test_removed_dependency_still_selects_the_old_dependant(self):
        old, new = inventory(), inventory()
        new["nodes"] = [new["nodes"][1]]
        new["nodes"][0]["statement_dependencies"] = []; new["nodes"][0]["proof_dependencies"] = []
        result = impact(old, new)
        self.assertIn("D", result["removed"])
        self.assertIn("T", {row["node"] for row in result["statement"]})

    def test_disjoint_edits_and_parallel_appends_keep_all_lean_lines(self):
        self.assertEqual(merge_text("a\nb\nc\n", "a\nb\nC\n", "A\nb\nc\n"), "A\nb\nC\n")
        initial = "def a := 0\n"
        left, right = "theorem t : True := by\n  trivial\n", "theorem u : True := by\n  trivial\n"
        result = merge_text(initial, initial + right, initial + left)
        self.assertEqual(result.count("  trivial\n"), 2)
        self.assertIn("theorem t", result); self.assertIn("theorem u", result)

    def test_local_obligation_ids_cannot_collide_between_nodes(self):
        value=inventory();other=deepcopy(value['nodes'][1]);other.update(id='U',ordinal=3,printed_number='3')
        value['nodes'].append(other)
        with self.assertRaises(ContractError):
            validate_inventory(value,self.root)

    def test_context_dependencies_are_validated_before_graph_freezing(self):
        value=inventory();value['nodes'][0]['context_dependencies']=['T']
        with self.assertRaisesRegex(ContractError,'cycle'):
            validate_inventory(value,self.root)

    def test_unrelated_literature_finding_cannot_excuse_a_proof_route_or_certify_invalidity(self):
        graph=inventory();candidate={'mappings':[{'node':'D','status':'defined'},{'node':'T','status':'proved'}],
                                   'repairs':[{'id':'r','node':'T','kind':'alternative_proof'}]}
        finding={'id':'old-priority','node':'T','scope':'contribution','contribution':'C','source':span(3),'certificate':None}
        for original in ['valid','invalid']:
            review={'proof_assessments':[{'node':'T','original_proof':original,'route':'alternative'}],
                    'repair_decisions':[{'id':'r','resolved':True,'coverage_complete':True}]}
            result=assess_manuscript(graph,candidate,[{'id':'repair:r','outcome':'proved'}],review,[finding],proof_route='required')
            self.assertFalse(result['nodes'][1]['closed'],original)

    def test_source_gap_needs_checked_local_completion_in_addition_to_new_whole_proof(self):
        graph=inventory();candidate={'mappings':[{'node':'D','status':'defined'},{'node':'T','status':'proved'}],
                                   'repairs':[{'id':'r','node':'T','kind':'substantive_completion','step':'s1','steps':['s1']}]}
        review={'proof_assessments':[{'node':'T','original_proof':'substantive_gap','route':'substantive_completion'}],
                'repair_decisions':[{'id':'r','resolved':True,'coverage_complete':True}]}
        finding={'id':'missing-step','node':'T','scope':'source','source':span(4),'step':'s1','certificate':None}
        certificates=[{'id':'repair:r','outcome':'proved'}]
        self.assertFalse(assess_manuscript(graph,candidate,certificates,review,[finding],proof_route='required')['closed'])
        certificates.append({'id':'local:reflexivity','outcome':'proved'})
        self.assertTrue(assess_manuscript(graph,candidate,certificates,review,[finding],proof_route='required')['closed'])

    def test_conflicting_edits_never_overwrite_the_integration_head(self):
        with self.assertRaises(MergeConflict):
            merge_text("def value := 0\n", "def value := 1\n", "def value := 2\n")
        for name, value in (("base", "0"), ("branch", "1"), ("head", "2")):
            directory = self.root / name; directory.mkdir(); (directory / "A.lean").write_text(value)
        with self.assertRaises(MergeConflict):
            merge_trees(self.root / "base", self.root / "branch", self.root / "head", self.root / "candidate")
        self.assertEqual((self.root / "head/A.lean").read_text(), "2")

    def test_alternate_proof_does_not_automatically_refute_original(self):
        graph = inventory()
        candidate = {"mappings": [{"node": "D", "status": "defined"}, {"node": "T", "status": "proved"}], "repairs": []}
        review = {"proof_assessments": [{"node": "T", "original_proof": "valid", "route": "alternative"}], "repair_decisions": []}
        result = assess_manuscript(graph, candidate, [], review, [], proof_route="required")
        theorem = result["nodes"][1]
        self.assertTrue(theorem["original_written_proof_accepted"])
        self.assertFalse(theorem["original_route_formalized"])
        self.assertFalse(theorem["closed"])

    def test_verified_local_repair_preserves_original_error_and_exact_scope(self):
        graph = inventory()
        repair = {"id": "r", "node": "T", "kind": "local_repair"}
        candidate = {"mappings": [{"node": "D", "status": "defined"}, {"node": "T", "status": "proved"}], "repairs": [repair]}
        review = {"proof_assessments": [{"node": "T", "original_proof": "local_error", "route": "local_repair"}],
                  "repair_decisions": [{"id": "r", "resolved": True, "coverage_complete": True}]}
        finding = {"id": "bad-step", "node": "T", "scope": "proof_step", "step": "s1", "certificate": "local:reflexivity"}
        result = assess_manuscript(graph, candidate, [{"id": "local:reflexivity", "outcome": "refuted"}, {"id": "repair:r", "outcome": "proved"}], review, [finding], proof_route="required")
        theorem = result["nodes"][1]
        self.assertFalse(theorem["original_written_proof_accepted"])
        self.assertTrue(theorem["repairs"][0]["verified"])
        self.assertEqual(theorem["confirmed_findings"], ["bad-step"])

    def test_a_gap_description_is_not_a_lean_refutation(self):
        graph = inventory()
        candidate = {"mappings": [{"node": "D", "status": "defined"}, {"node": "T", "status": "proved"}], "repairs": []}
        review = {"proof_assessments": [{"node": "T", "original_proof": "substantive_gap", "route": "unresolved"}], "repair_decisions": []}
        finding = {"id": "gap", "node": "T", "scope": "proof_step", "step": "s1", "certificate": None}
        result = assess_manuscript(graph, candidate, [], review, [finding], proof_route="required")
        self.assertFalse(result["closed"])
        self.assertEqual(result["confirmed_findings"], [])

    def test_statement_preserving_class_cannot_smuggle_new_assumptions(self):
        repairs = [{"id": "r", "node": "T", "kind": "local_repair"}]
        review = {"proof_assessments": [{"node": "T", "original_proof": "local_error", "route": "local_repair"}],
                  "repair_decisions": [{"id": "r", "classification": "local_repair", "same_statement": True,
                                       "same_core_method": True, "no_added_assumptions": False, "coverage_complete": True, "resolved": True}]}
        with self.assertRaisesRegex(ContractError, "assumptions"):
            validate_repair_review(review, repairs, inventory()["nodes"])
