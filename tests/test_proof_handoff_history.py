"""A statement correction is distinct from a proof rework request."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from mathpaperverifier.core.author_reuse import statement_history_covered
from mathpaperverifier.core.contracts import Task, write_json
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.core.store import Store


class PriorStatementCorrections(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        Store(root).initialize([
            Task("check", "audit", 3),
            Task("direct", "agent", 3, ("check",), "statement_review"),
            Task("peer", "agent", 3, ("check",), "statement_review"),
            Task("different", "agent", 3, ("other",), "statement_review"),
            Task("proof", "agent", 4, ("check",), "proof_review"),
        ])
        self.task = SimpleNamespace(options=dict(
            rolling_author=True, local_statement_reviews=["direct"],
            input_aliases={"statements": "writer", "interface_checks": "check"}))
        self.path = root / "archive" / "controller-context.json"
        self.path.parent.mkdir()
        self.context = SimpleNamespace(run=root, config={}, inputs={
            "statements": {"artifact": str(self.path.parent)},
            "interface_checks": {"result": {"data": {"ok": True}}},
        })

    def bind(self, peer="peer", target="writer"):
        history = [{"target": "writer", "review": {"task": "check"}},
                   {"target": target, "review": {"task": "direct", "peer_reviews": [{"task": peer}]}}]
        self.context.config["rework"] = history
        write_json(self.path, {"task": {"id": "writer", "stage": 3}, "context": {"rework": history}})
        self.context.inputs["statements"]["manifest"] = {"files": tree_manifest(self.path.parent)}

    def test_own_repaired_statement_with_same_compiler_and_peers(self):
        self.bind()
        self.assertTrue(statement_history_covered(self.task, self.context))
        self.context.inputs["interface_checks"]["result"]["data"]["ok"] = False
        self.assertFalse(statement_history_covered(self.task, self.context))

    def test_late_or_modified_context_cannot_skip_a_turn(self):
        self.bind()
        self.context.config["rework"][1]["event"] = 82
        self.assertFalse(statement_history_covered(self.task, self.context))
        self.bind()
        self.path.write_text("{}")
        self.assertFalse(statement_history_covered(self.task, self.context))

    def test_other_reviews_or_other_targets_still_need_an_author(self):
        for peer in ("different", "proof", "unknown"):
            self.bind(peer)
            self.assertFalse(statement_history_covered(self.task, self.context))
        self.bind(target="proof")
        self.assertFalse(statement_history_covered(self.task, self.context))
