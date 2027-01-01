"""Pairing is an exact convenience view, never a substitute for review."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from fixture_support import inventory
from mathpaperverifier.components.native_brief import first_turn
from mathpaperverifier.components.review_pairs import attach, paired_rows, NAME
from mathpaperverifier.core.contracts import ContractError, Task, digest
from mathpaperverifier.core.files import tree_manifest


class ReviewPairs(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        root = self.work / "archive" / "project"
        root.mkdir(parents=True)
        self.lean = root / "Later.lean"
        self.lean.write_text("theorem later : True := by\n  trivial\n")
        checked = {"ok":True, "project":"project","source_manifest":tree_manifest(root),
                   "mappings":[{"node":"T","statement":"Target","proof":"later","file":"First.lean",
                                "start_line":3,"end_line":3,"proof_file":"Later.lean",
                                "proof_start_line":1,"proof_end_line":2}],
                   "lean_packet":{"nodes":{"D":{"statement":"Other"}, "T":{"type":"Prop","statement":"Target"}},
                                   "local_goals":{"local:reflexivity":{"goal":"helper","type":"True"}}},
                   "proof_step_bindings":[{"node":"T","step":"s1","owner":"later",
                         "mapping":{"node":"T","step":"s1","file":"Later.lean","start_line":2,"end_line":2},
                         "source_sha256":digest("  trivial")}]}
        blind = {"translations":[{"node":"T","statement":"Target","natural_language":"blind text"}],
                 "local_translations":[{"id":"local:reflexivity","goal":"helper","natural_language":"blind local"}]}
        self.inputs = {k:{"result":{"data":d},"artifact":str(root.parent)}
                       for k,d in (("inventory",inventory()), ("proof_checks",checked),
                                   ("interface_checks",checked), ("backtranslation",blind))}
        self.events = []
        self.ctx = SimpleNamespace(work=self.work, inputs=self.inputs, emit=lambda *x:self.events.append(x))

    def task(self, role, part=None):
        return Task("test", "codex.exec", 3, role=role,options={"target_nodes":["T"],"statement_review_part":part})

    def test_proof_and_statement_are_separate_and_steps_are_bound_to_their_receipts(self):
        job = self.task("proof_review")
        request = {"task":job.json(),"instructions":""}
        attach(job,self.ctx,request)
        packet = json.loads(first_turn(self.work,request,{},"rules").splitlines()[-1])
        self.assertEqual(request["paired_review"]["ranges"],{"T":[1,3]})
        rows = packet[NAME]
        self.assertEqual(rows[0]["statement_location"]["file"],"First.lean")
        self.assertEqual(rows[0]["proof_declaration"]["lean"],self.lean.read_text().rstrip())
        self.assertEqual(rows[2]["mapped_step"]["lean"],"  trivial")
        self.assertEqual(rows[1]["obligation"]["id"],"local:reflexivity")
        self.assertEqual(rows[1]["compiled"]["goal"],"helper")
        self.assertNotIn("blind text",str(rows))
        self.assertNotIn("Other",str(rows))
        (self.work/NAME).write_text('{"bad":"replaced"}\n')
        self.assertNotIn(NAME,json.loads(first_turn(self.work,request,{},"rules").splitlines()[-1]))

    def test_round_trip_only_and_stale_reading(self):
        direct = list(paired_rows(self.task("statement_review","direct"),self.inputs))
        self.assertFalse(any("blind_reading" in r for r in direct))
        self.assertNotIn("written_proof",direct[0])
        task = self.task("statement_review","round_trip")
        other = list(paired_rows(task,self.inputs))
        self.assertEqual([r["blind_reading"] for r in other],["blind text","blind local"])
        self.inputs["backtranslation"]["result"]["data"]["translations"][0]["statement"] = "Other"
        with self.assertRaisesRegex(ContractError,"Stale"):
            list(paired_rows(task,self.inputs))
        attach(self.task("backtranslation"),self.ctx,{})
        self.assertFalse((self.work/NAME).exists())

    def test_unknown_compiler_location_never_suggests_a_substitute_step(self):
        task = self.task("proof_review")
        targets = self.inputs["proof_checks"]["result"]["data"]["proof_step_bindings"]
        targets[0]["source_sha256"] = digest("trivial")
        with self.assertRaisesRegex(ContractError,"snippet"):
            list(paired_rows(task,self.inputs))
        targets.clear()
        self.assertIsNone(list(paired_rows(task,self.inputs))[-1]["mapped_step"])
        self.lean.write_text("theorem changed : True := by trivial\n")
        attach(task,self.ctx,{"instructions":""})
        self.assertFalse((self.work/NAME).exists())
        self.assertEqual(self.events[0][0],"review_pairs_unavailable")
