import copy
import tempfile
import unittest
from pathlib import Path

from mathpaperverifier.components.step_disposition import changed_steps, inspect, DRAFT, TEMPLATE
from mathpaperverifier.core.contracts import load_json, write_json


class ChangedInferenceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.old = {"nodes": [{"id": "n", "proof_steps": [], "required_checks": [
            {"id": "p", "kind": "proof", "step": "old"},
            {"id": "s", "kind": "statement_clause", "step": None}]}],
            "premises": [{"id":"premise","claim":"A"}]}
        self.new = copy.deepcopy(self.old)
        self.owner = self.new["nodes"][0]
        self.owner["proof_steps"].append({"id":"specialize", "premises":["premise"],
            "source":{"file":"a.tex","start_line":5,"end_line":6},"claim":"B"})

    def template(self):
        self.assertFalse(inspect(self.work, self.old, self.new)["ok"])
        return load_json(self.work / TEMPLATE)[0]

    def test_only_changed_or_uncovered(self):
        self.assertFalse(changed_steps(self.new, copy.deepcopy(self.new)))
        self.assertTrue(changed_steps(self.old, self.new))
        covered = copy.deepcopy(self.new)
        covered["nodes"][0]["required_checks"][0]["step"] = "specialize"
        self.assertFalse(inspect(self.work, self.new, covered))
        self.assertTrue(changed_steps(covered, self.new))
        amended = copy.deepcopy(self.new)
        amended["premises"][0]["claim"] = "stronger A"
        self.assertTrue(changed_steps(self.new, amended))

    def test_checked_note_is_no_exemption(self):
        row = self.template()
        for kind, ids in (("shared",["p"]), ("connective",[])):
            answer = dict(row, kind=kind, checks=ids, reason="The substitution at a.tex:5 is the first line of the next check.")
            write_json(self.work / DRAFT, [answer])
            self.assertEqual(inspect(self.work, self.old, self.new, publish=True), {"step_exceptions_checked":1})
            receipt = load_json(self.work / "controller-step-dispositions.json")
            self.assertFalse(receipt["approval"])
            self.assertEqual(receipt["answers"],[answer])
            self.assertTrue(changed_steps(self.old, self.new))

    def test_foreign_duplicate_stale_and_blank(self):
        answer = dict(self.template(), kind="shared", checks=["p"], reason="Expansion in p at lines 5 and 6.")
        for rows in ([answer,answer], [], [dict(answer,checks=["s"])], [dict(answer,checks=["other"])],
                     [dict(answer,reason=" ")], [dict(answer,checks=["p","p"])], [dict(answer,kind="connective")]):
            write_json(self.work / DRAFT, rows)
            self.assertFalse(inspect(self.work, self.old, self.new)["ok"])
        write_json(self.work / DRAFT, [answer])
        self.owner["required_checks"][0]["claim"] = "Altered"
        self.assertFalse(inspect(self.work, self.old, self.new)["ok"])
        self.assertEqual(load_json(self.work / DRAFT),[answer])
        self.assertFalse((self.work / "controller-step-dispositions.json").exists())
