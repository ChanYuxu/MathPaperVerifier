from dataclasses import asdict
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

from mathpaperverifier.core.contracts import ContractError, Result, Task
from mathpaperverifier.core.review_reuse import rework_review_scope
from mathpaperverifier.runtime.branch_reviews import deferred, pending
from mathpaperverifier.core.store import Store
from mathpaperverifier.runtime.engine import Engine


class ReviewBatchRework(unittest.TestCase):
    def test_blind_supplement_keeps_gaps_and_reports_all_unrelated_observations(self):
        from mathpaperverifier.components.census_recheck import allowed_lines, prior_record, validate_supplement
        from mathpaperverifier.core.contracts import digest
        def span(a,b=None,f="p.tex"):
            return {"start_line":a, "end_line":b or a, "file":f}
        base = {"nodes":[{"id":"old", "source":span(6)}], "references":[{"opaque":1}]}
        passages = [{"node":"registration-private", "source":span(197),
                     "other_passages":[span(181,184), span(197), span(205,210)]}]
        scope = {"passages":passages, "scope_sha256":digest({"intake":"i","passages":passages}),
                 "intake_sha256":"i"}
        self.assertEqual(allowed_lines(scope), [{"file":"p.tex","first":a,"last":b}
                                               for a,b in ((181,184),(197,197),(205,210))])
        def check(*rows):
            return validate_supplement(dict(base,nodes=base["nodes"]+list(rows)),scope,{"data":base})
        self.assertEqual(check(),0)
        self.assertEqual(check({"id":"edge","source":span(184)},{"id":"second","source":span(209,214)}),2)
        with self.assertRaises(ContractError) as caught:
            check({"id":"gap","source":span(185,195)}, {"id":"other","source":span(197,f="q.tex")})
        self.assertIn("gap (p.tex:185-195)", str(caught.exception))
        self.assertIn("other (q.tex:197-197)", str(caught.exception))
        self.assertNotIn("registration-private", str(caught.exception))
        passages[0]["source"]["start_line"] = 180
        with self.assertRaisesRegex(ContractError,"passages changed"):
            prior_record(Mock(config={"rework":[{"review":{"source_census_recheck":scope}}]},
                              inputs={"intake":{"manifest":{"sha256":"i"}}}))

    def test_earlier_proof_conflict_requires_the_complete_machine_receipt(self):
        from mathpaperverifier.core.contracts import digest, write_json
        from mathpaperverifier.core.files import tree_manifest
        from mathpaperverifier.runtime.branch_reviews import prior_proof_conflicts, rework_feedback
        from dataclasses import replace

        task = Task("merge", "nodes.merge", 4, options={"target_nodes":["B","C"],"phase":"proof","previous_merge":"old"})
        changes = [{"node":"A","decision":"reject","frozen_changes":["proof"],"changed_fields":["proof"]}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "integration-differences.json"
            def packet(rows):
                write_json(path, {"phase":"proof","changes":rows})
                result = Result({"merge_conflict":True,"integration_changes_sha256":digest(rows)},
                                outcome="needs_revision",rework_category="proof")
                files = tree_manifest(Path(tmp))
                return result, {"task":task.id,"artifact":tmp,"manifest":{"files":files,"sha256":digest(files)}}
            result, record = packet(changes)
            self.assertEqual(prior_proof_conflicts(task, result, record), ["A"])
            self.assertEqual(prior_proof_conflicts(replace(task, component="other"), result, record), [])
            record["prior_proof_conflicts"] = ["A"]
            events = [{"seq":1,"payload":{"affected":["review"],"target":"proof:B","reason":"rebase","review":record}}]
            feedback = rework_feedback(events, "review")
            self.assertEqual(rework_review_scope(feedback, "proof_review"), ({"A"}, []))
            self.assertEqual(rework_review_scope(feedback, "statement_review"), (set(), ["proof:B"]))
            self.assertEqual(rework_review_scope(feedback + [{"target":"proof:B"}], "proof_review"), ({"A"}, ["proof:B"]))
            path.write_text("{}")
            self.assertFalse(prior_proof_conflicts(task, result, record))
            for bad in ({"node":"B"},{"decision":"awaiting_proof_review"},{"changed_fields":["proof","local_goals"]},
                        {"frozen_changes":["statement"],"changed_fields":["statement"]}):
                self.assertFalse(prior_proof_conflicts(task, *packet([{**changes[0], **bad}])))

    def test_mechanical_rework_requires_an_owner_whose_output_can_reach_the_check(self):
        from mathpaperverifier.core.contracts import RevisionRequired, write_json
        from mathpaperverifier.runtime.branch_reviews import proof_context_routing

        def author(nid):
            return Task("author-" + nid, "agent", 4, role="proofs", options={"node": nid})

        machine = Task("merge-B", "nodes.merge", 4, ("prior", "author-B"), options={"node": "B"})
        tasks = [author(nid) for nid in "ABC"] + [Task("prior", "nodes.merge", 4, ("author-A",))]
        ledger = Mock()
        ledger.jobs.return_value = [{"id": task.id, "spec": task.json()} for task in tasks]
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            receipt = "post-merge/unbound-source-premises.json"
            (work / "post-merge").mkdir()

            def evidence(nodes):
                rows = [{"node": nid, "goal": "goal-" + nid, "premise": "p-" + nid} for nid in nodes]
                write_json(work / receipt, {"phase": "proof", "blocking_uses": rows})
                return RevisionRequired("proof", "Open premises", details={
                    "unbound_source_premises": receipt, "findings": [{"node": nid} for nid in nodes]})

            impossible = proof_context_routing(machine, evidence("C"), work, ledger)
            self.assertEqual(impossible["repairable_nodes"], [])
            self.assertEqual(impossible["owner_jobs"], {"C": ["author-C"]})
            mixed = proof_context_routing(machine, evidence("ABC"), work, ledger)
            self.assertEqual(mixed["repairable_nodes"], ["A", "B"])
            self.assertEqual(mixed["unreachable_nodes"], ["C"])
            review = Task("review", "agent", 4, role="proof_review", options={"node": "B"})
            self.assertIsNone(proof_context_routing(review, evidence("C"), work, ledger))
            self.assertIsNone(proof_context_routing(machine, RevisionRequired("proof", "Revisit the argument"), work, ledger))

            engine = Mock(store=ledger, run=work)
            ledger.invalidate.return_value = ["author-A", "merge-B"]
            result = Result({"findings": [{"node": "A"}, {"node": "C"}],
                             "proof_context_routing": proof_context_routing(machine, evidence("AC"), work, ledger)},
                            outcome="needs_revision", rework_category="proof")
            with patch("mathpaperverifier.components.revision.capture_rework_checkpoint"):
                self.assertTrue(Engine.rework(engine, machine, result, {}))
            self.assertEqual([call.args[0] for call in ledger.invalidate.call_args_list], ["author-A"])

            # Exercise the actual engine publication path. A blocked machine result
            # has no retry target and retains the original, independently readable receipt.
            from types import SimpleNamespace
            from mathpaperverifier.core.contracts import load_json
            def fail_check(task, context):
                error = evidence("C")
                write_json(context.work / receipt, load_json(work / receipt))
                raise error
            engine.config = {}
            engine.registry.get.return_value = SimpleNamespace(execute=fail_check, info=SimpleNamespace(synthetic=True))
            engine.failure_observation.return_value = None
            engine.store.attempt_current.return_value = True
            ledger_store = Store(work)
            ledger_store.initialize([*tasks, machine])
            engine.store.transaction = ledger_store.transaction
            blocked, artifact, _ = Engine._execute(engine, machine, "scope-check", {})
            self.assertEqual(blocked.outcome, "blocked")
            self.assertIsNone(blocked.rework_category)
            self.assertFalse(blocked.retry_self)
            self.assertIn("controller_scope", blocked.message)
            self.assertEqual(load_json(work / artifact / receipt)["blocking_uses"][0]["node"], "C")

    def test_statement_certificate_finding_reopens_its_author_before_the_proof_stage(self):
        engine = Mock(store=Mock())
        engine.run = Path("/run")
        review = Task("review", "codex.exec", 3, role="statement_review",
                      options={"node": "T", "target_nodes": ["T"], "review_partition": True})
        engine.store.jobs.return_value = [
            {"id": "statement-author", "spec": {"role": "statements", "stage": 3, "options": {"node": "T"}}},
            {"id": "proof-author", "spec": {"role": "proofs", "stage": 4, "options": {"node": "T"}}},
        ]
        engine.store.invalidate.return_value = ["statement-author", "review", "proof-author"]
        result = Result({"findings": [{"node": "T"}]}, outcome="needs_revision", rework_category="proof")
        with patch("mathpaperverifier.components.revision.capture_rework_checkpoint"):
            self.assertTrue(Engine.rework(engine, review, result, {}))
        self.assertEqual(engine.store.invalidate.call_args.args[0], "statement-author")

    def test_inconsistent_worker_disposition_cannot_publish_accepted_evidence(self):
        from mathpaperverifier.components.codex import response_disposition

        response = {"outcome": "blocked", "rework_category": "inventory", "reason": "Need independent source evidence."}
        self.assertEqual(response_disposition(response), ("blocked", None, response["reason"], False))
        outcome, category, _, retry = response_disposition({**response, "outcome": "complete"})
        self.assertEqual((outcome, category, retry), ("needs_revision", None, True))

    def test_uncovered_source_passage_reopens_independent_census_only(self):
        from mathpaperverifier.components.census_recheck import recheck_scope, validate_supplement
        from fixture_support import inventory, span

        registry = inventory()
        item = registry["nodes"][1]
        prior = {"census_kind": "source-first/1", "nodes": [{"id": "existing", "source": span(1)}]}
        evidence = {"intake": {"manifest": {"sha256": "frozen-intake"}},
                    "inventory": {"result": {"data": registry}},
                    "independent_inventory": {"attempt": "census", "manifest": {"sha256": "bound"},
                                              "result": {"data": prior}}}
        scope = recheck_scope(evidence, {item["id"]})
        response = Result({"source_census_recheck": scope, "findings": [{"node": item["id"], "kind": "inventory"}]},
                          outcome="needs_revision", rework_category="inventory")
        engine = Mock(store=Mock())
        engine.store.completed.return_value = evidence
        engine.store.events.return_value = []
        review = {"artifact": "/run/graph-review"}
        task = Task("graph_review", "codex.exec", 2, role="graph_review")
        self.assertTrue(Engine.rework(engine, task, response, review))
        self.assertEqual(engine.store.invalidate.call_args.args[0], "independent_inventory")
        self.assertEqual(review["source_census_recheck"], scope)
        addition = {"id": "additional", "source": item["source"]}
        self.assertEqual(validate_supplement({**prior, "nodes": [*prior["nodes"], addition]}, scope, {"data": prior}), 1)
        with self.assertRaisesRegex(ContractError, "outside the assigned original passages"):
            validate_supplement({**prior, "nodes": [*prior["nodes"], {**addition, "source": {"file": "other.tex",
                                "start_line": 1, "end_line": 1}}]}, scope, {"data": prior})
        with self.assertRaisesRegex(ContractError, "preserve the original census"):
            validate_supplement({**prior, "nodes": [addition]}, scope, {"data": prior})

    def test_census_supplement_keeps_inherited_authors_out_of_fresh_session_set(self):
        from mathpaperverifier.components.census_recheck import bind_supplement
        from mathpaperverifier.core.review_reuse import sessions
        from fixture_support import span
        from dataclasses import asdict

        first = {"id": "old-observation", "source": span(2)}
        next_item = {"id": "new-observation", "source": span(3)}
        prior = {"attempt": "census", "manifest": {"sha256": "old-manifest"},
                 "result": asdict(Result({"nodes": [first]}, session_id="original"))}
        scope = {"passages": [{"source": next_item["source"], "other_passages": []}]}
        submitted = Result({"nodes": [first, next_item]}, session_id="supplement")
        with patch("mathpaperverifier.components.census_recheck.prior_record", return_value=(scope, prior)):
            bind_supplement(submitted, Mock())
            self.assertEqual(submitted.additional_sessions, [])
            self.assertEqual(submitted.reused_items[0]["node"], first["id"])
            self.assertEqual(sessions(asdict(submitted)), {"original", "supplement"})
            submitted.validate()
            with self.assertRaisesRegex(ContractError, "new independent producing sessions"):
                bind_supplement(Result(submitted.data, session_id="original"), Mock())

    def test_waits_for_peers_and_routes_combined_findings_after_last_response(self):
        tasks = {
            "A": Task("A", "codex.exec", 3, role="statement_review",
                      options={"target_nodes": ["T", "R"], "review_partition": True}),
            "B": Task("B", "codex.exec", 3, role="statement_review",
                      options={"target_nodes": ["U", "S"], "review_partition": True}),
            "merge": Task("merge", "nodes.merge", 3, ("A", "B"), options={"review_jobs": ["A", "B"]}),
        }
        a = Result({"findings": [{"id": "gap", "node": "T"}], "checks": [
                        {"item": "T", "aspect": "direct", "decision": "different"},
                        {"item": "R", "aspect": "direct", "decision": "consistent"}]},
                   outcome="needs_revision", message="Revise theorem T", session_id="review-a")
        b = Result({"findings": [{"id": "gap", "node": "U"}], "checks": [
                        {"item": "U/local", "aspect": "context_availability", "decision": "gap"},
                        {"item": "S", "aspect": "direct", "decision": "consistent"}]},
                   outcome="needs_revision", rework_category="inventory", message="Register concept U", session_id="review-b")
        ledger = Mock()
        rows = [{"id": "A", "state": "needs_revision"}, {"id": "B", "state": "running"}]
        self.assertEqual(list(pending(Path("/run"), ledger, rows, tasks)), [])
        ledger.jobs.assert_not_called()
        rows[1]["state"] = "needs_revision"
        ledger.jobs.return_value = [{"id": key, "artifact": "artifacts/" + key, "artifact_manifest": {"sha256": key},
                                     "result": asdict(result)} for key, result in (("A", a), ("B", b))]
        ((task, result, review),) = pending(Path("/run"), ledger, rows, tasks)
        self.assertEqual(task.id, "B")
        self.assertEqual(result.rework_category, "inventory")
        self.assertEqual({row["node"] for row in result.data["findings"]}, {"T", "U"})
        self.assertEqual(len({row["id"] for row in result.data["findings"]}), 2)
        self.assertEqual(review["mathematical_rework_nodes"], ["T", "U"])
        self.assertEqual(review["mathematical_rework_nodes_by_category"], {"statement": ["T"], "inventory": ["U"]})
        self.assertEqual({row["task"] for row in review["peer_reviews"]}, {"A", "B"})
        self.assertEqual(review["result"], asdict(b))
        self.assertFalse(deferred(tasks["A"], Result({}, outcome="needs_revision", retry_self=True)))

    def test_proof_only_findings_do_not_force_statement_rereviews(self):
        rework = [{"target": "statements", "review": {"mathematical_rework_nodes": ["T", "U"],
                    "mathematical_rework_nodes_by_category": {"statement": ["T"], "proof": ["U"]}}}]
        self.assertEqual(rework_review_scope(rework, "statement_review"), ({"T"}, []))
        self.assertEqual(rework_review_scope(rework, "backtranslation"), ({"T"}, []))
        self.assertEqual(rework_review_scope(rework, "proof_review"), ({"T", "U"}, []))

    def test_reading_only_return_invalidates_the_correct_reader_and_retains_its_diagnosis(self):
        from dataclasses import replace
        from mathpaperverifier.runtime.branch_reviews import check_reading_return
        review = Task("round", "codex.exec", 3, ("reader",), "statement_review", {
            "node": "batch", "target_nodes": ["T", "U"], "review_partition": True,
            "statement_review_part": "round_trip", "input_aliases": {"backtranslation": "reader"}})
        merge = Task("merge", "nodes.merge", 3, ("round",), options={"review_jobs": ["round"]})
        result = Result({"verdict": "needs_revision",
                         "checks": [{"aspect": "round_trip", "item": "T", "decision": "different", "reason": "Swapped."},
                                    {"aspect": "round_trip", "item": "U", "decision": "consistent", "reason": "Exact."}],
                         "findings": [{"id": "x", "node": "T", "kind": "statement", "claim": "Lean x = 1, read as y = 1."}]},
                        outcome="needs_revision", rework_category="backtranslation", session_id="independent")
        ledger = Mock()
        rows = [{"id": "round", "state": "needs_revision"}]
        ledger.jobs.return_value = [{"id": "round", "artifact": "artifacts/round", "artifact_manifest": {"sha256": "hash"},
                                     "result": asdict(result)}]
        task, decision, record = next(pending(Path("/run"), ledger, rows, {"round": review, "merge": merge}))
        self.assertEqual(record["peer_reviews"][0]["manifest_sha256"], "hash")
        self.assertEqual(record["mathematical_rework_nodes_by_category"], {"backtranslation": ["T"]})
        ledger.jobs.return_value = [{"id": "reader", "state": "done",
                                     "spec": {"role": "backtranslation", "options": {"target_nodes": ["U", "T"]}}}]
        ledger.invalidate.return_value = ["reader", "round", "merge"]
        engine = Mock(store=ledger)
        self.assertTrue(Engine.rework(engine, task, decision, record))
        self.assertEqual(ledger.invalidate.call_args.args[0], "reader")
        ledger.invalidate_many.assert_not_called()
        for other in (replace(task, dependencies=()), replace(task, stage=4),
                      replace(task, options={**task.options, "early_statement_section": True}),
                      replace(task, options={**task.options, "statement_review_part": "direct"})):
            with self.assertRaises(ContractError):
                check_reading_return(other, decision)
        with self.assertRaises(ContractError):
            check_reading_return(task, replace(decision, data={**decision.data, "findings": []}))
        ledger.jobs.return_value[0]["spec"]["options"]["target_nodes"] = ["U"]
        with self.assertRaises(ContractError):
            Engine.rework(engine, task, decision, record)

    def test_mixed_reading_and_real_statement_changes_keep_both_scopes(self):
        events = [{"review": {"mathematical_rework_nodes_by_category":
                  {"statement": ["T"], "backtranslation": ["R"], "proof": ["P"]}}}]
        self.assertEqual(rework_review_scope(events, "statement_review", "direct"), ({"T"}, []))
        self.assertEqual(rework_review_scope(events, "statement_review", "round_trip"), ({"T", "R"}, []))
        self.assertEqual(rework_review_scope(events, "backtranslation"), ({"T", "R"}, []))
        self.assertEqual(rework_review_scope(events, "proof_review"), ({"T", "P"}, []))

    def test_running_engine_gives_a_late_peer_time_to_publish(self):
        class FixtureEngine(Engine):
            def __init__(self, run):
                self.run = run
                self.store = Store(run)
                self.config = {"workers": 2, "prevent_idle_sleep": False}
                self.committed_first = Event()
                self.routed = []

            def verify_bindings(self):
                pass

            def refresh(self):
                pass

            def _execute(self, task, aid, inputs, phase_context):
                if task.id == "slow-review":
                    if not self.committed_first.wait(3):
                        raise RuntimeError("No first response")
                finding = {"id": "fixture", "node": task.options["target_nodes"][0]}
                result = Result({"findings": [finding]}, outcome="needs_revision",
                                session_id="synthetic-" + task.id, synthetic=True)
                return result, "artifacts/" + aid, {"sha256": aid}

            def rework(self, task, result, review=None):
                self.routed.append((result.data["findings"], review["peer_reviews"]))
                self.store.control("pause_requested")
                return True

        with tempfile.TemporaryDirectory() as directory:
            engine = FixtureEngine(Path(directory))
            roles = [Task(name, "fixture", 3, role="statement_review",
                          options={"target_nodes": [node], "review_partition": True})
                     for name, node in (("fast-review", "T"), ("slow-review", "U"))]
            peers = [task.id for task in roles]
            engine.store.initialize([*roles, Task("merge", "fixture", 3, tuple(peers), options={"review_jobs": peers})])
            commit = engine.store.commit

            def observed_commit(task, *args):
                commit(task, *args)
                if task.id == "fast-review":
                    engine.committed_first.set()

            engine.store.commit = observed_commit
            self.assertEqual(engine.run_until_wait(), "paused")
            self.assertEqual(len(engine.routed), 1)
            self.assertEqual({row["node"] for row in engine.routed[0][0]}, {"T", "U"})
            self.assertEqual({row["task"] for row in engine.routed[0][1]}, set(peers))
