"""Continuous authors can write just Lean and exact source markers."""
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fixture_support import inventory, project
from mathpaperverifier.components import author_capture, author_index
from mathpaperverifier.core.contracts import Context, ContractError, Task, digest
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.core.policy import validate_project_candidate

EXAMPLE = """namespace Sample
-- mpv:node D
def admissible (n : Nat) : Prop := n = n
-- mpv:goal local:reflexivity
theorem reflexivity (n : Nat) : n = n := rfl
-- mpv:node T
theorem conclusion (n : Nat) : admissible n := by
  -- mpv:step T s1 Apply the reflexivity lemma.
  exact reflexivity n
end Sample
"""


class Capture(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.inventory = inventory()
        with chdir(self.work):
            project("proofs")
        self.file = self.work / "project/PaperOrder/Section01.lean"
        self.context = Context(self.work, self.work, "fixture", {}, {"inventory": {"result": {"data": self.inventory}}},
                               lambda: False, lambda *_: None)

    def snapshot(self, text=EXAMPLE, *, targets=None):
        self.file.write_text(text)
        result = author_capture.capture(self.work, self.inventory, targets=targets)
        self.assertFalse(result["acceptance_inherited"])
        self.assertTrue(result["advisory_only"])
        self.assertEqual(result["project_sha256"], digest(tree_manifest(self.work / "project")))
        candidate, _ = author_index.expand(result["index"], self.work, self.inventory, targets)
        return result, candidate

    def test_opt_in_markers_bind_exact_explanation_and_range_without_deciding_truth(self):
        result, c = self.snapshot()
        self.assertEqual(result["unresolved"], [])
        self.assertEqual(result["index"]["nodes"], {"D": "Sample.admissible", "T": {"proved": "Sample.conclusion"}})
        self.assertEqual(c["local_checks"], [{"id": "local:reflexivity", "goal": "Sample.reflexivity",
                                              "proof": "Sample.reflexivity", "outcome": "proved"}])
        self.assertEqual(c["proof_steps"], [{"node": "T", "step": "s1", "file": "PaperOrder/Section01.lean",
                                             "start_line": 9, "end_line": 9, "declarations": ["Sample.conclusion"],
                                             "explanation": "Apply the reflexivity lemma."}])
        validate_project_candidate(c, Task("proofs", "fixture", 4, role="proofs"), self.context)
        again, _ = self.snapshot()
        self.assertEqual(again, result)
        moved, after = self.snapshot("\n" + EXAMPLE)
        self.assertNotEqual(moved["project_sha256"], result["project_sha256"])
        self.assertEqual(after["proof_steps"][0]["start_line"], 10)
        absent, partial = self.snapshot(EXAMPLE.replace("mpv:step", "ignored"))
        self.assertTrue(absent["unresolved"])
        with self.assertRaisesRegex(ContractError, "inference coverage"):
            validate_project_candidate(partial, Task("proofs", "fixture", 4, role="proofs"), self.context)

    def test_separate_targets_and_certificates_and_stacked_whole_proof(self):
        text = """-- mpv:node D
def admissible (n : Nat) : Prop := n = n
-- mpv:goal local:reflexivity
def stepGoal : Prop := ∀ n : Nat, n = n
-- mpv:node T
def paperStatement : Prop := ∀ n : Nat, admissible n
-- mpv:certificate local:reflexivity
theorem stepCertificate : stepGoal := by intro n; rfl
-- mpv:proof T
-- mpv:step T s1 Apply reflexivity.
theorem paperProof : paperStatement := by
  exact stepCertificate
"""
        result, c = self.snapshot(text)
        self.assertEqual(result["unresolved"], [])
        self.assertEqual(result["index"]["nodes"]["T"], {"statement": "paperStatement", "proof": "paperProof"})
        self.assertEqual(c["local_checks"][0]["proof"], "stepCertificate")
        self.assertEqual([c["proof_steps"][0][key] for key in ("start_line", "end_line")], [11, 12])
        for_definition, _ = self.snapshot(text, targets=["D"])
        self.assertEqual(for_definition["index"], {**author_index.starter(), "nodes": {"D": "admissible"}})
        self.assertFalse(for_definition["unresolved"])
        with self.assertRaisesRegex(ContractError, "Unassigned target"):
            self.snapshot(text, targets=["missing"])
        partial, c = self.snapshot(text.split("-- mpv:certificate")[0])
        self.assertEqual(c["mappings"][1]["status"], "pending")
        self.assertFalse(c["local_checks"])
        self.assertFalse(c["proof_steps"])
        self.assertTrue(partial["unresolved"])

    def test_author_selected_distinct_proof_beats_automatic_self_binding(self):
        text = EXAMPLE.replace("-- mpv:node T", "-- mpv:node T\ntheorem source (n : Nat) : admissible n := rfl\n-- mpv:proof T")
        result, c = self.snapshot(text)
        self.assertEqual(result["unresolved"], [])
        self.assertEqual(c["mappings"][1]["statement"], "Sample.source")
        self.assertEqual(c["mappings"][1]["proof"], "Sample.conclusion")
        mismatch, c = self.snapshot(text.replace("-- mpv:proof T", "-- mpv:proof T\n-- mpv:proof T"))
        self.assertIn("ambiguous_marker", {r["reason"] for r in mismatch["unresolved"]})
        self.assertEqual(c["mappings"][1]["status"], "pending")

    def test_original_premises_cannot_be_overridden(self):
        step = self.inventory["nodes"][1]["proof_steps"][0]
        step["premises"] = ["h", "p"]
        self.inventory["premises"] = [{"id": "h", "kind": "hypothesis"}, {"id": "p", "kind": "earlier_result"}]
        partial, c = self.snapshot()
        self.assertEqual([r["mode"] for r in c["local_contexts"][0]["premises"]], ["original_hypothesis", "open"])
        self.assertFalse(partial["index"]["premises"])
        result, c = self.snapshot(EXAMPLE + "-- mpv:premise p\n-- mpv:premise h\ntheorem prior : True := trivial\n")
        self.assertEqual([r["mode"] for r in c["local_contexts"][0]["premises"]], ["original_hypothesis", "established"])
        self.assertEqual(result["index"]["premises"], [{"premise": "p", "proposition": "prior", "proof": "prior",
                                                        "goals": ["local:reflexivity"]}])
        self.assertIn("no_assignable_uses", {r["reason"] for r in result["unresolved"]})

    def test_construction_needs_its_own_witness(self):
        self.inventory["nodes"][1]["kind"] = "construction"
        result, _ = self.snapshot()
        self.assertIn("missing_construction", {r["reason"] for r in result["unresolved"]})
        marked, c = self.snapshot(EXAMPLE + "-- mpv:witness T\ndef theWitness : Nat := 0\n")
        self.assertFalse(marked["unresolved"])
        self.assertEqual(c["mappings"][1]["construction"], "theWitness")

    def test_refine_placeholders_are_solved_by_later_tactics_and_claim_may_have_witness(self):
        text = EXAMPLE.replace("  exact reflexivity n", "  refine ?_\n  exact reflexivity n")
        _, c = self.snapshot(text + "-- mpv:witness T\ndef object : Nat := 0")
        self.assertEqual(c["mappings"][1]["construction"], "object")
        self.assertEqual(c["mappings"][1]["proof"], "Sample.conclusion")

    def test_data_definition_alone_does_not_prove_a_claim_or_local_target(self):
        text = "-- mpv:node T\n-- mpv:goal local:reflexivity\ndef value : Nat := 2"
        result, c = self.snapshot(text, targets=["T"])
        self.assertEqual(c["mappings"][0]["status"], "pending")
        self.assertFalse(c["local_checks"])
        self.assertEqual(sum(x["reason"] == "missing_proof" for x in result["unresolved"]), 2)

    def test_exact_suggested_names_respect_collisions_and_editions(self):
        unmarked, _ = self.snapshot("def arbitrary : Nat := 0\n")
        self.assertFalse(unmarked["index"]["nodes"])
        name = unmarked["suggested"]["nodes"]["D"]
        text = f"namespace Other\ndef {name} (n : Nat) := n = n\nend Other\n"
        result, _ = self.snapshot(text, targets=["D"])
        self.assertEqual(result["index"]["nodes"], {"D": "Other." + name})
        self.assertEqual(result["suggested"]["nodes"]["D"], author_capture.suggested_name("node", "D"))
        self.assertNotEqual(author_capture.suggested_name("node", "D"), author_capture.suggested_name("goal", "D"))
        self.inventory["nodes"][0]["source"]["excerpt"] += " change"
        changed, _ = self.snapshot(text, targets=["D"])
        self.assertNotEqual(result["inventory_sha256"], changed["inventory_sha256"])
        conflict, _ = self.snapshot(text + f"def {name} := 0\n", targets=["D"])
        self.assertFalse(conflict["index"]["nodes"])
        self.file.with_name("Additional.lean").write_text("namespace Other\ndef " + name + " := 0\nend Other\n")
        duplicate, _ = self.snapshot(text, targets=["D"])
        self.assertFalse(duplicate["index"]["nodes"])

    def test_invalid_or_ambiguous_annotations_never_supply_proofs(self):
        for text in (
            "-- mpv:node T\n-- mpv:node T\ntheorem t : True := trivial",
            "-- mpv:node T\ntheorem t : True := by sorry",
            "-- mpv:node T\ntheorem t : True := by admit",
            "-- mpv:node T\ntheorem t : True := by",
            "-- mpv:node T\ntheorem t : True := by exact ?_",
            "-- mpv:node T\nprivate theorem t : True := trivial",
            "-- mpv:node T\n\ntheorem t : True := trivial",
            "-- mpv:node T\n#check Nat\ntheorem t : True := trivial",
            "-- mpv:node T\naxiom missing : True",
            "-- mpv:node D\ntheorem t : True := trivial",
            "-- mpv:node unknown\ntheorem t : True := trivial",
            "-- mpv:node T\ntheorem t : True := trivial\n/- unterminated",
        ):
            with self.subTest(text=text):
                result, c = self.snapshot(text)
                self.assertFalse(result["index"]["nodes"])
                self.assertFalse(c["proof_steps"])
                self.assertTrue(result["unresolved"])

    def test_no_marker_in_quoted_identifier_string_or_nested_comment(self):
        name = author_capture.suggested_name("node", "T")
        fake = f"\n-- mpv:node T\ntheorem {name} : True := trivial\n"
        for left, right in (("/- /-", "-/ -/"), ('def a := "', '"'), ('def b := r#"foo "', '"#"'),
                            ("def «", "» := 3"), ("-- example ", "")):
            with self.subTest(left=left):
                if left.startswith("--"):
                    text = left + "-- mpv:node T\ntheorem t : True := trivial"
                else:
                    text = left + fake + right + "\ntheorem t : True := trivial"
                result, _ = self.snapshot(text)
                self.assertFalse(result["index"]["nodes"])

    def test_reject_changes_and_external_paths(self):
        self.file.write_text(EXAMPLE)
        with patch.object(author_capture, "tree_manifest", side_effect=[{}, {"new.lean": {}}]):
            with self.assertRaisesRegex(ContractError, "changed"):
                author_capture.capture(self.work, self.inventory)
        redirected = self.work / "redirect"
        redirected.mkdir()
        (redirected / "project").symlink_to(self.work / "project")
        with self.assertRaisesRegex(ContractError, "real project root"):
            author_capture.capture(redirected, self.inventory)
        self.file.with_name("Escape.lean").symlink_to(self.file)
        with self.assertRaisesRegex(ContractError, "symlink"):
            author_capture.capture(self.work, self.inventory)
