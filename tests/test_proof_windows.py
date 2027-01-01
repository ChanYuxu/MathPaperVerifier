"""Synthetic compiler receipts exercise scheduling only, never acceptance."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mathpaperverifier.components.nodes import changed_proof_evidence
from mathpaperverifier.core.author_reuse import prepared_paper_proofs, statement_history_covered
from mathpaperverifier.core.contracts import digest, write_json
from mathpaperverifier.core.fidelity import dependency_receipt
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.core.proof_base import shared_base_ready
from mathpaperverifier.core.proof_impact import proof_targets as affected_writers
from mathpaperverifier.core.rolling import rebatch
from mathpaperverifier.core.store import Store
from mathpaperverifier.runtime.engine import tasks_from_store
from mathpaperverifier.workflow import paper_tasks
from test_adaptive_dispatch import finish, install, partitions, setup


def receipt(root, key, data):
    files = tree_manifest(root)
    return {"attempt": key, "artifact": str(root), "manifest": {"files": files, "sha256": digest(files)},
            "result": {"data": data, "outcome": "complete", "session_id": "fixture-" + key, "synthetic": True}}


def reference(receipt):
    return {"attempt": receipt["attempt"], "manifest_sha256": receipt["manifest"]["sha256"]}


class PreparedWindows(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.store = Store(root)
        self.store.initialize(paper_tasks("agent", documentary_author="agent", primary_author="agent"))
        plan, config = setup(size=24)
        for node in plan["nodes"]:
            node.update(scope_role="target")
        plan["nodes"][0].update(proof_steps=[{"id": "s", "premises": []}],
                                required_checks=[{"id": "g", "kind": "proof_step"}])
        inv = {"nodes": plan["nodes"], "premises": [], "citation_uses": []}
        plan["binding"] = digest(inv)
        self.plan = plan
        self.cfg = install(self.store, plan, {**config, "author_mode": "continuous"}, "first")
        self.jobs = tasks_from_store(self.store)
        self.parts = partitions(self.jobs)
        self.author = next(k for k in self.jobs if "/statement:" in k)
        self.check = next(k for k in self.jobs if "/statement_check:" in k)
        writer, compiler = root / "writer", root / "compiler"
        (writer / "project").mkdir(parents=True)
        (writer / "project/Sec.lean").write_text("-- synthetic fixture")
        write_json(writer / "controller-context.json", {"task": self.jobs[self.author].json(), "context": {"rework": []}})
        names = plan["order"]
        maps = [{"node": n, "status": "proved", "proof": n, "statement": n, "file": "Sec.lean",
                 "start_line": 1, "end_line": 1, "construction": None, "conditional_goal": None,
                 "conditional_parameters": [], "conditional_proof": None} for n in names]
        step = {"node": "n0", "step": "s", "file": "Sec.lean", "declarations": ["n0"], "explanation": "fixture"}
        candidate = {"project": "project", "modules": ["Sec"], "mappings": maps, "proof_steps": [step],
                     "local_checks": [{"id": "g", "goal": "n0", "proof": "n0", "outcome": "proved"}],
                     "local_contexts": [{"id": "g", "premises": []}], "local_goals": [{"id": "g", "goal": "n0"}],
                     "repairs": []}
        self.done = {"inventory": receipt(root / "inv", "inv", inv), "node_plan": receipt(root / "plan", "plan", plan),
                     self.author: receipt(writer, "author", candidate)}
        write_json(compiler / "controller-context.json", {"task": self.jobs[self.check].json(),
                   "inputs": {k: reference(v) for k, v in self.done.items()}})
        steps = [{"node": "n0", "step": "s", "mapping": step, "source_sha256": "step", "owner": "n0",
                  "start_offset": 0, "end_offset": 1}]
        graph, uses = {n: {} for n in names}, {"n0/s": {}}
        proofs = {n: digest(n) for n in names}
        normalized = [dict(row, proof_file="Sec.lean") for row in maps]
        checked = {"ok": True, "mappings": normalized, "source_manifest": tree_manifest(writer / "project"),
                   "open_contexts": [], "conditional_targets": [], "proof_step_bindings": steps,
                   "node_bindings": {n: {"statement": n, "statement_code": n, "proof": n, "proof_code": n,
                                         "environment": {"sha256": "same"}} for n in names},
                   "proof_binding": {"declarations": proofs, "sha256": digest(proofs)},
                   "checked_certificates": deepcopy(candidate["local_checks"]), "local_bindings": {"g": {"goal": "n0"}},
                   "source_dependency_comparison": graph, "step_dependency_comparison": uses,
                   "dependency_receipt": dependency_receipt(inv, graph, uses, steps, normalized),
                   "audit_summary": {"modules": ["Sec"], "used_axioms": [], "inspected_declarations": len(names),
                                     "local_declarations": len(names), "certificates": 1},
                   "review_inputs": {"schema": "compiled-review-inputs/1", "build_config": "fixture", "nodes": {
                       n: {"status": "proved", "context": n, "proof": n, "interface": n, "repairs": {}} for n in names}}}
        self.done[self.check] = receipt(compiler, "compiled", checked)
        self.checked = checked

    def release(self):
        _, reviewers = self.parts[0]
        self.done[reviewers[0]] = receipt(self.store.run / "direct", "direct", {"verdict": "passed"})
        self.assertFalse(rebatch(self.store, self.plan, self.cfg, self.done))
        self.done[reviewers[1]] = receipt(self.store.run / "round", "round", {"verdict": "passed"})
        self.assertTrue(rebatch(self.store, self.plan, self.cfg, self.done))
        jobs = tasks_from_store(self.store)
        first = next(j for j in jobs.values() if j.role == "proofs" and j.options["queue_after"] == self.author)
        second = next(j for j in jobs.values() if j.role == "proofs" and j.options["queue_after"] == first.id)
        return jobs, first, second

    def test_only_a_complete_checked_tree_can_share_the_base(self):
        def eligible(done):
            return shared_base_ready(self.plan, done, self.author, self.check)
        self.assertTrue(eligible(self.done))
        for edit in [lambda a, c: a["repairs"].append({}), lambda a, c: a["proof_steps"].clear(),
                     lambda a, c: c["audit_summary"]["used_axioms"].append("sorryAx"),
                     lambda a, c: c["source_manifest"].clear(), lambda a, c: c["proof_step_bindings"].clear(),
                     lambda a, c: c["node_bindings"].pop("n23"), lambda a, c: c.update(ok=False),
                     lambda a, c: c["open_contexts"].append("g"), lambda a, c: a["local_checks"].clear(),
                     lambda a, c: c["checked_certificates"][0].update(outcome="refuted"),
                     lambda a, c: c["mappings"][-1].update(status="pending"),
                     lambda a, c: c["review_inputs"]["nodes"]["n23"].update(proof=None)]:
            saved = deepcopy(self.done)
            edit(saved[self.author]["result"]["data"], saved[self.check]["result"]["data"])
            self.assertFalse(eligible(saved))
        self.done[self.author]["attempt"] = "replaced"
        self.assertFalse(eligible(self.done))

    def test_only_writer_order_is_dropped_and_checks_stay_independent(self):
        jobs, first, second = self.release()
        self.assertEqual(second.options["base_job"], self.author)
        self.assertNotIn(first.id, second.dependencies)
        self.assertLessEqual({self.author, self.check, *second.options["local_statement_reviews"]}, set(second.dependencies))
        merges = sorted((t for t in jobs.values() if t.options.get("phase") == "proof"),
                        key=lambda t: t.options["merge_index"])
        self.assertIn(merges[0].id, merges[1].dependencies)
        self.assertIn(self.author, jobs["archive_precheck"].dependencies)
        self.assertTrue(all(set(m.options["review_jobs"]) <= set(m.dependencies) for m in merges))
        aid = finish(self.store, second)
        reopened = self.store.invalidate(first.id, "unrelated objection")
        self.assertIn(merges[1].id, reopened)
        self.assertNotIn(second.id, reopened)
        self.assertEqual(self.store.completed()[second.id]["attempt"], aid)
        self.assertFalse(rebatch(self.store, self.plan, self.cfg, self.done))

    def test_incomplete_replacement_restores_the_author_chain_and_keeps_attempts(self):
        _, first, second = self.release()
        aid = finish(self.store, first)
        self.store.invalidate(self.author, "different statement")
        self.checked["open_contexts"] = ["g"]
        self.assertTrue(rebatch(self.store, self.plan, self.cfg, self.done))
        restored = tasks_from_store(self.store)
        self.assertIn(first.id, restored[second.id].dependencies)
        self.assertNotIn("shared_proof_base", restored[second.id].options)
        self.assertIn(first.id, restored["archive_precheck"].dependencies)
        self.assertEqual(self.store.attempts(only=first.id)[0]["id"], aid)
        self.assertEqual(len(self.store.events(kind="proof_chain_restored")), 1)

    def test_unchecked_or_custom_compilation_keeps_the_writer_chain(self):
        for key in self.parts[0][1]:
            self.done[key] = receipt(self.store.run / "review", key, {"verdict": "passed"})
        plugin = {**self.cfg, "component_bindings": {"lean.audit": "plugin"}}
        self.assertFalse(rebatch(self.store, self.plan, plugin, self.done))
        self.checked["ok"] = False
        self.assertFalse(rebatch(self.store, self.plan, self.cfg, self.done))
        self.assertEqual(tasks_from_store(self.store), self.jobs)

    def test_actual_lean_consumer_rebases_on_validated_preceding_merge(self):
        jobs, first, second = self.release()
        source = first.options["target_nodes"][0]
        consumer = second.options["target_nodes"][0]
        # A new compiler edge from a previously revised proof window.
        key = next(t.id for t in jobs.values() if t.options.get("project_job") == second.id)
        extra = {"source_dependency_comparison": {consumer: {source: {"alignment": {"observed": ["proof"]}}}}}
        self.done[key] = receipt(self.store.run / "audit", "audit", extra)
        rows = self.store.jobs(with_results=False)
        next(row for row in rows if row["id"] == key)["state"] = "done"
        review = {}
        with patch.object(self.store, "completed", side_effect=lambda only: {k: self.done[k] for k in only}):
            targets = affected_writers(self.store, rows, [source], [first.id], review)
        self.assertCountEqual(targets, [first.id, second.id])
        self.assertEqual(review["proof_impact"]["paths"][consumer], [source, consumer])
        rebased = tasks_from_store(self.store)[second.id]
        parent = next(t.id for t in jobs.values() if t.options.get("candidate_job") == first.id)
        self.assertEqual(rebased.options["base_job"], parent)
        self.assertIn(parent, rebased.dependencies)
        self.assertNotIn("shared_proof_base", rebased.options)
        self.assertNotIn("queue_after", rebased.options)
        self.assertFalse(rebatch(self.store, self.plan, self.cfg, self.done))
        self.assertEqual(tasks_from_store(self.store)[second.id], rebased)

    def test_blind_only_return_needs_a_fresh_matching_review(self):
        jobs, first, _ = self.release()
        reviewer = next(k for k in self.parts[0][1] if k.endswith("/round-trip"))
        reader = jobs[reviewer].options["input_aliases"]["backtranslation"]
        finish(self.store, jobs[reader])
        owner = self.store.completed()[reader]
        path = self.store.run / "round"
        write_json(path / "controller-context.json", {"task": jobs[reviewer].json(),
                   "inputs": {reader: reference(owner), self.check: reference(self.done[self.check])}})
        self.done[reviewer] = receipt(path, "next", {"verdict": "passed", "findings": []})
        review = {"task": reviewer, "artifact": "archive/earlier", "mathematical_rework_nodes": ["n0"],
                  "mathematical_rework_nodes_by_category": {"backtranslation": ["n0"]}}
        context = SimpleNamespace(run=self.store.run, work=self.store.run / "proof", emit=lambda *_: None,
                                  config={"rework": [{"review": review, "target": reader}]},
                                  inputs={**self.done, "statements": self.done[self.author],
                                          "interface_checks": self.done[self.check]})
        self.assertTrue(statement_history_covered(first, context))
        self.assertTrue(prepared_paper_proofs(first, context).origin["same_run_prepared_proofs"])
        review["mathematical_rework_nodes_by_category"]["statement"] = ["n0"]
        self.assertFalse(statement_history_covered(first, context))
        del review["mathematical_rework_nodes_by_category"]["statement"]
        self.store.invalidate(reader, "another reading")
        self.assertFalse(statement_history_covered(first, context))

    def test_merge_guards_both_previous_helpers_and_incoming_step_evidence(self):
        current = deepcopy(self.checked)
        def changes():
            return changed_proof_evidence(self.checked, self.checked, current, {"n1"}, {"n0"})
        self.assertEqual(changes(), [])
        current["proof_step_bindings"][0]["mapping"]["explanation"] = "different argument"
        current["review_inputs"]["nodes"]["n1"]["context"] = "another local proof"
        self.assertCountEqual(changes(), ["n1", "n0"])
