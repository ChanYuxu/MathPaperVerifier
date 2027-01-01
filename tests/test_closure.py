"""Real Lean boundary regressions for repairs, conditionals and isolated history."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'src')]
from mathpaperverifier.core.contracts import Context, ContractError, ProcessFailure, Task, digest, load_json, write_json
from mathpaperverifier.core.files import tree_manifest, file_binding
from mathpaperverifier.core.handoff import freeze_handoff, document_bindings
from mathpaperverifier.core.obligations import mandatory_goals
from mathpaperverifier.components.lean import run_audit, LeanAudit
from mathpaperverifier.components.conditional import check_conditionals
from mathpaperverifier.components.history import HistoricalChecks
from fixture_support import inventory


class BundleContracts(unittest.TestCase):
    def test_group_confirmation_requires_exact_binding_and_preserves_per_item_decision(self):
        from mathpaperverifier.components.final_dependency_review import apply_confirmations
        with tempfile.TemporaryDirectory() as folder:
            earlier = {"item": "T/step/B", "aspect": "step_dependency_difference", "decision": "valid", "reason": "Prior review."}
            group = {"node": "T", "sha256": "exact", "original_review": {"attempt": "proof-review"}, "rows": [{"review": earlier}]}
            work = Path(folder)
            confirmation = {"node": "T", "sha256": "exact", "reason": "Report displays the checked route."}
            payload = {"checks": [], "confirmed_dependency_groups": [confirmation]}
            recorded = apply_confirmations(payload, [group], work, "final-review")
            self.assertEqual(recorded[0]["checked_items"], [earlier["item"]])
            self.assertEqual(payload["checks"][0]["aspect"], "final_step_dependency_difference")
            self.assertEqual(payload["checks"][0]["decision"], "valid")
            self.assertIn(earlier["reason"], payload["checks"][0]["reason"])
            with self.assertRaisesRegex(ContractError, "exact current evidence"):
                apply_confirmations({"checks": [], "confirmed_dependency_groups": [{**confirmation, "sha256": "stale"}]}, [group], work, "final-review")
            with self.assertRaisesRegex(ContractError, "both explicitly"):
                apply_confirmations({"checks": payload["checks"], "confirmed_dependency_groups": [confirmation]}, [group], work, "final-review")

    def test_missing_material_blocks_only_selected_dependency_paths(self):
        from mathpaperverifier.core.readiness import material_impacts
        census = inventory()
        census['materials'] = [{'id':'lost','nodes':['D'],'dimensions':['statement'],'status':'missing','reason':'missing definition'}]
        paths = material_impacts(census)
        self.assertEqual({(r['node'],r['dimension']) for r in paths}, {('D','statement'),('D','proof'),('T','statement'),('T','proof')})
        self.assertTrue(next(r for r in paths if r['node']=='T')['path'])

    def test_each_citation_occurrence_has_its_own_premises_and_consequence(self):
        census=inventory()
        census['citation_uses']=[{'id':iid,'node':'T','role':'proof','premises':['p','q'],'step':'s1','source':census['nodes'][1]['source'],'context':[]} for iid in ['u1','u2']]
        goals=mandatory_goals(census)
        self.assertEqual(len([i for i in goals if i.startswith('use:')]),6)
        self.assertIn('use:u1:premise:p',goals);self.assertIn('use:u2:premise:p',goals)

    def test_original_open_problem_cannot_omit_a_subproblem(self):
        from mathpaperverifier.core.policy import validate_candidate
        with tempfile.TemporaryDirectory() as folder:
            work=Path(folder);(work/'original.txt').write_text('Two original questions.')
            census=inventory();census['contributions']=[]
            census['problems']=[{'id':'P','parts':[{'id':'part1'},{'id':'part2'}]}]
            ctx=Context(work,work,'test',{'check_novelty':True},{'inventory':{'result':{'data':census}}},lambda:False,lambda *_:None)
            value={'searches':[],'claims':[],'comparisons':[],'problem_reviews':[{'id':'P','source':{'file':'original.txt','locator':'p1','excerpt':'Two original questions.'},'version':'original','parts':[]}]}
            from mathpaperverifier.core.contracts import Result
            with self.assertRaisesRegex(ContractError,'each original subproblem'):
                validate_candidate(Task('literature','test',4,role='literature'),Result(value,session_id='actual-test-session'),ctx)

    def test_contribution_kind_only_changes_after_exact_independent_confirmation(self):
        from mathpaperverifier.core.policy import contribution_kinds, validate_candidate
        from mathpaperverifier.core.contracts import Result
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            census = inventory()
            registered = census["contributions"][0]
            registered["kind"] = "problem_solution"
            kind_correction = {"registered_kind": "problem_solution", "reviewed_kind": "counterexample",
                               "reason": "The source asserts a counterexample for its specified dimension."}
            claim = {"id": registered["id"], "kind_correction": kind_correction, "decision": "not_found",
                     "reason": "Comparison is limited to the designated result.", "limits": "No global novelty conclusion.",
                     "comparison": None, "priors": [], "adequacy": "supported"}
            value = {"searches": [], "claims": [claim], "comparisons": [], "problem_reviews": []}
            ctx = Context(work, work, 'test', {'check_novelty': False}, {'inventory': {'result': {'data': census}}},
                          lambda: False, lambda *_: None)
            task = Task('literature', 'test', 4, role='literature')
            validate_candidate(task, Result(value, session_id='source-comparison'), ctx)
            expected = ({registered["id"]: "problem_solution"}, [registered["id"]])
            self.assertEqual(contribution_kinds(census, value), expected)
            judged = {"item": registered["id"], "aspect": "contribution", "decision": "consistent"}
            self.assertEqual(contribution_kinds(census, value, {"checks": [{**judged, "aspect": "final"}]}), expected)
            self.assertEqual(contribution_kinds(census, value, {"checks": [{**judged, "decision": "different"}]}), expected)
            self.assertEqual(contribution_kinds(census, value, {"checks": [judged]}), ({registered["id"]: "counterexample"}, []))
            self.assertEqual(registered["kind"], "problem_solution")
            kind_correction["registered_kind"] = "result"
            with self.assertRaisesRegex(ContractError, "stale or unknown source claim"):
                validate_candidate(task, Result(value, session_id='source-comparison'), ctx)

    def test_specification_audit_covers_every_original_requirement(self):
        from mathpaperverifier.spec_audit import audit
        self.assertEqual(audit()['requirements'],43)

    def test_node_progress_reads_compact_independent_review_receipts(self):
        from mathpaperverifier.readmodel import node_progress
        node=inventory()['nodes'][1]
        rows=[{'id':'node/x/'+role+':T','spec':{'role':role,'options':{'node':'T'}},'state':'done',
               'result':{'origin':None,'summary':{'checks':[{'item':'T','aspect':aspect,'decision':'consistent'} for aspect in aspects]}}}
              for role,aspects in [('statement_review',['direct','round_trip']),('proof_review',['original_proof','proof_route'])]]
        result=node_progress([node],rows)['T']
        self.assertEqual(result['statement_semantics'],'passed');self.assertEqual(result['proof_semantics'],'passed')
        for row in rows:
            for check in row['result']['summary']['checks']:
                check.pop('item')
        result=node_progress([node],rows)['T']
        self.assertEqual(result['statement_semantics'],'pending');self.assertEqual(result['proof_semantics'],'pending')

    def test_missing_compiled_import_invalidates_machine_cache_without_crashing(self):
        from mathpaperverifier.components.audit_cache import get
        from mathpaperverifier.core.files import freeze_tree
        with tempfile.TemporaryDirectory() as folder:
            run=Path(folder); source=run/'logs';source.mkdir();(source/'receipt.json').write_text('{}')
            cache=run/'cache/lean/key';cache.mkdir(parents=True);manifest=freeze_tree(source,cache/'receipts')
            write_json(cache/'record.json',{'key':'key','manifest':manifest,'imports':[{'path':'missing.olean','relative':True,'parts':{'.olean':'old'}}]})
            ctx=Context(run,run,'test',{}, {},lambda:False,lambda *_:None)
            self.assertIsNone(get(ctx,'key',run,run/'destination'))

    def test_short_lean_identifier_is_not_rejected_as_an_ambiguous_manuscript_quote(self):
        from mathpaperverifier.core.policy import validate_candidate
        from mathpaperverifier.core.contracts import Result
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);project=root/'project';project.mkdir()
            (project/'lean-toolchain').write_text('leanprover/lean4:v4.32.0')
            (project/'Checks.lean').write_text('def f : Nat := 0\n')
            census=inventory()
            value={'project':'project','modules':['Checks'],'mappings':[{'node':'D','statement':'f','proof':None,'construction':None,'status':'defined','conditional_goal':None,'conditional_proof':None,'conditional_parameters':[],'file':'Checks.lean','start_line':1,'end_line':1}],
                   'local_checks':[],'local_goals':[],'local_contexts':[],'repairs':[],'proof_steps':[]}
            context=Context(root,root,'fixture',{}, {'inventory':{'result':{'data':census}}},lambda:False,lambda *_:None)
            validate_candidate(Task('statement','fixture',3,role='statements',options={'target_nodes':['D']}),Result(value,session_id='fixture'),context)

    def test_computed_local_dependency_path_requires_explicit_adapter(self):
        from mathpaperverifier.components.portable import package_dependencies
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);project=root/'project';project.mkdir();dependency=root/'dep';dependency.mkdir()
            (dependency/'D.lean').write_text('def d := 0')
            (project/'lakefile.lean').write_text('import Lake\nopen Lake DSL\npackage P\nrequire dep from __dir__ / ".." / "dep"\n')
            write_json(project/'lake-manifest.json',{'packages':[{'type':'path','name':'dep','dir':str(dependency)}]})
            delivered=root/'delivered';delivered.mkdir()
            with self.assertRaisesRegex(ContractError,'computed/nonliteral'):
                package_dependencies(project,delivered)

    def test_local_library_bundle_excludes_unrelated_research_and_follows_imports(self):
        from mathpaperverifier.components.portable import lean_package_files
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'lakefile.toml').write_text('name="base"\n[[lean_lib]]\nname="Base"\n')
            (root/'Base.lean').write_text('import Shared.Helper\n')
            (root/'Shared').mkdir(); (root/'Shared/Helper.lean').write_text('def shared := 0\n')
            (root/'Papers').mkdir(); (root/'Papers/Private.lean').write_text('private manuscript\n')
            (root/'Papers/secret.tex').write_text('private manuscript\n')
            (root/'old-path').symlink_to(root/'Papers',target_is_directory=True)
            selected=lean_package_files(root)
            self.assertEqual(set(selected), {'Base.lean','Shared/Helper.lean','lakefile.toml'})

    def test_replacement_delivery_cannot_omit_fixed_artifacts(self):
        from mathpaperverifier.core.bindings import validate_delivery
        from mathpaperverifier.core.contracts import Result
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);context=Context(root,root,'fixture',{}, {},lambda:False,lambda *_:None)
            with self.assertRaisesRegex(ContractError,'standardized artifact'):
                validate_delivery(Task('delivery','replacement',7),Result({'report':'pretty.html'}),context)

    def test_handoff_validates_exact_bytes_and_unlisted_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); bundle = root / 'bundle'; bundle.mkdir()
            (bundle / 'paper.tex').write_text('source')
            files = tree_manifest(bundle)
            write_json(bundle / 'manifest.json', {'schema':'mpv-handoff/1', 'source':'writer', 'files':files})
            spec = {'path':str(bundle), 'source':'writer', 'return_to':'writer', 'manifest_sha256':file_binding(bundle / 'manifest.json')['sha256']}
            frozen = freeze_handoff(spec, {'files':files}, root / 'frozen')
            self.assertEqual(frozen['return_to'], 'writer')
            (bundle / 'unexpected.txt').write_text('not authorized')
            with self.assertRaisesRegex(ContractError, 'unlisted'):
                freeze_handoff(spec, {'files':files}, root / 'invalid')

    def test_document_revision_compares_bytes_when_file_and_locator_stay_same(self):
        record = {'result':{'data':{'source_file':'old.pdf'}}, 'manifest':{'files':{'old.pdf':{'sha256':'before','bytes':1}}}}
        current = {'result':record['result'], 'manifest':{'files':{'old.pdf':{'sha256':'after','bytes':1}}}}
        self.assertNotEqual(document_bindings(record), document_bindings(current))

    def test_prerequisite_original_proof_is_outside_scoped_local_audit(self):
        census = inventory(); census['nodes'][1]['scope_role'] = 'prerequisite'
        self.assertNotIn('local:reflexivity', mandatory_goals(census))


@unittest.skipUnless((Path.home() / '.elan/toolchains/leanprover--lean4---v4.32.0/bin/lean').is_file(), 'Pinned Lean unavailable')
class ActualClosure(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mpv-closure-'); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.work = self.root / 'work'; self.work.mkdir()
        self.context = Context(self.root, self.work, 'test', {'command_timeout_seconds':120, 'packages_dir':None}, {}, lambda:False, lambda *_:None)

    def project(self, path):
        path.mkdir()
        (path / 'lean-toolchain').write_text('leanprover/lean4:v4.32.0\n')
        (path / 'lakefile.toml').write_text('name = "closure"\n[[lean_lib]]\nname = "Checks"\n')
        write_json(path / 'lake-manifest.json', {"version":"1.1.0","packagesDir":".lake/packages","packages":[],"name":"closure","lakeDir":".lake"})
        return path

    def test_exact_original_repair_local_negation_and_wrong_goal(self):
        project = self.project(self.root / 'project')
        (project / 'Checks.lean').write_text('''def original : Prop := ∀ n : Nat, n = n
 def wrongStep : Prop := (0 : Nat) = 1
 theorem wrongStepNot : ¬ wrongStep := by unfold wrongStep; decide
 def revised : Prop := original
 theorem repairProof : revised := by intro n; rfl
 def changed : Prop := True
 theorem changedProof : changed := True.intro
''')
        checks = [{'id':'repair:r','goal':'revised','proof':'repairProof','outcome':'proved'},
                  {'id':'repair-original:r','goal':'original','proof':'repairProof','outcome':'proved'},
                  {'id':'local:step','goal':'wrongStep','proof':'wrongStepNot','outcome':'refuted'}]
        catalogue, rows, replay = run_audit(self.context, project, ['Checks'], checks, self.work / 'valid', replay=True, reuse=False)
        self.assertTrue(catalogue['complete']); self.assertIsNotNone(replay)
        self.assertIn('wrongStepNot', rows)
        with self.assertRaisesRegex(ContractError, 'different proposition'):
            run_audit(self.context, project, ['Checks'], [{'id':'r','goal':'original','proof':'changedProof','outcome':'proved'}], self.work / 'wrong', replay=False, reuse=False)

    def test_conditional_goal_must_be_exact_implication(self):
        project = self.project(self.root / 'project')
        (project / 'Checks.lean').write_text('''def original : Prop := ∀ n : Nat, n = n
 def external : Prop := True
 def conditional : Prop := external → original
 def unrelated : Prop := True
 theorem conditionalProof : conditional := by intro h n; rfl
''')
        run_audit(self.context, project, ['Checks'], [], self.work / 'audit', replay=False, reuse=False)
        candidate = {'modules':['Checks'], 'mappings':[{'status':'conditional','statement':'original','conditional_goal':'conditional','conditional_parameters':['external']}]}
        result = check_conditionals(self.context, project, candidate)
        self.assertTrue(result[0]['equal'])
        candidate['mappings'][0]['conditional_goal'] = 'unrelated'
        with self.assertRaises(ProcessFailure):
            check_conditionals(self.context, project, candidate)

    def test_incremental_type_mismatch_lists_all_exact_certificates_before_full_extraction(self):
        project = self.project(self.root / "project")
        (project / "Checks.lean").write_text(
            "def equalGoal : Prop := (1 : Nat) = 1\n"
            "theorem proofOfEquality : equalGoal := rfl\n"
            "def falseGoal : Prop := (1 : Nat) = 0\n"
            "theorem proofOfRefutation : ¬ falseGoal := by unfold falseGoal; decide\n"
            "theorem proofOfTrue : True := True.intro\n")
        self.context.config["incremental_checks"] = True
        checks = [
            {"id": "proved", "goal": "equalGoal", "proof": "proofOfEquality", "outcome": "proved"},
            {"id": "refuted", "goal": "falseGoal", "proof": "proofOfRefutation", "outcome": "refuted"},
            {"id": "distinct", "goal": "equalGoal", "proof": "proofOfTrue", "outcome": "distinct"},
        ]
        catalogue, _, _ = run_audit(self.context, project, ["Checks"], checks, self.work / "valid-types", replay=False, reuse=False)
        self.assertTrue(catalogue["complete"])
        invalid = checks + [
            {"id": "wrong-positive", "goal": "falseGoal", "proof": "proofOfTrue", "outcome": "proved"},
            {"id": "wrong-distinct", "goal": "equalGoal", "proof": "proofOfEquality", "outcome": "distinct"},
        ]
        with self.assertRaisesRegex(ContractError, "wrong-positive"):
            run_audit(self.context, project, ["Checks"], invalid, self.work / "bad-types", replay=False, reuse=False)
        evidence = load_json(self.work / "bad-types/certificate-type-errors.json")
        self.assertTrue(evidence["failed_before_full_extraction"])
        self.assertEqual({row["certificate"] for row in evidence["certificates"]}, {"wrong-positive", "wrong-distinct"})

    def test_history_builds_source_only_baseline_and_rejects_lake_injection(self):
        artifact = self.root / 'literature'; artifact.mkdir(); kit = artifact / 'kit'; kit.mkdir()
        (kit / 'lean-toolchain').write_text('leanprover/lean4:v4.32.0\n')
        (kit / 'History').mkdir()
        (kit / 'History/Prior.lean').write_text('theorem oldResult : True := True.intro\n')
        (kit / 'History/Compare.lean').write_text('''import History.Prior
 def bridgeGoal : Prop := True
 theorem bridgeProof : bridgeGoal := oldResult
 def separationGoal : Prop := (0 : Nat) = 0
 theorem separationProof : separationGoal := rfl
''')
        (artifact / 'prior.txt').write_text('Published old result and original proof, 2000-01-01.')
        intake = self.root / 'intake'; (intake / 'view').mkdir(parents=True)
        (intake / 'view/paper.tex').write_text('A new contribution.')
        source = {'file':'paper.tex','start_line':1,'end_line':1,'excerpt':'A new contribution.'}
        doc = {'file':'prior.txt','locator':'p.1','excerpt':'Published old result'}
        row = {'id':'H','project':'kit','prior_modules':['History.Prior'],'comparison_modules':['History.Compare'],'background_modules':[],
               'target_claim':'C','target_source':source,'prior_source':doc,'proof_source':doc,'publication_source':doc,'publication_date':'2000-01-01',
               'prior_declaration':'oldResult','allowed_background':[],
               'bridge':{'id':'bridge','goal':'bridgeGoal','proof':'bridgeProof','outcome':'proved'},
               'separation':{'id':'separation','goal':'separationGoal','proof':'separationProof','outcome':'proved'}}
        candidate = {'comparisons':[row],'claims':[{'id':'C','decision':'reduction','comparison':'H'}],'searches':[]}
        self.context.inputs = {'literature':{'artifact':str(artifact),'result':{'data':candidate}},
                               'inventory':{'result':{'data':{'contributions':[{'id':'C'}]}}},
                               'intake':{'artifact':str(intake),'result':{'data':{'view':'view'}}}}
        result = HistoricalChecks().execute(Task('historical_checks','history.isolated',5), self.context)
        self.assertTrue(result.data['ok']); self.assertTrue(result.data['comparisons']['H']['historical_dependency_path'])
        from mathpaperverifier.core.bindings import historical_logs

        files = tree_manifest(self.context.work)
        record = {"manifest": {"files": files}, "result": {"data": result.data}}
        evidence = historical_logs(record)
        for label in ("baseline", "comparison"):
            self.assertIn(f"comparisons/{digest('H')}/H-{label}-checks/replay/receipt.json", evidence)
        files.pop(f"comparisons/{digest('H')}/H-baseline-checks/isolated-build/receipt.json")
        with self.assertRaisesRegex(ContractError, "Incomplete historical"):
            historical_logs(record)
        (kit / 'lakefile.toml').write_text('name = "injected"')
        self.context.work = self.root / 'invalid-work'; self.context.work.mkdir()
        with self.assertRaisesRegex(ContractError, 'forbidden'):
            HistoricalChecks().execute(Task('historical_checks','history.isolated',5), self.context)

    def test_construction_requires_actual_witness_not_only_existential_statement(self):
        project=self.project(self.root/'project')
        (project/'Checks.lean').write_text('def witness : Nat := 0\ndef constructionSpec : Prop := witness = 0\n')
        (self.root/'paper.tex').write_text('Construction of a witness.\n')
        census=inventory();node=census['nodes'][0];census['nodes']=[node]
        node.update(kind='construction',source={'file':'paper.tex','start_line':1,'end_line':1,'excerpt':'Construction of a witness.'})
        candidate={'project':'project','modules':['Checks'],'mappings':[{'node':'D','statement':'constructionSpec','proof':None,'construction':'witness','status':'pending','conditional_goal':None,'conditional_proof':None,'conditional_parameters':[],'file':'Checks.lean','start_line':2,'end_line':2}],
                   'local_checks':[],'local_goals':[],'local_contexts':[],'proof_steps':[],'repairs':[]}
        self.context.inputs={'inventory':{'result':{'data':census}},'statements':{'artifact':str(self.root),'result':{'data':candidate,'session_id':'fixture'}}}
        task=Task('test','lean.audit',3,options={'project_job':'statements','replay':False})
        result=LeanAudit().execute(task,self.context)
        self.assertEqual(result.data['lean_packet']['nodes']['D']['construction']['name'],'witness')
        mapping = candidate['mappings'][0]
        mapping.update(statement='witness', start_line=1, end_line=1)
        self.context.work = self.root / 'nonpropositional'
        self.context.work.mkdir()
        with self.assertRaisesRegex(ContractError, 'do not elaborate to propositions'):
            LeanAudit().execute(task, self.context)
        errors = load_json(self.context.work / 'compiled-proposition-targets.json')['errors']
        self.assertEqual([(row['node'], row['declaration'], row['actual_lean_type']) for row in errors],
                         [('D', 'witness', 'Nat')])
        mapping.update(statement='constructionSpec', start_line=2, end_line=2)
        candidate['mappings'][0]['construction']=None
        self.context.work=self.root/'second';self.context.work.mkdir()
        with self.assertRaisesRegex(ContractError,'actual object/function'):
            LeanAudit().execute(task,self.context)

    def test_local_source_dependencies_relocate_after_archive_extraction(self):
        from mathpaperverifier.components.portable import package_dependencies,prepare_archive
        from mathpaperverifier.core.files import freeze_tree
        import shutil
        dependency=self.root/'dependency';dependency.mkdir()
        (dependency/'lean-toolchain').write_text('leanprover/lean4:v4.32.0\n')
        (dependency/'lakefile.toml').write_text('name="dep"\n[[lean_lib]]\nname="Dep"\n')
        (dependency/'Dep.lean').write_text('theorem reusable : True := True.intro\n')
        write_json(dependency/'lake-manifest.json',{'version':'1.1.0','packagesDir':'.lake/packages','packages':[],'name':'dep','lakeDir':'.lake'})
        project=self.project(self.root/'project')
        (project/'Checks.lean').write_text('import Dep\ntheorem useOld : True := reusable\n')
        (project/'lakefile.toml').write_text('name="closure"\n[[lean_lib]]\nname="Checks"\n[[require]]\nname="dep"\npath='+repr(str(dependency))+'\n')
        write_json(project/'lake-manifest.json',{'version':'1.1.0','packagesDir':'.lake/packages','packages':[{'type':'path','name':'dep','dir':str(dependency),'inherited':False,'opts':{},'manifestFile':'lake-manifest.json','configFile':'lakefile.toml'}],'name':'closure','lakeDir':'.lake'})
        delivered=self.root/'delivered';freeze_tree(project,delivered)
        plan,_=package_dependencies(project,delivered);self.assertEqual(len(plan),1)
        self.assertEqual(package_dependencies(project)[0], plan)
        shutil.rmtree(project);shutil.rmtree(dependency)
        prepare_archive(delivered,{})
        _,rows,_=run_audit(self.context,delivered,['Checks'],[],self.work/'portable-checks',replay=True,reuse=False)
        self.assertIn('useOld',rows)
