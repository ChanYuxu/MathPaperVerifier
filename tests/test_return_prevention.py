"""Deterministic safeguards before dispatch, during waits and on author feedback."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import os
import unittest
from unittest.mock import patch

from mathpaperverifier.components import author_feedback, incremental
from mathpaperverifier.components.source import pdf_reading_queue
from mathpaperverifier.components.source_author import Registry
from mathpaperverifier.core.contracts import ContractError, Interrupted, write_json


class SourceReadingQueue(unittest.TestCase):
    def test_repeated_exact_passage_preserves_uses_and_missing_pointers(self):
        nodes = [{"id":"T"}, {"id":"U"}, {"id":"V","pdf_location":{"page":1}}]
        passage = dict(file="paper.tex", start_line=4, end_line=5, start_offset=20, end_offset=50)
        unresolved = dict(status="unresolved",source=passage,file="paper.pdf",anchors={"start":{"page":1},"end":None})
        pdf = {"bindings":{"T":{"statement":unresolved,"proof":unresolved},
                           "U":{"statement":{**unresolved,"source":{**passage,"start_offset":22}},
                                "proof":{"status":"verified"}},"V":{"statement":unresolved}}}
        old = deepcopy(pdf)
        rows = pdf_reading_queue({"nodes":nodes},pdf)
        self.assertEqual([(x["node"],x["part"]) for x in rows[0]["uses"]],[("T","statement"),("T","proof")])
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[1]["offsets"],[22,50])
        self.assertEqual(rows[0]["uses"][0]["page_hints"],{"start":1})
        self.assertEqual(pdf,old)
        self.assertEqual(pdf_reading_queue({"nodes":nodes},{"bindings":{}}),[])

    def test_author_cannot_substitute_one_location_for_unknown_or_conflicting_uses(self):
        builder = Registry.__new__(Registry)
        builder.data = {"nodes":[dict(id="T",proof_source=None,pdf_location=None,proof_pdf_location=None)]}
        builder.locate("T","statement","paper.pdf",2)
        self.assertEqual(builder.data["nodes"][0]["pdf_location"],dict(file="paper.pdf",page=2,box=None))
        for node,part,page in [("T","proof",2),("T","statement",3),("U","statement",2),("T","statement",True)]:
            with self.assertRaises(ValueError):
                builder.locate(node,part,"paper.pdf",page)


class RuntimeWaits(unittest.TestCase):
    def test_reserved_compiler_slot_does_not_force_an_extra_wave_of_readers(self):
        from mathpaperverifier.runtime.process_slots import ProcessSlots
        slots = ProcessSlots(8)
        self.assertEqual(slots.native_limit,7)
        slots.active = 8
        slots.native_active = 1
        self.assertEqual(slots.graph_width(6),6)
        slots.native_active = 2
        self.assertEqual(slots.graph_width(6),5)
        self.assertEqual(slots.graph_width(3),3)
        slots.native_active = 7
        self.assertEqual(slots.graph_width(6),5)
        self.assertFalse(slots._eligible((1,1,True),1.0))
        self.assertTrue(slots._eligible((1,1,False),1.0))

    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        self.source = self.project / "X.lean"
        self.source.write_text("def x : Nat := 1")
        self.events = []
        self.context = SimpleNamespace(work=self.root, run=self.root, audit_workspace="synthetic",
            config={"command_timeout_seconds":.02}, cancelled=lambda:False,
            emit=lambda name,payload:self.events.append((name,payload)))

    def test_contention_defers_warmup_and_bounds_formal_wait_without_unlocking_owner(self):
        with patch("mathpaperverifier.components.lean.tools_for",return_value=(self.source,self.source)):
            with incremental.build_workspace(self.context,self.project) as owner:
                with incremental.build_workspace(self.context,self.project,empty_only=True) as scratch:
                    self.assertIsNone(scratch)
                with self.assertRaisesRegex(ContractError,"Timed out waiting"):
                    with incremental.build_workspace(self.context,self.project):
                        self.fail("A busy workspace was reused.")
                self.context.cancelled = lambda:True
                with self.assertRaises(Interrupted):
                    with incremental.build_workspace(self.context,self.project):
                        self.fail("A cancelled waiter entered the workspace.")
                self.assertEqual((owner / "X.lean").read_text(),self.source.read_text())
            self.assertIn("incremental_workspace_wait",[name for name,_ in self.events])
            self.assertIn("controller_cache_deferred",[name for name,_ in self.events])

    def test_random_feedback_filenames_cannot_reverse_failure_and_success(self):
        for i, char in enumerate(["b","a"]):
            key = char * 32
            path = self.root / "author-feedback/observations" / (key + ".json")
            receipt = "author-feedback/" + key + "/receipt.json"
            write_json(self.root / receipt, dict(elapsed_seconds=1, cwd=str(self.project),argv=["lake","build","+X"],
                       exit_code=1-i, timeout=False, interrupted=False))
            write_json(path,dict(file="X.lean",ok=bool(i),build_reused=False,elapsed_seconds=1,receipt=receipt))
            os.utime(path,(100+i,100+i))
        seen = set()
        author_feedback.observe_file_checks(self.context,seen)
        author_feedback.observe_file_checks(self.context,seen)
        self.assertEqual([row["ok"] for _,row in self.events],[False,True])
