"""Synthetic compiler records only. No manuscript, toolchain or model invocation."""

from copy import deepcopy
import unittest

from mathpaperverifier.components.dependency_alignment import align_dependencies, align_steps
from mathpaperverifier.components.lean import dependency_path
from mathpaperverifier.core.policy import final_correspondence_requirements


def decl(*body, types=(), annotations=(), proof=False):
    return {"body_dependencies": list(body), "type_dependencies": list(types),
            "body_type_dependencies": list(annotations), "is_proof": proof,
            "dependencies": sorted(set(body) | set(types) | set(annotations))}


class DependencyAlignment(unittest.TestCase):
    def setUp(self):
        self.mappings = {"T": {"statement": "claim", "proof": "result"},
                         "D": {"statement": "predicate", "proof": None, "status": "defined"},
                         "L": {"statement": "lemmaStatement", "proof": "lemmaProof"}}
        self.rows = {"claim": decl(annotations=["predicate"]),
                     "result": decl("helper", types=["claim"], proof=True),
                     "helper": decl("lemmaProof", proof=True),
                     "lemmaProof": decl(types=["lemmaStatement"], proof=True),
                     "lemmaStatement": decl(), "predicate": decl()}
        self.node = {"id": "T", "kind": "theorem", "proof_dependencies": ["L"],
                     "statement_dependencies": ["D"], "context_dependencies": [],
                     "proof_steps": [{"id": "a", "premises": ["p"]}]}
        self.inventory = {"nodes": [self.node], "premises": [{"id": "p", "dependencies": ["L"]}]}
        self.binding = {"mapping": {"node": "T", "step": "a", "declarations": ["result"]}, "owner": "result"}

    def compare(self, previous=None, uses=()):
        return align_dependencies(self.inventory, self.mappings, self.rows, previous, uses)["T"]

    def steps(self, *bindings):
        return align_steps(self.inventory, self.mappings, self.rows, bindings or [self.binding])

    def test_statement_and_proof_have_disjoint_witnesses(self):
        before = deepcopy((self.inventory, self.rows, self.mappings))
        result = self.compare()
        self.assertEqual(result["D"]["alignment"]["paths"], {"statement_body": ["claim", "predicate"]})
        self.assertEqual(result["L"]["alignment"]["paths"], {"proof": ["result", "helper", "lemmaProof"]})
        self.assertEqual(result["L"]["status"], "traced")
        self.assertEqual(result["D"]["status"], "type_only")  # Preserve earlier review requirements.
        self.assertEqual(before, (self.inventory, self.rows, self.mappings))
        self.assertNotIn("T", result)

    def test_role_swap_is_reviewed_even_with_old_body_path(self):
        self.node.update(statement_dependencies=["L"], proof_dependencies=["D"])
        result = self.compare()
        self.assertIn("missing_statement", result["L"]["alignment"]["issues"])
        self.assertIn("extra_proof", result["L"]["alignment"]["issues"])
        self.assertIn("missing_proof", result["D"]["alignment"]["issues"])
        self.assertEqual(result["L"]["status"], "review_required")
        required = final_correspondence_requirements(["T"], {"source_dependency_comparison": {"T": result}})
        self.assertIn(("T/L", "final_dependency_difference"), required)

    def test_missing_second_role_cannot_be_certified_by_wrapper(self):
        self.node["proof_dependencies"].append("D")
        self.rows["claim"] = decl("predicate")
        self.rows["result"] = decl("claim", "helper", proof=True)
        record = self.compare()["D"]
        self.assertEqual(record["path"], ["result", "claim", "predicate"])
        self.assertEqual(record["alignment"]["observed"], ["statement_body"])
        self.assertIn("missing_proof", record["alignment"]["issues"])

    def test_definition_type_body_and_construction_are_separate(self):
        self.node.update(kind="definition", proof_dependencies=[], statement_dependencies=["L"])
        self.mappings["T"]["proof"] = None
        self.rows["claim"] = decl("lemmaStatement", types=["predicate"])
        result = self.compare()
        self.assertEqual(result["D"]["status"], "lean_new_use")
        self.assertEqual(result["D"]["alignment"]["observed"], ["definition_type"])
        self.assertEqual(result["L"]["alignment"]["observed"], ["definition_body"])
        self.node["kind"] = "construction"
        self.mappings["T"].update(proof="result", construction="witness")
        self.rows.update(claim=decl("witness"), witness=decl("predicate"))
        self.assertEqual(self.compare()["D"]["alignment"]["paths"], {"definition_body": ["witness", "predicate"]})

    def test_annotations_and_proposition_arguments_do_not_prove_a_lemma(self):
        self.rows["result"] = decl("lemmaStatement", annotations=["lemmaProof"], proof=True)
        record = self.compare()["L"]
        self.assertEqual(record["alignment"]["observed"], ["proof_annotation", "proof_statement_only"])
        self.assertIn("missing_proof", record["alignment"]["issues"])
        self.assertEqual(record["status"], "review_required")

    def test_intermediate_paper_item_is_not_an_unmarked_helper(self):
        self.mappings["H"] = {"statement": "Hgoal", "proof": "helper"}
        result = self.compare()
        self.assertEqual(result["H"]["status"], "lean_new_use")
        self.assertEqual(result["L"]["path"], ["result", "helper", "lemmaProof"])
        self.assertIn("transitive_only", result["L"]["alignment"]["issues"])
        self.assertEqual(result["L"]["status"], "review_required")

    def test_background_has_no_proof_obligation_until_consumed(self):
        self.node.update(context_dependencies=["L"], proof_dependencies=[])
        self.rows["result"] = decl(types=["claim"], proof=True)
        self.assertEqual(self.compare()["L"]["status"], "context_only")
        use = {"id": "context", "node": "T", "role": "background"}
        self.assertEqual(self.compare(uses=[use])["external:context"]["alignment"]["issues"], [])
        self.rows["result"] = decl("lemmaProof", proof=True)
        result = self.compare()["L"]
        self.assertEqual(result["status"], "lean_new_use")
        self.assertIn("context_used", result["alignment"]["issues"])

    def test_unknown_roles_missing_rows_and_shared_targets_require_review(self):
        self.rows["helper"] = {"dependencies": ["lemmaProof"]}
        record = self.compare()["L"]
        self.assertIn("incomplete_evidence", record["alignment"]["issues"])
        self.rows["helper"] = decl("lemmaProof", proof=True)
        self.mappings["alias"] = dict(self.mappings["L"])
        self.assertIn("ambiguous_owner", self.compare()["L"]["alignment"]["issues"])
        del self.rows["lemmaProof"]
        record = self.compare()["L"]
        self.assertIn("missing_declaration", record["alignment"]["issues"])
        self.assertNotEqual(record["status"], "traced")
        del self.mappings["L"]
        self.assertEqual(self.compare()["L"]["status"], "outside_branch")

    def test_repeated_external_use_in_subgraph_does_not_inherit_another_occurrence(self):
        prior = {"T": {"L": {"status": "review_required", "path": None}}}
        self.assertEqual(self.compare(prior)["L"]["status"], "review_required")
        uses = [{"id": key, "node": owner, "step": "a", "role": "proof"} for key, owner in (("u1", "T"), ("u2", "U"))]
        self.assertEqual(self.compare(uses=uses)["external:u1"]["status"], "review_required")
        self.inventory["citation_uses"] = uses
        self.rows["result"] = decl("helper", "libraryTheorem", proof=True)
        self.rows["libraryTheorem"] = decl(proof=True)
        self.mappings["external:u1"] = {"statement": "libraryTheorem", "proof": "libraryTheorem"}
        self.assertEqual(self.compare(uses=uses)["external:u1"]["status"], "traced")
        self.mappings["external:u2"] = dict(self.mappings["external:u1"])
        for result in (self.compare(uses=uses), self.steps()["T/a"]):
            self.assertNotIn("external:u2", result)
            self.assertIn("ambiguous_owner", result["external:u1"]["alignment"]["issues"])

    def test_only_unique_declaration_can_support_reverse_step_check(self):
        self.rows["result"] = decl("lemmaProof", "predicate", proof=True)
        single = self.steps()["T/a"]
        self.assertEqual(single["L"]["status"], "traced")
        self.assertEqual(single["D"]["status"], "review_required")
        self.assertIn("extra_proof", single["D"]["alignment"]["issues"])
        self.node["proof_steps"].append({"id": "b", "premises": []})
        other = deepcopy(self.binding)
        other["mapping"]["step"] = "b"
        shared = self.steps(self.binding, other)
        self.assertIn("shared_declaration", shared["T/a"]["L"]["alignment"]["issues"])
        self.assertEqual(shared["T/a"]["L"]["status"], "review_required")
        self.assertNotIn("D", shared["T/a"])
        self.assertFalse(shared["T/b"])
        self.assertIn("extra_proof", self.compare()["D"]["alignment"]["issues"])

    def test_step_must_match_actual_owner_not_any_declared_helper(self):
        self.rows["result"] = decl(types=["helper"], proof=True)
        self.binding["mapping"]["declarations"].append("helper")
        record = self.steps()["T/a"]["L"]
        self.assertEqual(record["owner"], "result")
        self.assertEqual(record["path"], ["helper", "lemmaProof"])
        self.assertIn("missing_proof", record["alignment"]["issues"])
        self.assertEqual(record["status"], "review_required")

    def test_range_owner_in_theorem_type_only_does_not_count_as_a_proof_step(self):
        self.binding["owner"] = "helper"
        self.binding["mapping"]["declarations"] = ["helper"]
        self.assertEqual(self.steps()["T/a"]["L"]["owner_path"], ["result", "helper"])
        self.rows["result"] = decl(types=["helper"], proof=True)
        record = self.steps()["T/a"]["L"]
        self.assertIsNone(record["owner_path"])
        self.assertIn("owner_outside_proof_body", record["alignment"]["issues"])
        self.assertEqual(record["status"], "review_required")

    def test_batched_paths_preserve_transitive_witnesses_in_a_diamond(self):
        self.rows.update(result=decl("helper", "other", types=["claim"], proof=True),
                         other=decl("bridge", proof=True), bridge=decl("lemmaProof", "other", proof=True))
        result = self.compare()
        for dep in ("D", "L"):
            target = self.mappings[dep]
            names = {target["statement"], target["proof"]}
            self.assertEqual(result[dep]["path"], dependency_path(self.rows, "result", names, "body"))
            self.assertEqual(result[dep]["type_or_combined_path"], dependency_path(self.rows, "result", names))
        self.assertEqual(result["L"]["alignment"]["paths"]["proof"], ["result", "helper", "lemmaProof"])
