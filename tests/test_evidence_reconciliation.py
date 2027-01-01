"""Adversarial checks for direction, per-use identity and historical attribution."""
import unittest

from fixture_support import inventory, span
from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.dispositions import assess_manuscript
from mathpaperverifier.core.obligations import citation_certificates, citation_evidence_conflicts
from mathpaperverifier.core.policy import validate_comparison_links


class Reconciliation(unittest.TestCase):
    def setUp(self):
        self.graph = inventory()
        self.use = {"id": "u", "node": "T", "role": "proof", "external": "old", "premises": ["p"],
                    "context": [], "step": "s1", "source": span(4)}
        self.graph["citation_uses"] = [self.use]
        self.evidence = {"id": "u", "external": "old", "decision": "applicable",
                         "premises": [{"id": "p", "goal": "P", "proof": "hp", "outcome": "proved"}],
                         "conclusion": {"goal": "Q", "proof": "hq", "outcome": "proved"}}
        self.claim = {"id": "C", "decision": "reduction", "comparison": "H"}
        self.row = {"id": "H", "target_claim": "C", "bridge": {"outcome": "proved"}}
        self.history = {"claims": [self.claim], "comparisons": [self.row]}

    def test_applicable_requires_every_polarity_including_conclusion(self):
        for cert in (self.evidence["premises"][0], self.evidence["conclusion"]):
            cert["outcome"] = "refuted"
            self.assertTrue(citation_certificates(self.graph, [self.evidence], {})[1][0]["nonpositive_evidence"])
            cert["outcome"] = "proved"
        self.evidence["decision"] = "not_applicable"
        self.assertTrue(citation_certificates(self.graph, [self.evidence], {})[1][0]["rejected_without_refutation"])
        self.evidence["premises"][0]["outcome"] = "refuted"
        self.assertFalse(citation_certificates(self.graph, [self.evidence], {})[1])

    def test_changed_compilation_and_source_identity_never_pass(self):
        checked, errors = citation_certificates(self.graph, [self.evidence], {})
        self.assertFalse(errors)
        def conflicts():
            return list(citation_evidence_conflicts(self.graph, [self.evidence], checked))
        self.assertFalse(conflicts())
        self.evidence["external"] = "wrong"
        self.assertTrue(conflicts())
        self.evidence["external"] = "old"
        checked[0]["outcome"] = "refuted"
        self.assertTrue(conflicts())
        candidate = {"mappings": [{"node": "D", "status": "defined"}, {"node": "T", "status": "proved"}],
                     "uses": [self.evidence]}
        review = {"proof_assessments": [{"node": "T", "original_proof": "valid", "route": "faithful"}]}
        result = assess_manuscript(self.graph, candidate, checked, review, [], proof_route="required")
        self.assertFalse(result["closed"])
        self.assertFalse(result["original_manuscript_passed"])

    def test_reduction_target_and_direction(self):
        validate_comparison_links(self.history)
        self.row["target_claim"] = "other"
        with self.assertRaises(ContractError):
            validate_comparison_links(self.history)
        self.row["target_claim"] = "C"
        self.row["bridge"]["outcome"] = "refuted"
        with self.assertRaises(ContractError):
            validate_comparison_links(self.history)
        self.row["bridge"]["outcome"] = "proved"
        self.claim["decision"] = "strict_extension"
        for row in (None, {"outcome": "refuted"}):
            self.row["separation"] = row
            with self.assertRaises(ContractError):
                validate_comparison_links(self.history)

    def test_a_type_only_prior_is_not_a_bridge_proof_edge(self):
        from mathpaperverifier.components.lean import dependency_path
        rows = {"br": {"type_dependencies": ["old"], "dependencies": ["old"], "body_dependencies": []}}
        self.assertEqual(dependency_path(rows, "br", {"old"}), ["br", "old"])
        self.assertIsNone(dependency_path(rows, "br", {"old"}, mode="body"))
