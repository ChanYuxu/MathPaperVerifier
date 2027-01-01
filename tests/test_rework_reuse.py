"""A registry correction preserves code, not obsolete mathematical verdicts."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.environment import binding_value, checked_environment, compact_environments
from mathpaperverifier.components.receipt_reuse import eligible_comparisons


class ExactReceiptReuse(unittest.TestCase):
    def test_local_revision_must_have_exact_scope_and_independent_reviewer(self):
        from fixture_support import inventory
        from mathpaperverifier.core.contracts import Context, Result, Task
        from mathpaperverifier.core.policy import review_requirements
        from mathpaperverifier.core.review_reuse import checked_revision, clear_review_item

        inputs = {"inventory": {"result": {"data": inventory()}},
                  "interface_checks": {"result": {"data": {"producer_session": "author"}, "session_id": "author"}}}
        context = Context(Path("/run"), Path("/run/work"), "adverse", {}, inputs, lambda: False, lambda *_: None)
        task = Task("review", "codex.exec", 3, role="statement_review", options={"target_nodes": ["D", "T"]})
        rows = [{"item": item, "aspect": aspect, "decision": "different" if (item, aspect) == ("T", "direct") else "consistent",
                 "reason": "Synthetic protocol judgment."}
                for item, aspect in sorted(review_requirements(task.role, inputs, task.options["target_nodes"]))]
        value = {"verdict": "needs_revision", "checks": rows, "findings": [], "matches": [], "repair_decisions": [],
                 "proof_assessments": [], "reason": "One statement needs revision."}
        result = Result(value, outcome="needs_revision", session_id="independent")
        self.assertTrue(checked_revision(task, result, context))
        self.assertTrue(clear_review_item(value, "D", [row for row in rows if row["item"] == "D"], task.role))
        self.assertFalse(clear_review_item(value, "T", [row for row in rows if row["item"] == "T"], task.role))
        self.assertFalse(checked_revision(task, Result(value, outcome="needs_revision", session_id="author"), context))
        self.assertFalse(checked_revision(task, Result(value, outcome="needs_revision", session_id="independent", retry_self=True), context))
        self.assertFalse(checked_revision(task, Result({**value, "checks": rows[1:]}, outcome="needs_revision", session_id="independent"), context))
        unexplained = [{**row, "decision": "consistent"} for row in rows]
        self.assertFalse(checked_revision(task, Result({**value, "checks": unexplained}, outcome="needs_revision", session_id="independent"), context))

    def test_early_written_proof_reuse_reopens_on_different_version_or_actual_refutation(self):
        from fixture_support import inventory
        from mathpaperverifier.components.written_proofs import exact_approved_items
        from mathpaperverifier.core.contracts import Context, Task
        original = inventory()
        checked = [{"item": "T", "aspect": "original_proof", "decision": "valid"},
                   {"item": "T/s1", "aspect": "original_step", "decision": "valid"}]
        def reference(value, sha, sid=None):
            return {"manifest": {"sha256": sha}, "result": {"data": value, "session_id": sid}}
        inputs = {
            "intake": reference({}, "source"),
            "inventory": reference(original, "inventory"),
            "graph_review": reference({}, "graph"),
            "proofs": reference({"repairs": [], "mappings": [{"node": "T", "status": "proved"}]}, "proofs"),
            "proof_checks": reference({"checked_certificates": []}, "compiler"),
            "early": reference({"intake_sha256": "source", "inventory_sha256": "inventory", "graph_sha256": "graph",
                                "checks": checked}, "written", "independent-team"),
        }
        context = Context(Path("/run"), Path("/run/work"), "late", {}, inputs, lambda: False, lambda *_: None)
        task = Task("proof", "codex.exec", 4, role="proof_review", options={"target_nodes": ["T"], "written_proof_job": "early"})
        self.assertEqual(set(exact_approved_items(task, context)), {"T"})
        context.config["rework"] = [{"review": {"mathematical_rework_nodes": ["T"]}}]
        self.assertFalse(exact_approved_items(task, context))
        context.config["rework"] = []
        inputs["graph_review"]["manifest"]["sha256"] = "newer"
        self.assertEqual(exact_approved_items(task, context), {})
        inputs["graph_review"]["manifest"]["sha256"] = "graph"
        inputs["proof_checks"]["result"]["data"]["checked_certificates"] = [{"id": "local:reflexivity", "outcome": "refuted"}]
        self.assertEqual(exact_approved_items(task, context), {})

    def test_changed_natural_language_has_a_distinct_review_binding(self):
        from mathpaperverifier.core.review_reuse import translated_item
        complete = {"translations": [{"node": "T", "statement": "P", "natural_language": "For every natural number."}],
                    "local_translations": [{"id": "side", "goal": "H", "natural_language": "A positive natural number."}]}
        altered = deepcopy(complete)
        altered["translations"][0]["natural_language"] = "For some natural number."
        self.assertNotEqual(translated_item(complete, "T", {"side"}), translated_item(altered, "T", {"side"}))
        altered = deepcopy(complete)
        altered["local_translations"][0]["natural_language"] = "A natural number."
        self.assertNotEqual(translated_item(complete, "T", {"side"}), translated_item(altered, "T", {"side"}))
        self.assertIsNone(translated_item(complete, "T", {"side", "absent"}))

    def test_shared_import_map_preserves_old_fingerprint_and_rejects_tampering(self):
        environment = {'imports': {'Core': {'sha256': 'actual-import'}}, 'executables': {}, 'toolchain': 'pin'}
        original = {'signature': {'environment': environment}, 'node_bindings': {'T': {'environment': deepcopy(environment)}}}
        compact = deepcopy(original); compact_environments(compact)
        self.assertEqual(binding_value(original['node_bindings']['T'], 'environment'),
                         binding_value(compact['node_bindings']['T'], 'environment'))
        self.assertEqual(checked_environment(compact['node_bindings']['T'], compact), environment)
        self.assertEqual(original['node_bindings']['T']['environment'], environment)
        compact['signature']['environment']['imports']['Core']['sha256'] = 'changed'
        with self.assertRaisesRegex(ContractError, 'shared compiler environment'):
            checked_environment(compact['node_bindings']['T'], compact)

    def test_goal_subset_needs_actual_equal_or_negated_comparisons(self):
        row = {'kind': 'theorem', 'is_proof': True, 'axioms': [], 'unsafe': False, 'partial': False}
        catalogue = {'declarations': [{**row, 'lean_name': 'goal'}, {**row, 'lean_name': 'proof'}],
                     'statement_comparisons': [{'interface': 'goal', 'proof': 'proof', 'equal': True}],
                     'statement_negations': []}
        check = {'goal': 'goal', 'proof': 'proof', 'outcome': 'proved'}
        self.assertTrue(eligible_comparisons(catalogue, [check], ['proof']))
        self.assertFalse(eligible_comparisons(catalogue, [check], ['missing']))
        self.assertFalse(eligible_comparisons(catalogue, [{**check, 'outcome': 'refuted'}], []))
        self.assertFalse(eligible_comparisons(catalogue, [{**check, 'outcome': 'distinct'}], []))
        catalogue['statement_comparisons'] = []
        self.assertFalse(eligible_comparisons(catalogue, [{**check, 'outcome': 'distinct'}], []))
        catalogue['statement_negations'] = [{'interface': 'goal', 'proof': 'proof', 'equal': True}]
        self.assertTrue(eligible_comparisons(catalogue, [{**check, 'outcome': 'refuted'}], []))
        catalogue['declarations'][1]['axioms'] = ['unprovedAssumption']
        self.assertFalse(eligible_comparisons(catalogue, [{**check, 'outcome': 'refuted'}], []))

    def test_final_replay_cannot_use_a_rebound_receipt(self):
        from mathpaperverifier.components.lean import run_audit
        sentinel = object()
        with patch('mathpaperverifier.components.receipt_reuse.rebind', side_effect=AssertionError('Final replay reused evidence')), \
             patch('mathpaperverifier.components.lean._cached_audit', return_value=sentinel) as actual:
            from types import SimpleNamespace
            self.assertIs(run_audit(SimpleNamespace(config={'incremental_checks': True}), Path('/project'), [], [], Path('/checks'), replay=True), sentinel)
            self.assertFalse(actual.call_args.kwargs['reuse'])


@unittest.skipUnless((Path.home()/'.elan/toolchains/leanprover--lean4---v4.32.0/bin/lean').is_file(), 'Pinned Lean fixture unavailable')
class RegistryRework(unittest.TestCase):
    import test_engine as _fixture
    setUp = _fixture.EngineTests.setUp
    make = _fixture.EngineTests.make

    def test_census_rework_reuses_stems_but_rechecks_changed_goal_source_and_proof(self):
        from mathpaperverifier.core.store import Store
        plugins = [{'factory': 'fixture_plugins:agent', 'options': {'section_files': True, 'rework_census_after_proofs': True}}]
        run, engine = self.make(execution_granularity='section', incremental_checks=True, plugins=plugins)
        self.assertEqual(engine.run_until_wait(max_actions=125), 'complete',
                         [(r['id'], r['error']) for r in Store(run).jobs() if r['state'] != 'done'])
        store = Store(run)
        self.assertEqual(len(store.events(kind='rework_checkpoint')), 1)
        completed = store.completed()
        # Store.completed records omit the spec; select through the frozen jobs.
        roles = {r['id']: r['spec']['role'] for r in store.jobs()}
        stm = [r for name, r in completed.items() if roles[name] == 'statement_review' and name.startswith('node/')]
        self.assertEqual(len(stm), 2)
        specs = {r['id']: r['spec'] for r in store.jobs()}
        reviews = {specs[name]['options']['node']: row for name, row in completed.items()
                   if roles[name] == 'statement_review' and name.startswith('node/')}
        self.assertEqual(reviews['D']['result']['origin']['kind'], 'inherited')
        self.assertIsNone(reviews['T']['result']['origin'])
        # The main statement's code/type did not change. Its local goal's source
        # claim did: reuse author code, but reopen source-facing goal fidelity.
        authors = [r for name, r in completed.items() if roles[name] == 'statements' and name.startswith('node/')]
        self.assertTrue(all(r['result']['origin']['kind'] == 'inherited' for r in authors))
        proofs = [r for name, r in completed.items() if roles[name] == 'proof_review' and name.startswith('node/')]
        self.assertEqual(len(proofs), 1)
        self.assertIsNone(proofs[0]['result']['origin'])
        self.assertTrue(any(e['payload'].get('source') == 'checked_epoch' for e in store.events(kind='audit_cache_hit')))
        self.assertEqual(completed['acceptance']['result']['data']['status'], 'interim')

        from mathpaperverifier.components.revision import reuse_sources
        from mathpaperverifier.components.receipt_reuse import rebind
        from mathpaperverifier.components.audit_cache import extractor_api
        from mathpaperverifier.core.contracts import Context, load_json
        from mathpaperverifier.core.files import freeze_tree
        epoch, prior = next(reuse_sources(run))
        checked = prior['records']['proof_checks']['result']['data']
        project = epoch / prior['project']
        context = Context(run, self.root/'negative-checks', 'software-only', load_json(run/'request.json'), {}, lambda: False, lambda *_: None)
        modules = prior['records']['proofs']['result']['data']['modules']
        self.assertIsNotNone(rebind(context, project, modules, checked['checked_certificates'], [], self.root/'exact-subset'))
        with patch.object(extractor_api(), 'imported_module_fingerprints', return_value={'unexpected': 'changed'}):
            self.assertIsNone(rebind(context, project, modules, checked['checked_certificates'], [], self.root/'changed-import'))
        freeze_tree(project, self.root/'changed-project')
        source = next((self.root/'changed-project/PaperOrder').glob('Section*.lean'))
        source.write_text(source.read_text()+'\n-- Changed source bytes require current compilation.\n')
        self.assertIsNone(rebind(context, self.root/'changed-project', modules, checked['checked_certificates'], [], self.root/'changed-source'))

        # A later partial checkpoint carries prior code pools without importing
        # proof verdicts outside its exact prerequisite DAG.
        continued, engine = self.make(execution_granularity='section', incremental_checks=True, plugins=plugins,
                                     baseline={'path':str(run), 'kind':'native', 'subject':completed['delivery']['attempt'], 'project':None})
        merges = []
        for _ in range(25):
            status = engine.run_until_wait(max_actions=1)
            rows = Store(continued).jobs()
            self.assertNotEqual(status, 'failed', [(r['id'], r['error']) for r in rows if r['state']=='failed'])
            merges = [r for r in rows if r['spec']['options'].get('node')=='D'
                      and r['spec']['options'].get('phase')=='statement' and r['state']=='done']
            if merges:
                break
        self.assertTrue(merges, [(r['id'], r['state']) for r in rows])
        merge = merges[0]
        next_run, _ = self.make(execution_granularity='section', incremental_checks=True, plugins=plugins,
                               baseline={'path':str(continued), 'kind':'native', 'subject':merge['attempt'], 'project':None})
        imported = load_json(next_run/'inputs/baseline/baseline.json')
        self.assertFalse(any(r['spec']['role']=='proof_review' for r in imported['records'].values()))
        historical = [r for r in imported['reuse_candidates'] if r.get('source_material_only') and r['role']=='proofs' and 'T' in r['nodes']]
        self.assertTrue(historical)
        self.assertFalse(historical[0]['acceptance_inherited'])
        self.assertIn('theorem paperProof', (next_run/'inputs/baseline'/historical[0]['project']/'PaperOrder/Section02.lean').read_text())
