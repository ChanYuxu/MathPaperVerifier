"""Synthetic cold authorship with no registry IDs or manually written index."""
from contextlib import chdir
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fixture_support import inventory, project
from mathpaperverifier.components import author_capture, continuous
from mathpaperverifier.core.contracts import Context, ContractError, Task, digest
from mathpaperverifier.core.policy import validate_project_candidate


SOURCE_FIRST = """namespace Sample
-- mpv:node @lines:paper.tex:2-2
def admissible (n : Nat) : Prop := n = n
-- mpv:goal @lines:paper.tex:4-4
theorem reflexivity (n : Nat) : n = n := rfl
-- mpv:node @label:thm:main
theorem conclusion (n : Nat) : admissible n := by
  -- mpv:step @label:thm:main @lines:paper.tex:4-4 Apply the reflexivity lemma.
  exact reflexivity n
end Sample
"""


class SourceAnchors(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()
        with chdir(self.work):
            project("proofs")
        self.file = self.work / "project/PaperOrder/Section01.lean"
        self.file.write_text(SOURCE_FIRST)
        self.i = inventory()
        self.t = self.i["nodes"][1]
        self.t["tex_label"] = "thm:main"
        self.t["source"]["excerpt"] += r" \label{thm:main}"
        self.ctx = Context(self.work, self.work, "fixture", {}, {"inventory": {"result": {"data": self.i}}},
                           lambda: False, lambda *_: None)
        self.task = Task("proofs", "fixture", 4, role="proofs")

    def test_cold_handoff_rebinds_current_ids_without_editing_sources_or_accepting(self):
        before = digest(self.i)
        value, receipt = continuous.project_index(self.work, self.i, ["D", "T"])
        validate_project_candidate(value, self.task, self.ctx)
        self.assertFalse(receipt["unresolved"])
        self.assertEqual(digest(self.i), before)
        self.assertEqual(value["mappings"][1]["proof"], "Sample.conclusion")
        self.assertEqual(value["proof_steps"][0]["start_line"], 9)
        self.assertEqual(value["proof_steps"][0]["explanation"], "Apply the reflexivity lemma.")
        self.assertEqual(value["local_checks"][0]["proof"], "Sample.reflexivity")
        self.t["proof_steps"][0]["id"] = "current"
        self.t["required_checks"][0].update(id="current:goal", step="current")
        rebound, current = continuous.project_index(self.work, self.i, ["D", "T"])
        self.assertNotEqual(current["inventory_sha256"], receipt["inventory_sha256"])
        self.assertEqual(rebound["proof_steps"][0]["step"], "current")
        self.assertEqual(rebound["local_checks"][0]["id"], "current:goal")
        self.assertEqual(self.file.read_text(), SOURCE_FIRST)
        captured = author_capture.capture(self.work, self.i)
        self.assertTrue(captured["advisory_only"])
        self.assertFalse(captured["acceptance_inherited"])

    def test_duplicate_label_or_span_anywhere_invalidates_even_a_local_binding(self):
        other = deepcopy(self.t)
        other.update(id="elsewhere", required_checks=[], proof_steps=[])
        self.i["nodes"].append(other)
        result = author_capture.capture(self.work, self.i, targets=["T"])
        self.assertFalse(result["index"]["nodes"])
        self.assertEqual(result["unresolved"][0]["candidates"], ["T", "elsewhere"])
        other["source"] = deepcopy(self.i["nodes"][0]["source"])
        local = author_capture.capture(self.work, self.i, targets=["D"])
        self.assertFalse(local["index"]["nodes"])
        other["source"]["file"] = "other/paper.tex"
        self.assertTrue(author_capture.capture(self.work, self.i, targets=["D"])["index"]["nodes"])

    def test_stale_or_inactive_labels_are_not_guessed(self):
        for excerpt in (r"Text % \label{thm:main}", r"\label{thm:Main}", r"\label{thm:main-extra}",
                        r"\label{thm:main} \label{thm:main}"):
            with self.subTest(excerpt=excerpt):
                self.t["source"]["excerpt"] = excerpt
                result = author_capture.capture(self.work, self.i)
                self.assertNotIn("T", result["index"]["nodes"])
                self.assertFalse(result["index"]["steps"])
                self.assertIn("ambiguous_or_unbound_source", {r["reason"] for r in result["unresolved"]})

    def test_ambiguous_step_and_goal_keep_statement_but_require_manual_disambiguation(self):
        self.t["proof_steps"].append({**self.t["proof_steps"][0], "id": "also"})
        self.t["required_checks"].append({**self.t["required_checks"][0], "id": "another"})
        result = author_capture.capture(self.work, self.i)
        self.assertIn("T", result["index"]["nodes"])
        self.assertFalse(result["index"]["steps"])
        self.assertFalse(result["index"]["goals"])
        candidate, _ = continuous.project_index(self.work, self.i, ["D", "T"])
        with self.assertRaises(ContractError):
            validate_project_candidate(candidate, self.task, self.ctx)
        row = continuous._board_rows(self.i, result)[1]
        self.assertEqual({i["id"] for i in row["unbound"]}, {"s1", "also", "local:reflexivity", "another"})

    def test_same_line_requires_an_exact_offset_or_an_unambiguous_goal_kind(self):
        definition = self.i["nodes"][0]
        other = deepcopy(definition)
        other.update(id="other")
        self.i["nodes"].append(other)
        for item, start, end in ((definition, 0, 4), (other, 5, 9)):
            item["source"].update(offsets={"start": start, "end": end},
                                  excerpt=item["source"]["excerpt"][start:end])
        old = self.t["required_checks"][0]
        self.t["required_checks"].append({**old, "id": "also", "kind": "statement_clause"})
        unqualified = author_capture.capture(self.work, self.i)
        self.assertNotIn("D", unqualified["index"]["nodes"])
        self.assertFalse(unqualified["index"]["goals"])
        annotated = SOURCE_FIRST.replace("2-2", "2-2#0-4").replace("mpv:goal @lines:paper.tex:4-4",
                                                                  "mpv:goal @lines:paper.tex:4-4/proof_step")
        self.file.write_text(annotated)
        exact = author_capture.capture(self.work, self.i)
        self.assertIn("D", exact["index"]["nodes"])
        self.assertNotIn("other", exact["index"]["nodes"])
        self.assertEqual(set(exact["index"]["goals"]), {"local:reflexivity"})
        self.file.write_text(annotated.replace("#0-4", "#0-5"))
        self.assertNotIn("D", author_capture.capture(self.work, self.i)["index"]["nodes"])

    def test_no_reinterpretation_of_dependencies_or_roles_from_lean(self):
        self.t.update(statement_dependencies=[], proof_dependencies=["D"], context_dependencies=["D"])
        before = deepcopy(self.i)
        result = author_capture.capture(self.work, self.i)
        row = continuous._board_rows(self.i, result)[1]
        self.assertEqual(row["dependencies"], {"statement": [], "proof": ["D"], "context": ["D"]})
        self.assertEqual(row["unbound"], [])
        self.assertEqual(self.i, before)
        self.file.write_text(SOURCE_FIRST.replace("paper.tex:4-4 Apply", "paper.tex:3-4 Apply"))
        value, _ = continuous.project_index(self.work, self.i, ["D", "T"])
        self.assertFalse(value["proof_steps"])
        with self.assertRaisesRegex(ContractError, "inference coverage"):
            validate_project_candidate(value, self.task, self.ctx)

    def test_selector_conflicts_with_other_id_or_reserved_name_cannot_sneak_into_a_slice(self):
        for code in (SOURCE_FIRST.replace("-- mpv:node @label", "-- mpv:node D\n-- mpv:node @label"),
                     SOURCE_FIRST.replace("conclusion", author_capture.suggested_name("node", "D"))):
            self.file.write_text(code)
            result = author_capture.capture(self.work, self.i, targets=["T"])
            self.assertNotIn("T", result["index"]["nodes"])
            self.assertIn("conflicting_source_annotations", {r["reason"] for r in result["unresolved"]})
