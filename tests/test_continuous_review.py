"""Synthetic control-flow tests. No Codex invocation and no mathematical acceptance."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mathpaperverifier.components import early_author as early
from mathpaperverifier.core.contracts import ComponentInfo, Context, Interrupted, Result
from mathpaperverifier.core.store import Store
from mathpaperverifier.workflow import paper_tasks


class RecordingReviewer:
    """Unit double with explicitly test-only identifiers to exercise the independence guard."""
    info = ComponentInfo("test-reviewer", "test", ("agent",))

    def __init__(self):
        self.calls = []
        self.session = None
        self.action = None

    def execute(self, task, context):
        packet = json.loads((context.work / "working-module.json").read_text())
        self.calls.append((packet["module"], packet["source_sha256"], sorted(context.inputs)))
        if self.action:
            self.action(context)
        return Result({"module": packet["module"], "source_sha256": packet["source_sha256"],
                       "observations": [{"declaration": "x", "assessment": "uncertain", "reason": "Test only.",
                                         "source": {"file": "p.tex", "start_line": 1, "end_line": 1, "excerpt": "alpha"}}]},
                      session_id=self.session or "test-reviewer-" + str(len(self.calls)))


class ContinuousReview(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run = Path(self.tmp.name)
        tasks = early.streaming_review_tasks(paper_tasks(continuous=True, primary_author="test-worker",
                                                          early_statement_reviewer="test-reviewer"))
        self.primary = next(t for t in tasks if t.id == "primary_draft")
        self.slots = [t for t in tasks if t.id in early.REVIEW_SLOTS]
        self.assertEqual(len(self.slots), 4)
        self.assertTrue(all(t.dependencies == ("intake",) for t in self.slots))
        self.assertFalse(any(set(t.dependencies) & set(early.REVIEW_SLOTS) for t in tasks))
        self.store = Store(self.run)
        self.store.initialize([self.primary, *self.slots])
        self.author = self.store.claim(self.primary, {})
        self.project = self.run / "work" / self.author / "project"
        (self.project / "PaperOrder").mkdir(parents=True)
        log = self.project.parent / "execution/stdout.jsonl"
        log.parent.mkdir()
        log.write_text(json.dumps({"type": "thread.started", "thread_id": "test-author"}) + "\n")
        intake = self.run / "source"
        (intake / "view").mkdir(parents=True)
        (intake / "view/p.tex").write_text("alpha\n")
        self.inputs = {"intake": {"manifest": {"sha256": "edition"}, "artifact": str(intake),
                                  "result": {"data": {"view": "view"}}}}
        self.reviewer = RecordingReviewer()
        self.component = early.EarlyStatementReview(SimpleNamespace(get=lambda *_: self.reviewer))
        settle = patch.object(early, "SETTLE_SECONDS", 0)
        settle.start()
        self.addCleanup(settle.stop)

    def ready(self, index):
        return early.early_review_ready(self.slots[index], self.store, {**self.store.completed(), **self.inputs})

    def publish(self, section, value=1, imports=""):
        name = f"PaperOrder/Section{section:02}.lean"
        (self.project / name).write_text(imports + f"def x := {value}\n")
        return early.publish_source_checkpoint(self.run, self.author, f"PaperOrder.Section{section:02}",
                                               self.project, early.primary_sources(self.project, name), "edition", self.store)

    def finish(self):
        self.store.commit(self.primary, self.author, Result({"available": False}, synthetic=True), "stub",
                          {"sha256": "stub", "files": {}})

    def read(self, index, *, cancelled=lambda: False):
        self.assertTrue(self.ready(index))
        task = self.slots[index]
        aid = self.store.claim(task, {})
        work = self.run / "work" / aid
        work.mkdir()
        result = self.component.execute(task, Context(self.run, work, aid,
            {"agent_timeout_seconds": 3600, "primary_draft_seconds": 3600, "author_mode": "continuous"},
            self.inputs, cancelled, lambda *_: None))
        self.store.commit(task, aid, result, "mock/" + aid, {"sha256": "stub", "files": {}})
        self.assertFalse(result.data["acceptance_inherited"])
        return result

    def test_multiple_snapshots_coalesce_and_require_exact_import_closure(self):
        self.assertFalse(self.ready(0))
        self.publish(1, 1)
        self.publish(1, 2)
        final = self.publish(1, 3)
        with patch.object(early, "SETTLE_SECONDS", 300):
            self.assertFalse(self.ready(0))
        self.assertFalse(self.ready(1))
        first = self.read(0)
        self.assertTrue(first.data["available"])
        self.assertEqual(first.data["source_sha256"], final["files"]["PaperOrder/Section01.lean"]["sha256"])
        self.assertFalse(self.ready(1))
        support = self.project / "Support.lean"
        support.write_text("def z := 0\n")
        self.publish(2, imports="import Support\n")
        self.assertTrue(self.read(1).data["available"])
        self.assertFalse(self.ready(2))
        self.assertTrue(all(names == ["intake"] for _, _, names in self.reviewer.calls))
        self.assertEqual(len(early.current_feedback(self.store, "edition", self.project)), 2)
        self.assertFalse(early.current_feedback(self.store, "other", self.project))
        self.assertFalse(early.current_feedback(self.store, "edition", self.run / "gone"))
        support.write_text("def z := 1\n")
        self.assertEqual([x["module"] for x in early.current_feedback(self.store, "edition", self.project)],
                         ["PaperOrder.Section01"])
        self.assertFalse(self.ready(2))
        self.publish(2, imports="import Support\n")
        second = self.read(2)
        self.assertTrue(second.data["available"])
        self.assertEqual(second.data["source_sha256"], self.reviewer.calls[1][1])
        self.assertEqual(len(early.current_feedback(self.store, "edition", self.project)), 2)

    def test_unfinished_draft_does_not_delay_or_start_an_idle_reviewer(self):
        self.assertFalse(self.ready(0))
        self.finish()
        for index in range(4):
            self.assertFalse(self.read(index).data["available"])
        self.assertFalse(self.reviewer.calls)

    def test_retry_uses_published_reviews_across_engine_resume(self):
        self.publish(1)
        self.read(0)
        self.store = Store(self.run)
        self.assertFalse(self.ready(1))
        self.publish(2)
        self.assertTrue(self.ready(1))
        self.assertFalse(self.ready(2))

    def test_author_identity_and_reviewer_reuse_are_denied(self):
        self.publish(1)
        self.reviewer.session = "test-author"
        denied = self.read(0)
        self.assertFalse(denied.data["available"])
        self.assertIsNone(denied.session_id)
        self.publish(2)
        self.reviewer.session = "test-repeated"
        self.assertTrue(self.read(1).data["available"])
        self.publish(3)
        again = self.read(2)
        self.assertFalse(again.data["available"])
        self.assertIsNone(again.session_id)
        self.assertEqual(len(early.current_feedback(self.store, "edition", self.project)), 1)

    def test_live_editor_supersedes_feedback_before_review_returns(self):
        self.publish(1)
        self.reviewer.action = lambda _: self.publish(1, 2)
        self.assertFalse(self.read(0).data["available"])
        self.assertFalse(early.current_feedback(self.store, "edition", self.project))
        self.reviewer.action = None
        self.assertTrue(self.read(1).data["available"])

    def test_author_finishes_while_reviewer_is_active(self):
        self.publish(1)
        def interrupt(context):
            self.finish()
            self.assertTrue(context.cancelled())
            raise Interrupted("author ended")
        self.reviewer.action = interrupt
        self.assertFalse(self.read(0).data["available"])
        self.assertFalse(self.read(1).data["available"])
        self.assertEqual(len(self.reviewer.calls), 1)

    def test_real_pause_propagates_instead_of_publishing(self):
        self.publish(1)
        with self.assertRaises(Interrupted):
            self.read(0, cancelled=lambda: True)
        self.assertFalse(self.reviewer.calls)

    def test_tampered_checkpoint_is_not_dispatched(self):
        self.publish(1)
        row = self.store.events(kind="primary_author_source_checkpoint")[0]["payload"]
        (self.run / row["root"] / "PaperOrder/Section01.lean").write_text("def x := 42")
        self.assertFalse(self.ready(0))
        self.assertFalse(self.reviewer.calls)


if __name__ == "__main__":
    unittest.main()
