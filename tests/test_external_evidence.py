"""External Lean is a source of candidate witnesses, never a reviewer."""
from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from mathpaperverifier.components import (
    author_index, evidence_author, existing_evidence, finish_author, lean, lean_requests, preflight,
)
from mathpaperverifier.core.contracts import (
    ContractError, DependencyUnavailable, Interrupted, ProcessFailure, digest, write_json,
)
from mathpaperverifier.core.files import tree_manifest


class ExternalIndex(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "project"
        self.project.mkdir()
        self.file = self.project / "A.lean"
        self.file.write_text("def goal : Prop := True\ntheorem witness : goal := trivial\n"
                             "theorem result : goal := witness\ntheorem descendant : goal := result\n")
        self.index = {
            name: dict(source_file="A.lean", source_range=[i,0,i,20], axioms=[], is_proof=i>1,
                       kind="theorem" if i>1 else "definition", type_dependencies=[],
                       dependencies=deps, body_expr_repr="bound" if i==1 else None,
                       type_expr_repr="bound" if i>1 else "Prop")
            for i,(name,deps) in enumerate([("goal",[]),("witness",["goal"]),
                                           ("result",["witness"]),("descendant",["result"])],1)}
        self.catalog = author_index.catalogue(self.project)
        self.plan = dict(nodes=[dict(key="N1",id="t",kind="theorem",clauses=["result"],
                                    statement_file="A.lean",proof_file="A.lean")],
                         goals=[dict(key="G1",id="g",owner="N1",kind="clause",claim="unrelated",
                                     allowed_dependencies=[])],
                         steps=[],premises=[],proof_targets={"G1":"goal"},basis_sha256="basis",
                         completion=dict(statements=["N1"],node_proofs=["N1"],goal_names=[],goal_proofs=["G1"],
                                         steps=[],premise_uses=[],construction_objects=[],provisional=False,
                                         template="base"))
        self.captured = {"nodes":{"t":{"statement":"goal","proof":"result"}}}

    def packet(self):
        return existing_evidence.candidates(self.plan,self.catalog,self.index,self.captured)

    def test_mode_and_preflight(self):
        cfg = dict(execution="external",execution_profile="standard",author_mode="staged")
        task = SimpleNamespace(role="statements", options={"paper_batch":True})
        self.assertTrue(lean_requests.index_supported(cfg,task,None))
        self.assertTrue(preflight.submission_checks(task.role,task.options,cfg))
        self.assertFalse(lean_requests.index_supported({},task,None))
        task.role = "proofs"
        self.assertFalse(lean_requests.index_supported(cfg,task,None))
        self.assertTrue(lean_requests.index_supported(cfg,task,{"valid":True}))
        task.role = "proof_review"
        self.assertFalse(lean_requests.index_supported(cfg,task,{"valid":True}))
        self.assertFalse(preflight.submission_checks(task.role,task.options,cfg))

    def test_index_bound_to_frozen_project_and_receipt(self):
        result = {"synthetic":False,"data":dict(external=True,status="build_passed",project="project",
                  manifest=digest(tree_manifest(self.project)),index_sha256=digest(self.index),declarations=4)}
        write_json(self.root/"component-result.json",result)
        write_json(self.root/"declarations.json", self.index)
        files = tree_manifest(self.root)
        saved = {"result":result,"artifact":str(self.root),"manifest":dict(files=files,sha256=digest(files))}
        self.assertEqual(existing_evidence.current_index(saved,self.project),self.index)
        other = self.root/"different"
        other.mkdir()
        self.assertEqual(existing_evidence.current_index(saved,other),{})
        write_json(self.root/"declarations.json",{})
        with self.assertRaises(ContractError):
            existing_evidence.current_index(saved,self.project)
        self.file.write_text("def changed := 0\n")
        with self.assertRaises(ContractError):
            existing_evidence.current_index(saved,self.project)

    def test_exclude_self_descendant_and_ambiguous_names(self):
        packet = self.packet()
        self.assertFalse(packet["acceptance_inherited"])
        self.assertTrue(packet["explicit_selection_required"])
        self.assertEqual(packet["markers"],{"N1":self.captured["nodes"]["t"]})
        self.assertEqual(packet["suggestions"]["G1"],["witness"])
        self.catalog["witness"] *= 2
        self.plan["nodes"][0]["proof_file"]="Other.lean"
        self.assertFalse(self.packet()["markers"])
        self.assertNotIn("G1",self.packet()["suggestions"])
        self.index["goal"]["unsafe"]=True
        self.assertNotIn("goal",self.packet()["declarations"])

    def test_explicit_choice_is_atomic_and_preserves_checked_proposition(self):
        for filename,value in [("evidence-plan.json",self.plan),("existing-evidence.json",self.packet()),
                               ("lead-symbols.json",{}),("lean-index-template.json",
                                {**author_index.starter(),"base_sha256":"base"})]:
            write_json(self.root/filename,value)
        with patch.dict(sys.modules,{"mpv_bind":evidence_author}), patch.object(
                evidence_author,"__file__",str(self.root/"mpv_bind.py")):
            writer = finish_author.finish_class()()
        self.assertEqual(list(writer.existing("G1")["G1"]),["witness"])
        before = deepcopy(writer.index)
        for choices in [[],[(1,"witness"),(1,"witness")],[(1,"goal")],[(2,"witness")]]:
            with self.assertRaises(ValueError):
                writer.reuse_goals(choices)
            self.assertEqual(before,writer.index)
        with self.assertRaises(ValueError):
            writer.use_markers("N1","N1")
        writer.use_markers("N1")
        writer.reuse_goals([("G1","witness")])
        self.assertEqual(writer.index["goals"]["g"],{"statement":"goal","proof":"witness"})
        self.assertEqual(writer.index["nodes"],self.captured["nodes"])
        self.assertNotIn("verdict",writer.index)
        with self.assertRaises(ValueError):
            writer.reuse_goals([("G1","witness")])


class ExtractionRecovery(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root/"project"
        self.project.mkdir()
        (self.project/"T.lean").write_text("theorem ok : True := trivial\n")
        self.events, self.calls = [], []
        self.context = SimpleNamespace(work=self.root,config={"command_timeout_seconds":10},
                                       emit=lambda k,p:self.events.append((k,p)))
        self.cancelled = False
        self.args = ["extract","T","--compare","Goal","Proof","--inspect","Witness"]

    def run_checks(self, codes, *, change=False, build=0, cancel=False):
        def execute(argv,cwd,directory,*,timeout,cancelled,env):
            self.calls.append((list(argv),env))
            directory.mkdir()
            (directory/"stderr").write_text("diagnostic")
            code = codes[len(self.calls)-1]
            if code == 0:
                return 123
            if change:
                (self.project/"T.lean").write_text("def changed := True\n")
            self.cancelled = cancel
            folder = self.root/"extractor"/str(len(self.calls))
            folder.mkdir(parents=True)
            write_json(folder/"build.process.json",{"exit_code":build})
            write_json(folder/"extraction.process.json",{"exit_code":code})
            raise ProcessFailure("extract")
        with patch.object(lean,"execute",side_effect=execute):
            return lean.extract_checked(self.context,self.project,self.root,self.args,[],
                                        lambda:self.cancelled,{"safe":"yes"})

    def test_retry_once_same_scope_keeps_first_receipts_and_isolation(self):
        self.assertEqual(self.run_checks([137,0]),123)
        self.assertEqual([cmd for cmd,_ in self.calls],[self.args]*2)
        self.assertEqual(self.calls[1][1],{"safe":"yes","LEAN_NUM_THREADS":"1"})
        self.assertTrue((self.root/"interrupted-audit/stderr").exists())
        self.assertTrue((self.root/"extractor/1/extraction.process.json").exists())
        self.assertEqual([e[0] for e in self.events],["lean_extraction_retry"])

    def test_repeat_is_blocked_without_a_math_return(self):
        with self.assertRaises(DependencyUnavailable):
            self.run_checks([-9,137])
        self.assertEqual(len(self.calls),2)

    def test_prepared_final_build_must_match_its_receipt_and_not_be_stale(self):
        folder = self.root/"extractor/run"
        folder.mkdir(parents=True)
        failure = folder/"extraction.process.json"
        write_json(failure,{"exit_code":137})
        self.assertIsNone(lean.extraction_kill(self.root))
        prepared = self.root/"isolated-build"
        prepared.mkdir()
        build = {"exit_code":0,"interrupted":False,"timeout":False,"argv":["lake","build","+T"]}
        write_json(prepared/"receipt.json",build)
        write_json(prepared/"prepared.json",{"process":build})
        self.assertEqual(lean.extraction_kill(self.root),137)
        self.assertIsNone(lean.extraction_kill(self.root,{failure}))
        write_json(prepared/"prepared.json",{"process":dict(build,argv=["other"])})
        self.assertIsNone(lean.extraction_kill(self.root))

    def test_ordinary_compile_error_never_retries(self):
        with self.assertRaises(ProcessFailure):
            self.run_checks([1])
        self.assertEqual(len(self.calls),1)

    def test_no_retry_on_cancel(self):
        with self.assertRaises(Interrupted):
            self.run_checks([137],cancel=True)
        self.assertEqual(len(self.calls),1)

    def test_changed_source_is_blocked(self):
        with self.assertRaises(DependencyUnavailable):
            self.run_checks([137],change=True)
        self.assertEqual(len(self.calls),1)

    def test_failed_build_is_not_an_extraction_retry(self):
        with self.assertRaises(ProcessFailure):
            self.run_checks([137],build=1)
        self.assertEqual(len(self.calls),1)

    def test_failed_type_has_priority(self):
        error = {"expected":"proved","certificate":"c"}
        with patch.object(lean,"early_certificate_errors",return_value=[error]):
            with self.assertRaisesRegex(ContractError,"different proposition"):
                self.run_checks([137])
        self.assertEqual(len(self.calls),1)
