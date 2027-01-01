from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fixture_support import inventory, parallel_inventory, review
from mathpaperverifier.core.contracts import Context, Result, Task, digest, write_json
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.core.policy import review_requirements
from mathpaperverifier.core.review_reuse import plan
from mathpaperverifier.core.store import Store
from mathpaperverifier.project import code_manifest


class SameRunReviewHistory(unittest.TestCase):
    def test_completed_early_section_donates_only_exact_final_items(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            store = Store(run)
            config = {"pdf": None}
            write_json(run / "request.json", config)
            write_json(run / "bindings.json", {"controller": code_manifest()})
            intake = Task("intake", "fixture", 1)
            census = Task("independent_inventory", "fixture", 2, (intake.id,))
            source = Task("inventory", "fixture", 2, (intake.id,))
            source_checks = Task("inventory_checks", "fixture", 2, (intake.id, source.id))
            graph = Task("graph_review", "fixture", 2, (intake.id, source.id, source_checks.id, census.id))
            scope = Task("early-statement/example/plan", "fixture", 2, (source.id,))
            audit = Task("early-statement/example/check", "fixture", 3, (source.id, scope.id),
                         options={"input_aliases": {"early_clearance": scope.id}})
            options = {"early_statement_section": "1", "target_nodes": ["D", "T"],
                       "input_aliases": {"early_clearance": scope.id, "interface_checks": audit.id}}
            translator = Task("early-statement/example/translate", "fixture", 3, (audit.id, scope.id),
                              role="backtranslation", options=options)
            direct = Task("early-statement/example/direct", "fixture", 3, (source.id, audit.id, scope.id),
                          role="statement_review", options={**options, "statement_review_part": "direct"})
            compare = Task("early-statement/example/compare", "fixture", 3, (source.id, audit.id, scope.id, translator.id),
                           role="statement_review", options={**options, "statement_review_part": "round_trip",
                           "input_aliases": {**options["input_aliases"], "backtranslation": translator.id}})
            final_audit = Task("node/current-statement-check", "fixture", 3, (source.id, graph.id))
            store.initialize([intake, census, source, source_checks, graph, scope, audit, translator, direct, compare, final_audit])

            def publish(task, value):
                finished = store.completed()
                inputs = {key: {"attempt": finished[key]["attempt"], "manifest_sha256": finished[key]["manifest"]["sha256"]}
                          for key in task.dependencies}
                attempt = store.claim(task, inputs)
                relative = "artifacts/" + attempt
                artifact = run / relative
                write_json(artifact / "controller-context.json", {"task": task.json(), "inputs": inputs})
                write_json(artifact / "component-result.json", asdict(value))
                files = tree_manifest(artifact)
                store.commit(task, attempt, value, relative, {"files": files, "sha256": digest(files)})

            source_value = parallel_inventory()
            publish(intake, Result({}, synthetic=True))
            publish(census, Result(source_value, synthetic=True))
            publish(source, Result(source_value, synthetic=True))
            fingerprints = {"D": "definition", "T": "theorem"}
            publish(scope, Result({"early_clearance": {"section": "1", "targets": ["D", "T"],
                                                       "statement_fingerprints": fingerprints}}, synthetic=True))
            binding = {"statement": "compiled", "statement_code": "code", "local_goals": {},
                       "environment": {"sha256": "fixture"}}
            proof_input = {"interface": "compiled", "context": "local"}
            compiled = {"ok": True, "node_bindings": {nid: deepcopy(binding) for nid in ("D", "T", "U")},
                        "review_inputs": {"schema": "compiled-review-inputs/1", "build_config": "build",
                                          "nodes": {nid: proof_input for nid in ("D", "T", "U")}},
                        "producer_session": "fixture-author"}
            publish(audit, Result(compiled, synthetic=True))
            translated = {"translations": [{"node": nid, "statement": "fixture_" + nid, "natural_language": nid}
                                           for nid in ("D", "T")], "local_translations": []}
            publish(translator, Result(translated, session_id="section-translator", synthetic=True))
            for job, sid in ((direct, "section-direct"), (compare, "section-compare")):
                rows = review_requirements(job.role, store.completed(), job.options["target_nodes"],
                                           statement_part=job.options["statement_review_part"])
                value = review(job.role)
                value["checks"] = [{"item": item, "aspect": aspect, "decision": "consistent", "reason": "Fixture"}
                                   for item, aspect in sorted(rows)]
                publish(job, Result(value, session_id=sid, synthetic=True))

            store.invalidate(source.id, "Revise only the other source section.")
            revised = deepcopy(source_value)
            revised["nodes"][-1]["clauses"][0]["claim"] = "Revised U"
            publish(source, Result(revised, synthetic=True))
            publish(source_checks, Result({}, synthetic=True))
            publish(graph, Result({"verdict": "passed"}, synthetic=True))
            publish(final_audit, Result(compiled, synthetic=True))
            completed = store.completed()
            inputs = {"intake": completed["intake"], "inventory": completed["inventory"],
                      "interface_checks": completed[final_audit.id],
                      "backtranslation": {"result": asdict(Result(translated, session_id="section-translator", synthetic=True))}}
            context = Context(run, run, "final-review", config, inputs, lambda: False, lambda *_: None)

            with patch("mathpaperverifier.components.section_clearance.scope_fingerprints",
                       return_value={**fingerprints, "U": "changed-unrelated"}) as fingerprints_for:
                for part, sid in (("direct", "section-direct"), ("round_trip", "section-compare")):
                    task = Task("current-" + part, "fixture", 3, role="statement_review",
                                options={"target_nodes": ["D", "T", "U"], "statement_review_part": part})
                    reuse = plan(task, context)
                    self.assertEqual([row["node"] for row in reuse["reused"]], ["D", "T"])
                    self.assertEqual({row["session_id"] for row in reuse["reused"]}, {sid})
                    self.assertEqual(reuse["fresh"], ["U"])
                    self.assertEqual(reuse["reused"][0]["early_source_clearance"]["node_sha256"], "definition")
                combined = Task("current-combined", "fixture", 3, role="statement_review",
                                options={"target_nodes": ["D", "T", "U"]})
                reuse = plan(combined, context)
                self.assertEqual(reuse["fresh"], ["U"])
                for retained in reuse["reused"]:
                    node = retained["node"]
                    checks = {(row["item"], row["aspect"]) for row in retained["payload"]["checks"]}
                    self.assertEqual(checks, review_requirements(combined.role, inputs, [node]))
                    self.assertEqual(retained["evidence_sessions"], ["section-compare", "section-direct"])
                    self.assertEqual(set(retained["section_statement_receipts"]), {"direct", "round_trip"})

                task = Task("current-backtranslation", "fixture", 3, role="backtranslation",
                            options={"target_nodes": ["D", "T", "U"]})
                fresh_context = Context(run, run, "final-translation", config, {"interface_checks": inputs["interface_checks"]},
                                        lambda: False, lambda *_: None)
                self.assertEqual(plan(task, fresh_context)["fresh"], ["U"])
                final = inputs["interface_checks"]["result"]["data"]
                final["node_bindings"]["T"]["statement"] = "Different checked expression"
                self.assertEqual(plan(task, fresh_context)["fresh"], ["T", "U"])
                final["node_bindings"]["T"]["statement"] = "compiled"
                fingerprints_for.return_value = {"D": "changed-source", "T": "changed-prerequisite"}
                self.assertIsNone(plan(task, fresh_context))
                fingerprints_for.return_value = fingerprints
                changed_translation = deepcopy(translated)
                changed_translation["translations"][0]["natural_language"] = "Different interpretation"
                inputs["backtranslation"]["result"]["data"] = changed_translation
                task = Task("current-compare", "fixture", 3, role="statement_review",
                            options={"target_nodes": ["D", "T", "U"], "statement_review_part": "round_trip"})
                self.assertEqual(plan(task, context)["fresh"], ["D", "U"])

    def test_reuses_exact_unmerged_review_items_and_excludes_later_adverse_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            store = Store(run)
            config = {"pdf": None}
            write_json(run / "request.json", config)
            write_json(run / "bindings.json", {"controller": code_manifest()})
            source = Task("inventory", "fixture", 2, role="inventory")
            compiler = Task("compiled-statement-draft", "fixture", 3, ("inventory",))
            translator = Task("backtranslation-scope", "fixture", 3, (compiler.id,), role="backtranslation",
                              options={"target_nodes": ["D", "T"], "input_aliases": {"interface_checks": compiler.id}})
            store.initialize([source, compiler, translator])

            def publish(task, value):
                finished = store.completed()
                inputs = {key: {"attempt": finished[key]["attempt"], "manifest_sha256": finished[key]["manifest"]["sha256"]}
                          for key in task.dependencies}
                attempt = store.claim(task, inputs)
                relative = "artifacts/" + attempt
                artifact = run / relative
                write_json(artifact / "controller-context.json", {"task": task.json(), "inputs": inputs})
                write_json(artifact / "component-result.json", asdict(value))
                files = tree_manifest(artifact)
                store.commit(task, attempt, value, relative, {"files": files, "sha256": digest(files)})

            publish(source, Result(inventory(), synthetic=True, session_id="fixture-source"))
            binding = {"statement": "old", "statement_code": "old", "local_goals": {}, "environment": {"sha256": "fixture"}}
            compiled = {"node_bindings": {"D": deepcopy(binding), "T": deepcopy(binding)}, "producer_session": "fixture-author"}
            publish(compiler, Result(compiled, synthetic=True))
            translated = {"translations": [{"node": nid, "statement": "fixture_" + nid, "natural_language": "Fixture"}
                                           for nid in ("D", "T")], "local_translations": []}
            publish(translator, Result(translated, session_id="fixture-translation", synthetic=True))
            store.invalidate(translator.id, "Another scope changed one statement")
            new = deepcopy(compiled)
            new["node_bindings"]["T"]["statement_code"] = "changed"
            context = Context(run, run, "next-attempt", config,
                              {"interface_checks": {"result": {"data": new}}}, lambda: False, lambda *_: None)
            reuse = plan(translator, context)
            self.assertEqual([row["node"] for row in reuse["reused"]], ["D"])
            self.assertEqual(reuse["fresh"], ["T"])
            self.assertEqual(reuse["reused"][0]["session_id"], "fixture-translation")
            self.assertNotIn("interface_checks", store.completed())
            publish(translator, Result({}, outcome="needs_revision", session_id="fixture-objection", synthetic=True))
            self.assertIsNone(plan(translator, context))
