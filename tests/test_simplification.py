"""Invariants at the shared code paths. Synthetic fixtures never certify a paper."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from fixture_support import inventory
from mathpaperverifier.components import lean, source
from mathpaperverifier.core.contracts import ContractError, digest, digest_without, index_by_id, load_json
from mathpaperverifier.core.policy import unique
from mathpaperverifier.core.review_reuse import downstream_nodes, repair_review_nodes


class SharedRules(TestCase):
    def test_lookup_is_not_validation(self):
        rows = [{"id": "D", "version": i} for i in (1, 2)]
        self.assertIs(index_by_id(rows)["D"], rows[-1])
        with self.assertRaises(ContractError):
            unique(rows)
        record = {"sha256": "previous", "rows": rows, "data": {"sha256": "nested"}}
        self.assertEqual(digest_without(record, "sha256"), digest(dict(rows=rows, data=record["data"])))
        self.assertEqual(record["sha256"], "previous")

    def test_context_edges_are_only_added_for_repair_review(self):
        def node(key, statement="", proof="", context=""):
            return dict(id=key, statement_dependencies=list(statement), proof_dependencies=list(proof),
                        context_dependencies=list(context))

        paper = {"nodes": [node("C", proof="B"), node("A", statement="C"), node("B", statement="A"),
                           node("D", context="B"), node("E", proof="D"), node("F")]}
        self.assertEqual(downstream_nodes(paper, ["A"]), set("ABC"))
        self.assertEqual(repair_review_nodes(paper, [{"node": "A", "affected_nodes": []}]), set("ABCDE"))
        self.assertEqual(repair_review_nodes(paper, []), set())

    def test_frozen_steps_bind_by_node_and_step_and_reject_changed_text(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "T.lean"
            path.write_text("-- moved\nexact h\n")
            row = {"node": "T", "step": "s", "owner": "p", "start_offset": 0, "end_offset": 0,
                   "source_sha256": digest("exact h")}
            prior = [dict(row, node="D", owner="another"), row]
            task = SimpleNamespace(options={"rebind_locations": True, "step_bindings": prior})
            args = (task, SimpleNamespace(work=root),
                    {"proof_steps": [{"node": "T", "step": "s", "declarations": ["p"]}]},
                    {"T": {"proof": "p"}}, {"p": {"source_file": path.name, "source_range": [2, 0, 2, 7]}},
                    root, "proof")
            self.assertEqual(lean._bind_proof_steps(*args)[0]["mapping"]["start_line"], 2)
            path.write_text("-- moved\nexact g\n")
            with self.assertRaisesRegex(ContractError, "actual source fragment"):
                lean._bind_proof_steps(*args)

    def test_preflight_and_controller_keep_earlier_evidence_on_failure(self):
        with TemporaryDirectory() as folder:
            events, changes = [], {}
            context = SimpleNamespace(work=Path(folder), emit=lambda *args: events.append(args))
            with patch.object(source, "derive_clause_checks", return_value=["test"]), \
                 patch.object(source, "derive_local_reference_targets", side_effect=ContractError("ambiguous")):
                with self.assertRaisesRegex(ContractError, "ambiguous"):
                    source.derive_registry(inventory(), context.work, [], changes=changes, context=context)
            self.assertEqual(changes, {"derived_clause_checks": ["test"], "derived_proof_edges": []})
            self.assertEqual(load_json(context.work / "derived-clause-checks.json"), ["test"])
            self.assertEqual(events, [("source_clause_checks_derived", {"checks": 1})])
