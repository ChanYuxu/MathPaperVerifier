import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mathpaperverifier.components.early_author import EarlyStatementReview, live_working_evidence
from mathpaperverifier.core.contracts import ComponentInfo, Context, Result, Task, digest, write_json
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.core.store import Store
from mathpaperverifier.workflow import expand_sections


class RollingHandoff(unittest.TestCase):
    def test_repairs_can_return_to_the_node_and_integrated_statement_audit(self):
        from mathpaperverifier.workflow import expand_nodes, paper_tasks
        node = {"id":"theorem", "section":"s", "proof_section":None, "kind":"lemma",
                "statement_dependencies":[], "proof_dependencies":[], "context_dependencies":[],
                "required_checks":[], "proof_steps":[]}
        plan = {"binding":"abc", "order":["theorem"], "nodes":[node], "module_layout":{"s":"Sec.lean"}}
        base = {"execution_profile":"prompt-paced", "role_bindings":{}, "component_bindings":{},
                "agent_component":"agent", "parallel_statement_review":True, "review_parallelism":4,
                "workers":8, "process_workers":8, "primary_draft_seconds":1500}
        for granularity in ("node", "section", "paper"):
            tasks, gates = expand_nodes(plan, {**base, "execution_granularity":granularity})
            self.assertIn("intake",gates["interface_checks"])
            for task in [*paper_tasks(documentary_author="agent"), *tasks]:
                if task.component == "lean.audit" or task.options.get("capability") == "lean.audit":
                    self.assertIn("intake",task.dependencies,task.id)

    def test_interrupted_partial_mappings_seed_only_the_unchanged_formal_scope(self):
        from contextlib import chdir
        from copy import deepcopy
        from dataclasses import replace
        import shutil
        from fixture_support import inventory, project
        from mathpaperverifier.components.working_statements import (
            adopt_primary_candidate, record_primary_candidate, seed_working_mappings)
        from mathpaperverifier.core.contracts import ContractError

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root)
            registry = Task("inventory", "agent", 2, role="inventory")
            store.initialize([registry])
            aid = store.claim(registry, {})
            source = root / "inventory-artifact"
            source.mkdir()
            write_json(source / "controller-context.json", {"task": registry.json(),
                       "inputs": {"intake": {"manifest_sha256": "edition"}}})
            paper = inventory()
            files = tree_manifest(source)
            sha = digest(files)
            store.commit(registry, aid, Result(paper, session_id="fixture-registry", synthetic=True),
                         source.name, {"files": files, "sha256": sha})
            draft = root / "working"
            draft.mkdir()
            with chdir(draft):
                candidate = project("statements", {"task": {"options": {"target_nodes": ["T"]}}})
            write_json(draft / "working-statements.json", {"inventory_sha256": sha, "candidate": candidate})
            write_json(draft / "working-source-obligations" / (sha + ".json"), {"inventory": {"attempt": aid}})
            inputs = {"intake": {"manifest": {"sha256": "edition"}},
                      "inventory": {"result": {"data": deepcopy(paper)}}}
            ctx = Context(root, draft, "working", {"execution_profile": "prompt-paced"}, inputs,
                          lambda: False, lambda *_: None)
            binding = record_primary_candidate(ctx)
            self.assertFalse(binding["complete"])
            saved = {"attempt": "working", "artifact": str(draft), "manifest": {"files": tree_manifest(draft)},
                     "result": {"session_id": "observed", "data": {"available": True, "source_only": True,
                                "acceptance_inherited": False, "native_response_complete": False,
                                "intake_sha256": "edition", "working_statements": binding}}}
            formal = root / "formal"
            formal.mkdir()
            shutil.copytree(draft / "project", formal / "project")
            ctx = replace(ctx, work=formal, inputs={**inputs, "working_draft": saved})
            task = Task("formal", "agent", 3, role="statements", options={"paper_batch": True, "target_nodes": ["D", "T"]})
            self.assertIsNone(adopt_primary_candidate(task, ctx))
            def seed():
                template = {"project": "project", "mappings": []}
                return seed_working_mappings(task, ctx, saved, template), template
            current = ctx.inputs["inventory"]["result"]["data"]
            current["nodes"][0]["pdf_location"] = {"file": "paper.pdf", "page": 2, "box": None}
            receipt, template = seed()
            self.assertEqual((receipt["nodes"], receipt["remaining"]), (["T"], ["D"]))
            self.assertEqual(template["local_goals"], candidate["local_goals"])
            self.assertFalse(receipt["semantic_review_inherited"])
            current["nodes"][1]["proof_source"] = {**current["nodes"][1]["proof_source"], "excerpt": "A different argument"}
            result, changed = seed()
            self.assertEqual(result["proof_evidence_reopened"], ["T"])
            self.assertEqual((changed["mappings"][0]["status"], changed["proof_steps"], changed["local_contexts"]),
                             ("pending", [], [{"id": "local:reflexivity", "premises": []}]))
            current["nodes"][0]["clauses"][0]["claim"] = "Changed predecessor definition"
            self.assertIsNone(seed()[0])
            current["nodes"][0] = deepcopy(paper["nodes"][0])
            target = formal / "project" / candidate["mappings"][0]["file"]
            original = target.read_text()
            target.write_text(original + "-- changed file\n")
            self.assertIsNone(seed()[0])
            target.write_text(original)
            ctx.inputs["intake"]["manifest"]["sha256"] = "different edition"
            self.assertIsNone(seed()[0])
            ctx.inputs["intake"]["manifest"]["sha256"] = "edition"
            (draft / binding["candidate"]).write_text("{}")
            with self.assertRaisesRegex(ContractError, "mapping packet changed"):
                seed()

    def test_formal_writer_receives_registered_open_contexts_without_a_draft(self):
        from unittest.mock import patch
        from fixture_support import inventory
        from mathpaperverifier.components.codex import CodexExec
        from mathpaperverifier.components.preflight import blocking_open_premises, local_context_records
        from mathpaperverifier.core.obligations import mandatory_goals
        from mathpaperverifier.core.contracts import load_json

        paper = inventory()
        t = paper["nodes"][1]
        t["proof_steps"][0]["premises"] = ["h", "p"]
        paper["premises"] = [{"id": pid, "kind": kind, "source": t["source"]} for pid, kind in
                             (("h", "hypothesis"), ("p", "earlier_result"))]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            component = CodexExec({"executable": "unused"})
            component.info = ComponentInfo("fixture", "0", ("agent",), synthetic=True)
            inputs = {"intake": {"result": {"data": {"baseline": None}}}, "inventory": {"result": {"data": paper}}}
            ctx = Context(root, root, "no-draft", {}, inputs, lambda: False, lambda *_: None)
            task = Task("formal", "fixture", 3, role="statements", options={"target_nodes": ["T"]})
            class TemplateWritten(Exception):
                pass
            def intercept(path, value):
                write_json(path, value)
                if path.name == "candidate-template.json":
                    raise TemplateWritten()
            with patch("mathpaperverifier.components.codex.write_json", side_effect=intercept), self.assertRaises(TemplateWritten):
                component.execute(task, ctx)
            rows = load_json(root / "candidate-template.json")["local_contexts"]
            self.assertEqual(rows, load_json(root / "source-context-template.json"))
            self.assertEqual([(p["mode"], p["certificate"]) for p in rows[0]["premises"]],
                             [("original_hypothesis", None), ("open", None)])
            requirements = mandatory_goals(paper, ["T"])
            errors, certificates, opened = local_context_records(paper, requirements, {row["id"]: row for row in rows})
            self.assertEqual((errors, certificates), ([], []))
            blockers = blocking_open_premises(paper, requirements, {"T": {"status": "proved"}}, opened, "proof")
            self.assertEqual([(item["node"], item["premise"]) for item in blockers], [("T", "p")])

    def test_working_context_certificates_need_same_source_and_retained_lean(self):
        from contextlib import chdir
        from copy import deepcopy
        import shutil
        from unittest.mock import patch
        from fixture_support import inventory, project
        from mathpaperverifier.components.working_statements import seed_working_mappings

        prior = inventory()
        t = prior["nodes"][1]
        t["proof_steps"][0]["premises"] = ["p", "q"]
        # Another node owns these premises. A changed source must still
        # invalidate the referring goal's previously proposed certificate.
        prior["premises"] = [{"id": pid, "node": "D", "kind": "earlier_result", "claim": pid,
                              "source": t["source"], "dependencies": []} for pid in ["p", "q"]]
        t["required_checks"].append({**t["required_checks"][0], "id": "extra"})
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "formal"
            draft = root / "draft"
            draft.mkdir(); work.mkdir()
            with chdir(draft):
                candidate = project("proofs")
            cert = {"id": "cert", "goal": "stepGoal", "proof": "stepCertificate", "outcome": "proved"}
            candidate["local_contexts"][0]["premises"] = [{"id": "p", "mode": "established", "certificate": cert}]
            write_json(draft / "candidate.json", candidate)
            shutil.copytree(draft / "project", work / "project")
            saved = {"attempt": "working", "artifact": str(draft), "manifest": {"files": tree_manifest(draft)},
                     "result": {"session_id": "observed", "data": {"source_only": True, "acceptance_inherited": False,
                          "intake_sha256": "edition", "working_statements": {"source_attempt": "old",
                              "source_manifest": "bound", "inventory": digest(prior), "candidate": "candidate.json"}}}}
            current = deepcopy(prior)
            ctx = Context(root, work, "active", {}, {"intake": {"manifest": {"sha256": "edition"}},
                          "inventory": {"result": {"data": current}}}, lambda: False, lambda *_: None)
            task = Task("formal", "agent", 3, role="statements", options={"target_nodes": ["D", "T"]})
            def seed():
                value = {"mappings": [], "project": "project"}
                with patch.object(Store, "committed_attempt", return_value={"manifest": {"sha256": "bound"},
                                  "result": {"data": prior}}):
                    result = seed_working_mappings(task, ctx, saved, value)
                return result, {row["id"]: row["premises"] for row in value["local_contexts"]}
            result, rows = seed()
            self.assertEqual(rows["local:reflexivity"], [{"id": "p", "mode": "established", "certificate": cert},
                                                          {"id": "q", "mode": "open", "certificate": None}])
            self.assertEqual([p["mode"] for p in rows["extra"]], ["open", "open"])
            self.assertEqual(result["local_context_registration"]["proposed_certificates"], 1)
            current["premises"][1]["claim"] = "Changed other premise in the same source context"
            result, rows = seed()
            self.assertEqual(rows["local:reflexivity"][0], {"id": "p", "mode": "open", "certificate": None})
            self.assertEqual(result["local_context_registration"]["proposed_certificates"], 0)
            current["premises"][1]["claim"] = prior["premises"][1]["claim"]
            cert["proof"] = "Missing.proof"
            write_json(draft / "candidate.json", candidate)
            saved["manifest"]["files"] = tree_manifest(draft)
            result, rows = seed()
            self.assertEqual(rows["local:reflexivity"][0], {"id": "p", "mode": "open", "certificate": None})

    def test_partial_working_packet_rebinds_only_unique_retained_names(self):
        from contextlib import chdir
        from copy import deepcopy
        from unittest.mock import patch
        from fixture_support import inventory, project
        from mathpaperverifier.components.working_statements import record_primary_candidate
        from mathpaperverifier.core.contracts import ContractError, load_json
        from mathpaperverifier.core.files import file_binding

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "draft"; work.mkdir()
            with chdir(work):
                candidate = project("statements")
            paper = inventory()
            ref = root / "inventory"; ref.mkdir()
            write_json(ref / "controller-context.json", {"task": {"id": "inventory"},
                                                        "inputs": {"intake": {"manifest_sha256": "edition"}}})
            sha = "b" * 64
            write_json(work / "working-source-obligations" / (sha + ".json"), {"inventory": {"attempt": "source"}})
            saved = {"artifact": str(ref), "attempt": "source", "manifest": {"sha256": sha}, "result": {"data": paper}}
            main = "PaperOrder/Section01.lean"
            extra = "PaperOrder/Section02.lean"
            first, second = candidate["mappings"]
            original_declaration = first["statement"]
            first["file"] = extra   # The full original name occurs once, in the first file.
            second["statement"] = "Ambiguous.missing"
            (work / "project" / extra).write_text("namespace Ambiguous\ndef missing := 1\nend Ambiguous\n")
            with (work / "project" / main).open("a") as fp:
                fp.write("\nnamespace Ambiguous\ndef missing := 2\nend Ambiguous\n")
            retained = {name: file_binding(work / "project" / name)["sha256"] for name in (main, extra)}
            ctx = Context(root, work, "draft", {}, {"intake": {"manifest": {"sha256": "edition"}}},
                          lambda: False, lambda *_: None)

            def submit(value):
                write_json(work / "working-statements.json", {"inventory_sha256": sha, "candidate": value})
                return record_primary_candidate(ctx, retained_sources=retained)

            with patch.object(Store, "committed_attempt", return_value=saved):
                binding = submit(candidate)
                checked = load_json(work / binding["candidate"])
                feedback = load_json(work / binding["location_feedback"])
                self.assertFalse(binding["complete"])
                self.assertEqual([(row["node"], row["statement"], row["file"]) for row in checked["mappings"]],
                                 [(first["node"], original_declaration, main)])
                self.assertEqual([x["file_sha256"] for x in feedback["corrected"]], [retained[main]])
                self.assertEqual(feedback["omitted"][0]["reason"], "ambiguous_declaration")
                self.assertEqual({x["file"] for x in feedback["omitted"][0]["matches"]}, {main, extra})
                self.assertEqual(checked["local_goals"], [])
                self.assertEqual(checked["proof_steps"], [])
                missing = deepcopy(candidate)
                missing["mappings"][1]["statement"] = "Absent.name"
                self.assertEqual(load_json(work / submit(missing)["location_feedback"])["omitted"][0]["reason"],
                                 "missing_declaration")
                wrong = deepcopy(candidate)
                wrong["mappings"][1]["file"] = "../external.lean"
                self.assertEqual(load_json(work / submit(wrong)["location_feedback"])["omitted"][0]["reason"],
                                 "unretained_file")
                wrong = deepcopy(candidate)
                wrong["local_goals"][0]["id"] = "unregistered-goal"
                with self.assertRaisesRegex(ContractError, "unassigned local goal"):
                    submit(wrong)
                retained[main] = "0" * 64
                with self.assertRaisesRegex(ContractError, "retained Lean source changed"):
                    submit(candidate)

    def test_reviewed_prefix_can_move_before_the_rest_of_the_paper(self):
        nodes = [{"id": f"n{i}", "section": "s", "proof_section": None, "kind": "lemma",
                  "statement_dependencies": [f"n{i-1}"] if i else [], "proof_dependencies": [],
                  "context_dependencies": [], "required_checks": [], "proof_steps": []} for i in range(25)]
        plan = {"binding": "abc", "order": [n["id"] for n in nodes], "nodes": nodes, "module_layout": {"s": "Sec.lean"}}
        config = {"execution_granularity": "paper", "execution_profile": "prompt-paced", "role_bindings": {},
                  "component_bindings": {}, "agent_component": "agent", "parallel_statement_review": True,
                  "review_parallelism": 4, "workers": 8, "process_workers": 8, "primary_draft_seconds": 1500}
        tasks, _ = expand_sections(plan, config)
        formal = next(t for t in tasks if t.role == "statements")
        self.assertNotIn("working_draft", formal.dependencies)
        self.assertNotIn("primary_draft", formal.dependencies)
        self.assertIn("graph_review", formal.dependencies)
        proofs = [t for t in tasks if t.role == "proofs"]
        first, remainder = proofs
        all_reviews = {t.id for t in tasks if t.role == "statement_review"}
        self.assertLess(set(first.options["local_statement_reviews"]), all_reviews)
        self.assertEqual(set(remainder.options["local_statement_reviews"]), all_reviews)
        self.assertEqual(set(first.options["target_nodes"]) | set(remainder.options["target_nodes"]), set(plan["order"]))
        self.assertEqual(remainder.options["base_job"], first.id)
        self.assertNotIn("statement_review", first.dependencies)
        self.assertTrue(all(k in first.dependencies for k in first.options["input_aliases"].values()))
        merges = [t for t in tasks if t.options.get("phase") == "proof"]
        for merge in merges:
            self.assertTrue({"statements", "interface_checks"} <= set(merge.dependencies))
            self.assertTrue(set(merge.options["review_jobs"]) <= set(merge.dependencies))
        self.assertEqual(len([t for t in expand_sections(plan, {**config, "execution_profile": "standard"})[0]
                              if t.role == "proofs"]), 1)

    def test_stale_working_module_feedback_never_reaches_the_author(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"; (work / "project").mkdir(parents=True)
            file = work / "project/A.lean"; file.write_text("def current := 1\n")
            sha = tree_manifest(work / "project")["A.lean"]["sha256"]
            store = Store(root); task = Task("early_statement_review", "review.working-module", 3)
            store.initialize([task])
            aid = store.claim(task, {})
            row = {"available": True, "file": "A.lean", "module": "A", "source_sha256": sha,
                   "intake_sha256": "edition", "observations": ["feedback"]}
            store.commit(task, aid, Result(row), "review", {"files": {}, "sha256": "review"})
            def feedback(edition):
                return live_working_evidence(root, "author", {"intake": {"manifest_sha256": edition}}, work, store)
            self.assertIn("early_statement_feedback", feedback("edition"))
            self.assertEqual(feedback("other edition"), {})
            file.write_text("def revised := 2\n")
            self.assertEqual(feedback("edition"), {})

    def test_source_author_uses_its_own_session_for_checked_working_scope(self):
        from mathpaperverifier.core.continuity import continuation_plan
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            options = {"agent": "codex.exec"}
            primary = Task("primary_draft", "lean.support-draft", 2, options=options)
            working = Task("working_draft", "lean.support-draft", 3, ("primary_draft",), options=options)
            writer = Task("writer", "codex.exec", 3, role="statements", options={"paper_batch": True})
            store.initialize([primary, working, writer])
            config = {"continuous_authors": True, "fresh_manuscript": True}
            inputs = {"intake": {"manifest": {"sha256": "edition"}}}
            source = {"intake_sha256": "edition", "available": True, "source_only": True,
                      "acceptance_inherited": False, "files": [{"file": "A.lean"}], "native_response_complete": True}
            first = store.claim(primary, {})
            store.commit(primary, first, Result(source, session_id="one-writer"), "one", {"sha256": "s1", "files": {}})
            inputs["primary_draft"] = store.committed_attempt(first)
            plan = continuation_plan(store, working, config, inputs=inputs)
            self.assertEqual((plan["previous_attempt"], plan["session_id"]), (first, "one-writer"))
            second = store.claim(working, {})
            store.commit(working, second, Result(source, session_id="one-writer", continuation=plan),
                         "two", {"sha256": "s2", "files": {}})
            inputs["working_draft"] = store.committed_attempt(second)
            self.assertEqual(continuation_plan(store, writer, config, inputs=inputs)["previous_attempt"], second)
            inputs["intake"] = {"manifest": {"sha256": "changed-edition"}}
            self.assertIsNone(continuation_plan(store, writer, config, inputs=inputs))

    def test_freezing_graph_stops_only_the_provisional_writer_and_keeps_its_saved_sources(self):
        import sys
        import time
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace
        from fixture_support import inventory
        from mathpaperverifier.components.draft_handoff import DraftHandoff
        from mathpaperverifier.components.support_draft import SupportDraft
        from mathpaperverifier.core.contracts import load_json
        from mathpaperverifier.runtime.process import execute

        class WaitingDraft:
            info = ComponentInfo("fixture", "1", ("agent",), synthetic=True)
            def execute(self, task, context):
                file = context.work / "project" / "PaperOrder/Section01.lean"
                file.parent.mkdir(parents=True)
                file.write_text("theorem saved : True := True.intro\n")
                execute([sys.executable, "-c", "import time; time.sleep(30)"], context.work, context.work / "execution",
                        timeout=context.config["agent_timeout_seconds"], cancelled=context.cancelled)
                raise AssertionError("The optional author should have yielded its turn.")

        for name in ("primary_draft", "working_draft"):
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                root = Path(tmp)
                work = root / "work"; work.mkdir()
                graph = Task("graph_review", "review", 2)
                draft = Task(name, "lean.support-draft", 3, options={"agent": "fixture"})
                store = Store(root); store.initialize([graph, draft])
                graph_id = store.claim(graph, {})
                config = {"execution_profile": "prompt-paced", "primary_draft_seconds": 1500,
                          "agent_timeout_seconds": 6, "author_continuation": {"session_id": "prior"}}
                inputs = {"intake": {"result": {"data": {"baseline": None}}, "manifest": {"sha256": "source"}},
                          "primary_draft": {"result": {"data": {}}}, "inventory_checks": {"attempt": "machine"},
                          "inventory": {"attempt": "source", "manifest": {"sha256": "source"},
                                        "result": {"data": inventory()}}}
                context = Context(root, work, "draft", config, inputs, lambda: False, lambda *_: None)
                component = SupportDraft(SimpleNamespace(get=lambda *_: WaitingDraft()))
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pending = pool.submit(component.execute, draft, context)
                    receipt = work / "execution/receipt.json"
                    deadline = time.monotonic() + 4
                    while time.monotonic() < deadline and not (receipt.is_file() and load_json(receipt)["pid"]):
                        time.sleep(.02)
                    self.assertTrue(receipt.is_file(), "The provisional writer must already be running.")
                    store.commit(graph, graph_id, Result({}), "graph", {"files": {}, "sha256": "graph"})
                    result = pending.result(timeout=7)
                self.assertEqual(result.data["graph_handoff"]["graph_attempt"], graph_id)
                self.assertTrue(load_json(receipt)["interrupted"])
                self.assertFalse(load_json(receipt)["timeout"])
                self.assertTrue(result.data["source_only"])
                self.assertFalse(result.data["native_response_complete"])
                self.assertFalse(result.data["acceptance_inherited"])
                self.assertFalse((work / "draft-recovery").exists())
                self.assertEqual((work / result.data["files"][0]["file"]).read_text(), "theorem saved : True := True.intro\n")
                self.assertFalse(DraftHandoff(Task("formal", "codex.exec", 3, role="statements"), context).cancelled())
                self.assertFalse(DraftHandoff(Task("review", "codex.exec", 3, role="statement_review"), context).cancelled())
                self.assertFalse(component.execute(draft, context).data["available"])

    def test_early_mappings_are_candidates_on_the_exact_frozen_inventory(self):
        from contextlib import chdir
        from copy import deepcopy
        from fixture_support import inventory, project
        from mathpaperverifier.components.working_statements import adopt_primary_candidate
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "primary"; raw.mkdir()
            with chdir(raw):
                candidate = project("statements")
                write_json(raw / "source-bindings.json", candidate)
            paper = inventory()
            saved = {"attempt": "working-turn", "manifest": {"sha256": "files"}, "artifact": str(raw), "result": {
                "session_id": "primary", "synthetic": False, "origin": None, "data": {
                    "source_only": True, "acceptance_inherited": False, "native_response_complete": True,
                    "intake_sha256": "edition", "working_statements": {"inventory": digest(paper), "candidate": "source-bindings.json"}}}}
            inputs = {"inventory": {"result": {"data": paper}}, "intake": {"manifest": {"sha256": "edition"}},
                      "primary_draft": saved}
            work = root / "formal"; work.mkdir()
            context = Context(root, work, "formal", {"execution_profile": "prompt-paced"}, inputs,
                              lambda: False, lambda *_: None)
            formal = Task("author", "codex.exec", 3, role="statements", options={"paper_batch": True})
            changed = deepcopy(paper); changed["nodes"][0]["label"] = "A different registered statement"
            inputs["inventory"]["result"]["data"] = changed
            self.assertIsNone(adopt_primary_candidate(formal, context))
            inputs["inventory"]["result"]["data"] = paper
            inputs["intake"]["manifest"]["sha256"] = "new edition"
            self.assertIsNone(adopt_primary_candidate(formal, context))
            inputs["intake"]["manifest"]["sha256"] = "edition"
            result = adopt_primary_candidate(formal, context)
            self.assertTrue(result.origin["same_run_working_candidate"])
            self.assertEqual(result.origin["producer_sessions"], ["primary"])
            self.assertIsNone(result.session_id)
            self.assertNotIn("verdict", result.data)
            self.assertEqual(tree_manifest(work / "project"), tree_manifest(raw / "project"))

    def test_module_build_and_candidate_registration_have_separate_results(self):
        from contextlib import chdir, redirect_stdout, redirect_stderr
        from io import StringIO
        from fixture_support import inventory, project
        from mathpaperverifier.cli import main
        from mathpaperverifier.core.contracts import load_json
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = Task("inventory", "source", 2)
            task = Task("proof", "codex.exec", 4, ("inventory",), role="proofs")
            store = Store(root); store.initialize([source, task])
            source_id = store.claim(source, {})
            store.commit(source, source_id, Result(inventory()), "inventory", {"sha256": "src", "files": {}})
            inputs = {"inventory": {"attempt": source_id, "manifest_sha256": "src"}}
            attempt = store.claim(task, inputs)
            work = root / "work" / attempt; work.mkdir(parents=True)
            write_json(root / "request.json", {"command_timeout_seconds": 45})
            write_json(work / "controller-context.json", {"task": task.json(), "inputs": inputs})
            with chdir(work):
                candidate = project("proofs")
            relative = "PaperOrder/Section01.lean"
            write_json(work / "candidate.json", candidate)
            args = ["check-author-file", str(root), attempt, relative, "--candidate", "candidate.json"]
            def run_check():
                out, err = StringIO(), StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    code = main(args)
                return code, json.loads((out if code == 0 else err).getvalue())
            code, result = run_check()
            self.assertEqual((code, result["status"], result["candidate_check"]["ok"]), (0, "passed", True))
            self.assertFalse(result["candidate_check"]["publication"])
            receipt = load_json(work / result["receipt"])
            self.assertEqual(receipt["exit_code"], 0)
            candidate["local_checks"] = []
            write_json(work / "candidate.json", candidate)
            code, result = run_check()
            self.assertEqual((code, result["status"], result["candidate_check"]["ok"]), (2, "passed", False))
            self.assertIn("local:reflexivity", str(result["candidate_check"]["errors"]))
            (work / "project" / relative).write_text("def broken : Nat := True\n")
            code, result = run_check()
            self.assertEqual((code, result["status"], result["ok"]), (2, "failed", False))
            self.assertNotIn("candidate_check", result)
            self.assertTrue(result["diagnostics"])
            self.assertTrue(store.attempt_current(task.id, attempt))

    def test_milestones_distinguish_working_feedback_from_formal_clearance(self):
        from mathpaperverifier.runtime.timing import timeline
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            review = Task("node/hash/statement_review:n/direct", "codex.exec", 3, role="statement_review")
            merge = Task("node/hash/statement_merge:n", "nodes.merge", 3, (review.id,))
            proof = Task("node/hash/proof:n", "codex.exec", 4, role="proofs")
            store = Store(root); store.initialize([review, merge, proof])
            write_json(root / "bindings.json", {"controller": {"sha256": "program"}, "request_sha256": "request"})
            write_json(root / "request.json", {"workers": 4})
            store.event("created", {})
            store.event("author_module_built", {"job": "primary_draft", "attempt": "main", "ended": 1})
            store.event("early_statement_feedback", {"available": False, "observations": 0})
            store.event("early_statement_feedback", {"available": True, "observations": 0})
            first = store.claim(review, {})
            store.commit(review, first, Result({}, session_id="review"), "review", {"sha256": "r", "files": {}})
            proof_id = store.claim(proof, {})
            interim = timeline(root, alive=False)["milestones"]
            self.assertEqual(interim["first_author_module"]["at"], 1)
            self.assertEqual(interim["first_independent_statement_review_receipt"]["attempt"], first)
            self.assertEqual(interim["first_proof_author"]["attempt"], proof_id)
            self.assertNotIn("first_early_statement_feedback", interim)
            self.assertNotIn("first_independently_checked_statement_batch", interim)
            store.event("early_statement_feedback", {"available": True, "observations": 1, "acceptance_inherited": False})
            store.event("working_statements_adopted", {"source": "main", "semantic_review_inherited": False})
            second = store.claim(merge, {review.id: {"attempt": first, "manifest_sha256": "r"}})
            store.commit(merge, second, Result({}), "merge", {"sha256": "m", "files": {}})
            final = timeline(root, alive=False)["milestones"]
            self.assertEqual(final["first_independently_checked_statement_batch"]["attempt"], second)
            self.assertFalse(final["first_early_statement_feedback"]["acceptance_inherited"])
            self.assertFalse(final["first_working_candidate_adopted"]["semantic_review_inherited"])

    def test_early_observations_keep_unique_repairs_and_reject_only_unbound_rows(self):
        from copy import deepcopy
        from mathpaperverifier.components.early_author import bind_early_observations

        with TemporaryDirectory() as tmp:
            view = Path(tmp)
            (view / "p.tex").write_text("A header\nα unique\nrepeat repeat\n")
            def observation(declaration, line, quote, start):
                return {"declaration": declaration, "assessment": "uncertain", "reason": "Check this.",
                        "source": {"file": "p.tex", "start_line": line, "end_line": line, "excerpt": quote,
                                   "offsets": {"start": start, "end": start + len(quote)}}}
            unique = observation("x", 2, "unique", 11)
            mixed = [unique, observation("x", 3, "repeat", 42), observation("unknown", 2, "unique", 2),
                     observation("x", 2, "α", 0)]
            before = deepcopy(mixed)
            kept, rows = bind_early_observations(mixed, {"x": [1]}, view)
            self.assertEqual(mixed, before)
            self.assertEqual([row["status"] for row in rows], ["bound", "unresolved", "unresolved", "bound"])
            self.assertEqual([row["assessment"] for row in kept], ["uncertain", "uncertain"])
            self.assertEqual(kept[0]["source"]["offsets"], {"start": 2, "end": 8})
            self.assertEqual(rows[0]["corrections"][0]["before"]["offsets"], unique["source"]["offsets"])
            self.assertEqual(rows[3]["corrections"], [])
            self.assertTrue(all(rows[i]["reason"] for i in (1, 2)))

    def test_early_observation_binds_the_compile_source_and_independent_author_identity(self):
        from types import SimpleNamespace
        field = "The manuscript definition"
        class Reviewer:
            info = ComponentInfo("reviewer", "1", ("agent",))
            session = "independent"
            checksum = None
            def execute(self, task, context):
                packet = json.loads((context.work / "working-module.json").read_text())
                return Result({"module": packet["module"], "source_sha256": self.checksum or packet["source_sha256"], "observations": [
                    {"declaration": "x", "source": {"file": "p.tex", "start_line": 1, "end_line": 1, "excerpt": field},
                     "assessment": "uncertain", "reason": "Independent source check."}]}, session_id=self.session)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root); store.initialize([])
            view = root / "intake/view"; view.mkdir(parents=True); (view / "p.tex").write_text(field)
            checkpoint = root / "snap"; (checkpoint / "PaperOrder").mkdir(parents=True)
            (checkpoint / "PaperOrder/Section01.lean").write_text("def x := 0")
            files = tree_manifest(checkpoint)
            store.event("primary_author_source_checkpoint", {"intake_sha256": "edition", "attempt": "main",
                        "module": "PaperOrder.Section01", "root": "snap", "manifest": {"files": files, "sha256": digest(files)}})
            log = root / "work/main/execution/stdout.jsonl"; log.parent.mkdir(parents=True)
            log.write_text(json.dumps({"type": "thread.started", "thread_id": "main"})+"\n")
            work = root / "audit"; work.mkdir()
            context = Context(root, work, "audit", {"agent_timeout_seconds": 100, "primary_draft_seconds": 100},
                              {"intake": {"manifest": {"sha256": "edition"}, "artifact": str(view.parent),
                                          "result": {"data": {"view": "view"}}}}, lambda: False, lambda *_: None)
            reviewer = Reviewer()
            component = EarlyStatementReview(SimpleNamespace(get=lambda *_: reviewer))
            task = Task("early_statement_review", "review.working-module", 3, options={"agent": "reviewer"})
            self.assertTrue(component.execute(task, context).data["available"])
            reviewer.checksum = "another snapshot"
            self.assertFalse(component.execute(task, context).data["available"])
            reviewer.checksum = None
            reviewer.session = "main"
            denied = component.execute(task, context).data
            self.assertFalse(denied["available"])
            self.assertFalse(denied["acceptance_inherited"])
