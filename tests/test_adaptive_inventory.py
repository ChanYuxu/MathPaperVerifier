"""Assignment size is independent from intake, source coverage and review."""
from contextlib import chdir
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fixture_support import PAPER, inventory, project
from mathpaperverifier.components.author_scope import unchanged_local_targets
from mathpaperverifier.components.inventory_assembly import (
    inventory_strategy, plan_inventory_tasks, prepare_single_registry)
from mathpaperverifier.components.source_author import Registry
from mathpaperverifier.components.working_statements import seed_working_mappings
from mathpaperverifier.core.contracts import Context, ContractError, Result, Task, digest, write_json
from mathpaperverifier.core.continuity import author_key, continuation_plan
from mathpaperverifier.core.files import freeze_tree, tree_manifest
from mathpaperverifier.core.source import tex_references
from mathpaperverifier.core.store import Store
from mathpaperverifier.project import normalized_request
from mathpaperverifier.workflow import paper_tasks


class AdaptiveInventory(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.tex = self.source / "paper.tex"
        self.tex.write_text("\n".join((r"\begin{document}", r"\section{Statement}",
                                       r"\begin{theorem}\label{main} P.\end{theorem}",
                                       r"\section{Proof}", r"\begin{proof}[Proof of \ref{main}]",
                                       "Therefore P.", r"\end{proof}", r"\end{document}")))
        self.request = {"title": "Synthetic", "source_root": str(self.source), "entrypoint": "paper.tex",
                        "lean_project": str(self.root), "execution_profile": "prompt-paced", "workers": 7}
        self.auto = normalized_request(self.request)
        tasks = paper_tasks(primary_author="lean", early_statement_reviewer="reader", continuous=True)
        self.tasks = [replace(t, component="source.inventory-assembly", options={
            "registry_author": "source.author", "capability": "agent", "source_partition_count": 4,
            "whole_paper_author": False}) if t.id == "inventory" else t for t in tasks]

    def manifest(self):
        files = tree_manifest(self.source)
        return {"files": files, "sha256": digest(files)}

    def test_single_writer_retains_continuation_and_every_independent_worker(self):
        self.assertEqual((self.auto["source_partition_count"], self.auto["source_partition_strategy"]), (4, "auto"))
        tasks = plan_inventory_tasks(self.tasks, self.auto, self.source, self.manifest())
        self.assertEqual([t for t in tasks if t.id != "inventory"], [t for t in self.tasks if t.id != "inventory"])
        by_id = {t.id: t for t in tasks}
        self.assertIn("independent_inventory", by_id["graph_review"].dependencies)
        self.assertIn("inventory_checks", by_id["graph_review"].dependencies)
        self.assertIn("graph_review", by_id["acceptance"].dependencies)
        assigned = by_id["inventory"]
        self.assertEqual(assigned.component, "source.author")
        self.assertNotIn("source_partition_count", assigned.options)
        self.assertEqual(assigned.options["inventory_strategy"]["selected"], 0)
        self.assertEqual(author_key(assigned), "source-inventory")
        store = Store(self.root)
        store.initialize(tasks)
        key = store.claim(assigned, {})
        store.commit(assigned, key, Result({}, session_id="test-writer", synthetic=True),
                     "unused", {"files": {}, "sha256": digest({})})
        self.assertEqual(continuation_plan(store, assigned, self.auto)["previous_attempt"], key)
        self.assertIsNone(continuation_plan(store, by_id["graph_review"], self.auto))

    def test_explicit_count_legacy_and_disabled_are_unchanged(self):
        fixed = normalized_request({**self.request, "source_partition_count": 4})
        off = normalized_request({**self.request, "source_partition_count": 0})
        self.assertEqual(fixed["source_partition_strategy"], "fixed")
        legacy = {k: v for k, v in fixed.items() if k != "source_partition_strategy"}
        for cfg in (fixed, off, legacy):
            self.assertIs(plan_inventory_tasks(self.tasks, cfg, self.source, self.manifest()), self.tasks)
            self.assertEqual(inventory_strategy(self.source, cfg, self.manifest())["selected"],
                             cfg["source_partition_count"])
        explicit = {**fixed, "source_partition_strategy": "auto"}
        self.assertEqual(inventory_strategy(self.source, explicit, self.manifest())["selected"], 0)
        with self.assertRaises(ContractError):
            normalized_request({**self.request, "source_partition_strategy": "omit-review"})

    def test_large_dense_and_unsplittable_sources(self):
        small = self.tex.read_text()
        for extra in ["a" * 24001, r"\begin{lemma} Q.\end{lemma}" * 50, r"\ref{main}" * 100,
                      "\n".join(r"\subsection{Part}" for _ in range(12))]:
            self.tex.write_text(small.replace("Therefore", extra + "\nTherefore"))
            strategy = inventory_strategy(self.source, self.auto, self.manifest())
            self.assertEqual(strategy["selected"], 2)
        self.tex.write_text(r"\begin{document}" + "\n" + "a" * 100000 + "\n" + r"\end{document}")
        self.assertEqual(inventory_strategy(self.source, self.auto, self.manifest())["reason"], "no-safe-split")
        (self.source / "part.tex").write_text(small)
        self.assertEqual(inventory_strategy(self.source, self.auto, self.manifest())["reason"], "not-single-tex")

    def test_strategy_remains_bound_to_the_frozen_input(self):
        manifest = self.manifest()
        self.tex.write_text("Different manuscript")
        with self.assertRaisesRegex(ContractError, "Changed frozen TeX"):
            inventory_strategy(self.source, self.auto, manifest)
        manifest["files"]["paper.tex"]["sha256"] = "changed"
        with self.assertRaisesRegex(ContractError, "manifest"):
            inventory_strategy(self.source, self.auto, manifest)

    def test_single_author_preflight_identifies_the_actual_cycle(self):
        from mathpaperverifier.components.source import preflight_candidate
        self.tex.write_text(PAPER)
        work = self.root / "work" / "probe"
        work.mkdir(parents=True)
        intake = {"view": "source", "source_view": {"paper.tex": {}}, "cross_reference_candidates": [], "candidates": []}
        inputs = {"intake": {"artifact": str(self.root), "result": {"data": intake}}}
        write_json(self.root / "request.json", self.auto)
        write_json(work / "source-index.json", {"files": [{"source": "paper.tex"}]})
        write_json(work / "controller-context.json", {"task": {"id": "inventory", "role": "inventory"}})
        candidate = inventory()
        del candidate["scope_resolution"]
        candidate["nodes"][0]["context_dependencies"] = ["T"]
        write_json(work / "candidate.json", candidate)
        with patch.object(Store, "completed", return_value=inputs):
            preview = preflight_candidate(self.root, "probe", "candidate.json")
        self.assertFalse(preview["ok"])
        self.assertFalse(preview["publication"])
        self.assertEqual(preview["dependency_cycles"][0]["path"], ["D", "T", "D"])
        self.assertEqual(preview["dependency_cycles"][0]["edges"][0]["roles"], ["context"])

    def test_builder_has_full_scope_named_proof_locations_and_unmodified_preflight(self):
        assigned = next(t for t in plan_inventory_tasks(self.tasks, self.auto, self.source, self.manifest())
                        if t.id == "inventory")
        context = Context(self.root, self.root, "test", self.auto, {}, lambda: False, lambda *_: None)
        request = {"instructions": "", "task": assigned.json(), "targets": [],
                   "source_preflight": {"command": ["synthetic-preflight"]}}
        prepare_single_registry(assigned, context, request, self.source, tex_references(self.source))
        self.assertEqual(request["source_preflight"]["command"], ["synthetic-preflight"])
        labels = request["single_registry"]["labels"]
        self.assertEqual(labels[0]["named_proof"], {"file": "paper.tex", "start_line": 5, "end_line": 7})
        self.assertEqual(len(labels[0]["uses"]), 1)
        write_json(self.root / "request.json", request)
        write_json(self.root / "source-index.json", {"files": [{"file": 2, "source": "paper.tex"}]})
        with patch("mathpaperverifier.components.source_author.__file__", str(self.root / "mpv_source.py")):
            builder = Registry()
            self.assertEqual(builder.file, 2)
            self.assertEqual([s["id"] for s in builder.data["sections"]], ["section:1", "section:2", "section:4"])
            request["task"]["role"] = "independent_inventory"
            write_json(self.root / "request.json", request)
            with self.assertRaisesRegex(ValueError, "assigned"):
                Registry()
        limited = replace(context, config={**self.auto, "source_partition_count": 0},
                          inputs={"intake": {"result": {"data": {"source_view": {"paper.tex": {}}}}}})
        packet = {"instructions": ""}
        prepare_single_registry(replace(assigned, options={}), limited, packet, self.source, tex_references(self.source))
        self.assertEqual(packet["single_registry"], request["single_registry"])


class EarlyStatementOnly(unittest.TestCase):
    def test_exact_goals_required_even_when_only_proof_changed(self):
        before = inventory()
        now = deepcopy(before)
        now["nodes"][1]["proof_source"]["excerpt"] = "Alternative derivation"
        self.assertEqual(unchanged_local_targets(before, now, {"T"}), {"T"})
        for field, value in (("claim", "Modified target"), ("allowed_dependencies", []), ("step", None)):
            other = deepcopy(now)
            other["nodes"][1]["required_checks"][0][field] = value
            self.assertFalse(unchanged_local_targets(before, other, {"T"}))
        for field, value in (("scope_role", "prerequisite"), ("statement_dependencies", [])):
            other = deepcopy(now)
            other["nodes"][1][field] = value
            self.assertFalse(unchanged_local_targets(before, other, {"T"}))
        for item in (before, now):
            item["premises"].append({"id": "p", "kind": "hypothesis", "node": "D", "claim": "P",
                                      "source": item["nodes"][0]["source"], "dependencies": [], "step": None})
            item["nodes"][1]["proof_steps"][0]["premises"] = ["p"]
        now["premises"][0]["claim"] = "Q"
        self.assertFalse(unchanged_local_targets(before, now, {"T"}))

    def test_only_early_statement_packets_can_recover_unchanged_goal_names(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            earlier = inventory()
            store = Store(root)
            registry = Task("inventory", "agent", 2, role="inventory")
            store.initialize([registry])
            key = store.claim(registry, {})
            store.commit(registry, key, Result(earlier, session_id="source-worker", synthetic=True),
                         "unused", {"files": {}, "sha256": digest({})})
            old = root / "old"
            old.mkdir()
            with chdir(old):
                assignment = {"task": {"options": {"target_nodes": ["T"]}}}
                candidate = project("proofs", assignment)
            write_json(old / "candidate.json", candidate)
            saved = {"attempt": "draft", "artifact": str(old), "manifest": {"files": tree_manifest(old)},
                     "result": {"session_id": "writer", "data": {"source_only": True, "acceptance_inherited": False,
                         "intake_sha256": "same-edition", "working_statements": {"source_attempt": key,
                             "source_manifest": digest({}), "inventory": digest(earlier), "candidate": "candidate.json"}}}}
            current = deepcopy(earlier)
            current["nodes"][1]["proof_source"]["excerpt"] = "Alternative derivation"
            work = root / "new"
            freeze_tree(old / "project", work / "project")
            inputs = {"intake": {"manifest": {"sha256": "same-edition"}},
                      "inventory": {"result": {"data": current}}}
            context = Context(root, work, "test", {}, inputs, lambda: False, lambda *_: None)
            for role, options, eligible in (("statements", {"early_statement_section": "1"}, True),
                                             ("statements", {}, False),
                                             ("proofs", {"early_statement_section": "1", "early_proof": True}, False)):
                task = Task("n", "agent", 3, role=role, options={**options, "target_nodes": ["T"]})
                template = {"project": "project", "mappings": []}
                receipt = seed_working_mappings(task, context, saved, template)
                self.assertEqual(receipt["statement_only_rechecks"], ["T"] if eligible else [])
                self.assertEqual(template["local_goals"], candidate["local_goals"] if eligible else [])
                self.assertEqual(receipt["proof_evidence_reopened"], ["T"])
                self.assertEqual((template["proof_steps"], template["local_checks"]), ([], []))
                self.assertIsNone(template["mappings"][0]["proof"])
                self.assertEqual(template["mappings"][0]["status"], "pending")
