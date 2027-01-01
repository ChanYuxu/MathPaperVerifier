from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mathpaperverifier.components.graph_review import reference_reading
from mathpaperverifier.components.source_coverage import coverage_questions
from mathpaperverifier.core.contracts import ContractError


def passage(text, offset=0, *, file="paper.tex"):
    return dict(file=file, start_line=1, end_line=1, excerpt=text,
                offsets={"start": offset, "end": offset + len(text)})


class SourceCoverageTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for file in ("paper.tex", "section.tex"):
            (self.root / file).write_text("a→b a→b last\n", encoding="utf-8")
        self.step = dict(id="s", source=passage("a→b", 4))
        self.goal = dict(id="g", kind="proof_step", source=passage("a→b", 4), step="s")
        self.owner = dict(id="T", proof_steps=[self.step], required_checks=[self.goal])
        self.draft = dict(nodes=[self.owner])
        self.obs = dict(id="first", source=passage("a→b"), claim="A")
        self.census = dict(nodes=[dict(id="observed", proof_steps=[self.obs])])

    def compare(self):
        frozen = deepcopy((self.draft, self.census))
        result = coverage_questions(self.draft, self.census, self.root)
        self.assertEqual(frozen, (self.draft, self.census))
        self.assertTrue(result["advisory_only"])
        return result["compare"]

    def test_same_line_or_different_file_is_not_an_exact_binding(self):
        self.assertEqual(self.compare()[0]["nearby_checks"], [])
        self.obs["source"] = passage("a→b", 4, file="section.tex")
        self.assertEqual(self.compare()[0]["unpaired_steps"], [])
        self.obs["source"] = self.step["source"]
        self.assertEqual(self.compare(), [])

    def test_new_owner_and_wider_passage_stay_visible(self):
        self.obs["source"] = self.step["source"]
        self.draft["nodes"].append(dict(id="S", proof_steps=[dict(id="s2", source=passage("a→b a→b"))]))
        row = self.compare()[0]
        self.assertTrue(row["multiple_owners"])
        self.assertEqual(row["unpaired_steps"], [["S","s2"]])
        self.assertEqual(row["nearby_checks"], [["T","g"]])

    def test_risk_compares_right_kind_and_offsets_are_checked(self):
        item = self.census["nodes"][0]
        item["risks"] = [dict(id="r", claim="B", kind="boundary", source=self.step["source"])]
        risk, = [r for r in self.compare() if r["observation"] == "r"]
        self.assertEqual(risk["compare_kind"], "representative_instance")
        self.goal["kind"] = "representative_instance"
        self.assertEqual(len(self.compare()), 1)
        self.obs["source"] = passage("a→b", 2)
        with self.assertRaises(ContractError):
            self.compare()

    def test_large_independent_readers_handoff_to_another_author(self):
        from mathpaperverifier.components.graph_review import findings_only, parallel_source_return
        from mathpaperverifier.components.graph_author import guide_for
        from mathpaperverifier.components.registry_edits import edit_lineage
        config = dict(author_mode="continuous",execution_profile="prompt-paced",process_workers=7)
        rows = [(str(i),"inventory") for i in range(42)]
        self.assertTrue(findings_only(config, rows))
        self.assertFalse(findings_only(config, rows[:12]))
        self.assertFalse(findings_only(config, [(str(i),"dependency_role") for i in range(50)]))
        self.assertFalse(findings_only({**config,"author_continuation":"old"},rows))
        self.assertIn("Leave registry_edits empty",guide_for(True))
        self.assertNotIn("pass edits=",guide_for(True))
        self.assertIn("pass edits=",guide_for(False))
        finding = dict(id="f", node="T", kind="inventory",scope="proof_step",source=passage("proof"))
        self.assertTrue(parallel_source_return(config,{"source-1":rows},[finding]))
        self.assertFalse(parallel_source_return(config,{"source-1":rows},[{**finding,"scope":"source"}]))
        self.assertFalse(parallel_source_return(config,{"retained-by-item":rows},[finding]))
        # Reader instructions do not grant independence if a real offer was still submitted.
        finding["registry_edits"] = [{"operation":"register_check"}]
        self.assertEqual(edit_lineage([finding],[],[{"finding":"f"}],{"f":{"reader"}}),([],["reader"]))

    def test_reference_assignments_cannot_swallow_mixed_readings(self):
        refs = [("T/r", "dependency_role"), ("census-reference:1", "dependency_role")]
        self.assertTrue(reference_reading(refs))
        self.assertFalse(reference_reading(refs + [("T", "inventory")]))
        self.assertFalse(reference_reading([]))
