"""Timeout advice can survive a branch handoff. It can never suppress a Lean retry."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from mathpaperverifier.components import kernel_feedback as feedback
from mathpaperverifier.core.contracts import write_json
from mathpaperverifier.core.files import file_binding


class KernelAdvice(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root / "team-03"
        self.file = "PaperOrder/Section02.lean"
        self.source = self.work / "project" / self.file
        self.source.parent.mkdir(parents=True)
        self.source.write_text("namespace X\nset_option maxHeartbeats 400000 in\n"
                               "theorem example_id (n : Nat) : n = n := by\n  rfl\nend X\n")
        self.req = SimpleNamespace(work=self.work, sources={self.file:file_binding(self.source)["sha256"]})
        self.folder = self.work / "author-feedback" / ("a"*32)
        self.folder.mkdir(parents=True)
        self.failure = {"exit_code":1, "timeout":False, "interrupted":False, "ended":2.3, "elapsed_seconds":65.22,
                        "cwd":str(self.work/"project"), "argv":["lean", self.file]}
        (self.folder/"stderr.txt").write_text("")
        self.error = self.file + ":3:8: error: (kernel) deterministic timeout"
        self.record(self.error)

    def record(self, error, **overrides):
        write_json(self.folder/"receipt.json",{**self.failure,**overrides})
        (self.folder/"stdout.jsonl").write_text(error + "\n")
        feedback.observe(self.req, self.file, self.folder, True)

    def test_kernel_notice_same_text_and_real_ended_process_only(self):
        actual = feedback.extra(self.work, self.file, self.folder)["kernel_feedback"]
        self.assertIs(actual["advisory_only"], True)
        self.assertEqual(actual["kernel_timeouts"], [{"line":3, "declaration":"X.example_id", "local_maxHeartbeats":400000}])
        self.assertEqual(actual["seconds"], 65.22)
        self.assertIsNone(feedback.notice(self.work, self.file, folder=self.folder.parent))
        for fields in ({"exit_code":0},{"timeout":True},{"interrupted":True},{"ended":None},
                       {"argv":["lean","Main.lean"]},{"cwd":"elsewhere"}):
            self.record(self.error, **fields)
            self.assertIsNone(feedback.notice(self.work, self.file))
        self.record(self.error)
        (self.folder/"stdout.jsonl").write_text(self.error + " altered")
        self.assertIsNone(feedback.notice(self.work, self.file))
        self.record(self.error)
        self.source.write_text("example : True := True.intro\n")
        self.assertIsNone(feedback.notice(self.work, self.file))

    def test_kernel_streak_follows_the_module_across_edits_and_stops_at_success(self):
        for n,code in ((1,1),(2,0),(3,1)):
            folder=self.work/"author-feedback"/str(n)
            folder.mkdir()
            write_json(folder/"receipt.json",{**self.failure,"ended":n/2,"exit_code":code})
            (folder/"stderr.txt").write_text("")
            (folder/"stdout.jsonl").write_text(self.error.replace(":3:8:",":2:8:"))
        item=feedback.extra(self.work,self.file,self.folder)["kernel_feedback"]
        rows=item["same_file_kernel_failures"]
        self.assertEqual([r["lines"] for r in rows],[[3],[2]])

    def test_whnf_is_located_separately_from_a_kernel_timeout(self):
        message = "(deterministic) timeout at `whnf`, maximum number of heartbeats (700000) has been reached"
        header = self.file + ":3:8: error: "
        nested = "Tactic `simp` failed with a nested error:\n"
        for prefix in ("", nested):
            self.record(header+prefix+message)
            item = feedback.notice(self.work,self.file)
            self.assertNotIn("kernel_timeouts",item)
            self.assertEqual(item["elaboration_timeouts"], [
                {"line":3, "local_maxHeartbeats":400000, "declaration":"X.example_id",
                 "heartbeats":700000, "operation":"whnf"}])
        for line in (message, header+"unsolved goals\n"+message,
                     header+nested+"info: unrelated\n"+message,
                     header.replace(self.file,"Main.lean")+nested+message):
            self.record(line)
            self.assertIsNone(feedback.notice(self.work,self.file))

    def test_notice_cleared_after_success_or_different_failure(self):
        feedback.observe(self.req, self.file, self.folder, False)
        self.assertIsNone(feedback.notice(self.work, self.file))
        for error in ("out of memory","timeout",self.error.replace(self.file,"Main.lean"),
                      self.error.replace("3:8", "9:8"),"untrusted: "+self.error):
            self.record(error)
            self.assertIsNone(feedback.notice(self.work, self.file))

    def test_remapped_early_section_keeps_advice_and_pending_state(self):
        p = [{"basis_sha256":"input", "editable":[self.file]}]
        q = [{"assignment":"input","outcome":"blocked","acceptance_inherited":False}]
        feedback.append_notes(self.root,q,p,None,{})
        self.assertNotIn("last_draft_diagnostics",q[0])
        feedback.append_notes(self.root,q,p,SimpleNamespace(pins={3:(None,self.root)}),{1:3})
        self.assertEqual(q[0]["last_draft_diagnostics"][0]["file"], self.file)
        self.assertIs(q[0]["acceptance_inherited"], False)
        self.assertEqual(q[0]["outcome"],"blocked")
