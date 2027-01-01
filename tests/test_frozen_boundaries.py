"""Failure receipts identify a real frozen boundary without inventing semantics."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mathpaperverifier.components.frozen_interfaces import definitions, source_changes, signature_changes, write_index
from mathpaperverifier.core.contracts import load_json, write_json


class FrozenBoundaries(unittest.TestCase):
    def test_generated_proof_dependency_drift_has_a_concrete_delta(self):
        from mathpaperverifier.components.lean import interface_binding
        from mathpaperverifier.components.frozen_interfaces import preview_changes
        old = {"kind": "definition", "body_dependencies": ["S._proof_1", "X"],
               "body_expr_repr": "before", "type_dependencies": ["Y"]}
        frozen = {"D": interface_binding(old)}
        self.assertEqual(preview_changes(frozen, {"D": old}), [])
        after = dict(old, body_dependencies=["h._proof_1", "X"], body_expr_repr="new")
        note, = preview_changes(frozen, {"D": after})
        self.assertEqual(note["dependencies_added"], ["h._proof_1"])
        self.assertEqual(note["dependencies_removed"], ["S._proof_1"])
        self.assertNotEqual(interface_binding(after), frozen["D"])

    def test_author_index_keeps_definitions_and_source_moves_are_only_advisory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); project = root / "approved"; project.mkdir()
            (project / "Main.lean").write_text("def item : Prop := True\ntheorem proved : item := True.intro\n")
            rows = [{"lean_name": name, "is_proof": proof, "module": "Main", "source_file": "Main.lean",
                     "source_range": [line, 0, line, end]} for name, proof, line, end in
                    [("item", False, 1, 23), ("proved", True, 2, 41)]]
            write_json(root / "catalogue.json", {"declarations": rows, "modules": ["Main"]})
            audit = {"catalogue_file": "catalogue.json", "project": "approved",
                     "mappings": [{"statement": "item"}],
                     "signature": {"sha256": "synthetic", "declarations": {"item": {}}}}
            saved = {"artifact": str(root), "result": {"data": audit}}
            self.assertEqual([r["name"] for r in definitions(saved)], ["item"])
            name = write_index(saved, root)
            index = load_json(root / name)
            self.assertEqual(index["definitions"][0]["code"], "def item : Prop := True")
            self.assertEqual(index["approved_project"], str(project.resolve()))
            moved = root / "moved"; moved.mkdir()
            (moved / "Main.lean").write_text("import Support\n")
            (moved / "Support.lean").write_text("def item : Prop := True\n")
            advisory = source_changes(saved, moved)
            self.assertEqual(advisory[0]["name"], "item")
            self.assertFalse(advisory[0]["mathematical_equivalence_decided"])

    def test_actual_frozen_diff_names_definition_environment_and_runtime_changes(self):
        before = {"declarations": {"p": {"type": "A", "body": "old"}, "unassigned": {}},
                  "environment": {"imports": {"Base": "old"}, "toolchain": "v1", "executables": {"lean": "same"}}}
        after = {"declarations": {"p": {"type": "A", "body": "new"}},
                 "environment": {"imports": {"Base": "new", "Extra": "allowed"}, "toolchain": "v2", "executables": {"lean": "same"}}}
        diff = signature_changes(before, after)
        self.assertEqual([r["name"] for r in diff["declarations"]], ["p"])
        self.assertEqual(diff["existing_imports"], ["Base"])
        self.assertEqual(diff["runtime"], ["toolchain"])
        after["declarations"]["p"] = before["declarations"]["p"]
        after["environment"] = before["environment"]
        self.assertFalse(any(signature_changes(before, after).values()))

    def test_generated_instance_binders_do_not_turn_a_module_move_into_a_math_change(self):
        from mathpaperverifier.components.lean import signature

        def expr(module, *, name=None, body_index=0, constant="Nat", binder="instImplicit"):
            generated = ('Lean.Name.mkNum (Lean.Name.mkStr (Lean.Name.mkStr '
                         f'(Lean.Name.mkNum `inst.«_@».{module} 956220446) "_hygCtx") "_hyg") 3')
            nodes = [["const", constant, []], ["bvar", body_index],
                     ["forallE", name or generated, 0, 1, "Lean.BinderInfo." + binder]]
            return json.dumps({"format": "lean-expr-dag/1", "root": 2, "nodes": nodes})

        def bind(body):
            row = {"kind": "definition", "is_proof": False, "type_expr_repr": body, "expanded_type_expr_repr": body,
                   "body_expr_repr": body, "type_dependencies": [], "body_dependencies": [], "body_type_dependencies": []}
            return signature({"item": row}, ["item"])

        before, moved = expr("Paper.Section01"), expr("Paper.Section01Interfaces")
        self.assertNotEqual(before, moved)
        self.assertEqual(bind(before), bind(moved))
        self.assertNotEqual(bind(before), bind(expr("Paper.Section01Interfaces", body_index=1)))
        self.assertNotEqual(bind(before), bind(expr("Paper.Section01Interfaces", constant="Int")))
        self.assertNotEqual(bind(before), bind(expr("Paper.Section01Interfaces", binder="implicit")))
        self.assertNotEqual(bind(expr("Paper.Section01", name="instA")), bind(expr("Paper.Section01", name="instB")))

    def test_controller_routing_failure_stops_and_preserves_actual_candidate(self):
        # A real subprocess produces a synthetic rework candidate. The program
        # must retain that receipt even if its own scheduler cannot route it.
        from mathpaperverifier.project import create, registry_for
        from mathpaperverifier.runtime.engine import Engine
        from mathpaperverifier.core.store import Store
        from fixture_support import PAPER
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); source = root / "source"; source.mkdir()
            (source / "paper.tex").write_text(PAPER)
            raw = {"title": "Synthetic routing failure", "source_root": str(source), "entrypoint": "paper.tex",
                   "prevent_idle_sleep": False, "execution_granularity": "node", "incremental_checks": False,
                   "agent_component": "fixture.codex", "plugins": [{"factory": "fixture_plugins:agent", "options": {"rework_once": "graph_review"}}]}
            run = create(raw, root / "run"); engine = Engine(run, registry_for(load_json(run / "request.json")))
            with patch.object(engine, "rework", side_effect=ValueError("Synthetic missing batch owner")):
                self.assertEqual(engine.run_until_wait(), "failed")
            store = Store(run); row = next(r for r in store.jobs() if r["id"] == "graph_review")
            self.assertEqual(row["state"], "failed")
            self.assertIn("Synthetic missing batch owner", row["error"])
            self.assertTrue(row["result"]["session_id"])
            self.assertEqual(row["result"]["outcome"], "needs_revision")
            attempt = next(r for r in store.attempts() if r["id"] == row["attempt"])
            self.assertEqual(attempt["result"]["usage"], row["result"]["usage"])
            self.assertTrue((run / row["artifact"] / "component-result.json").is_file())
            self.assertTrue(store.events(kind="controller_routing_failed"))
