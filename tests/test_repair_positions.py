"""Strict repair evidence and read-only reproduction of a stopped proof check."""
from contextlib import chdir
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fixture_support import PAPER, inventory, project, span
from mathpaperverifier.components.lean import LeanAudit
from mathpaperverifier.components.preflight import author_candidate_schema, preview_lean_candidate, resolve_author_repairs
from mathpaperverifier.core.contracts import Context, ContractError, RevisionRequired, Task, digest, load_json, write_json
from mathpaperverifier.core.dispositions import check_repair_dependencies, repair_certificates
from mathpaperverifier.core.files import file_binding, tree_manifest
from mathpaperverifier.core.repair_positions import compiled_errors, declaration_span, derive_span
from mathpaperverifier.core.schemas import SCHEMAS, validate


class RepairPositions(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.work = self.root / "work" / "draft"
        self.work.mkdir(parents=True)
        self.source = self.root / "view"
        self.source.mkdir()
        (self.source / "paper.tex").write_text(PAPER)
        with chdir(self.work):
            self.candidate = project("proofs")
        self.project = self.work / "project"
        step = self.candidate["proof_steps"][0]
        self.file = self.project / step["file"]
        start, end = step["start_line"], step["end_line"]
        lines = self.file.read_text().splitlines()
        self.decl = {"source_file": step["file"], "source_range": [start, 0, end, len(lines[end - 1])],
                     "lean_name": "paperProof", "is_proof": True}
        self.repair = dict(id="r", node="T", kind="routine_completion", step="s1", steps=["s1"],
                           original_goal="paperStatement", revised_goal="paperStatement", revised_proof="paperProof",
                           reason="Synthetic record", original_source=span(4), revised_source=declaration_span(self.project, self.decl),
                           original_certificate=None, added_lemmas=[], affected_nodes=["T"], allowed_dependencies=[],
                           translation_before=None)
        self.candidate["repairs"] = [self.repair]
        checked = self.root / "checked"
        checked.mkdir()
        write_json(checked / "catalogue.json", {"complete": True, "schema_version": "pmr-lean-declarations/1",
                                                "declarations": [self.decl]})
        self.snapshot = {"ok": True, "catalogue_file": "catalogue.json", "source_manifest": tree_manifest(self.project),
                         "mappings": [{**self.candidate["mappings"][1], "proof_file": step["file"],
                                       "proof_start_line": start, "proof_end_line": end}]}
        self.inputs = {"inventory": {"result": {"data": inventory()}},
                       "intake": {"artifact": str(self.root), "result": {"data": {"view": "view"}}},
                       "interface_checks": {"artifact": str(checked), "result": {"data": self.snapshot},
                                            "manifest": {"files": tree_manifest(checked)}}}
        for record in self.inputs.values():
            record.setdefault("manifest", {})["sha256"] = digest(record["result"])

    def test_only_explicit_transport_null_resolves_from_unique_checked_proof(self):
        expected = self.repair["revised_source"]
        self.repair["revised_source"] = None
        validate(self.candidate, author_candidate_schema(SCHEMAS["proofs"]))
        with self.assertRaises(ContractError):
            validate(self.candidate, SCHEMAS["proofs"])
        with self.assertRaises(RevisionRequired):
            repair_certificates(self.candidate, inventory(), self.source, self.project)
        value = resolve_author_repairs(self.candidate, self.inputs, self.work, "proof")
        self.assertEqual(value["repairs"][0]["revised_source"], expected)
        self.assertIsNone(self.repair["revised_source"])
        validate(value, SCHEMAS["proofs"])
        receipt = load_json(self.work / "repair-position-bindings.json")
        self.assertEqual(receipt["generated"][0]["declaration"]["source_sha256"], file_binding(self.file)["sha256"])
        self.assertIsNone(receipt["mathematical_verdict"])
        checks = repair_certificates(value, inventory(), self.source, self.project)
        self.assertEqual([c["id"] for c in checks], ["repair:r", "repair-original:r"])
        self.assertFalse(compiled_errors(value, self.project, {"paperProof": self.decl}))

    def test_null_selectors_are_transport_only_and_explicit_wrong_values_remain_rejected(self):
        expected = dict(self.repair)
        self.repair.update(original_goal=None, original_source=None, revised_source=None)
        validate(self.candidate, author_candidate_schema(SCHEMAS["proofs"]))
        value = resolve_author_repairs(self.candidate, self.inputs, self.work, "proof")
        self.assertEqual(value["repairs"][0], expected)
        validate(value, SCHEMAS["proofs"])
        self.assertEqual(len(load_json(self.work / "repair-field-bindings.json")["generated"]), 2)
        for field, wrong in [("original_goal", "wrong"), ("step", "missing"), ("original_source", {})]:
            self.repair[field] = wrong
            with self.assertRaises(RevisionRequired):
                resolve_author_repairs(self.candidate, self.inputs, self.work, "proof", preview=True)
            self.repair[field] = expected[field] if field == "step" else None

    def test_stale_ambiguous_and_unavailable_locations_require_an_explicit_span(self):
        self.repair["revised_source"] = None
        def rejected(inputs):
            with self.assertRaises(RevisionRequired) as error:
                resolve_author_repairs(self.candidate, inputs, self.work, "proof", preview=True)
            self.assertEqual(error.exception.details["findings"], [{"node": "T"}])
            self.assertEqual(error.exception.details["repair_position_errors"][0]["field"], "revised_source")
        rejected({k: v for k, v in self.inputs.items() if k != "interface_checks"})
        for change in ({"ok": False}, {"mappings": self.snapshot["mappings"] * 2},
                       {"mappings": [{**self.snapshot["mappings"][0], "proof_start_line": 1}]},
                       {"mappings": [{**self.snapshot["mappings"][0], "statement": "other"}]}):
            with patch.dict(self.snapshot, change):
                rejected(self.inputs)
        self.file.write_text(self.file.read_text() + "-- changed\n")
        rejected(self.inputs)
        self.snapshot["source_manifest"] = tree_manifest(self.project)
        (self.root / "checked/catalogue.json").write_text("{}")
        rejected(self.inputs)
        self.assertFalse((self.work / "repair-position-bindings.json").exists())

    def test_conflicting_manual_span_is_never_replaced_or_reinterpreted(self):
        good = self.repair["revised_source"]
        (self.project / "paper.tex").write_text(PAPER)
        for override in ({"file": "paper.tex"}, {"file": "missing.lean"}, {"file": "../Other.lean"},
                         {"file": "/tmp/Other.lean"}, {"file": ".lake/packages/Other.lean"},
                         {"excerpt": "invented passage"}, {"end_line": 9000}, {"offsets": {"start": 0, "end": 1}}):
            self.repair["revised_source"] = {**good, **override}
            original = deepcopy(self.candidate)
            for category in ("statement", "proof", "citation"):
                with self.assertRaises(RevisionRequired) as called:
                    resolve_author_repairs(self.candidate, self.inputs, self.work, category)
                self.assertEqual(called.exception.category, category)
                self.assertEqual(called.exception.details["repair_position_errors"][0]["field"], "revised_source")
                self.assertEqual(original, self.candidate)
            with self.assertRaises(RevisionRequired):
                repair_certificates(self.candidate, inventory(), self.source, self.project)
        self.repair["revised_source"] = good
        self.repair["original_source"] = span(3)
        with self.assertRaises(RevisionRequired) as called:
            repair_certificates(self.candidate, inventory(), self.source, self.project)
        self.assertEqual(called.exception.details["repair_position_errors"][0]["field"], "original_source")
        self.repair["original_source"] = span(4)
        with self.assertRaises(RevisionRequired):
            repair_certificates(self.candidate, inventory(), self.root / "missing-view", self.project)

    def test_a_real_fragment_outside_actual_compiled_proof_fails_even_on_same_line(self):
        file = self.project / "More.lean"
        file.write_text("π theorem x : True := trivial -- comment\nnext\n")
        end = file.read_text().index(" --")
        row = {"source_file": "More.lean", "source_range": [1, 2, 1, end]}
        span = declaration_span(self.project, row)
        self.assertEqual(span["excerpt"], "theorem x : True := trivial")
        self.repair["revised_source"] = span
        self.assertFalse(compiled_errors(self.candidate, self.project, {"paperProof": row}))
        for text in ("π", "comment"):
            self.repair["revised_source"] = {**span, "offsets": None, "excerpt": text}
            with self.assertRaises(RevisionRequired):
                check_repair_dependencies(self.candidate, {"paperProof": row}, None, inventory(),
                                          project=self.project, owner="proof", work=self.work)
        span = declaration_span(self.project, {**row, "source_range": [1, 2, 2, 0]})
        self.assertEqual(span["excerpt"], "theorem x : True := trivial -- comment")

    def preview(self):
        task = Task("proofs", "codex.exec", 4, role="proofs")
        write_json(self.work / "controller-context.json", {"task": task.json(), "inputs": {
            key: {"attempt": key, "manifest_sha256": record["manifest"]["sha256"]}
            for key, record in self.inputs.items() if key != "interface_checks"}})
        write_json(self.root / "request.json", {"command_timeout_seconds": 120})
        write_json(self.work / "candidate.json", self.candidate)
        with patch("mathpaperverifier.core.store.Store") as store:
            store.return_value.attempt_current.return_value = True
            store.return_value.committed_attempt.side_effect = self.inputs.get
            return preview_lean_candidate(self.root, "draft", "candidate.json", compiled_dependencies=True)

    def test_compiler_checks_repair_type_and_rejects_other_real_proof_in_same_file(self):
        missing = self.preview()
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["errors"][0]["missing"], ["admissible"])
        self.assertEqual(missing["errors"][0]["path"], ["paperProof","paperStatement","admissible"])
        self.repair["allowed_dependencies"] = ["admissible"]
        first = self.preview()
        self.assertTrue(first["ok"], first["errors"])
        self.assertEqual(first["compiled_dependency_feedback"]["certificate_types_checked"], 3)
        lines = self.file.read_text().splitlines()
        wrong = next(number for number, line in enumerate(lines, 1) if line.startswith("theorem stepCertificate "))
        self.repair["revised_source"].update(start_line=wrong, end_line=wrong, excerpt=lines[wrong - 1], offsets=None)
        second = self.preview()
        self.assertFalse(second["ok"])
        self.assertEqual([error["field"] for error in second["errors"]], ["revised_source"])
        self.assertEqual(second["errors"][0]["expected_range"], self.decl["source_range"])

    def test_preflight_and_machine_gate_stop_before_build_for_all_disputed_fields(self):
        self.repair.update(original_goal="stepGoal", revised_source=span(4), allowed_dependencies=["node-id"])
        with patch("mathpaperverifier.components.author_dependencies.read_dependencies", side_effect=AssertionError):
            response = self.preview()
        self.assertFalse(response["ok"])
        self.assertEqual(set(response["repair_by_node"]), {"T"})
        self.assertEqual({e["field"] for e in response["errors"]}, {"original_goal", "revised_source", "allowed_dependencies"})
        self.inputs["proofs"] = {"artifact": str(self.work), "result": {"data": self.candidate}}
        context = Context(self.root, self.work, "draft", {}, self.inputs, lambda: False, lambda *_: None)
        with patch("mathpaperverifier.components.lean.prepare_project", side_effect=AssertionError), \
             self.assertRaises(RevisionRequired) as called:
            LeanAudit().check(Task("audit", "lean.audit", 4, options={"project_job": "proofs"}), context)
        self.assertEqual(called.exception.details["repair_position_errors"], response["errors"])


if __name__ == "__main__":
    unittest.main()
