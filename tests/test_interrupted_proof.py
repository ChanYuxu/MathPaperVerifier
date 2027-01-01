from copy import deepcopy
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from mathpaperverifier.components import interrupted_proof as draft
from mathpaperverifier.core.contracts import Context, Task, digest, load_json, write_json
from mathpaperverifier.core.store import Store


class ProofCheckpointTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "run"
        self.job = Task("proof:T", "codex.exec", 4, role="proofs", options={
            "target_nodes": ["T"], "local_statement_reviews": ["review"], "base_job": "statement",
            "planned_files": {"s": "PaperOrder/T.lean"},
            "input_aliases": {"statements": "statement", "interface_checks": "check"}})
        self.store = Store(self.root)
        self.store.initialize([self.job])
        self.inputs = {key: {"attempt": key, "manifest": {"sha256": key}, "result": {"data": {}}}
                       for key in ("intake", "inventory", "node_plan", "review", "interface_checks", "check", "statement", "statements")}
        self.inputs["inventory"]["result"]["data"] = {"nodes": [
            {"id": n, "statement_dependencies": ["D"] if n == "T" else [], "proof_dependencies": [],
             "context_dependencies": []} for n in ["D", "T", "other"]]}
        self.inputs["review"]["result"]["data"] = {"verdict": "passed", "findings": [], "checks": [
            {"item": "T", "aspect": "statement", "decision": "consistent"}]}
        self.inputs["interface_checks"]["result"]["data"] = {
            "ok": True, "review_inputs": {"build_config": "build", "schema": "compiled-review-inputs/1",
                "nodes": {n: {"interface": n, "proof": n, "context": n, "status": "defined", "repairs": {}} for n in ("T", "D")}},
            "node_bindings": {n: {"environment": {"sha256": "env"}} for n in ("T", "D")}}
        self.plan = {"author_key": "paper", "session_id": "native", "previous_job": "statement", "request_sha256": "task"}
        self.template = {"local_contexts": [{"id": "goal", "premises": [{"id": "P", "mode": "open", "certificate": None}]}]}
        self.proposed = {"id": "goal", "premises": [{"id": "P", "mode": "established",
                         "certificate": {"id": "P", "goal": "G", "proof": "H", "outcome": "proved"}}]}
        self.handoff = {"schema": "mpv-proof-delta/1", "base_sha256": digest(self.template),
                        "interface_receipt_sha256": "interface_checks", "carried_steps": [], "checked_local_certificates": [],
                        "open_premise_uses": 1, "statement_files": {"PaperOrder/T.lean": hashlib.sha256(b"original").hexdigest()}}
        self.assignment = {"context": {"request_sha256": "user", "rework": []},
                           "inputs": {k: {"attempt": k, "manifest_sha256": k} for k in self.inputs}}

    def claim(self):
        attempt = self.store.claim(self.job, {})
        work = self.root / "work" / attempt
        (work / "project/PaperOrder").mkdir(parents=True)
        (work / "project/PaperOrder/T.lean").write_text("original")
        write_json(work / "controller-context.json", self.assignment)
        write_json(work / "checklist.json", {"target": "T"})
        return Context(self.root, work, attempt, {"author_continuation": self.plan}, self.inputs, lambda: False,
                       lambda kind, payload: self.store.event(kind, {"job": self.job.id, "attempt": attempt, **payload}))

    def prepare(self, current):
        return draft.prepare(self.job, current, self.template, self.handoff, "checklist.json")

    def stop(self, redirect=False):
        old = self.claim()
        basis, none = self.prepare(old)
        self.assertTrue(basis)
        self.assertIsNone(none)
        source = old.work / "project/PaperOrder/T.lean"
        if redirect:
            source.unlink()
            source.symlink_to(old.work / "controller-context.json")
        else:
            source.write_text("new Lean draft")
        (old.work / "project/lakefile.lean").write_text("old configuration")
        write_json(old.work / "candidate.json", {"schema": "mpv-proof-delta/1", "base_sha256": self.handoff["base_sha256"],
                                                 "updates": {"local_contexts": [self.proposed], "repairs": ["never carried"]}})
        write_json(old.work / "execution/receipt.json", {"interrupted": True, "ended": 1, "exit_code": -15})
        draft.save(old, basis, self.job, self.handoff, self.template)
        self.store.fail(self.job, old.attempt, "stopped", interrupted=True)
        return old

    def test_retry_receives_only_unaccepted_draft_after_off_scope_change(self):
        old = self.stop()
        self.assignment["context"]["rework"].append({"target": "statement", "review": {"mathematical_rework_nodes": ["other"],
            "mathematical_rework_nodes_by_category": {"statement": ["other"]}}})
        fresh = self.claim()
        _, offer = self.prepare(fresh)
        self.assertEqual(offer["attempt"], old.attempt)
        self.assertFalse(offer["publication"])
        self.assertEqual((fresh.work / offer["sources"][0]).read_text(), "new Lean draft")
        self.assertEqual(load_json(fresh.work / offer["proposal"])["local_contexts"], [self.proposed])
        self.assertEqual((fresh.work / "project/PaperOrder/T.lean").read_text(), "original")
        self.assertEqual(sorted(p.name for p in (fresh.work/"interrupted-proof-draft").rglob("*") if p.is_file()),
                         ["T.lean", "proposal.json"])
        self.assertIsNone(self.store.committed_attempt(old.attempt))

    def test_changes_to_source_control_or_author_disable_reuse(self):
        old = self.stop()
        original = self.assignment
        def signature(record, inputs, plan, handoff):
            return draft.scope_binding(self.job.json(), record, inputs, plan, handoff, {"target": "T"})
        baseline = signature(original, self.inputs, self.plan, self.handoff)
        for case in ("unknown control", "local finding", "prerequisite", "source edition", "author", "handoff"):
            with self.subTest(case=case):
                record, inputs, plan, hand = map(deepcopy, (original, self.inputs, self.plan, self.handoff))
                if case == "unknown control":
                    record["context"]["rework"].append({"review": {}})
                elif case == "local finding":
                    record["context"]["rework"].append({"review": {"mathematical_rework_nodes": ["D"]}})
                elif case == "prerequisite":
                    inputs["interface_checks"]["result"]["data"]["review_inputs"]["nodes"]["D"]["proof"] = "new"
                elif case == "source edition":
                    record["inputs"]["intake"]["manifest_sha256"] = "new"
                elif case == "author":
                    plan["session_id"] = "new"
                else:
                    hand["base_sha256"] = "new"
                self.assertNotEqual(baseline, signature(record, inputs, plan, hand))
        checkpoint = self.root/"proof-draft-checkpoints"/old.attempt/"sources/PaperOrder/T.lean"
        checkpoint.write_text("modified after interruption")
        fresh = self.claim()
        self.assertIsNone(self.prepare(fresh)[1])
        self.assertFalse((fresh.work/"interrupted-proof-draft").exists())

    def test_redirected_source_cannot_create_or_offer_a_checkpoint(self):
        self.stop(redirect=True)
        self.assertFalse(self.store.events(kind=draft.EVENT))
        self.assertIsNone(self.prepare(self.claim())[1])
