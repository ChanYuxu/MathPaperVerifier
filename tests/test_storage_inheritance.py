"""Lossless storage and compiler-bound locators for checkpoint continuation."""
from pathlib import Path
from contextlib import closing
import errno
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mathpaperverifier.core.contracts import Context, ContractError, Result, Task, digest, write_json
from mathpaperverifier.core.files import file_binding, freeze_tree, tree_manifest
from mathpaperverifier.core.inheritance import checked_positions
from mathpaperverifier.core.store import Store, encode_result, decode_result


class StorageAndLocations(unittest.TestCase):
    def test_repair_text_is_editable_only_on_exact_local_spans_and_target(self):
        from mathpaperverifier.core.author_reuse import editable_repairs
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "view").mkdir()
            (root / "view/paper.tex").write_text("Calculation\n")
            work = root / "project"
            work.mkdir()
            (work / "Main.lean").write_text("theorem p : True := trivial\n")
            source = dict(file="paper.tex", start_line=1, end_line=1, excerpt="Calculation")
            revised = dict(file="Main.lean", start_line=1, end_line=1, excerpt="theorem p : True := trivial")
            repair = dict(id="r", node="n", kind="routine_completion", original_goal="p", revised_goal="p",
                          revised_proof="p", original_source=source, revised_source=revised,
                          original_certificate=None, step="s", steps=["s"], translation_before=None, affected_nodes=["n"])
            raw = {"nodes":[{"id":"n","proof_steps":[{"id":"s","source":source}]}]}
            inputs = {"intake":{"artifact":tmp,"result":{"data":{"view":"view"}}},
                      "inventory":{"result":{"data":raw}}}
            def eligible(**change):
                return editable_repairs({"repairs":[{**repair, **change}], "mappings":[{"node":"n","statement":"p"}]},
                                        inputs, work, tree_manifest(work), {"n"})
            self.assertTrue(eligible())
            self.assertTrue(eligible(kind="local_repair"))
            def same_job(**change):
                row = {**repair,"kind":"substantive_completion",**change}
                return editable_repairs({"repairs":[row],"mappings":[{"node":"n","statement":"p"}]},
                                        inputs,work,tree_manifest(work),{"n"},same_paper_draft=True)
            self.assertTrue(same_job())
            self.assertFalse(same_job(kind="alternative_proof"))
            self.assertFalse(same_job(affected_nodes=["n","other"]))
            self.assertFalse(same_job(original_certificate="outside"))
            self.assertFalse(same_job(revised_goal="changed"))
            for different in ({"node":"n2"},{"original_certificate":"outside"},{"revised_goal":"q"},
                              {"translation_before":{}},{"kind":"substantive_completion"},{"step":"s2"},
                              {"original_source":{**source,"file":"other.tex"}},
                              {"revised_source":{**revised,"file":"../Main.lean"}},
                              {"revised_source":{**revised,"excerpt":"different"}}):
                self.assertFalse(eligible(**different), different)

    def test_documentary_source_snapshot_and_final_registry_keep_separate_checkpoint_owners(self):
        tasks = {task.id: task for task in (
            Task("intake", "source.frozen", 1), Task("inventory", "author", 2, ("intake",)),
            Task("inventory_checks", "inventory.validate", 2, ("intake", "inventory")),
            Task("citation_sources", "citations.sources", 4, ("intake",), options={"snapshot_inventory": True}),
            Task("citations", "audit", 4, ("inventory", "inventory_checks", "citation_sources")),
            Task("delivery", "report.offline", 7, ("citations",)))}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            store = Store(root)
            store.initialize(list(tasks.values()))

            def commit(job, record, extras=()):
                task = tasks[job]
                previous = store.completed(only=set(task.dependencies) | set(extras))
                refs = {key: {"attempt": row["attempt"], "manifest_sha256": row["manifest"]["sha256"]}
                        for key, row in previous.items()}
                aid = store.claim(task, refs)
                path = root / "artifacts" / aid
                write_json(path / "controller-context.json", {"task": task.json(), "inputs": refs})
                write_json(path / "component-result.json", record)
                files = tree_manifest(path)
                store.commit(task, aid, Result(record), str(path.relative_to(root)), {"files": files, "sha256": digest(files)})
                return aid

            commit("intake", {"edition": "one"})
            original = commit("inventory", {"draft": 1})
            checked = commit("inventory_checks", {"checked": 1})
            sha = store.completed(only={"inventory"})["inventory"]["manifest"]["sha256"]
            early = commit("citation_sources", {"ready": True, "inventory_sha256": sha}, ("inventory", "inventory_checks"))
            store.invalidate("inventory", "Source graph review repaired its registered item.")
            final = commit("inventory", {"draft": 2})
            commit("inventory_checks", {"checked": 2})
            commit("citations", {"checked_against": final})
            commit("delivery", {"done": True})
            current = store.checkpoint("delivery")
            self.assertEqual(current["inventory"]["attempt"], final)
            self.assertEqual(current["citation_sources"]["attempt"], early)
            self.assertEqual(store.checkpoint(early)["inventory"]["attempt"], original)
            (root / "artifacts" / checked / "controller-context.json").write_text("{}")
            with self.assertRaisesRegex(ContractError, "prerequisite changed"):
                store.checkpoint("delivery")

    def test_snapshot_bytes_are_independent_under_source_and_destination_edits(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); source = root / 'source'; source.mkdir()
            (source / 'A.lean').write_text('def a := 0\n')
            before = freeze_tree(source, root / 'frozen')
            (source / 'A.lean').write_text('def a := 1\n')
            self.assertEqual((root / 'frozen/A.lean').read_text(), 'def a := 0\n')
            (root / 'frozen/A.lean').write_text('def a := 2\n')
            self.assertEqual((source / 'A.lean').read_text(), 'def a := 1\n')
            self.assertNotEqual(file_binding(source / 'A.lean')['sha256'], before['files']['A.lean']['sha256'])

    def test_result_codec_is_lossless_and_reads_older_plain_json(self):
        value = {'data': {'expression': '数学 α := ' * 20000}, 'outcome': 'complete'}
        encoded = encode_result(value)
        self.assertIsInstance(encoded, bytes)
        self.assertLess(len(encoded), 10000)
        self.assertEqual(decode_result(encoded), value)
        self.assertEqual(decode_result('{"outcome":"complete"}'), {'outcome':'complete'})

    def test_compressed_ledger_preserves_job_attempt_and_checkpoint_results(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); task = Task('check', 'fixture', 1, ())
            store = Store(root); store.initialize([task])
            aid = store.claim(task, {})
            result = Result({'large_expression':'(application)' * 20000})
            artifact = root / 'artifacts/check'; artifact.mkdir(parents=True)
            write_json(artifact / 'controller-context.json', {'task':task.json(), 'inputs':{}})
            store.commit(task, aid, result, 'artifacts/check', {'files':{}, 'sha256':'fixture'})
            with closing(sqlite3.connect(store.path)) as db:
                self.assertEqual(db.execute('SELECT typeof(result),typeof(result_meta) FROM jobs').fetchone(), ('blob','text'))
            self.assertEqual(store.completed()['check']['result']['data'], result.data)
            self.assertEqual(store.attempts()[0]['result']['data'], result.data)
            with patch.object(store, 'completed', side_effect=AssertionError('Checkpoint scanned unrelated completed jobs.')):
                exact = store.checkpoint(aid)
                self.assertEqual(exact, store.checkpoint('check'))
            self.assertEqual(exact['check']['result']['data'], result.data)

    def test_author_retry_seeds_only_exact_assignment_and_unchanged_source(self):
        from mathpaperverifier.core.author_reuse import continuation_candidate

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            task = Task("statement", "codex.exec", 3, ("inventory",), role="statements")
            store = Store(root)
            store.initialize([task])
            attempt = store.claim(task, {})
            artifact = root / "artifacts" / "statement"
            project = artifact / "project"
            project.mkdir(parents=True)
            formal = project / "Paper.lean"
            formal.write_text("def draft := True\n")
            prior = {"task": task.json(), "inputs": {"inventory": {"attempt": "one", "manifest_sha256": "frozen"}}}
            write_json(artifact / "controller-context.json", prior)
            files = tree_manifest(artifact)
            candidate = {"project": "project", "repairs": []}
            store.commit(task, attempt, Result(candidate, session_id="fixture-session"), "artifacts/statement",
                         {"files": files, "sha256": digest(files)})
            active = root / "work" / "retry"
            write_json(active / "controller-context.json", prior)
            plan = {"previous_job": task.id, "previous_attempt": attempt, "session_id": "fixture-session"}
            context = Context(root, active, "retry", {"author_continuation": plan}, {}, lambda: False, lambda *_: None)
            self.assertEqual(continuation_candidate(task, context)["candidate"], candidate)
            changed = {**prior, "inputs": {"inventory": {"attempt": "two", "manifest_sha256": "revised"}}}
            write_json(active / "controller-context.json", changed)
            self.assertIsNone(continuation_candidate(task, context))
            write_json(active / "controller-context.json", prior)
            formal.write_text("def draft := False\n")
            with self.assertRaisesRegex(ContractError, "Frozen file manifest changed"):
                continuation_candidate(task, context)

    def test_unaccepted_author_project_is_recovered_only_as_its_own_editable_candidate(self):
        from dataclasses import asdict
        from mathpaperverifier.core.author_reuse import continuation_candidate

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            task = Task("statement", "codex.exec", 3, ("inventory",), role="statements")
            store = Store(root)
            store.initialize([task])
            attempt = store.claim(task, {})
            artifact = root / "artifacts" / "invalid"
            project = artifact / "project"
            project.mkdir(parents=True)
            (project / "Paper.lean").write_text("def foo : Prop := True\n")
            session = "fixture-source-author"
            prior = {"task": task.json(), "inputs": {"inventory": {"attempt": "one", "manifest_sha256": "frozen"}}}
            write_json(artifact / "controller-context.json", prior)
            candidate = {"project": "project", "modules": ["Paper"], "mappings": [], "local_checks": [],
                         "local_goals": [], "local_contexts": [], "proof_steps": [], "repairs": []}
            result = Result(candidate, outcome="needs_revision", message="Synthetic author candidate", session_id=session,
                            rework_category="statement")
            write_json(artifact / "component-result.json", asdict(result))
            files = tree_manifest(artifact)
            store.commit(task, attempt, result, "artifacts/invalid", {"files": files, "sha256": digest(files)})
            active = root / "work" / "retry"
            write_json(active / "controller-context.json", prior)
            plan = {"previous_job": task.id, "previous_attempt": attempt, "session_id": session}
            context = Context(root, active, "retry", {"author_continuation": plan}, {}, lambda: False, lambda *_: None)
            self.assertIsNone(store.committed_attempt(attempt))
            ready = continuation_candidate(task, context)
            self.assertTrue(ready["unaccepted_candidate"])
            self.assertEqual(ready["candidate"], candidate)
            self.assertEqual(ready["project"], project.resolve())
            (project / "Paper.lean").write_text("def foo : Prop := False\n")
            with self.assertRaisesRegex(ContractError, "Frozen file manifest changed"):
                continuation_candidate(task, context)

    def test_advisory_draft_can_refer_to_an_older_provisional_inventory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            store = Store(root)
            intake = Task("intake", "source.frozen", 1)
            inventory = Task("inventory", "agent", 2, ("intake",), role="inventory")
            draft = Task("interface_draft", "lean.support-draft", 3, ("intake",))
            formal = Task("formal", "agent", 3, ("inventory",), role="statements")
            store.initialize([intake, inventory, draft, formal])

            def publish(task, payload, references):
                attempt = store.claim(task, references)
                archive = root / "artifacts" / attempt
                write_json(archive / "controller-context.json", {"task": task.json(), "inputs": references})
                files = tree_manifest(archive)
                checksum = digest(files)
                result = Result(payload, session_id="fixture-" + attempt if task.role else None, synthetic=True)
                store.commit(task, attempt, result, archive.relative_to(root).as_posix(),
                             {"files": files, "sha256": checksum})
                return {"attempt": attempt, "manifest_sha256": checksum}

            frozen = publish(intake, {}, {})
            provisional = publish(inventory, {"version": 1}, {"intake": frozen})
            scratch = publish(draft, {"source_only": True, "acceptance_inherited": False, "intake_sha256": frozen["manifest_sha256"]},
                              {"intake": frozen, "inventory": provisional})
            store.invalidate(inventory.id, "Independent source review requested corrections.")
            final = publish(inventory, {"version": 2}, {"intake": frozen})
            commit = publish(formal, {}, {"inventory": final, "interface_draft": scratch})
            restored = store.checkpoint(commit["attempt"])
            self.assertEqual(restored["inventory"]["attempt"], final["attempt"])
            self.assertEqual(restored["interface_draft"]["attempt"], scratch["attempt"])
            self.assertEqual(store.checkpoint(scratch["attempt"])["inventory"]["attempt"], provisional["attempt"])

    def test_stale_stem_range_cannot_overwrite_checked_proof_branch_locator(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); path=root/'A.lean'; path.write_text('def helper := 0\n\ndef target := True\n')
            mapping={'node':'T','statement':'target','construction':None,'file':'A.lean','start_line':1,'end_line':1}
            stale={'mappings':[mapping], 'source_manifest':{'A.lean':{'sha256':'old-stem'}}}
            checked={'mappings':[{**mapping,'start_line':3,'end_line':3}], 'source_manifest':{'A.lean':{'sha256':file_binding(path)['sha256']}}}
            self.assertEqual(checked_positions(root,[mapping],[stale,checked])['T']['start_line'],3)
            self.assertIsNone(checked_positions(root,[mapping],[stale]))
            path.write_text('def target := False\n')
            self.assertIsNone(checked_positions(root,[mapping],[checked]))

    def test_optional_cache_full_does_not_discard_actual_audit_and_other_errors_raise(self):
        from mathpaperverifier.components.lean import _cached_audit
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); events=[]
            context=Context(root,root,'test',{}, {},lambda:False,lambda kind,value:events.append((kind,value)))
            actual=({'declarations':[]},{},None)
            with patch('mathpaperverifier.components.lean.tools_for',return_value=(root/'lean',root/'lake')), \
                 patch('mathpaperverifier.components.audit_cache.cache_key',return_value='key'), \
                 patch('mathpaperverifier.components.audit_cache.get',return_value=None), \
                 patch('mathpaperverifier.components.lean._run_audit',return_value=actual), \
                 patch('mathpaperverifier.components.audit_cache.put',side_effect=OSError(errno.ENOSPC,'full')):
                self.assertIs(_cached_audit(context,root,[],[],root/'checks',replay=False), actual)
            self.assertEqual(events[0][0],'audit_cache_write_skipped')
            with patch('mathpaperverifier.components.lean.tools_for',return_value=(root/'lean',root/'lake')), \
                 patch('mathpaperverifier.components.audit_cache.cache_key',return_value='key'), \
                 patch('mathpaperverifier.components.audit_cache.get',return_value=None), \
                 patch('mathpaperverifier.components.lean._run_audit',return_value=actual), \
                 patch('mathpaperverifier.components.audit_cache.put',side_effect=OSError(errno.EIO,'corrupt')):
                with self.assertRaises(OSError):
                    _cached_audit(context,root,[],[],root/'checks2',replay=False)


@unittest.skipUnless((Path.home()/'.elan/toolchains/leanprover--lean4---v4.32.0/bin/lean').is_file(), 'Pinned Lean fixture unavailable')
class UnmergedStatementCheckpoint(unittest.TestCase):
    import test_engine as _fixture
    setUp = _fixture.EngineTests.setUp
    make = _fixture.EngineTests.make

    def test_checked_statement_branch_is_restored_before_its_first_merge(self):
        plugins=[{'factory':'fixture_plugins:agent','options':{'section_files':True}}]
        original,engine=self.make(execution_granularity='section',incremental_checks=True,plugins=plugins)
        self.assertEqual(engine.run_until_wait(max_actions=80),'complete',
                         [(row['id'],row['error']) for row in Store(original).jobs() if row['state']=='failed'])
        reviewed=next(row for row in Store(original).jobs() if row['spec']['role']=='statement_review' and row['spec']['options'].get('node')=='T')
        baseline={'path':str(original),'kind':'native','subject':reviewed['attempt'],'project':None}
        continued,engine=self.make(execution_granularity='section',incremental_checks=True,plugins=plugins,baseline=baseline)
        for _ in range(35):
            engine.run_until_wait(max_actions=1)
            authors=[row for row in Store(continued).jobs() if row['spec']['role']=='statements' and row['spec']['options'].get('node')=='T' and row['state']=='done']
            if authors:
                break
        self.assertTrue(authors)
        self.assertEqual(authors[0]['result']['origin']['kind'],'inherited')
        self.assertTrue((continued/authors[0]['artifact']/'project/PaperOrder/Section02.lean').is_file())
