"""Written mathematics is an independent axis, even before any Lean is available."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from mathpaperverifier.components import compact_judgments, native_brief, review_transport as rt
from mathpaperverifier.core.contracts import ContractError, write_json
from mathpaperverifier.core.schemas import SCHEMAS, validate


class WrittenTransport(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        role = "written_proof_review"
        self.index = rt.checklist({("T", "original_proof"), ("T/id", "original_step")})
        self.base = SCHEMAS[role]
        self.schema = rt.schema(self.base)
        guide = compact_judgments.response_guide(self.work, role, self.base, self.index)
        self.request = {"task": {"role": role, "options": {}},
                        "written_checklist_sha256": self.index["sha256"], "review_brief": guide}
        write_json(self.work / "request.json", self.request)
        write_json(self.work / "review-index.json", self.index)
        write_json(self.work / "candidate-schema.json", self.schema)
        self.answer = {"checks": [[2, "gap", "L4, division needs a nonzero premise."],
                                  [1, "unresolved", "L3-5, division is essential."]],
                       "checklist_sha256": self.index["sha256"], "reason": "Missing premise at L4."}

    def preview(self, payload):
        write_json(self.work / "answer.json", payload)
        return rt.preflight_review_candidate(self.work, "answer.json")

    def test_first_turn_contains_exact_items_before_any_lean(self):
        prompt = native_brief.first_turn(self.work, self.request, self.schema, "Inspect the source.")
        self.assertIn('[2,"T/id","original_step"]', prompt)
        self.assertIn(self.index["sha256"], prompt)
        self.assertNotIn("proof_assessments", prompt)

    def test_index_and_verbose_are_lossless_even_for_adverse_rows(self):
        full = rt.expand(self.answer, self.index)
        validate(full, self.base)
        self.assertEqual(set(full), {"checks","reason"})
        self.assertEqual(full["checks"][0], {"item":"T/id", "aspect":"original_step",
                                             "decision":"gap", "reason":self.answer["checks"][0][2]})
        summary = self.preview(full)
        self.assertEqual(summary, self.preview(self.answer))
        self.assertEqual(summary["rows"], 2)
        self.assertFalse(summary["publication"])
        self.assertNotIn("verdict",summary)

    def test_unassigned_ids_and_missing_rows_cannot_pass(self):
        rows = self.answer["checks"]
        with self.assertRaises(rt.ChecklistError) as caught:
            self.preview({**self.answer, "checks": [rows[0],rows[0],[7,"valid","L4."]]})
        details = caught.exception.diagnostics
        self.assertFalse(details["publication"])
        self.assertEqual(details["missing_ids"], [1])
        self.assertEqual(details["unexpected_ids"], [7])
        self.assertEqual(details["repeated_ids"], [2])
        with self.assertRaises(rt.ChecklistError):
            self.preview({**self.answer, "checklist_sha256": "old"})
        full = rt.expand(self.answer, self.index)
        full["checks"][0]["aspect"] = "written_proof"
        with self.assertRaises(rt.ChecklistError) as caught:
            self.preview(full)
        self.assertEqual(caught.exception.diagnostics["missing"], [("T/id","original_step")])

    def test_changing_disk_index_and_reply_together_invalidates_request(self):
        index = rt.checklist({("A","original_step"),("B","original_proof")})
        write_json(self.work / "review-index.json", index)
        with self.assertRaisesRegex(ContractError, "checklist changed"):
            self.preview({**self.answer, "checklist_sha256": index["sha256"]})

    def test_native_adapter_binds_exact_items_with_no_model_or_publication(self):
        from unittest.mock import patch
        from fixture_support import PAPER, inventory
        import test_step2_evidence
        from mathpaperverifier.components import codex
        from mathpaperverifier.core.contracts import Context, Task, load_json
        from mathpaperverifier.project import normalized_request
        view = self.work/"view"
        view.mkdir()
        (view/"paper.tex").write_text(PAPER)
        inputs = test_step2_evidence.StepTwoEvidenceTest().inputs(inventory())
        inputs = {k:inputs[k] for k in ("intake","inventory")}
        inputs["intake"]["result"] = {"data":dict(view="view",pdfs=[],source_view=["paper.tex"],
                                                    candidates=[],cross_reference_candidates=[])}
        for name,value in inputs.items():
            value.update(artifact=str(self.work),attempt=name)
        task = Task("node/a/written_review:T","codex.exec",4,role="written_proof_review",
                    options={"target_nodes":["T"]})
        config = normalized_request(dict(title="Synthetic",entrypoint="paper.tex",
                                         source_root=str(view),fresh_manuscript=True,lean_project=str(self.work)))
        config["rework"] = []
        ctx = Context(self.work,self.work,"synthetic",config,inputs,lambda:False,lambda *_:None)
        def transport(*args, **kwargs):
            request = load_json(self.work/"request.json")
            index = load_json(self.work/"review-index.json")
            self.assertIn("preflight-review-candidate",request["review_preflight"]["command"])
            self.assertEqual(index["sha256"],request["written_checklist_sha256"])
            self.assertIn('[2,"T/s1","original_step"]', kwargs["stdin"])
            answer = {**self.answer,"checklist_sha256":index["sha256"]}
            write_json(self.work/"candidate.json",answer)
            self.assertTrue(rt.preflight_review_candidate(self.work,"candidate.json")["ok"])
            write_json(self.work/"response.json",dict(outcome="complete",payload_path="candidate.json",
                                                      reason="Synthetic transport",rework_category=None))
        with patch.object(codex,"execute",side_effect=transport), patch.object(codex,"codex_observation",
                return_value=dict(sessions=["synthetic-unit-fixture"],completed=True,usage={})):
            result=codex.CodexExec({"executable":"disabled"})._execute_single(task,ctx)
        self.assertEqual(result.data["checks"][0]["item"],"T/s1")
        self.assertEqual(result.data["checks"][0]["decision"],"gap")
        self.assertNotIn("matches",result.data)
