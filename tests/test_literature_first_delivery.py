from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from fixture_support import inventory
from mathpaperverifier.components.citation_sources import CitationSources, assemble, exact_source_packet
from mathpaperverifier.components.literature_preflight import preview
from mathpaperverifier.components.preflight import preview_literature_candidate
from mathpaperverifier.core.contracts import ComponentInfo, Context, ContractError, Result, Task, write_json


class LiteratureFirstDelivery(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root / "work" / "author"
        self.work.mkdir(parents=True)
        self.doc = {"file": "old.txt", "locator": "p. 1", "excerpt": "Earlier result."}
        (self.work / "old.txt").write_text(self.doc["excerpt"])
        (self.root / "manuscript.txt").write_text("Current result.")
        self.registry = {"nodes": [{"id": "T"}], "contributions": [{"id": key, "kind": "result"} for key in "CD"],
                         "problems": []}
        inputs = {"inventory": {"manifest": {"sha256": "inv"}, "result": {"data": self.registry}},
                  "intake": {"artifact": str(self.root), "result": {"data": {"view": "."}}}}
        self.ctx = Context(self.root, self.work, "author", {"check_novelty": True, "rework": []},
                           inputs, lambda: False, lambda *_: None)
        prior = {"id": "P", "title": "Old result", "url": "https://example.invalid/P", "edition": "v1",
                 "publication_date": "1999", "date_source": self.doc, "statement_source": self.doc,
                 "proof_source": None, "relation": "unclear", "statement_status": "partial",
                 "proof_status": "not_available"}
        self.record = {"searches": [{"date": "2026-12-09", "query": "U", "source": "archive",
                                     "url": "https://example.invalid/search"}],
                       "claims": [{"id": key, "decision": "not_found", "comparison": None, "reason": "Related",
                                   "limits": "bounded", "adequacy": "supported", "priors": [deepcopy(prior)]}
                                  for key in "CD"], "problem_reviews": [], "comparisons": []}
        self.first, self.second = [row["priors"][0] for row in self.record["claims"]]

    def test_two_distinct_pairs_cannot_share_one_terminal_review(self):
        from mathpaperverifier.core.policy import (final_literature_requirements, paired_ids,
                                                   validate_literature_evidence, written_proof_requirements)
        for row, claim, key in zip(self.registry["contributions"], self.record["claims"], ["C/A","C"]):
            row["id"] = claim["id"] = key
        self.first["id"], self.second["id"] = "B", "A/B"
        previewed = preview(self.record, self.ctx)
        self.assertFalse(previewed["ok"] or previewed["ready_for_review"])
        self.assertIn("C/A/B", str(previewed["errors"]))
        with self.assertRaisesRegex(ContractError, "Ambiguous"):
            final_literature_requirements(self.record)
        with self.assertRaisesRegex(ContractError, "Ambiguous"):
            validate_literature_evidence(self.record, self.ctx)
        nodes = [{"id":row["id"], "kind":"lemma", "scope_role":"target", "proof_steps":row["priors"],
                  "parts":row["priors"]} for row in self.record["claims"]]
        with self.assertRaisesRegex(ContractError, "Ambiguous"):
            written_proof_requirements(nodes)
        with self.assertRaisesRegex(ContractError, "Ambiguous"):
            list(paired_ids(nodes, "parts"))
        self.second["id"] = "D/B"
        self.assertEqual(len(final_literature_requirements(self.record)),6)
        self.record["comparisons"] = [{"id":"C/D/B"}]
        with self.assertRaisesRegex(ContractError, "Ambiguous"):
            final_literature_requirements(self.record)

    def test_early_holds_are_not_verdicts_or_shared_clearances(self):
        self.second.update(url="https://example.invalid/alias", statement_source={**self.doc, "file": "copy.txt"})
        (self.work / "copy.txt").write_text(self.doc["excerpt"])
        self.second["impact"] = {"priority": "unaffected", "correctness": "unaffected",
                                 "limitation": "No proof", "reason": "Different object"}
        result = preview(self.record, self.ctx)
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["ready_for_review"])
        self.assertEqual([row["item"] for row in result["acceptance_blockers"]], ["C/P"])
        self.assertEqual(result["shared_evidence"], [["C/P", "D/P"]])
        self.assertEqual(result["related_items_to_check"], ["D/P"])
        # A shared date source alone never couples the two claims.
        (self.work / "copy.txt").write_text("Other result.")
        self.second["statement_source"]["excerpt"] = "Other result."
        self.first["impact"] = self.second["impact"]
        result = preview(self.record, self.ctx)
        self.assertEqual(result["shared_evidence"], [])
        self.assertTrue(result["ready_for_review"])
        self.assertTrue(result["independent_review_required"])
        self.assertFalse(result["publication"])
        self.first.update(relation="same_result", statement_status="matched")
        self.assertFalse(preview(self.record, self.ctx)["ready_for_review"])

    def test_file_date_scope_subproblem_and_claim_errors_arrive_together(self):
        self.record["searches"][0].update(date="2026-02-30", claims=["C", "unknown"])
        self.first.update(publication_date="1999-02-30", statement_source={**self.doc, "file": "missing"})
        self.registry["problems"] = [{"id": "Q", "parts": [{"id": "a"}, {"id": "b"}]}]
        self.record["problem_reviews"] = [{"id": "Q", "source": self.doc, "version": "1",
            "parts": [{"id": "a", "decision": "covered", "reason": "T", "nodes": []}]}]
        self.record["claims"][1].update(decision="strict_extension")
        original = deepcopy(self.record)
        result = preview(self.record, self.ctx)
        self.assertFalse(result["ok"])
        self.assertEqual(original, self.record)
        paths = {tuple(row["path"]) for row in result["errors"]}
        self.assertTrue({("searches", 0, "date"), ("searches", 0, "claims"), ("searches",),
                         ("claims", 0, "priors", 0, "statement_source", "file"),
                         ("claims", 0, "priors", 0, "publication_date"), ("claims", 1, "comparison"),
                         ("problem_reviews", 0, "parts"), ("problem_reviews", 0, "parts", 0, "nodes")} <= paths, result)

    def test_isolated_kit_and_frozen_source_checked_without_lean(self):
        (self.work / "kit").mkdir()
        self.record["comparisons"] = [{"id": "bridge", "project": "kit", "prior_modules": ["History.P"],
            "comparison_modules": ["History.P"], "background_modules": [], "target_claim": "C",
            "target_source": {"file": "manuscript.txt", "start_line": 1, "end_line": 1, "excerpt": "Wrong."},
            "prior_source": self.doc, "proof_source": self.doc, "publication_source": self.doc,
            "publication_date": "1999", "prior_declaration": "History.P.a", "allowed_background": [],
            "bridge": {"id": "a", "goal": "g", "proof": "p", "outcome": "proved"}, "separation": None}]
        with patch("mathpaperverifier.components.history.run_audit") as audit:
            result = preview(self.record, self.ctx)
            audit.assert_not_called()
        self.assertEqual({tuple(r["path"]) for r in result["errors"]},
                         {("comparisons", 0, "project"), ("comparisons", 0, "target_source")}, result)

    def test_preflight_retains_attempt_and_edition_guards(self):
        write_json(self.root / "request.json", self.ctx.config)
        write_json(self.work / "controller-context.json",
                   {"task": {"id": "literature", "role": "literature"},
                    "inputs": {"inventory": {"attempt": "snap", "manifest_sha256": "inv"}}})
        del self.first["publication_date"]
        self.record["claims"][0]["priors"].append({**self.second, "id": "other",
            "statement_source": {**self.doc, "file": "other-missing"}})
        self.second["statement_source"] = {**self.doc, "file": "not-archived"}
        write_json(self.work / "candidate.json", self.record)
        def inspect():
            return preview_literature_candidate(self.root, "author", "candidate.json")
        with patch("mathpaperverifier.core.store.Store") as store:
            store.return_value.checkpoint.return_value = self.ctx.inputs
            self.assertEqual(len(inspect()["errors"]), 3)
            self.ctx.inputs["inventory"]["manifest"]["sha256"] = "changed"
            with self.assertRaisesRegex(ContractError, "registry changed"):
                inspect()
            store.return_value.attempt_current.return_value = False
            with self.assertRaisesRegex(ContractError, "no longer active"):
                inspect()

    def test_bad_document_cannot_drop_good_uses_or_close_a_partial_assignment(self):
        self.registry.update(inventory())
        self.registry["citation_uses"] = [{"id": key, "external": "book", "role": "background"} for key in "ABC"]
        good = {"id": "A", "external": "book", "decision": "background", "source_status": "verified",
                "source_file": "citation-sources/A.md", "source_locator": "p. 1", "premises": [], "conclusion": None,
                "result_declaration": None, "conditional_parameters": [], "reason": "Background."}
        doc = self.work / good["source_file"]
        doc.parent.mkdir()
        doc.write_text("Bound text.")
        agent = Mock(info=ComponentInfo("fixture", "1", ("agent",), synthetic=True))
        rows = [good, {**good, "id": "B", "source_file": "citation-sources/missing"},
                {**good, "id": "C", "source_locator": " "}]
        agent.execute.return_value = Result({"uses": rows}, session_id="document-author")
        collector = CitationSources(Mock(**{"get.return_value": agent}))
        task = Task("citation_sources", "citations.sources", 3, options={"agent": "fixture"})
        result = collector.execute(task, self.ctx)
        self.assertTrue(result.data["ready"], result.data)
        self.assertEqual(result.data["uses"], [good])
        self.assertEqual(set(result.data["document_errors"]), {"B", "C"})
        self.assertEqual(result.data["unverified_uses"], ["B", "C"])
        self.ctx.inputs["citation_sources"] = {"artifact": str(self.work),
            "result": {"session_id": result.session_id, "data": result.data}}
        self.assertIsNone(assemble(Task("citations", "fixture", 4), self.ctx))
        doc.write_text("Tampered.")
        with self.assertRaises(ContractError):
            exact_source_packet(self.ctx)
        rows.append(good)
        self.assertFalse(collector.execute(task, self.ctx).data["ready"])
