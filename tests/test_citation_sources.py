from contextlib import chdir
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from fixture_support import inventory, project
from mathpaperverifier.components.citation_sources import CitationSources, assemble, join_partial_packet, prepare_partial_packet
from mathpaperverifier.core.contracts import ComponentInfo, Context, ContractError, Result, write_json
from mathpaperverifier.core.files import freeze_tree, tree_manifest
from mathpaperverifier.core.policy import validate_project_candidate
from mathpaperverifier.core.review_reuse import sessions
from mathpaperverifier.core.store import Store
from mathpaperverifier.workflow import paper_tasks


class EarlyCitationEvidence(unittest.TestCase):
    def test_premises_and_materials_follow_actual_owners_and_explicit_context(self):
        from mathpaperverifier.components.citation_sources import source_use_bindings

        registry = inventory()
        # T depends on D. S is a separate section; one citation explicitly
        # calls on S's local context despite living at D.
        registry["nodes"].append({**deepcopy(registry["nodes"][0]), "id": "S"})
        registry["external_results"] = [{"id": "book", "version": "first"}]
        registry["citation_uses"] = [
            {"id": key, "node": owner, "external": "book", "role": "background", "context": ids}
            for key, owner, ids in (("d", "D", []), ("t", "T", []), ("s", "S", []), ("shared", "D", ["ps"]))]
        registry["premises"] = [{"id": "p" + owner.lower(), "node": owner, "claim": owner, "dependencies": []}
                                for owner in ("D", "T", "S")]
        registry["materials"] = [{"id": owner, "nodes": [owner], "status": "available"} for owner in ("D", "T", "S")]
        registry["materials"].append({"id": "general", "nodes": [], "status": "available"})
        def bindings(current):
            return source_use_bindings({"intake": {"manifest": {"sha256": "same-edition"}},
                                        "inventory": {"result": {"data": current}}})

        before = bindings(registry)
        self.assertEqual(before.keys(), {"d", "t", "s", "shared"})
        def affected(update, expected):
            current = deepcopy(registry)
            update(current)
            after = bindings(current)
            self.assertEqual({key for key in before if before[key] != after.get(key)}, expected)

        for field, key in (("premises", "claim"), ("materials", "status")):
            for index, expected in enumerate(({"d", "t", "shared"}, {"t"}, {"s", "shared"})):
                with self.subTest(field=field, owner=index):
                    affected(lambda value: value[field][index].update({key: "changed"}), expected)
        affected(lambda value: value["materials"][3].update(status="ambiguous"), set(before))
        affected(lambda value: value["materials"][2].update(nodes=["T"]), {"t", "s", "shared"})
        affected(lambda value: value["premises"][2].update(dependencies=["T"]), {"s", "shared"})
        for field in ("materials", "premises"):
            affected(lambda value: value[field].reverse(), set())
        unresolved = deepcopy(registry)
        unresolved["citation_uses"][0]["context"] = ["unregistered"]
        self.assertEqual(bindings(unresolved).keys(), before.keys() - {"d"})

    def test_snapshot_is_early_and_only_unchanged_documentary_uses_can_return(self):
        from mathpaperverifier.components.citation_sources import exact_source_packet, source_use_bindings
        from mathpaperverifier.components.support_draft import author_input, draft_ready
        from mathpaperverifier.core.files import file_binding

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            doc = root / "citation-sources/paper.txt"
            doc.parent.mkdir()
            doc.write_text("Primary text")
            registry = inventory()
            registry["external_results"] = [{"id": "A", "version": "1"}]
            registry["citation_uses"] = [{"id": node, "role": "background", "node": node, "external": "A"}
                                          for node in ("D", "T")]
            inputs = {"intake": {"manifest": {"sha256": "edition"}},
                      "inventory": {"manifest": {"sha256": "initial"}, "result": {"data": registry}}}
            task = next(task for task in paper_tasks(documentary_author="fixture") if task.id == "citation_sources")
            self.assertFalse(draft_ready(task, inputs))
            ready = {**inputs, "inventory_checks": {"attempt": "checked"}}
            self.assertTrue(draft_ready(task, ready))
            self.assertEqual(author_input(task, {"intake": inputs["intake"]}, ready), ready)
            uses = [{"id": node, "external": "A", "decision": "background", "source_status": "verified",
                     "source_file": "citation-sources/paper.txt", "source_locator": "p. 1", "premises": [],
                     "conclusion": None, "result_declaration": None, "conditional_parameters": []} for node in ("D", "T")]
            record = {"ready": True, "uses": uses, "inventory_sha256": "initial", "source_use_bindings": source_use_bindings(inputs),
                      "documents": {"citation-sources/paper.txt": file_binding(doc)["sha256"]}}
            saved = {"artifact": str(root), "result": {"session_id": "author", "data": record}}
            newest = deepcopy(registry)
            current = {**inputs, "citation_sources": saved,
                       "inventory": {"manifest": {"sha256": "changed"}, "result": {"data": newest}}}
            ctx = Context(root, root, "trial", {"rework": []}, current, lambda: False, lambda *_: None)
            newest["nodes"][1]["clauses"][0]["claim"] = "A revised assertion."
            self.assertEqual([row["id"] for row in exact_source_packet(ctx)[1]["uses"]], ["D"])
            newest["nodes"][0]["clauses"][0]["claim"] = "The predecessor changed as well."
            self.assertIsNone(exact_source_packet(ctx))

    def test_complete_background_evidence_is_bound_to_the_proof_and_reviewers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, proof, integration = (root / name for name in ("source", "proof", "combined"))
            for folder in (source, proof, integration):
                folder.mkdir()
            use = {"id": "background", "external": "book", "role": "background"}
            citation = {"id": "background", "external": "book", "decision": "background", "source_status": "verified",
                        "source_file": "citation-sources/book.md", "source_locator": "Section 1, page 1",
                        "premises": [], "conclusion": None, "result_declaration": None, "conditional_parameters": [],
                        "reason": "Synthetic document for the composition test."}
            document = source / citation["source_file"]
            document.parent.mkdir()
            document.write_text("Synthetic book excerpt.\n")
            registry = inventory()
            registry["citation_uses"] = [use]
            inputs = {"inventory": {"manifest": {"sha256": "inventory"}, "result": {"data": registry}}}
            fixture = Mock(info=ComponentInfo("fixture", "1", ("agent",), synthetic=True))
            fixture.execute.return_value = Result({"uses": [citation]}, session_id="document-author")
            collector = CitationSources(Mock(**{"get.return_value": fixture}))
            tasks = {task.id: task for task in paper_tasks(documentary_author="fixture")}
            self.assertEqual(tasks["citation_sources"].dependencies, ("intake",))
            self.assertTrue(tasks["citation_sources"].options["snapshot_inventory"])
            self.assertIn("citation_sources", tasks["citations"].dependencies)
            context = Context(root, source, "source-attempt", {"rework": []}, inputs, lambda: False, lambda *_: None)
            result = collector.execute(tasks["citation_sources"], context)
            self.assertTrue(result.data["ready"])
            self.assertTrue(result.synthetic)
            with chdir(proof):
                candidate = project("proofs")
            base = tree_manifest(proof / "project")
            inputs.update(citation_sources={"attempt": "source-attempt", "artifact": str(source), "manifest": {"sha256": "source-receipt"},
                                           "result": {"data": result.data, "session_id": result.session_id, "synthetic": result.synthetic}},
                          proofs={"artifact": str(proof), "result": {"data": candidate}},
                          proof_checks={"result": {"data": {"source_manifest": base}}})
            context = Context(root, integration, "composition", {"rework": []}, inputs, lambda: False, lambda *_: None)
            composed = assemble(tasks["citations"], context)
            self.assertEqual(composed.data["uses"], [citation])
            self.assertEqual(composed.origin["session_id"], "document-author")
            self.assertTrue(composed.synthetic)
            self.assertEqual(tree_manifest(integration / "project"), base)
            self.assertEqual((integration / citation["source_file"]).read_bytes(), document.read_bytes())
            document.write_text("Changed bytes.\n")
            with self.assertRaisesRegex(ContractError, "bound documents"):
                assemble(tasks["citations"], context)

    def test_no_citations_skip_documentary_role(self):
        agent = Mock()
        runner = CitationSources(agent)
        task = next(task for task in paper_tasks(documentary_author="fixture") if task.id == "citation_sources")
        inputs = {"inventory": {"result": {"data": {"citation_uses": []}}}}
        context = Context(Path("."), Path("."), "draft", {}, inputs, lambda: False, lambda *_: None)
        self.assertFalse(runner.execute(task, context).data["ready"])
        agent.get.assert_not_called()

    def test_partial_mixed_evidence_keeps_all_operative_checks_and_both_producers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            evidence = root / "evidence"
            combined = root / "combined"
            evidence.mkdir()
            combined.mkdir()
            background = {"id": "b", "external": "book", "role": "background"}
            unresolved = {"id": "u", "external": "other-book", "role": "background"}
            operative = {"id": "p", "external": "lemma", "role": "proof"}
            documented = {"id": "b", "external": "book", "decision": "background", "source_status": "verified",
                          "source_file": "citation-sources/book.md", "source_locator": "Page 1",
                          "premises": [], "conclusion": None, "result_declaration": None, "conditional_parameters": [],
                          "reason": "Documentary evidence for this use."}
            recorded = evidence / documented["source_file"]
            recorded.parent.mkdir()
            recorded.write_text("Fixture original.")
            cited_proof = {**documented, "id": "p", "external": "lemma", "decision": "unresolved",
                           "source_file": "citation-sources/second-copy.md"}
            (evidence / cited_proof["source_file"]).write_bytes(recorded.read_bytes())
            registry = inventory()
            registry["citation_uses"] = [background, unresolved, operative]
            inputs = {"inventory": {"manifest": {"sha256": "inventory"}, "result": {"data": registry}}}
            fixture = Mock(info=ComponentInfo("fixture", "1", ("agent",), synthetic=True))
            fixture.execute.return_value = Result({"uses": [documented, cited_proof]}, outcome="needs_revision",
                                                  session_id="document-author", rework_category="citation",
                                                  message="The other background source is still open.")
            collector = CitationSources(Mock(**{"get.return_value": fixture}))
            tasks = {task.id: task for task in paper_tasks(documentary_author="fixture")}
            context = Context(root, evidence, "source", {"rework": []}, inputs, lambda: False, lambda *_: None)
            collected = collector.execute(tasks["citation_sources"], context)
            self.assertTrue(collected.data["ready"])
            self.assertEqual(collected.data["unverified_uses"], ["u"])
            self.assertEqual(collected.data["source_outcome"], "needs_revision")
            self.assertEqual(fixture.execute.call_args.args[0].options["citation_use_ids"], ["b", "u", "p"])
            inputs["citation_sources"] = {"attempt": "source", "artifact": str(evidence), "manifest": {"sha256": "source-receipt"},
                                           "result": asdict(collected)}
            context = replace(context, work=combined)
            self.assertIsNone(assemble(tasks["citations"], context))
            packet = prepare_partial_packet(context)
            self.assertEqual([row["id"] for row in packet["uses"]], ["b"])
            self.assertEqual([row["id"] for row in packet["operative_documents"]], ["p"])
            self.assertEqual(packet["operative_documents"][0]["decision"], "unresolved")
            self.assertEqual(len(packet["documents"]), 1)
            self.assertEqual((combined / packet["uses"][0]["source_file"]).read_bytes(), recorded.read_bytes())

            with chdir(combined):
                candidate = project("proofs")
            pending = {**documented, "id": "u", "external": "other-book", "source_file": "other.md"}
            certificate = {"id": "premise", "goal": "LocalPremise", "proof": "LocalPremise.proof", "outcome": "proved"}
            applied = {**documented, "id": "p", "external": "lemma", "source_file": "lemma.md", "decision": "applicable",
                       "result_declaration": "ReferencedLemma", "premises": [certificate],
                       "conclusion": {**certificate, "id": "consequence"}}
            for name in ("other.md", "lemma.md"):
                (combined / name).write_text("Fixture source.")
            candidate["uses"] = [pending, applied]
            result = Result(candidate, session_id="remaining-author")
            join_partial_packet(result, packet, context)
            validate_project_candidate(result.data, tasks["citations"], context)
            uses = {row["id"]: row for row in result.data["uses"]}
            self.assertEqual(uses["p"], applied)
            self.assertEqual(uses["u"], pending)
            self.assertEqual(uses["b"], packet["uses"][0])
            self.assertEqual(sessions(asdict(result)), {"document-author", "remaining-author"})
            self.assertTrue(result.synthetic)

            (combined / uses["b"]["source_file"]).write_text("Changed after dispatch.")
            with self.assertRaisesRegex(ContractError, "carried background document"):
                join_partial_packet(result, packet, context)

    def test_same_frozen_background_revision_retains_verified_rows_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            work, retry = root / "initial", root / "retry"
            work.mkdir()
            retry.mkdir()
            tasks = {task.id: task for task in paper_tasks(documentary_author="fixture")}
            task = tasks["citations"]
            registry = inventory()
            registry["citation_uses"] = [
                {"id": key, "external": key, "role": "background"} for key in ("available", "missing")]
            inputs = {key: {"attempt": key, "manifest": {"sha256": key}} for key in task.dependencies}
            inputs["inventory"]["result"] = {"data": registry}
            inputs["citation_sources"].update(result={"data": {"ready": False}}, artifact=str(work))
            bindings = {key: {"attempt": row["attempt"], "manifest_sha256": row["manifest"]["sha256"]}
                        for key, row in inputs.items()}
            store = Store(root)
            store.initialize(list(tasks.values()))
            attempt = store.claim(task, bindings)
            with chdir(work):
                candidate = project("proofs")
            relative = "citation-sources/book.txt"
            document = work / relative
            document.parent.mkdir()
            document.write_text("Available exact source.")
            available = {"id": "available", "external": "available", "decision": "background",
                         "source_status": "verified", "source_file": relative, "source_locator": "page 1",
                         "premises": [], "conclusion": None, "result_declaration": None,
                         "conditional_parameters": [], "reason": "Source covers this use."}
            missing = {**available, "id": "missing", "external": "missing", "source_status": "unresolved"}
            candidate["uses"] = [available, missing]
            result = Result(candidate, outcome="needs_revision", rework_category="citation", session_id="source-author")
            write_json(work / "controller-context.json", {"inputs": bindings})
            write_json(work / "component-result.json", asdict(result))
            archive = root / "artifacts" / attempt
            manifest = freeze_tree(work, archive)
            store.commit(task, attempt, result, archive.relative_to(root).as_posix(), manifest)
            source_review = {"task": "citations", "artifact": str(archive), "manifest_sha256": manifest["sha256"]}
            revision = {"target": "citations", "review": source_review}
            context = Context(root, retry, "retry", {"rework": [revision]}, inputs, lambda: False, lambda *_: None)

            changed = {**inputs, "proof_checks": {**inputs["proof_checks"], "attempt": "later-proof"}}
            self.assertIsNone(prepare_partial_packet(replace(context, inputs=changed)))
            independent = {**revision, "review": {**source_review, "task": "final_review"}}
            self.assertIsNone(prepare_partial_packet(replace(context, config={"rework": [independent]})))
            packet = prepare_partial_packet(context)
            self.assertEqual([row["id"] for row in packet["uses"]], ["available"])
            newer = Result({**candidate, "uses": [missing]}, outcome="needs_revision", rework_category="citation",
                           session_id="other-source-author")
            join_partial_packet(newer, packet, context)
            self.assertEqual(newer.outcome, "needs_revision")
            self.assertEqual(sessions(asdict(newer)), {"source-author", "other-source-author"})
            self.assertEqual({row["id"] for row in newer.data["uses"] if row["source_status"] == "unresolved"},
                             {"missing"})

            (archive / relative).write_text("Tampered source.")
            with self.assertRaisesRegex(ContractError, "citation document changed"):
                prepare_partial_packet(context)
