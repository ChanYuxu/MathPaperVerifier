"""Batch coverage and incremental safety, with synthetic Agents and real Lean."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import test_engine
from mathpaperverifier.core.batches import section_batches
from mathpaperverifier.core.contracts import Context, ContractError, DependencyUnavailable, load_json, write_json
from mathpaperverifier.core.files import file_binding
from mathpaperverifier.core.store import Store
from mathpaperverifier.components.incremental import module_keys
from mathpaperverifier.components.lean import run_audit


class BatchPlanning(unittest.TestCase):
    def test_unreviewed_downstream_proof_is_not_mistaken_for_accepted_evidence(self):
        from mathpaperverifier.components.nodes import integration_binding_changes
        before = {'Appendix': {'statement':'type', 'statement_code':'definition', 'local_goals':{},
                               'proof':'upstream-old', 'proof_code':'unchanged-appendix'}}
        after = {'Appendix': {**before['Appendix'], 'proof':'upstream-reviewed'}}
        phases = {'statement':{'Appendix'}, 'proof':set()}
        changes = integration_binding_changes(before, after, phases, {'Main'})
        self.assertEqual(changes, [{'node':'Appendix', 'changed_fields':['proof'], 'frozen_changes':[],
                                    'decision':'awaiting_proof_review'}])
        # After the appendix's own independent proof review, precisely the same
        # upstream change must invalidate its accepted proof evidence.
        phases['proof'].add('Appendix')
        self.assertEqual(integration_binding_changes(before, after, phases, {'Main'})[0]['decision'], 'reject')

    def test_statement_and_local_goals_remain_frozen_before_proof_review(self):
        from mathpaperverifier.components.nodes import integration_binding_changes
        original = {'statement':'type', 'statement_code':'definition', 'local_goals':{}, 'proof':'old', 'proof_code':'same'}
        for field in ['statement', 'statement_code', 'local_goals']:
            with self.subTest(field=field):
                after = {**original, field: {'changed':True} if field=='local_goals' else 'changed'}
                changes = integration_binding_changes({'U':original}, {'U':after}, {'statement':{'U'}, 'proof':set()}, {'T'})
                self.assertEqual(changes[0]['frozen_changes'], [field])
                self.assertEqual(changes[0]['decision'], 'reject')

    def test_proof_windows_gate_open_premises_only_when_their_proof_is_due(self):
        from unittest.mock import patch
        from mathpaperverifier.components.lean import LeanAudit
        from mathpaperverifier.components.nodes import NodeMerge
        from mathpaperverifier.core.contracts import RevisionRequired, Task

        class ReachedCompilation(Exception):
            pass

        def record(data, root=None):
            return {"artifact": str(root or ""), "attempt": "attempt", "result": {"data": data}}

        # B is a real future positive proof with an open local premise, not a
        # pending theorem. The first merge already contains the global catalogue.
        def check(root, selected, accepted, unbound, *, paper, expected_blockers):
            nodes, premises, mappings, goals, contexts = [], [], [], [], []
            for nid in ("A", "B", "C"):
                pid, goal = "premise-" + nid, "goal-" + nid
                nodes.append({"id": nid, "kind": "theorem", "scope_role": "target", "main_result": False,
                              "section": "s", "proof_section": None,
                              "proof_steps": [{"id": "step", "premises": [pid]}],
                              "required_checks": [{"id": goal, "kind": "proof_step", "step": "step", "source": {}}]})
                premises.append({"id": pid, "node": nid, "kind": "earlier_result", "source": {}})
                mappings.append({"node": nid, "status": "proved", "statement": "goal" + nid, "proof": "proof" + nid})
                goals.append({"id": goal, "goal": "local" + nid})
                declaration = {"goal": "premise" + nid, "proof": "established" + nid, "outcome": "proved"}
                contexts.append({"id": goal, "premises": [{"id": pid, "mode": "open" if nid in unbound else "established",
                                                           "certificate": None if nid in unbound else declaration}]})
            inventory = {"nodes": nodes, "premises": premises, "citation_uses": []}
            previous = {"modules": [], "project": "project", "mappings": mappings, "local_goals": goals,
                        "local_contexts": contexts, "local_checks": [], "proof_steps": [], "repairs": [],
                        "accepted_node_phases": {"statement": ["A", "B", "C"], "proof": accepted}}
            branch = {**previous, "mappings": [m for m in mappings if m["node"] in selected],
                      "local_contexts": [], "local_goals": []}
            for directory in ("head/project", "branch/project", "merge"):
                (root / directory).mkdir(parents=True)
            write_json(root / "branch/controller-context.json", {"task": {"options": {}}})
            inputs = {"inventory": record(inventory), "intake": record({"baseline": None}),
                      "previous": record(previous, root / "head"), "branch": record(branch, root / "branch"),
                      "review": record({"verdict": "passed"}), "preflight": record({"mappings": branch["mappings"]}),
                      "node_plan": record({"module_layout": {"s": "S.lean"}, "nodes": nodes})}
            options = {"phase": "proof", "candidate_job": "branch", "review_job": "review", "check_job": "preflight",
                       "previous_merge": "previous", "node": selected[0], "paper_batch": paper, "merge_index": 1}
            if paper:
                options["target_nodes"] = selected
            task = Task("node/test/proof_merge:" + selected[0], "nodes.merge", 4, options=options)
            context = Context(root, root / "merge", "attempt", {"component_bindings": {}}, inputs,
                              lambda: False, lambda *_: None)
            with patch("mathpaperverifier.project.registry_for") as registry, patch(
                "mathpaperverifier.components.lean.prepare_project", side_effect=ReachedCompilation
            ):
                registry.return_value.get.return_value = LeanAudit()
                if expected_blockers:
                    with self.assertRaisesRegex(RevisionRequired, "source premise uses") as caught:
                        NodeMerge().execute(task, context)
                    receipt = load_json(root / "merge" / caught.exception.details["unbound_source_premises"])
                    self.assertEqual({row["node"] for row in receipt["blocking_uses"]}, expected_blockers)
                else:
                    with self.assertRaises(ReachedCompilation):
                        NodeMerge().execute(task, context)
                deferred = root / "merge/post-merge/deferred-source-premises.json"
                deferred_nodes = {r["node"] for r in load_json(deferred)["deferred_uses"]} if deferred.is_file() else set()
                self.assertEqual(deferred_nodes, unbound - expected_blockers)

        cases = [
            (["A"], [], {"B"}, True, set()),           # Future B does not block A.
            (["A"], [], {"A", "B"}, False, {"A"}),    # Single-node mode still rejects A.
            (["B"], ["A"], {"A", "C"}, True, {"A"}), # Previously accepted A stays protected.
            (["B", "C"], ["A"], {"B"}, True, {"B"}), # Final merge rejects untouched B.
        ]
        for selected, accepted, unbound, paper, blockers in cases:
            with self.subTest(selected=selected, accepted=accepted, open=unbound), tempfile.TemporaryDirectory() as tmp:
                check(Path(tmp), selected, accepted, unbound, paper=paper, expected_blockers=blockers)

    def test_legacy_proof_integration_without_phase_history_cannot_silently_pass(self):
        from mathpaperverifier.components.nodes import accepted_node_phases
        with self.assertRaisesRegex(DependencyUnavailable, 'legacy proof integration'):
            accepted_node_phases({'merge':{'phase':'proof','nodes':['T']}})
        self.assertEqual(accepted_node_phases({'accepted_node_phases':{'statement':['T','U'],'proof':['T']}}),
                         {'statement':{'T','U'},'proof':{'T'}})

    def test_first_proof_merge_keeps_frozen_sibling_inferences(self):
        from mathpaperverifier.components.nodes import merged_step_bindings
        old = {'node':'U','step':'s1','owner':'paperProofU','source_sha256':'checked-U'}
        earlier = {'node':'T','step':'s1','owner':'earlier-T','source_sha256':'old-T'}
        incoming = {**earlier,'owner':'paperProof','source_sha256':'checked-T'}
        steps = [{'node':'T','step':'s1'},{'node':'U','step':'s1'}]
        result=merged_step_bindings({}, {'proof_step_bindings':[incoming]}, {'proof_step_bindings':[old,earlier]}, steps)
        self.assertEqual(result,[incoming,old])
        with self.assertRaisesRegex(DependencyUnavailable,'controller lacks'):
            merged_step_bindings({}, {'proof_step_bindings':[incoming]}, {}, steps)

    def test_cross_section_cycle_joins_sections_without_losing_nodes(self):
        nodes = []
        for nid, section, dependencies in [("D", "one", []), ("T", "two", ["D"]), ("U", "one", ["T"])]:
            nodes.append({"id": nid, "section": section, "proof_section": section, "kind": "definition" if nid == "D" else "theorem",
                          "statement_dependencies": dependencies, "context_dependencies": [], "proof_dependencies": dependencies})
        plan = {"nodes": nodes, "order": ["D", "T", "U"]}
        batches = section_batches(plan, "statement")
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0]["nodes"], ["D", "T", "U"])
        self.assertEqual(set(batches[0]["sections"]), {"one", "two"})
        self.assertEqual(batches[0]["dependencies"], [])

    def test_module_keys_invalidate_importers_but_preserve_unrelated_modules(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "A.lean").write_text("import B\ndef a := b\n")
            (root / "B.lean").write_text("def b := 0\n")
            (root / "C.lean").write_text("def c := 0\n")
            modules = {name: name + ".lean" for name in ("A", "B", "C")}
            def keys():
                source = {path: file_binding(root / path)["sha256"] for path in modules.values()}
                return module_keys(root, source, modules, {"extractor": "fixture"})
            before = keys()
            (root / "B.lean").write_text("def b := 1\n")
            after = keys()
            self.assertNotEqual(before["A"], after["A"])
            self.assertNotEqual(before["B"], after["B"])
            self.assertEqual(before["C"], after["C"])

    def test_batch_reader_does_not_spread_one_nodes_semantic_failure(self):
        from mathpaperverifier.readmodel import node_progress
        job = {"id":"node/batch/statement_review:D", "state":"done",
               "spec":{"role":"statement_review","options":{"node":"D","target_nodes":["D","T"]}},
               "result":{"summary":{"checks":[{"item":"D","aspect":"direct","decision":"consistent"},
                                                  {"item":"T","aspect":"direct","decision":"different"}]}}}
        nodes=[{"id":"D","kind":"definition","scope_role":"target"},{"id":"T","kind":"theorem","scope_role":"target"}]
        status=node_progress(nodes,[job])
        self.assertEqual(status['D']['statement_semantics'],'passed')
        self.assertEqual(status['T']['statement_semantics'],'review_required')

    def test_split_statement_reviews_need_both_dimensions_for_a_green_badge(self):
        from mathpaperverifier.readmodel import node_progress
        node = {"id": "D", "kind": "definition", "scope_role": "target"}
        def submitted(part, decision, state):
            return {"id": "node/batch/statement_review:D/" + part, "state": state,
                    "spec": {"role": "statement_review", "options": {"target_nodes": ["D"], "statement_review_part": part}},
                    "result": {"summary": {"checks": [{"item": "D", "aspect": part, "decision": decision}]}}}
        direct = submitted("direct", "consistent", "done")
        self.assertEqual(node_progress([node], [direct])["D"]["statement_semantics"], "pending")
        adverse = submitted("round_trip", "different", "needs_revision")
        self.assertEqual(node_progress([node], [direct, adverse])["D"]["statement_semantics"], "review_required")
        round_trip = submitted("round_trip", "valid", "done")
        self.assertEqual(node_progress([node], [direct, round_trip])["D"]["statement_semantics"], "passed")


@unittest.skipUnless((Path.home() / ".elan/toolchains/leanprover--lean4---v4.32.0/bin/lean").is_file(), "Pinned Lean fixture unavailable")
class BatchExecution(unittest.TestCase):
    setUp = test_engine.EngineTests.setUp
    make = test_engine.EngineTests.make

    def test_mixed_review_retains_clear_items_across_two_revisions(self):
        plugin = {"factory": "fixture_plugins:agent", "options": {"partial_statement_review_rounds": 2}}
        run, engine = self.make(execution_granularity="paper", plugins=[plugin])
        store = Store(run)
        self.assertEqual(engine.run_until_wait(max_actions=70), "complete",
                         [(row["id"], row["error"]) for row in store.jobs() if row["state"] != "done"])
        review = next(row for row in store.jobs() if row["spec"]["role"] == "statement_review")
        rounds = store.attempts(only=review["id"])
        self.assertEqual([row["state"] for row in rounds], ["needs_revision", "needs_revision", "done"])
        first_reviewer = rounds[0]["result"]["session_id"]
        original_checks = {(row["item"], row["aspect"]) for row in rounds[0]["result"]["data"]["checks"]}
        for row in rounds[1:]:
            self.assertEqual([(item["node"], item["session_id"]) for item in row["result"]["reused_items"]],
                             [("D", first_reviewer)])
            self.assertEqual({(check["item"], check["aspect"]) for check in row["result"]["data"]["checks"]}, original_checks)
        reworks = [row["payload"]["review"]["mathematical_rework_nodes"] for row in store.events(kind="rework")]
        self.assertEqual(reworks, [["T"], ["T"]])
        self.assertEqual(store.completed()["acceptance"]["result"]["data"]["status"], "interim")

    def test_split_reviews_bind_each_node_and_local_goal_before_merging(self):
        from unittest.mock import patch

        def split_small_fixture(batch, nodes, count, phase):
            return [{**batch, "id": batch["id"] + "/review-" + str(index), "nodes": [nid], "review_partition": True}
                    for index, nid in enumerate(batch["nodes"], 1)]

        plugin = {"factory": "fixture_plugins:agent", "options": {"definition_local_goal": True}}
        run, engine = self.make(execution_granularity="paper", review_parallelism=2, parallel_statement_review=True,
                                written_proof_audit_seconds=120, plugins=[plugin])
        with patch("mathpaperverifier.core.batches.review_batches", split_small_fixture):
            control = engine.run_until_wait(max_actions=80)
        store = Store(run)
        self.assertEqual(control, "complete", [(row["id"], row["error"]) for row in store.jobs() if row["state"] != "done"])
        saved = store.completed()
        statement_jobs = [row for row in store.jobs() if row["spec"]["role"] == "statement_review"]
        self.assertEqual(len(statement_jobs), 4)
        self.assertEqual(len({row["result"]["session_id"] for row in statement_jobs}), 4)
        for row in statement_jobs:
            review = row["spec"]["options"]["statement_review_part"]
            checks = row["result"]["data"]["checks"]
            saw_translation = bool(row["spec"]["options"]["input_aliases"].get("backtranslation"))
            self.assertEqual(saw_translation, review == "round_trip")
            self.assertTrue(all((check["aspect"] == "round_trip") == saw_translation for check in checks))
        checks = saved["statement_review"]["result"]["data"]["checks"]
        verified = {(row["item"], row["aspect"]) for row in checks}
        self.assertEqual(len(verified), len(checks))
        self.assertTrue({(node, aspect) for node in ("T", "D") for aspect in ("direct", "round_trip")} <= verified)
        proof_jobs = [row for row in store.jobs() if row["spec"]["role"] == "proof_review"]
        self.assertEqual(len(proof_jobs), 2)
        self.assertEqual(len({row["result"]["session_id"] for row in proof_jobs}), 2)
        checks = saved["proof_review"]["result"]["data"]["checks"]
        self.assertIn(("D/local:def-instance", "local_goal"), {(row["item"], row["aspect"]) for row in checks})
        self.assertEqual({row["aspect"] for row in checks if row["reason"] == "Synthetic source-only decision."},
                         {"original_proof", "original_step"})
        written = [row for row in store.jobs() if row["spec"]["options"]["capability"] == "review.written-proofs"]
        self.assertTrue(written)
        self.assertTrue(all(row["started"] < proof_jobs[0]["started"] for row in written))
        self.assertTrue(any(event["payload"]["checked_rows"] == 2 for event in store.events(kind="ready_written_proof_evidence")))
        origins = {row["result"]["session_id"] for row in written} - {None}
        self.assertFalse(origins & {row["result"]["session_id"] for row in proof_jobs})
        translations = saved["backtranslation"]["result"]["data"]
        self.assertEqual({row["node"] for row in translations["translations"]}, {"T", "D"})
        self.assertEqual(sum(row["id"] == "local:def-instance" for row in translations["local_translations"]), 1)

    def test_definition_local_goal_is_proved_and_independently_reviewed_before_citations(self):
        plugin = {"factory": "fixture_plugins:agent", "options": {"definition_local_goal": True}}
        run, engine = self.make(execution_granularity="paper", plugins=[plugin])
        store = Store(run)
        self.assertEqual(engine.run_until_wait(max_actions=65), "complete",
                         [(row["id"], row["error"]) for row in store.jobs() if row["state"] != "done"])
        saved = store.completed()
        proof_check = saved["proof_checks"]["result"]["data"]
        mapping = next(row for row in proof_check["mappings"] if row["node"] == "D")
        self.assertEqual(mapping["status"], "defined")
        self.assertIsNone(mapping["proof"])
        self.assertIn("local:def-instance", {row["id"] for row in proof_check["checked_certificates"]})
        review = saved["proof_review"]["result"]["data"]
        self.assertIn(("D/local:def-instance", "local_goal"), {(row["item"], row["aspect"]) for row in review["checks"]})
        self.assertNotIn("D", {row["node"] for row in review["proof_assessments"]})

    def test_prepared_paper_proof_still_runs_normal_machine_and_independent_review(self):
        plugin = {"factory": "fixture_plugins:agent", "options": {"preproved_statements": ["D", "T"]}}
        run, engine = self.make(execution_granularity="paper", plugins=[plugin])
        store = Store(run)
        self.assertEqual(engine.run_until_wait(max_actions=65), "complete",
                         [(row["id"], row["error"]) for row in store.jobs() if row["state"] != "done"])
        author = next(row for row in store.jobs() if row["spec"]["role"] == "proofs")
        self.assertTrue(author["result"]["origin"]["same_run_prepared_proofs"])
        self.assertIsNone(author["result"]["session_id"])
        self.assertNotEqual(author["result"]["origin"]["session_id"],
                            next(row for row in store.jobs() if row["spec"]["role"] == "proof_review")["result"]["session_id"])
        result = store.completed(only={"proof_checks", "proof_review"})
        self.assertTrue(result["proof_checks"]["result"]["data"]["ok"])
        self.assertTrue(any(row["aspect"] == "proof_route" for row in result["proof_review"]["result"]["data"]["checks"]))

    def test_section_batch_preserves_all_item_reviews_and_final_clean_replay(self):
        run, engine = self.make(execution_granularity="section", incremental_checks=True)
        self.assertEqual(engine.run_until_wait(max_actions=65), "complete", [(x["id"], x["error"]) for x in Store(run).jobs() if x["state"] != "done"])
        saved = Store(run).completed()
        statements = [row for row in Store(run).jobs() if row["spec"]["role"] == "statements"]
        self.assertEqual(len(statements), 1)
        self.assertEqual(set(statements[0]["spec"]["options"]["target_nodes"]), {"D", "T"})
        reviews = saved["statement_review"]["result"]["data"]["checks"]
        self.assertEqual({x["item"] for x in reviews if x["aspect"] == "direct"}, {"D", "T"})
        self.assertEqual(len(saved["backtranslation"]["result"]["data"]["translations"]), 2)
        self.assertIsNotNone(saved["citation_checks"]["result"]["data"]["kernel_replay"])
        self.assertEqual(saved["acceptance"]["result"]["data"]["status"], "interim", "Synthetic reviews cannot pass mathematical acceptance.")
        from mathpaperverifier.presentation import projection
        progress = projection(run)["node_progress"]
        self.assertTrue(progress["D"]["statement_checked"])
        self.assertTrue(progress["T"]["statement_checked"])
        self.assertTrue(progress["T"]["proof_compiled"])
        # A batched reviewer cannot replace per-item coverage by one summary.
        from copy import deepcopy
        from mathpaperverifier.core.policy import validate_candidate
        from mathpaperverifier.core.contracts import Result, Task
        row = next(row for row in Store(run).jobs() if row["spec"]["role"] == "statement_review")
        spec = row["spec"]
        inputs = {key: saved[key] for key in spec["dependencies"]}
        inputs.update({alias: inputs[key] for alias, key in spec["options"].get("input_aliases", {}).items()})
        value = deepcopy(row["result"]["data"])
        value["checks"] = [check for check in value["checks"] if not (check["item"] == "T" and check["aspect"] == "direct")]
        with self.assertRaisesRegex(ContractError, "cover"):
            validate_candidate(Task(spec["id"], spec["component"], spec["stage"], tuple(spec["dependencies"]), role=spec["role"], options=spec["options"]),
                               Result(value, session_id="fresh-synthetic-coverage-check"), Context(run, run, "negative-test", {}, inputs, lambda: False, lambda *_: None))

    def test_distinct_subsections_merge_without_rebasing_individual_nodes(self):
        run, engine = self.make(execution_granularity="section", incremental_checks=True,
                               plugins=[{"factory":"fixture_plugins:agent","options":{"section_files":True}}])
        self.assertEqual(engine.run_until_wait(max_actions=80),"complete",[(x['id'],x['error']) for x in Store(run).jobs() if x['state']!='done'])
        store=Store(run);saved=store.completed()
        self.assertEqual(len([row for row in store.jobs() if row['spec']['role']=='statements']),2)
        self.assertFalse(store.events(kind='branch_rebase'))
        self.assertEqual({row['node']:row['file'] for row in saved['statements']['result']['data']['mappings']},
                         {'D':'PaperOrder/Section01.lean','T':'PaperOrder/Section02.lean'})

    def test_preexisting_statement_proof_survives_first_proof_batch(self):
        from fixture_support import PARALLEL_PAPER
        (self.source/'paper.tex').write_text(PARALLEL_PAPER)
        run, engine = self.make(execution_granularity='section',incremental_checks=True,
                               plugins=[{'factory':'fixture_plugins:agent','options':{'parallel_nodes':True,'section_files':True,'preproved_statements':['U']}}])
        self.assertEqual(engine.run_until_wait(max_actions=90),'complete',[(x['id'],x['error']) for x in Store(run).jobs() if x['state']!='done'])
        s=Store(run);saved=s.completed()
        self.assertTrue(saved['statements']['result']['data']['proof_steps'])
        self.assertTrue(all(row['state']=='done' for row in s.attempts(with_results=False)))
        self.assertEqual({row['node'] for row in saved['proof_checks']['result']['data']['proof_step_bindings']},{'T','U'})

    def test_batch_reuse_checks_every_member_and_preserves_real_origins(self):
        from fixture_support import PARALLEL_PAPER
        (self.source/'paper.tex').write_text(PARALLEL_PAPER)
        plugins=[{'factory':'fixture_plugins:agent','options':{'parallel_nodes':True}}]
        original,engine=self.make(execution_granularity='section',incremental_checks=True,plugins=plugins)
        self.assertEqual(engine.run_until_wait(max_actions=70),'complete',
                         [(r['id'],r['error']) for r in Store(original).jobs() if r['state']=='failed'])
        baseline={'path':str(original),'kind':'native','subject':Store(original).completed()['delivery']['attempt'],'project':None}
        identical,engine=self.make(execution_granularity='section',incremental_checks=True,plugins=plugins,scope='revision',baseline=baseline)
        self.assertEqual(engine.run_until_wait(max_actions=70),'complete',
                         [(r['id'],r['error']) for r in Store(identical).jobs() if r['state']=='failed'])
        reused=[row for row in Store(identical).jobs() if row['spec']['options'].get('batch') and row['spec']['role']]
        self.assertTrue(reused)
        self.assertTrue(all((row['result'].get('origin') or {}).get('kind')=='inherited' for row in reused))
        self.assertTrue(all(row['result']['session_id'] is None and not row['result']['usage'] for row in reused))
        # U is not the batch anchor: its changed original proof must still
        # invalidate the whole affected batch's mathematical review.
        text=PARALLEL_PAPER.rsplit('Apply reflexivity.',1)
        (self.source/'paper.tex').write_text('Use equality reflexivity.'.join(text))
        changed,engine=self.make(execution_granularity='section',incremental_checks=True,plugins=plugins,scope='revision',baseline=baseline)
        self.assertEqual(engine.run_until_wait(max_actions=70),'complete')
        for row in Store(changed).jobs():
            if row['spec']['options'].get('batch') and row['spec']['role'] in {'proofs','proof_review'}:
                self.assertIsNone(row['result']['origin'])


@unittest.skipUnless((Path.home() / ".elan/toolchains/leanprover--lean4---v4.32.0/bin/lean").is_file(), "Pinned Lean fixture unavailable")
class IncrementalEvidence(unittest.TestCase):
    def test_module_cache_compression_is_lossless_and_tamper_evident(self):
        from mathpaperverifier.components.incremental import read_record,write_record
        from mathpaperverifier.core.contracts import load_json,write_json
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"module.json"
            module = {"key":"k","rows":[{"type":"∀ U : α, U = U","body_expr_repr":"[]"}]}
            write_record(path,module)
            self.assertEqual(read_record(path),module)
            self.assertEqual(load_json(path)["data"],module)
            module["rows"][0]["type"] *= 25000
            write_record(path,module)
            saved = load_json(path)
            self.assertEqual(saved["encoding"],"gzip+base64")
            self.assertLess(path.stat().st_size, saved["bytes"]//4)
            self.assertEqual(read_record(path),module)
            for changed in ({"packed":saved["packed"][:-4]}, {"sha256":"fake"}, {"bytes":saved["bytes"]-1},
                            {"bytes":saved["bytes"]+1},{"encoding":"new"},{"data":module}):
                write_json(path,{**saved,**changed})
                with self.assertRaises(ValueError):
                    read_record(path)

    def test_unchanged_modules_are_rebound_and_import_changes_are_reextracted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); project = root / "source"; project.mkdir()
            (project / "lean-toolchain").write_text("leanprover/lean4:v4.32.0\n")
            (project / "lakefile.toml").write_text('name="incremental"\n[[lean_lib]]\nname="A"\n[[lean_lib]]\nname="B"\n[[lean_lib]]\nname="C"\n')
            write_json(project / "lake-manifest.json", {"version": "1.1.0", "packagesDir": ".lake/packages", "packages": [], "name": "incremental", "lakeDir": ".lake"})
            (project / "A.lean").write_text("import B\ndef a : Nat := b\n")
            (project / "B.lean").write_text("def b : Nat := 0\n")
            (project / "C.lean").write_text("def c : Nat := 5\n")
            work = root / "checks"; work.mkdir()
            events = []
            context = Context(root, work, "fixture", {"command_timeout_seconds": 120, "packages_dir": None, "incremental_checks": True}, {}, lambda: False,
                              lambda kind, value: events.append((kind, value)), audit_workspace="fixture")
            first, _, _ = run_audit(context, project, ["A", "B", "C"], [], work / "one", replay=False, inspect=["a"], reuse=False)
            second, _, _ = run_audit(context, project, ["A", "B", "C"], [], work / "two", replay=False, inspect=["a"], reuse=False)
            self.assertEqual(set(second["module_reuse"]["reused"]), {"A", "B", "C"})
            self.assertEqual(second["module_reuse"]["fresh"], [])
            self.assertEqual(first["declarations"], second["declarations"])
            (project / "B.lean").write_text("def b : Nat := 1\n")
            third, _, _ = run_audit(context, project, ["A", "B", "C"], [], work / "three", replay=False, inspect=["a"], reuse=False)
            self.assertEqual(set(third["module_reuse"]["fresh"]), {"A", "B"})
            self.assertEqual(set(third["module_reuse"]["reused"]), {"C"})
            old_b = next(x for x in first["declarations"] if x["lean_name"] == "b")
            new_b = next(x for x in third["declarations"] if x["lean_name"] == "b")
            self.assertNotEqual(old_b["body_expr_repr"], new_b["body_expr_repr"])
            # A forged compiled product is quarantined, never trusted as a hit.
            compiled = next((root / ".runtime/lean-workspaces").glob("*/project/.lake/build/lib/lean/B.olean"))
            compiled.write_bytes(b"untrusted compiled proof")
            run_audit(context, project, ["A", "B", "C"], [], work / "four", replay=False, inspect=["a"], reuse=False)
            self.assertTrue(any(kind == "incremental_build_quarantined" for kind, _ in events))
