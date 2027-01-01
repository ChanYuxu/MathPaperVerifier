"""Regression boundaries for the shared task builder and evidence primitives."""
from contextvars import ContextVar
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase

from mathpaperverifier.components.worker_tools import stage_tool
from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.files import read_json_at, receipt_json, tree_manifest
from mathpaperverifier.core.traversal import reachable, walk
from mathpaperverifier.runtime.process import background_monitor
from mathpaperverifier.runtime.usage import observed_usage
from mathpaperverifier.workflow import expand_nodes


class Architecture(TestCase):
    def test_all_scopes_keep_local_proofs_and_independent_checks(self):
        nodes = [dict(id=name, kind=kind, section="A", proof_section="B", proof_steps=[],
                      statement_dependencies=[], context_dependencies=[], proof_dependencies=[],
                      required_checks=checks) for name, kind, checks in (
            ("D", "definition", []), ("W", "definition", [{"kind": "well_defined"}]), ("T", "theorem", []))]
        plan = dict(nodes=nodes, binding="1" * 64, order=["D", "W", "T"], module_layout={"A": "A.lean", "B": "B.lean"})
        for mode in ("node", "section", "paper"):
            with self.subTest(mode=mode):
                tasks, gates = expand_nodes(plan, dict(execution_granularity=mode, role_bindings={},
                    component_bindings={"lean.audit": "custom"}, agent_component="worker", workers=4,
                    review_parallelism=2, parallel_statement_review=True))
                for role in ("statements", "backtranslation", "statement_review", "proofs", "proof_review"):
                    expected = {"W", "T"} if role.startswith("proof") else {"D", "W", "T"}
                    self.assertEqual(expected, {n for t in tasks if t.role == role for n in t.options["target_nodes"]})
                for task in tasks:
                    if task.component == "custom":
                        self.assertEqual("lean.audit", task.options["capability"])
                    if task.role == "proofs":
                        self.assertEqual(task.options["planned_file"], "B.lean")
                    if task.component == "nodes.merge":
                        self.assertIn(task.options["review_job"], task.dependencies)
                        self.assertIn(task.id, gates[task.options["phase"] + "s"])

    def test_closed_cycles_and_unknown_dependency(self):
        graph = {"A": ["B", "C"], "B": ["A"], "C": ["C", "B"]}
        self.assertEqual(list(walk(["A"], graph.__getitem__)), ["A", "C", "B"])
        self.assertEqual(reachable(["A"], graph.__getitem__), set(graph))
        with self.assertRaises(KeyError):
            reachable(["missing"], graph.__getitem__)

    def test_verified_and_untrusted_reads_remain_distinct(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "check.json"
            path.write_text("{}")
            record = {"artifact": tmp, "manifest": {"files": tree_manifest(root)}}
            self.assertEqual(receipt_json(record, path.name, "changed "), {})
            path.write_text("[]")
            self.assertEqual(read_json_at(root, path.name), [])
            with self.assertRaisesRegex(ContractError, "changed check"):
                receipt_json(record, path.name, "changed ")
            with self.assertRaises(ContractError):
                read_json_at(root, "../outside")
            self.assertEqual(observed_usage(root), {})
            (root / "usage-observation.json").write_text('{"x":0,"x":1}')
            with self.assertRaises(ContractError):
                observed_usage(root)
            with self.assertRaises(KeyError):
                stage_tool(root, "../outside")

    def test_monitor_finishes_after_join_on_failure(self):
        token = ContextVar("scope", default="isolated")
        token.set("author")
        for inherit in (True, False):
            stop, events = Event(), []

            def observe():
                if stop.wait(5):
                    events.append(token.get())

            with self.assertRaisesRegex(RuntimeError, "cancel"):
                with background_monitor("test", observe, stop, inherit=inherit, finish=lambda: events.append("joined")):
                    raise RuntimeError("cancel")
            self.assertEqual(events, ["author" if inherit else "isolated", "joined"])
