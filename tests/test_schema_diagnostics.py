import unittest

from mathpaperverifier.components.graph_author import submission_span
from mathpaperverifier.core.schemas import validate, SPAN, obj, arr
from mathpaperverifier.core.contracts import ContractError


class FocusedSubmissionFeedback(unittest.TestCase):
    def test_indexed_passage_keeps_offsets_and_rejects_unknowns(self):
        source = {"file": "paper.tex", "start_line": 1, "end_line": 1, "excerpt": "proof",
                  "offsets": {"start": 10, "end": 15}}
        indexed = {**source, "source_sha256": "file", "excerpt_sha256": "span",
                   "start_offset": 10, "end_offset": 15}
        with self.assertRaises(ContractError):
            validate(indexed, SPAN)
        projected = submission_span(indexed)
        self.assertEqual(projected, source)
        self.assertIn("excerpt_sha256", indexed)
        validate(projected, SPAN)
        with self.assertRaises(ContractError):
            validate(submission_span({**indexed, "unexpected": True}), SPAN)

    def test_union_error_identifies_correct_alternative_and_all_invalid_paths(self):
        update = {"anyOf": [obj({"action": {"const": "move"}, "node":{"type":"string"}}),
                            obj({"action": {"const":"link"}, "source": SPAN})]}
        contract = {"anyOf":[obj({"checks":arr({"type":"string"}), "review":{"type":"string"}}),
                             obj({"claims":arr({"type":"string"}), "edits":arr(update)})]}
        bad = {"claims":["CONFIDENTIAL"*10000],
               "edits":[{"action":"link","source":{"file":"a","start_line":0,"end_line":1}}]}
        with self.assertRaises(ContractError) as ex:
            validate(bad, contract)
        text = str(ex.exception)
        self.assertIn("edits/0/source/start_line", text)
        self.assertIn("'excerpt' is a required property", text)
        self.assertNotIn("CONFIDENTIAL", text)
        self.assertNotIn("'node'", text)
        self.assertLess(len(text), 700)
        bad["edits"][0]["source"].update(start_line=1,excerpt="Original")
        validate(bad, contract)

    def test_large_record_is_rejected_without_dumping_it(self):
        with self.assertRaises(ContractError) as ex:
            validate({"items": ["a"*10000]*150}, obj({"items":arr({"enum":["b"]})}))
        self.assertIn("items/0", str(ex.exception))
        self.assertLess(len(str(ex.exception)), 3000)
        self.assertIn("omitted", str(ex.exception))
