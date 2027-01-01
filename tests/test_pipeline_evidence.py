from pathlib import Path
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mathpaperverifier.components.compact_judgments import (
    expand_translations, response_guide, translation_schema, translation_table)
from mathpaperverifier.components.citation_sources import collect_search_leads
from mathpaperverifier.components.literature_revision import stage_primary_documents
from mathpaperverifier.components.lean import LeanAudit
from mathpaperverifier.components.portable import archive_environment, rebind_archive_audit
from mathpaperverifier.components.reader_links import check_links
from mathpaperverifier.components.review_transport import checklist
from mathpaperverifier.core.contracts import Context, ContractError, Result, Task, digest, write_json, load_json
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.core.policy import validate_candidate
from mathpaperverifier.core.schemas import validate, SCHEMAS
from mathpaperverifier.runtime.rework_cost import observed_cost


class Evidence(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()  # Match Engine.run on systems where /var is a symlink.
        self.work = self.root / "work"
        self.work.mkdir()
        self.ctx = Context(self.root, self.work, "fixture", {"check_novelty": True}, {}, lambda: False, lambda *_: None)

    def test_named_blind_readings_bind_each_role_even_with_a_reused_declaration(self):
        packet={"nodes":{"X":{"statement":"Example.point_x"},"Y":{"statement":"Example.point_y"}},
                "local_goals":{"G":{"goal":"Example.point_x"}}}
        table=translation_table(packet,named=True)
        self.assertEqual([r[0]for r in table["rows"]],["1:point_x","point_y","3:point_x"])
        response={"packet_sha256":table["sha256"],"readings":[["point_y","y at P."],
                  ["3:point_x","x has value minus one."],["1:point_x","x at P."]]}
        validate(response,translation_schema(SCHEMAS["backtranslation"],table))
        result=expand_translations(response,table)
        self.assertEqual(result["translations"][0]["node"],"Y")
        self.assertEqual(result["local_translations"][0]["id"],"G")
        for key in (1,"1","point_x","1:point_x","point_Y"):
            with self.assertRaises(ContractError):
                expand_translations({**response,"readings":[[key,"Y."],*response["readings"][1:]]},table)

    def test_every_reading_has_exact_identity_and_independent_author(self):
        packet = {"nodes": {"T": {"statement": "A.Target", "type": "∀ n : Nat, n = n"}},
                  "local_goals": {"G": {"goal": "A.Goal", "type": "True"}}}
        table = translation_table(packet)
        schema = translation_schema(SCHEMAS["backtranslation"], table)
        response = {"packet_sha256": table["sha256"], "readings": [[2, "True."], [1, "Each natural number equals itself."]]}
        validate(response, schema)
        full = expand_translations(response, table)
        self.assertEqual(full["translations"][0]["statement"], "A.Target")
        self.assertEqual(full["local_translations"][0]["goal"], "A.Goal")
        self.ctx.inputs["interface_checks"] = {"result": {"data": {"producer_session": "author", "lean_packet": packet}}}
        task = Task("reading", "fixture", 3, role="backtranslation")
        validate_candidate(task, Result(full, synthetic=True, session_id="reader"), self.ctx)
        with self.assertRaises(ContractError):
            validate_candidate(task, Result(full, synthetic=True, session_id="author"), self.ctx)
        for readings in ([[2, "A"]], [[1, "A"], [1, "B"]], [[1, "A"], [3, "B"]], [[1, "A"], [2, " "]]):
            with self.assertRaises(ContractError):
                expand_translations({**response, "readings": readings}, table)
        packet["nodes"]["T"]["type"] = "False"
        with self.assertRaises(ContractError):
            expand_translations(response, translation_table(packet))

    def test_reader_guides_never_fill_a_review_decision(self):
        index = checklist({("T", "model"), ("T/step", "original_step")})
        for role in ("statement_review", "proof_review", "graph_review", "final_review"):
            output = response_guide(self.work, role, SCHEMAS[role], index)
            guide = load_json(self.work / output)
            self.assertEqual(len(guide["assignment"]), 2)
            self.assertEqual(guide["indexed_reply_fields"]["checklist_sha256"], index["sha256"])
            self.assertIn("unresolved", guide["indexed_reply_fields"]["checks"][0][1])
            with self.assertRaises(ContractError):
                validate(guide, SCHEMAS[role])

    def test_literature_leads_are_edition_and_claim_bound_and_do_not_imply_a_verdict(self):
        claim = {"id": "main", "nodes": ["T"]}
        work = self.work
        directory = work / "citation-sources"
        directory.mkdir()
        doc = directory / "old.txt"
        doc.write_text("primary text")
        row = {"claim": "main", "search": {"date": "2026-01-01", "url": "https://example.test",
                                          "query": "prior result", "source": "fixture"},
               "document": "citation-sources/old.txt", "locator": "p. 3"}
        bad = {**row, "search": {**row["search"], "date": "2026-02-29"}}
        leads = collect_search_leads([row, bad, row, {**row, "claim": "other"}], {"main": digest(claim)}, self.ctx)
        self.assertEqual(len(leads), 1)
        validate({"uses": [], "search_leads": [row]}, SCHEMAS["citation_sources"])
        with self.assertRaises(ContractError):
            validate({"uses": [], "search_leads": [{**row, "verdict": "passed"}]}, SCHEMAS["citation_sources"])
        write_json(work / "controller-context.json", {"inputs": {"intake": {"manifest_sha256": "frozen"}}})
        data = {"search_leads": leads, "documents": {}, "uses": []}
        files = tree_manifest(work)
        inputs = {"intake": {"manifest": {"sha256": "frozen"}},
                  "inventory": {"result": {"data": {"contributions": [claim]}}},
                  "citation_sources": {"artifact": str(work), "manifest": {"files": files, "sha256": digest(files)},
                                       "attempt": "seed", "result": {"data": data}}}
        def stage(name):
            dest = self.root / name
            dest.mkdir()
            ctx = Context(self.root, dest, name, {"check_novelty": True}, inputs, lambda: False, lambda *_: None)
            return stage_primary_documents(ctx, search=True)
        self.assertEqual(len(stage("same")), 1)
        self.assertFalse(load_json(self.root / "same/search-leads.json")["verdict_inherited"])
        claim.update(nodes=["other"])
        self.assertFalse(stage("changed"))
        claim.update(nodes=["T"])
        inputs["intake"]["manifest"]["sha256"] = "other"
        self.assertFalse(stage("wrong-edition"))
        inputs["intake"]["manifest"]["sha256"] = "frozen"
        doc.write_text("changed")
        with self.assertRaises(ContractError):
            stage("tampered")

    def test_archive_never_waives_the_actual_project_or_operational_citation(self):
        task = Task("archive_precheck", "lean.audit", 5, options={"archive_precheck": True})
        citations = [{"role": "proof"}]
        self.ctx.inputs["inventory"] = {"result": {"data": {"citation_uses": citations}}}
        with patch.object(LeanAudit, "check", side_effect=AssertionError("Unexpected full check")):
            self.assertFalse(LeanAudit().execute(task, self.ctx).data["replay_ready"])
            citations.clear()
            self.assertFalse(LeanAudit().execute(task, self.ctx).data["replay_ready"])
        base = archive_environment({})
        with patch.dict(os.environ, {"LEAN_PATH": str(self.root)}):
            self.assertNotEqual(base, archive_environment({}))
        baseline = {"source": "same", "resolver": base, "inspect": ["target"]}
        self.ctx.inputs["archive_precheck"] = {"result": {"data": {"replay_ready": True, "binding": baseline}}}
        for changed in ({"resolver": "other"}, {"inspect": ["target", "more"]}, {"source": "different"}):
            self.assertIsNone(rebind_archive_audit(self.ctx, self.root, {**baseline, **changed}, self.work, self.work))

    def test_reader_rejects_missing_duplicate_or_mislocated_cross_section_links(self):
        (self.root / "A.lean").write_text("def Target := True\n")
        (self.root / "B.lean").write_text("import A\ntheorem proved : Target := trivial\n")
        target = {"file": "A.lean", "node": "T", "start_line": 1, "end_line": 1,
                  "proof_file": "B.lean", "proof_start_line": 2, "proof_end_line": 2}
        step = {"file": "B.lean", "node": "T", "step": "s", "start_line": 2, "end_line": 2}
        def links(rows):
            return check_links(self.root, rows, [step], self.work / "links.json", ["T"])
        self.assertEqual(links([target])["links"], 3)
        for bad in ([], [target, target], [{**target, "proof_end_line": 3}], [{**target, "node": "U"}]):
            with self.assertRaises(ContractError):
                links(bad)

    def test_one_retry_two_causes_and_concurrent_processes(self):
        attempts = [{"job": "proof", "id": "a", "generation": 0, "started": 1, "result": None},
                    {"job": "proof", "id": "b", "generation": 1, "started": 9, "result": {"usage": {"output_tokens": 50}}}]
        instructions = [{"seq": n, "at": 6, "payload": {"target": str(n), "affected": ["proof"],
                         "reopened": {"proof": {"attempt": "a"}}}} for n in (1, 2)]
        processes = [{"name": "execution", "attempt": "b", "started": 10+i, "ended": 14+i,
                      "queue_seconds": 1, "monotonic_seconds": 4} for i in (0, 1)]
        measured = observed_cost(attempts, {}, processes, instructions, {})
        totals = measured["repeat_totals"]
        self.assertEqual(totals["attempt_count"], 1)
        self.assertEqual(measured["repeated"][0]["events"], [1, 2])
        self.assertEqual(totals["agent_process_seconds"], 8)
        self.assertEqual(totals["agent_occupied_seconds"], 5)
        self.assertEqual(totals["output_tokens"], 50)
        self.assertIsNone(totals["uncached_input_tokens"])
