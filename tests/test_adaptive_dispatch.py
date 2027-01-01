"""Exercise the actual SQLite transitions as well as the pure scheduling functions."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mathpaperverifier.core.contracts import ContractError, Result, Task, digest
from mathpaperverifier.core.rolling import rebatch, required_reviews, ready_groups, proof_windows, stable_groups
from mathpaperverifier.core.store import Store
from mathpaperverifier.runtime import branch_reviews
from mathpaperverifier.runtime.engine import tasks_from_store
from mathpaperverifier.workflow import expand_sections, paper_tasks


def setup(group="a", *, chain=False, size=40):
    nodes = [{"id": "n" + str(i), "section": "s", "proof_section": None, "kind": "lemma",
              "statement_dependencies": ["n" + str(i-1)] if i and chain else [], "proof_dependencies": [],
              "context_dependencies": [], "required_checks": [], "proof_steps": []} for i in range(size)]
    plan = {"binding": group * 64, "order": [n["id"] for n in nodes], "nodes": nodes, "module_layout": {"s": "Sec.lean"}}
    config = {"execution_granularity": "paper", "execution_profile": "prompt-paced", "role_bindings": {},
              "component_bindings": {}, "agent_component": "agent", "parallel_statement_review": True,
              "review_parallelism": 5, "workers": 10, "process_workers": 10, "primary_draft_seconds": 1500,
              "early_citation_sources": True, "written_proof_audit_seconds": 1200}
    return plan, config


def install(store, plan, config, attempt):
    ns = store.plan_namespace(plan["binding"], attempt)
    cfg = {**config, "_node_namespace": ns}
    tasks, gates = expand_sections(plan, cfg)
    store.install_plan(plan["binding"], tasks, gates, namespace=ns)
    return cfg


def partitions(tasks):
    parts = {}
    for job in tasks.values():
        if job.role == "statement_review":
            parts.setdefault(tuple(job.options["target_nodes"]), []).append(job.id)
    return list(parts.items())


def finish(store, task, *, outcome="complete"):
    aid = store.claim(task, {})
    store.commit(task, aid, Result({"findings": []}, outcome=outcome, synthetic=True, session_id="fixture-" + aid),
                 "artifact/" + aid, {"sha256": digest({}), "files": {}})
    return aid


class Dispatch(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name))
        self.store.initialize(paper_tasks("agent", documentary_author="agent"))
        self.plan, self.config = setup()
        self.store.invalidate("inventory", "unclaimed placeholder before the first graph")
        self.cfg = install(self.store, self.plan, self.config, "first")
        self.jobs = tasks_from_store(self.store)
        self.parts = partitions(self.jobs)
        self.check = next(k for k in self.jobs if "/statement_check:" in k)

    def test_reorder_after_frontier_changes_while_preserving_claimed_writer(self):
        self.store.invalidate(self.check, "unclaimed author after Step 3 revision")
        finish(self.store, self.jobs[self.check])
        done = self.store.completed()
        for job in self.parts[2][1]:
            self.assertFalse(rebatch(self.store, self.plan, self.cfg, done))
            finish(self.store, self.jobs[job])
            done = self.store.current_receipts(self.store.frontier_state(), done)
        self.assertTrue(rebatch(self.store, self.plan, self.cfg, done))
        tasks = tasks_from_store(self.store)
        first, = [t for t in tasks.values() if t.role == "proofs" and set(t.options["local_statement_reviews"]) <= done.keys()]
        self.assertEqual(first.options["target_nodes"], list(self.parts[2][0]))
        attempt = finish(self.store, first)
        for i in [0, 3]:
            for job in self.parts[i][1]:
                finish(self.store, self.jobs[job])
        self.assertTrue(rebatch(self.store, self.plan, self.cfg, self.store.completed()))
        after = tasks_from_store(self.store)
        self.assertEqual(tasks[first.id], after[first.id])
        self.assertEqual(self.store.completed()[first.id]["attempt"], attempt)
        second, = [t for t in after.values() if t.role == "proofs" and t.options["base_job"] == first.id]
        self.assertEqual(second.options["target_nodes"], list(self.parts[0][0] + self.parts[3][0]))
        self.assertEqual({k: v for k, v in self.jobs.items() if "/written_review:" in k},
                         {k: v for k, v in after.items() if "/written_review:" in k})
        for role in ("proofs", "proof_review"):
            all_targets = [n for t in after.values() if t.role == role for n in t.options["target_nodes"]]
            self.assertCountEqual(all_targets, self.plan["order"])
        for name in ("proofs", "proof_review", "archive_precheck", "proof_checks"):
            self.assertLessEqual(set(after[name].dependencies), after.keys())
        self.assertNotIn("proof_checks", after["archive_precheck"].dependencies)
        self.assertIn("proof_checks", after["citation_checks"].dependencies)
        self.assertIn("proof_review", after["acceptance"].dependencies)
        self.assertFalse(rebatch(self.store, self.plan, self.cfg, self.store.completed()))
        self.assertEqual(len(self.store.events(kind="proof_frontier_rebatched")), 2)

    def test_pending_file_move_coalesces_exactly_touching_files_and_transitive_children(self):
        plan, _ = setup(size=8)
        nodes = plan["nodes"]
        plan["module_layout"] = {s: s + ".lean" for s in "abcd"}
        for node, section in zip(nodes, "dabbdddc"):
            node["section"] = section
        nodes[3].update(proof_section="c")
        nodes[4].update(kind="definition", statement_dependencies=["n2"])
        nodes[5].update(context_dependencies=["n4"])
        groups = [["n0"], ["n1", "n2", "n3", "n5", "n6"], ["n7"]]
        checked = {"mappings": [{"node": "n3", "status": "proved", "proof_file": "b.lean"},
                                {"node": "n2", "status": "proved", "proof_file": "a.lean"}]}
        kept = stable_groups(plan, groups, groups[:1], checked)
        self.assertEqual(kept, [["n0"], ["n6"], ["n1", "n2", "n3", "n5", "n7"]])
        reviews = {n["id"]: [n["id"] + "r"] for n in nodes}
        windows = proof_windows(plan, [{"nodes": sum(groups, [])}], reviews, groups=kept)
        self.assertIn("n4r", windows[-1]["required_reviews"])
        self.assertNotIn("n7r", windows[1]["required_reviews"])
        self.assertEqual(stable_groups(plan, groups, groups[:1], {}), groups)
        checked["mappings"][0]["proof_file"] = "c.lean"
        self.assertEqual(stable_groups(plan, groups, groups[:1], checked), groups)

    def test_checked_move_defers_unsafe_first_window_until_all_its_reviewers_finish(self):
        self.store.invalidate(self.check, "before a checked move")
        finish(self.store, self.jobs[self.check])
        for key in self.parts[2][1]:
            finish(self.store, self.jobs[key])
        done = self.store.completed()
        done[self.check]["result"]["data"]["mappings"] = [
            {"node": self.parts[2][0][0], "status": "proved", "proof_file": "Earlier.lean"}]
        self.assertTrue(rebatch(self.store, self.plan, self.cfg, done))
        writers = [t for t in tasks_from_store(self.store).values() if t.role == "proofs"]
        self.assertEqual([w.options["target_nodes"] for w in writers], [self.plan["order"]])
        self.assertTrue(set(writers[0].options["local_statement_reviews"]) - set(done))
        self.assertFalse(rebatch(self.store, self.plan, self.cfg, done))

    def test_invalidation_is_not_permission_to_move_a_previously_claimed_job(self):
        first = next(t for t in self.jobs.values() if t.role == "proofs")
        finish(self.store, first)
        self.store.invalidate(first.id, "amend this proof")
        done = {self.check, *(key for _, keys in self.parts for key in keys)}
        self.assertFalse(rebatch(self.store, self.plan, self.cfg, done))
        self.assertEqual(tasks_from_store(self.store)[first.id], first)
        self.assertEqual(len(self.store.attempts(only=first.id)), 1)

    def test_same_graph_reactivation_keeps_rebatched_history_and_uses_fresh_namespace(self):
        done = {self.check, *self.parts[2][1]}
        self.assertTrue(rebatch(self.store, self.plan, self.cfg, done))
        prior = next(t for t in tasks_from_store(self.store).values() if t.role == "proofs")
        aid = finish(self.store, prior)
        self.store.invalidate("inventory", "B")
        install(self.store, setup("b")[0], self.config, "second")
        self.store.invalidate("inventory", "A again")
        cfg = install(self.store, self.plan, self.config, "third")
        self.assertNotEqual(cfg["_node_namespace"], self.cfg["_node_namespace"])
        self.assertEqual(cfg, install(self.store, self.plan, self.config, "resume"))
        self.assertNotIn(prior.id, tasks_from_store(self.store))
        self.assertEqual(self.store.attempts(only=prior.id)[0]["id"], aid)

    def test_one_reader_adverse_outcome_and_rebase_cannot_deadlock(self):
        merge = next(j for j in self.jobs.values() if j.options.get("phase") == "proof" and j.options["merge_index"] == 0)
        self.assertEqual(len(merge.options["review_jobs"]), 1)
        key = merge.options["review_job"]
        finish(self.store, self.jobs[key], outcome="needs_revision")
        pending = list(branch_reviews.pending(self.store.run, self.store, self.store.jobs(with_results=False), self.jobs))
        self.assertEqual([entry[0].id for entry in pending], [key])
        owner = merge.options["candidate_job"]
        self.store.rebase_branch(owner, "statements")
        writer = tasks_from_store(self.store)[owner]
        self.assertNotIn("statements", writer.options["input_aliases"])
        self.assertIn("statements", writer.dependencies)
        self.assertEqual(writer.options["base_job"], "statements")

    def test_closed_transitive_statement_proof_and_context_chain(self):
        plan, config = setup(chain=False, size=5)
        plan["nodes"][1].update(kind="definition", statement_dependencies=["n0"])
        plan["nodes"][2]["proof_dependencies"] = ["n1"]
        plan["nodes"][3]["context_dependencies"] = ["n2"]
        reviews = {key: [key+"d", key+"r"] for key in plan["order"]}
        self.assertEqual(len(required_reviews(plan, reviews)["n3"]), 8)
        done = {k for v in reviews.values() for k in v} - {"n1r"}
        self.assertEqual(ready_groups(plan, reviews, done, []), [["n0", "n4"], ["n2", "n3"]])
        for invalid in ([["n0","n2","n3"]], [["n2","n3","n0","n4"]], [["n0","n2","n3","n4","n2"]]):
            with self.assertRaises(ContractError):
                proof_windows(plan, [{"nodes": ["n0", "n2", "n3", "n4"]}], reviews, groups=invalid)
        config["component_bindings"]["lean.audit"] = "plugin.audit"
        self.assertNotIn("archive_precheck", expand_sections(plan, config)[1])

    def test_cached_receipt_drops_reopened_version_and_matches_new_publication(self):
        task = self.jobs[self.check]
        finish(self.store, task)
        old = self.store.current_receipts(self.store.frontier_state(), {})
        self.store.invalidate(task.id, "replace")
        self.assertEqual(self.store.current_receipts(self.store.frontier_state(), old), {})
        finish(self.store, task)
        now = self.store.current_receipts(self.store.frontier_state(), old)
        self.assertNotEqual(old[task.id]["attempt"], now[task.id]["attempt"])
        self.assertEqual(now, self.store.completed())
        self.assertEqual(branch_reviews.rework_feedback(self.store.events(kind="rework"), task.id),
                         branch_reviews.rework_feedback(self.store.rework_instructions(), task.id))
