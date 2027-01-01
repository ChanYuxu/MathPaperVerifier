"""Isolated software fixtures. No Codex, compiler, manuscript run or verdict."""
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from mathpaperverifier.components import author_inbox as inbox
from mathpaperverifier.core.contracts import Result, Task, load_json, write_json
from mathpaperverifier.core.files import file_binding, publish
from mathpaperverifier.core.store import Store


class AuthorInbox(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.run = Path(folder.name).resolve()
        self.store = Store(self.run)
        self.work = self.run / "work" / "fixture-author"
        self.project = self.work / "project"
        self.project.mkdir(parents=True)
        self.tasks = {task.id: task for task in (
            Task("intake", "source.frozen", 1),
            Task("inventory", "fixture.registry", 2, ("intake",)),
            Task("inventory_checks", "inventory.validate", 2, ("intake", "inventory")),
            Task("graph_review", "fixture.reader", 2, ("intake", "inventory", "inventory_checks"),
                 role="graph_review"),
            Task("early_statement_review", "review.working-module", 3, ("intake",)),
            Task("early-statement/fixture/direct", "fixture.reader", 3, ("intake",), role="statement_review"),
        )}
        self.store.initialize(list(self.tasks.values()))
        self.refs = {}
        self.commit("intake", Result({}))
        self.edition = self.refs["intake"]["manifest_sha256"]

    def commit(self, name, result, *, override=None):
        task = self.tasks[name]
        refs = {k: self.refs[k] for k in task.dependencies}
        aid = self.store.claim(task, refs)
        path = self.run / "work" / aid
        write_json(path / "controller-context.json", {"task": task.json(), "inputs": override or refs})
        write_json(path / "component-result.json", asdict(result))
        artifact = "artifacts/" + aid
        manifest = publish(path, self.run / artifact, asdict(result))
        self.store.commit(task, aid, result, artifact, manifest)
        self.refs[name] = {"attempt": aid, "manifest_sha256": manifest["sha256"]}
        return {"task": name, "artifact": str(self.run / artifact), "manifest": manifest, "result": asdict(result)}

    def register(self, *, origin=None):
        node = {"id": "n", "section": "sec", "proof_steps": [{"id": "s"}],
                "required_checks": [{"id": "g", "kind": "construction"}]}
        self.commit("inventory", Result({"nodes": [node], "citation_uses": []}, origin=origin))

    def read(self):
        return inbox.snapshot(self.run, self.edition, store=self.store, project=self.project)

    def test_registry_only_after_bound_machine_check_and_poll_is_read_only(self):
        self.register(origin={"kind": "review_directed_inventory"})
        self.assertNotIn("inventory", self.read())
        checked = self.commit("inventory_checks", Result({"ok": True}))
        seq = self.store.event_summary()["sequence"]
        value = self.read()
        self.assertTrue(value["advisory_only"])
        self.assertFalse(value["acceptance_inherited"])
        source = value["inventory"]
        self.assertEqual((source["nodes"], source["steps"], source["goals"]), (1, 1, 1))
        self.assertEqual(source["by_section"], {"sec": ["n"]})
        self.assertEqual(file_binding(source["path"])["sha256"], source["sha256"])
        with patch.object(inbox, "load_json", side_effect=AssertionError("unchanged candidate read twice")):
            self.assertTrue(inbox.publish(self.work, self.run, self.edition))
            self.store.event("heartbeat", {})
            self.assertFalse(inbox.publish(self.work, self.run, self.edition))
        self.assertEqual(self.store.event_summary()["sequence"], seq + 1)
        self.assertEqual(load_json(self.work / "author-inbox.json"), value)
        self.assertNotIn("inventory", inbox.snapshot(self.run, "different-intake"))
        self.assertNotIn("inventory", inbox.snapshot(self.work, self.edition, store=self.store))
        write_json(Path(checked["artifact"]) / "component-result.json", {"changed": True})
        self.assertNotIn("inventory", self.read())
        self.assertTrue(inbox.publish(self.work, self.run, self.edition))

    def test_foreign_inventory_check_and_prior_run_do_not_supply_current_requirements(self):
        self.register()
        self.commit("inventory_checks", Result({"ok": True}),
                    override={"inventory": self.refs["inventory"], "intake": {"attempt": "other"}})
        self.assertNotIn("inventory", self.read())
        self.store.invalidate("inventory", "fixture")
        self.register(origin={"kind": "inherited"})
        self.commit("inventory_checks", Result({"ok": True}))
        self.assertNotIn("inventory", self.read())

    def test_live_findings_are_deduplicated_rebound_then_withdrawn_after_repair(self):
        self.register()
        self.commit("inventory_checks", Result({"ok": True}))
        finding = {"node": "n", "kind": "statement", "claim": "Check quantifier order."}
        review = self.commit("graph_review", Result({"findings": [finding, finding]}, outcome="needs_revision",
                                                   session_id="fixture-reader"))
        current = self.read()
        self.assertEqual(len(current["feedback"]), 1)
        self.assertEqual(current["feedback"][0]["reason"], finding["claim"])
        self.store.invalidate("inventory", "fixture", review=review)
        routed = self.read()
        self.assertNotIn("inventory", routed)
        self.assertEqual(current["feedback"], routed["feedback"])
        self.assertEqual(current["evidence"], routed["evidence"])
        self.register()
        self.assertFalse(self.read()["feedback"])
        self.store.invalidate("inventory", "new unrelated edit")
        self.assertFalse(self.read()["feedback"])

    def test_synthetic_or_unrelated_advice_is_excluded(self):
        key = "early-statement/fixture/direct"
        self.commit(key, Result({"reason": "synthetic"}, outcome="needs_revision",
                                synthetic=True, session_id="fixture-synthetic"))
        self.assertFalse(self.read()["feedback"])
        self.store.invalidate(key, "fixture reset")
        self.commit(key, Result({"reason": "unrelated"}, outcome="needs_revision",
                                session_id="fixture-revision"), override={"intake": {"attempt": "old"}})
        self.assertFalse(self.read()["feedback"])

    def test_module_edit_removes_advice_without_a_ledger_event(self):
        source = self.project / "Main.lean"
        source.write_text("def fixture : Nat := 1")
        reading = {"declaration": "fixture", "assessment": "different", "reason": "Fixture concern."}
        self.commit("early_statement_review", Result({
            "available": True, "file": "Main.lean", "module": "Main",
            "source_sha256": file_binding(source)["sha256"], "intake_sha256": self.edition,
            "observations": [reading, {**reading, "assessment": "consistent", "reason": "Fixture positive."}]},
            session_id="fixture-module-review"))
        self.assertTrue(inbox.publish(self.work, self.run, self.edition))
        path = self.work / "author-inbox.json"
        self.assertEqual([f["reason"] for f in load_json(path)["feedback"]], [reading["reason"]])
        self.assertNotIn("consistent", path.read_text())
        source.write_text("def fixture : Nat := 2")
        self.assertTrue(inbox.publish(self.work, self.run, self.edition))
        self.assertFalse(load_json(path)["feedback"])
        self.assertFalse(inbox.publish(self.work, self.run, self.edition))

    def test_concurrent_invalidation_cannot_leave_mixed_edition(self):
        self.register()
        self.commit("inventory_checks", Result({"ok": True}))
        with patch.object(inbox, "latest_author_brief", side_effect=lambda *_: self.store.invalidate("inventory", "edit")):
            self.assertNotIn("inventory", self.read())
