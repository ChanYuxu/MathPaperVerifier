"""Efficiency shortcuts must retain exact coverage and original identities."""
from pathlib import Path
import json
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mathpaperverifier.core.contracts import ContractError, Result, Task
from mathpaperverifier.core.continuity import continuation_plan, observed_increment
from mathpaperverifier.core.store import Store


class FinalReviewParallelism(unittest.TestCase):
    def test_mixed_duplicate_retry_preserves_real_partition_receipt_structure(self):
        from mathpaperverifier.components.final_review import run_workers
        from mathpaperverifier.components.partition_retry import retry_wave
        from mathpaperverifier.core.contracts import Context, load_json, write_json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            context = Context(root, root, "fixture", {"workers": 2}, {}, lambda: False, lambda *_: None)
            def fake_worker(task, local, scope, rows):
                sid, n = {"a":("first",100),"b":("first",80),"c":("fresh",60)}[scope]
                write_json(local.work/"execution/receipt.json", {"fixture":True})
                write_json(local.work/"usage-observation.json", dict(session_id=sid, completed=True,
                           usage=dict(input_tokens=n, cached_input_tokens=0, uncached_input_tokens=n, output_tokens=1)))
                return Result({}, synthetic=True, session_id=sid)
            def wave(scopes):
                return run_workers(None, context, {name:[] for name in scopes}, fake_worker, "fixture-"+scopes)
            _, ids, usage = wave("a")
            with self.assertRaisesRegex(ContractError, "new recorded session"):
                retry_wave(root, ids, usage, lambda: wave("bc"))
            observed = load_json(root/"usage-observation.json")
            self.assertEqual(observed["usage"]["input_tokens"], 160)
            self.assertTrue(observed["partial_native_usage"])
            self.assertEqual(observed["additional_sessions"], ["fresh"])

    def test_independent_workers_join_one_exact_report_checklist(self):
        from threading import Barrier
        from mathpaperverifier.components import final_review
        from mathpaperverifier.core.contracts import Context, load_json, write_json
        from mathpaperverifier.core.policy import review_requirements

        inputs = {name: {"manifest": {"sha256": name}, "result": {"data": value}} for name, value in {
            "inventory": {"nodes": [{"id": "T"}], "citation_uses": [{"id": "C"}], "contributions": [], "problems": []},
            "citation_checks": {}, "report_draft": {"interface_revisions": [{"id": "R"}]},
            "literature": {"claims": [], "comparisons": [{"id": "P"}]},
        }.items()}
        barrier = Barrier(3, timeout=5)

        def worker(task, context, *, final_scope):
            scope, rows = final_scope
            barrier.wait()
            write_json(context.work / "execution/receipt.json", {"exit_code": 0})
            write_json(context.work / "usage-observation.json", {"session_id": scope, "completed": True,
                       "usage": {"input_tokens": 10, "cached_input_tokens": 2}})
            return Result({"verdict": "completed_with_findings" if scope == "citations" else "passed",
                "checks": [{"item": item, "aspect": aspect, "decision": "consistent", "reason": scope} for item, aspect in sorted(rows)],
                "interface_revision_decisions": [{"id": "R", "classification": "consistent", "reason": scope}] if scope == "manuscript" else [],
                "matches": [], "proof_assessments": [], "repair_decisions": [], "findings": [], "reason": scope}, session_id=scope)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            context = Context(root, root, "attempt", {"workers": 3}, inputs, lambda: False, lambda *_: None)
            result = final_review.execute(Task("final_review", "codex.exec", 5, role="final_review"), context, worker)
            self.assertEqual(result.session_id, "manuscript")
            self.assertEqual(result.additional_sessions, ["citations", "literature"])
            self.assertEqual(result.usage["input_tokens"], 30)
            self.assertEqual(result.data["verdict"], "completed_with_findings")
            self.assertEqual({(row["item"], row["aspect"]) for row in result.data["checks"]}, review_requirements("final_review", inputs))
            evidence = load_json(root / "checks/final-review-partitions.json")
            self.assertEqual(evidence["inputs"]["report_draft"], "report_draft")
            self.assertEqual(len(evidence["observations"]), 3)

    def test_missing_or_duplicated_scoped_judgment_cannot_be_merged(self):
        from mathpaperverifier.components.final_review import validate_slice
        row = {"item": "C", "aspect": "citation_premises"}
        for malformed in ([], [row, row], [{**row, "aspect": "citation_source"}]):
            with self.subTest(checks=malformed), self.assertRaisesRegex(ContractError, "assigned checks"):
                validate_slice(Result({"checks": malformed, "interface_revision_decisions": []}),
                               {("C", "citation_premises")}, set())


class Continuity(unittest.TestCase):
    def test_primary_lean_author_can_continue_only_from_the_exact_current_draft(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            scratch = Task("primary_draft", "lean.support-draft", 2, options={"agent": "codex.exec"})
            inventory = Task("inventory", "codex.exec", 2, role="inventory", options={"whole_paper_author": True})
            author = Task("author", "codex.exec", 3, role="statements", options={"paper_batch": True})
            store.initialize([scratch, inventory, author])
            seed = store.claim(scratch, {})
            record = {"available": True, "files": [{"file": "draft-sources/A.lean", "sha256": "file"}],
                      "native_response_complete": True, "source_only": True, "acceptance_inherited": False,
                      "intake_sha256": "source-1"}
            store.commit(scratch, seed, Result(record, session_id="draft-author"), "draft", {"sha256": "draft-1", "files": {}})
            raw = store.claim(inventory, {})
            store.commit(inventory, raw, Result({}, session_id="source-author"), "source", {"files": {}})
            config = {"continuous_authors": True, "fresh_manuscript": True}
            inputs = {"primary_draft": store.committed_attempt(seed), "intake": {"manifest": {"sha256": "source-1"}}}
            plan = continuation_plan(store, author, config, inputs=inputs)
            self.assertEqual(plan["previous_attempt"], seed)
            self.assertEqual(plan["session_id"], "draft-author")
            wrong_edition = {**inputs, "intake": {"manifest": {"sha256": "source-2"}}}
            self.assertEqual(continuation_plan(store, author, config, inputs=wrong_edition)["session_id"], "source-author")
            aid = store.claim(author, {})
            with self.assertRaisesRegex(ContractError, "exact committed Lean"):
                forged = {**plan, "primary_draft_sha256": "another-draft"}
                store.commit(author, aid, Result({}, session_id="draft-author", continuation=forged), "paper", {"files": {}})
            store.commit(author, aid, Result({}, session_id="draft-author", continuation=plan), "paper", {"files": {}})

    def test_committed_whole_paper_inventory_can_seed_the_formal_author(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            source = Task("inventory", "codex.exec", 2, role="inventory", options={"whole_paper_author": True})
            author = Task("author", "codex.exec", 3, role="statements", options={"paper_batch": True})
            reviewer = Task("review", "codex.exec", 3, role="statement_review", options={"paper_batch": True})
            store.initialize([source, author, reviewer])
            config = {"continuous_authors": True}
            first = store.claim(source, {})
            store.commit(source, first, Result({}, session_id="initial", outcome="needs_revision"), "unused", {"files": {}})
            self.assertIsNone(continuation_plan(store, author, config))
            store.invalidate(source.id, "Correct the source draft.")
            accepted = store.claim(source, {})
            store.commit(source, accepted, Result({}, session_id="integrated"), "unused", {"files": {}})
            plan = continuation_plan(store, author, config)
            self.assertEqual(plan["previous_attempt"], accepted)
            self.assertEqual(plan["session_id"], "integrated")
            self.assertIsNone(continuation_plan(store, reviewer, config))
            next_id = store.claim(author, {})
            store.commit(author, next_id, Result({}, session_id="integrated", continuation=plan), "unused", {"files": {}})

    def test_only_committed_same_author_can_continue_and_review_cannot(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            author = Task("author", "codex.exec", 3, role="statements", options={"paper_batch": True})
            proof = Task("proof", "codex.exec", 4, role="proofs", options={"paper_batch": True})
            review = Task("review", "codex.exec", 4, role="proof_review", options={"paper_batch": True})
            store.initialize([author, proof, review])
            config = {"continuous_authors": True}
            aid = store.claim(author, {})
            self.assertIsNone(continuation_plan(store, proof, config))
            store.commit(author, aid, Result({}, session_id="synthetic-author", usage={"input_tokens": 100}), "unused", {"files": {}})
            plan = continuation_plan(store, proof, config)
            self.assertEqual(plan["session_id"], "synthetic-author")
            self.assertIsNone(continuation_plan(store, review, config))
            self.assertIsNone(continuation_plan(store, proof, {"continuous_authors": False}))
            next_id = store.claim(proof, {})
            store.commit(proof, next_id, Result({}, session_id="synthetic-author", continuation=plan), "unused", {"files": {}})
            review_id = store.claim(review, {})
            with self.assertRaisesRegex(ContractError, "fresh actual session"):
                store.commit(review, review_id, Result({}, session_id="synthetic-author"), "unused", {"files": {}})
            with self.assertRaisesRegex(ContractError, "same mathematical author"):
                store.commit(review, review_id, Result({}, session_id="synthetic-author", continuation=plan), "unused", {"files": {}})

    def test_missing_team_usage_retains_observed_subtotal_without_claiming_completeness(self):
        from mathpaperverifier.runtime.usage import author_subtotals
        lead = {"input_tokens": 113, "cached_input_tokens": 13, "uncached_input_tokens": 100, "output_tokens": 17}
        self.assertEqual(author_subtotals([lead]), {"usage":lead,"partial_native_usage":False})
        branch = author_subtotals([lead, {}, {"output_tokens":9, "input_tokens":None}])
        self.assertTrue(branch["partial_native_usage"])
        self.assertEqual(branch["usage"], {**lead, "output_tokens":26})
        # A superseded early contributor must not hide missing counts.
        joined = author_subtotals([branch["usage"], lead], partial=branch["partial_native_usage"])
        self.assertTrue(joined["partial_native_usage"])
        self.assertEqual(joined["usage"]["output_tokens"], 43)
        self.assertEqual(author_subtotals([{}])["usage"], {})

    def test_cumulative_counters_are_differenced_and_reset_is_unknown(self):
        delta, scope = observed_increment({"input_tokens": 120, "output_tokens": 19}, {"input_tokens": 100, "output_tokens": 12})
        self.assertEqual(delta, {"input_tokens": 20, "output_tokens": 7})
        self.assertEqual(scope, "observed-session-total-difference")
        self.assertEqual(observed_increment({"input_tokens": 3}, {"input_tokens": 100})[0], {"input_tokens": None})

    def test_native_events_use_latest_totals_instead_of_summing_history(self):
        from mathpaperverifier.runtime.usage import codex_observation
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "events.jsonl"
            p.write_text('\n'.join(json.dumps(x) for x in [
                {"type": "thread.started", "thread_id": "synthetic"},
                {"type": "turn.completed", "usage": {"input_tokens": 100}},
                {"type": "turn.completed", "usage": {"input_tokens": 120}}]))
            self.assertEqual(codex_observation(p)["usage"]["input_tokens"], 120)

    def test_failed_continuation_is_counted_once_and_keeps_committed_ownership(self):
        from mathpaperverifier.runtime.engine import Engine
        from mathpaperverifier.core.contracts import write_json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); store = Store(root)
            author = Task("author", "codex.exec", 3, role="statements", options={"paper_batch": True})
            proof = Task("proof", "codex.exec", 4, role="proofs", options={"paper_batch": True})
            store.initialize([author, proof]); aid = store.claim(author, {})
            store.commit(author, aid, Result({}, session_id="synthetic", usage={"input_tokens": 100}), "unused", {"files": {}})
            plan = continuation_plan(store, proof, {"continuous_authors": True})
            failed = store.claim(proof, {}); work = root / "work" / failed; work.mkdir(parents=True)
            write_json(work / "author-continuation.json", plan)
            write_json(work / "usage-observation.json", {"session_id": "synthetic", "usage": {"input_tokens": 150}})
            engine = Engine.__new__(Engine); engine.run = root
            observation = engine.failure_observation(failed, interval=True)
            self.assertEqual(observation["usage"]["input_tokens"], 50)
            store.fail(proof, failed, "Synthetic transport failure", observation=observation)
            next_plan = continuation_plan(store, proof, {"continuous_authors": True})
            self.assertEqual(next_plan["previous_attempt"], aid)
            self.assertEqual(next_plan["reported_totals_before"], {"input_tokens": 150})
            self.assertEqual(observed_increment({"input_tokens": 175}, next_plan["reported_totals_before"])[0], {"input_tokens": 25})


class Evidence(unittest.TestCase):
    def test_immutable_large_expression_snapshots_check_current_bytes_and_stay_independent(self):
        from mathpaperverifier.components.review_packets import compact
        from mathpaperverifier.core.files import file_binding, tree_manifest
        from mathpaperverifier.core.contracts import ContractError
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            first,second=root/"one",root/"two"
            obj={"expression":["∀ n : Nat,", "n = n"*2000]}
            a=compact(obj,first)
            packet={"artifact":str(first),"manifest":{"files":tree_manifest(first)}}
            self.assertEqual(compact(obj,second,packets=(packet,)),a)
            rel=a["expression_ref"]["file"]
            self.assertFalse((first/rel).samefile(second/rel))
            (second/rel).write_bytes(b"corrupted")
            with self.assertRaises(ContractError):
                compact(obj,second,packets=(packet,))
            self.assertEqual(a["expression_ref"]["sha256"],file_binding(first/rel)["sha256"])
            (first/rel).write_bytes(b"also changed")
            with self.assertRaises(ContractError):
                compact(obj,root/"three",packets=(packet,))
            self.assertNotEqual(compact({"expression":"new"*2000},root/"new",packets=(packet,)),a)

    def test_proof_rework_resolves_statement_batch_owner_instead_of_proof_anchor(self):
        from mathpaperverifier.runtime.engine import Engine
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); store = Store(root)
            statement = Task("node/g/statement:D", "fixture", 3, role="statements", options={"node": "D", "target_nodes": ["D", "T"]})
            proof = Task("node/g/proof:T", "fixture", 4, (statement.id,), role="proofs", options={"node": "T", "target_nodes": ["T"]})
            store.initialize([statement, proof]); engine = Engine.__new__(Engine); engine.run = root; engine.store = store
            self.assertTrue(engine.rework(proof, Result({}, outcome="needs_revision", rework_category="statement")))
            self.assertEqual(store.events(kind="rework")[-1]["payload"]["target"], statement.id)

    def test_final_finding_for_non_anchor_member_reworks_its_real_batch(self):
        from mathpaperverifier.runtime.engine import Engine
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); store = Store(root)
            author = Task("node/g/statement:D", "fixture", 3, role="statements", options={"node": "D", "target_nodes": ["D", "T"]})
            final = Task("final_review", "fixture", 5, role="final_review")
            store.initialize([author, final]); engine = Engine.__new__(Engine); engine.run = root; engine.store = store
            result = Result({"findings": [{"node": "T", "kind": "statement"}]}, outcome="needs_revision", rework_category="statement")
            self.assertTrue(engine.rework(final, result, review={"task": final.id}))
            self.assertEqual(store.events(kind="rework")[-1]["payload"]["target"], author.id)

    def test_large_expressions_remain_lossless_and_small_bodies_readable(self):
        from mathpaperverifier.components.review_packets import compact
        from mathpaperverifier.core.files import file_binding
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            body = "compiler expression" * 5000
            result = compact({"small": {"type": "Prop", "body": "False"}, "big": {"type": "Nat", "body": body}}, root)
            self.assertEqual(result["small"]["body"], "False")
            ref = result["big"]["body_ref"]
            self.assertEqual(json.loads((root / ref["file"]).read_text()), body)
            self.assertEqual(file_binding(root / ref["file"])["sha256"], ref["sha256"])
            self.assertLess(len(json.dumps(result)), 1500)

    def test_paper_batch_keeps_all_nodes_and_proof_excludes_only_definitions(self):
        from mathpaperverifier.core.batches import paper_batches
        nodes = [{"id": "D", "kind": "definition", "section": "1", "proof_section": None},
                 {"id": "T", "kind": "theorem", "section": "2", "proof_section": "3"}]
        self.assertEqual(paper_batches({"nodes": nodes}, "statement")[0]["nodes"], ["D", "T"])
        self.assertEqual(paper_batches({"nodes": nodes}, "proof")[0]["sections"], ["3"])

    def test_merging_delta_review_preserves_actual_per_item_reviewers(self):
        from mathpaperverifier.core.review_reuse import combine, sessions
        task = Task("bt", "fixture", 3, role="backtranslation")
        reused = {"node": "D", "role": "backtranslation", "session_id": "synthetic-old-independent",
                  "synthetic": True, "payload": {"translations": [{"node": "D", "statement": "d", "natural_language": "old"}], "local_translations": []}}
        fresh = Result({"translations": [{"node": "T", "statement": "t", "natural_language": "new"}], "local_translations": []}, session_id="synthetic-new-independent")
        result = combine(task, fresh, {"reused": [reused], "fresh": ["T"]})
        self.assertEqual({row["node"] for row in result.data["translations"]}, {"D", "T"})
        from dataclasses import asdict
        self.assertEqual(sessions(asdict(result)), {"synthetic-old-independent", "synthetic-new-independent"})

    def test_background_citation_locator_does_not_rewrite_math_but_operative_use_does(self):
        from copy import deepcopy
        from fixture_support import inventory
        from mathpaperverifier.core.revision import impact
        before = inventory()
        before["citation_uses"] = [{"id": "U", "node": "T", "role": "background", "source": before["nodes"][1]["source"], "locator": "old"}]
        after = deepcopy(before); after["citation_uses"][0]["locator"] = "corrected"
        result = impact(before, after)
        self.assertFalse(result["statement"]); self.assertFalse(result["proof"])
        self.assertEqual(result["literature"][0]["node"], "U")
        before["citation_uses"][0]["role"] = after["citation_uses"][0]["role"] = "proof"
        self.assertEqual({row["node"] for row in impact(before, after)["proof"]}, {"T"})

    def test_source_offsets_are_fixed_only_for_unique_exact_excerpts(self):
        from mathpaperverifier.core.source_locators import normalize
        from mathpaperverifier.core.policy import source_span
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); (root / "paper.tex").write_text("repeated\nunique theorem\nrepeated\n")
            span = {"file": "paper.tex", "start_line": 1, "end_line": 1, "excerpt": "unique theorem"}
            self.assertEqual(len(normalize(span, root)), 1)
            self.assertEqual(span["start_line"], 2)
            ambiguous = {**span, "excerpt": "repeated"}
            self.assertFalse(normalize(ambiguous, root))
            self.assertEqual(ambiguous["start_line"], 2)
            (root / "paper.tex").write_text("x\nx\nx\n")
            overlapping = {"file": "paper.tex", "start_line": 10, "end_line": 11, "excerpt": "x\nx"}
            self.assertFalse(normalize(overlapping, root))
            self.assertEqual(overlapping["start_line"], 10)
            text = "heading\nα; repeated here\nrepeated\n"
            (root / "paper.tex").write_text(text, encoding="utf-8")
            clip = {"file": "paper.tex", "start_line": 2, "end_line": 2, "excerpt": "repeated",
                    "offsets": {"start": text.index("repeated"), "end": text.index("repeated") + 8}}
            self.assertEqual(len(normalize(clip, root)), 1)
            self.assertEqual(source_span(clip, root)["offsets"], {"start": 3, "end": 11})
            whole_line = {**clip, "excerpt": "α; repeated here\n", "offsets": {"start": 8, "end": 25}}
            repaired = normalize(whole_line, root)
            self.assertEqual(whole_line["excerpt"], "α; repeated here")
            self.assertNotEqual(repaired[0]["excerpt_sha256"], repaired[0]["submitted_excerpt_sha256"])
            self.assertEqual(source_span(whole_line, root)["end_line"], 2)
            self.assertFalse(normalize({**whole_line, "excerpt": "α; changed here\n"}, root))

    def test_worker_view_keeps_actual_lean_and_full_result_is_not_mutated(self):
        from mathpaperverifier.components.review_packets import worker_view
        value = {"data": {"ok": True, "catalogue_file": "checked.json", "signature": {"sha256": "S", "declarations": {"d": {}}},
                          "lean_packet": {"nodes": {"D": {"lean": "def d : Nat := 1"}}}}}
        view = worker_view(value)
        self.assertEqual(view["data"]["lean_packet"], value["data"]["lean_packet"])
        self.assertEqual(view["data"]["signature"], {"sha256": "S", "declaration_count": 1})
        self.assertIn("declarations", value["data"]["signature"])

    def test_source_review_packet_keeps_source_premises_and_dependency_locators(self):
        from fixture_support import inventory
        from mathpaperverifier.components.review_packets import source_review_view

        data = inventory()
        data["nodes"][1]["proof_steps"][0]["premises"] = ["local-premise"]
        data["premises"] = [{"id": "local-premise", "node": "D"}, {"id": "unrelated-premise", "node": "D"}]
        packet = source_review_view({"data": data}, ["T"])["data"]
        self.assertEqual([row["id"] for row in packet["nodes"]], ["T"])
        self.assertEqual([row["id"] for row in packet["premises"]], ["local-premise"])
        self.assertEqual(packet["prerequisite_index"][0]["source"], data["nodes"][0]["source"])
        self.assertEqual([row["id"] for row in data["nodes"]], ["D", "T"])

    def test_binary_import_vectors_are_not_repeated_in_agent_reading_views(self):
        from copy import deepcopy
        from mathpaperverifier.components.review_packets import worker_view, blind_view
        signature = {"sha256": "S", "declarations": {"d": {}}, "environment": {"imports": {str(n): {"path": "compiler-binary", "sha256": "a" * 64} for n in range(1000)}}}
        packet = {"nodes": {"D": {"type": "Prop", "body": "False"}}, "signature": signature}
        result = {"data": {"ok": True, "catalogue_file": "checked.json", "signature": signature, "lean_packet": packet}}
        original = deepcopy(result)
        value = worker_view(result)
        self.assertEqual(result, original)
        self.assertLess(len(json.dumps(value)), 1500)
        self.assertLess(len(json.dumps(blind_view(packet))), 1000)
        self.assertEqual(value["data"]["lean_packet"]["nodes"], packet["nodes"])

    def test_changed_local_goal_source_reopens_its_fidelity_without_changing_main_statement(self):
        from copy import deepcopy
        from fixture_support import inventory
        from mathpaperverifier.core.revision import node_fingerprints
        before = inventory(); after = deepcopy(before)
        after["nodes"][1]["required_checks"][0]["claim"] = "A materially different inference claim."
        old = node_fingerprints(before["nodes"][1], before)
        new = node_fingerprints(after["nodes"][1], after)
        self.assertEqual(old["statement"], new["statement"])
        self.assertNotEqual(old["goal_sources"], new["goal_sources"])

    def test_proof_repair_scope_follows_consumers_and_explicit_affected_items(self):
        from mathpaperverifier.core.review_reuse import repair_review_nodes

        def node(nid, *, uses=(), context=()):
            return {"id": nid, "statement_dependencies": [], "proof_dependencies": list(uses),
                    "context_dependencies": list(context)}

        inventory = {"nodes": [node("setup"), node("lemma", uses=["setup"]), node("theorem", uses=["lemma"]),
                               node("corollary", context=["theorem"]), node("appendix"), node("independent")]}
        repair = {"node": "lemma", "affected_nodes": ["lemma", "appendix"]}
        self.assertEqual(repair_review_nodes(inventory, []), set())
        self.assertEqual(repair_review_nodes(inventory, [repair]), {"lemma", "theorem", "corollary", "appendix"})

    def test_proof_scope_keeps_all_global_repair_records_and_only_own_differences(self):
        from fixture_support import parallel_inventory
        from mathpaperverifier.core.review_reuse import proof_scope
        from mathpaperverifier.core.policy import review_requirements
        from copy import deepcopy
        def ref(value): return {"result": {"data": value}}
        checked = ref({"source_dependency_comparison": {"T": {"D": {"status": "review_required"}}, "U": {"D": {"status": "review_required"}}},
                       "step_dependency_comparison": {"T/s1": {"D": {"status": "review_required"}}, "U/s1": {"D": {"status": "review_required"}}}})
        inputs = {"inventory": ref(parallel_inventory()), "proofs": ref({"repairs": []}), "proof_checks": checked, "original_check": checked}
        original = deepcopy(inputs)
        value = proof_scope(inputs, ["T"])
        requirements = review_requirements("proof_review", value, ["T"])
        self.assertTrue(all(not key.startswith("U/") for key, _ in requirements))
        self.assertIn(("T/D", "dependency_difference"), requirements)
        self.assertIn(("T/s1/D", "step_dependency_difference"), requirements)
        self.assertEqual(inputs, original)
        self.assertIs(value["proof_checks"], value["original_check"])
        inputs["proofs"]["result"]["data"]["repairs"] = [{"id": "R", "node": "U"}]
        self.assertEqual(proof_scope(inputs, ["T"])["proofs"], inputs["proofs"])

    def test_registry_windows_are_not_a_global_source_edit(self):
        from copy import deepcopy
        from fixture_support import PAPER, inventory
        from mathpaperverifier.core.source import source_context_changed
        with tempfile.TemporaryDirectory() as folder:
            old, new = Path(folder) / "old", Path(folder) / "new"
            old.mkdir(); new.mkdir()
            for root in (old, new): (root / "paper.tex").write_text(PAPER)
            before = inventory(); after = deepcopy(before)
            after["nodes"][0]["source"]["excerpt"] = "An admissible number equals itself."
            self.assertFalse(source_context_changed(old, before, new, after))
            (new / "paper.tex").write_text("\\newcommand{\\Carrier}{OtherType}\n" + PAPER)
            self.assertTrue(source_context_changed(old, before, new, after))


@unittest.skipUnless((Path.home() / ".elan/toolchains/leanprover--lean4---v4.32.0/bin/lean").is_file(), "Pinned Lean fixture unavailable")
class Pipeline(unittest.TestCase):
    from test_engine import EngineTests
    setUp = EngineTests.setUp
    make = EngineTests.make

    def test_paper_author_continuation_and_cross_batch_item_reuse(self):
        from fixture_support import PARALLEL_PAPER
        (self.source / "paper.tex").write_text(PARALLEL_PAPER)
        plugins = [{"factory": "fixture_plugins:agent", "options": {"parallel_nodes": True, "section_files": True, "preproved_statements": ["U"]}}]
        original, engine = self.make(execution_granularity="section", incremental_checks=True, plugins=plugins)
        self.assertEqual(engine.run_until_wait(max_actions=85), "complete", [(r["id"], r["state"], r["error"]) for r in Store(original).jobs() if r["state"] != "done"])
        native = [r for r in Store(original).attempts() if r["result"] and r["result"].get("continuation")]
        self.assertTrue(native)
        self.assertTrue(all(r["result"]["usage"]["input_tokens"] == 100 for r in native))
        registry, census = self.make(execution_granularity="section", incremental_checks=True, plugins=plugins)
        self.assertEqual(census.run_until_wait(max_actions=6), "ready")
        graph_attempt = Store(registry).completed()["graph_review"]["attempt"]
        baseline = {"path": str(original), "kind": "native", "subject": Store(original).completed()["delivery"]["attempt"], "project": None,
                    "inventory_path": str(registry), "inventory_subject": graph_attempt}
        paper, engine = self.make(execution_granularity="paper", incremental_checks=True, plugins=plugins, scope="revision", baseline=baseline)
        self.assertEqual(engine.run_until_wait(max_actions=65), "complete", [(r["id"], r["state"], r["error"]) for r in Store(paper).jobs() if r["state"] != "done"])
        store = Store(paper)
        self.assertEqual(store.completed()["graph_review"]["result"]["origin"]["attempt"], graph_attempt)
        authors = [r for r in store.jobs() if r["spec"]["options"].get("batch") and r["spec"]["role"] in {"statements", "proofs"}]
        self.assertEqual(len(authors), 2)
        self.assertTrue(all(r["result"]["origin"]["kind"] == "inherited" for r in authors))
        self.assertTrue(any(r["result"]["origin"].get("granularity_rebound") for r in authors))
        judgments = [r for r in store.jobs() if r["spec"]["options"].get("batch") and r["spec"]["role"] in {"backtranslation", "statement_review", "proof_review"}]
        self.assertTrue(any(r["result"]["reused_items"] for r in judgments))
        self.assertTrue(all(r["result"]["session_id"] is None for r in judgments))
        proof_review = next(r for r in judgments if r["spec"]["role"] == "proof_review")
        self.assertEqual({row["node"] for row in proof_review["result"]["reused_items"]}, {"T", "U"})
        self.assertIsNotNone(store.completed()["citation_checks"]["result"]["data"]["kernel_replay"])
        self.assertEqual(store.completed()["acceptance"]["result"]["data"]["status"], "interim")
