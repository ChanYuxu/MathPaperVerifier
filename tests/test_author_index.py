from contextlib import chdir
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fixture_support import inventory, project
from mathpaperverifier.components import author_index, early_author, proof_delta
from mathpaperverifier.components.working_layout import relocation_plan, working_layout_feedback
from mathpaperverifier.components.working_statements import record_primary_candidate, seed_continued_index
from mathpaperverifier.core.contracts import Context, ContractError, ProcessFailure, Result, Task, digest, load_json, write_json
from mathpaperverifier.core.files import file_binding, tree_manifest
from mathpaperverifier.core.policy import validate_project_candidate
from mathpaperverifier.core.store import Store


class AuthorIndex(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.paper = inventory()
        with chdir(self.work):
            self.base = project("statements")
            self.full = project("proofs")
        self.file = self.work / "project/PaperOrder/Section01.lean"
        self.index = {**author_index.starter(), "modules": self.full["modules"],
                      "nodes": {"D": "admissible", "T": {"statement": "paperStatement", "proof": "paperProof"}},
                      "goals": {"local:reflexivity": {"statement": "stepGoal", "proof": "stepCertificate"}},
                      "steps": [{"node": "T", "step": "s1", "owner": "paperProof", "explanation": "Reflexivity.",
                                 "fragment": "theorem paperProof", "through": "intro n; rfl"}]}
        self.context = Context(self.work, self.work, "attempt", {}, {"inventory": {"result": {"data": self.paper}}},
                               lambda: False, lambda *_: None)

    def test_finish_shortcuts_produce_the_same_candidate_and_keep_base_read_only(self):
        import subprocess,sys,json
        from mathpaperverifier.components.author_remaining import prepare
        write_json(self.work/"candidate-template.json",self.base)
        write_json(self.work/"lean-index-template.json",author_index.starter(self.base))
        self.context.inputs["inventory"]["manifest"]={"sha256":"version"}
        request={"instructions":"","lean_index":"lean-index-template.json"}
        prepare(self.context,Task("paper","worker",3,role="statements",
                options={"paper_batch":True,"target_nodes":["D","T"]}),request)
        self.assertEqual(request["author_bindings"]["before_selections"]["steps"],1)
        script="""from mpv_finish import Finish
b=Finish()
print(b.remaining())
b.node(2,'paperStatement',proof='paperProof')
b.goal('G1','stepGoal',proof='stepCertificate')
b.step(1,'paperProof','theorem paperProof','Reflexivity.',through='intro n; rfl')
assert not b.remaining()["steps"] and not b.remaining()["goal_proofs"]
b.save(preflight=False)
"""
        subprocess.run([sys.executable,"-c",script],cwd=self.work,check=True,capture_output=True)
        result=load_json(self.work/"candidate.json")
        self.assertEqual(result["base_sha256"],digest(self.base))
        out,_=author_index.expand(result,self.work,self.paper,template=self.base)
        self.assertEqual(out,self.full)
        self.assertEqual(self.base,load_json(self.work/"candidate-template.json"))
        self.assertNotIn("verdict",request["author_bindings"])
        from mathpaperverifier.components.native_brief import writer_focus
        view=writer_focus(self.work,request)
        self.assertIn("S1",next(row[-1] for row in view["rows"] if row[1]=="T"))
        cmd=[sys.executable,"mpv_finish.py","N2","G1","S1"]
        displayed=json.loads(subprocess.check_output(cmd,cwd=self.work))
        self.assertEqual([q["id"] for q in displayed],["T","local:reflexivity","s1"])

    def test_proof_helper_preserves_compiled_target_through_actual_handoff_expansion(self):
        import json, subprocess, sys
        from mathpaperverifier.components.author_remaining import prepare
        write_json(self.work/"candidate-template.json",self.base)
        write_json(self.work/"lean-index-template.json",author_index.starter(self.base))
        self.context.inputs["inventory"]["manifest"]={"sha256":"version"}
        self.context.inputs["interface_checks"]={"result":{"data":{"local_bindings":{
            "local:reflexivity":{"goal":"stepGoal","signature":"observed"}}}}}
        req={"instructions":"","lean_index":"lean-index-template.json"}
        prepare(self.context,Task("paper","worker",4,role="proofs",
                options={"paper_batch":True,"target_nodes":["D","T"]}),req)
        script="""from mpv_finish import Finish
b=Finish()
b.node(2,'paperStatement',proof='paperProof')
b.prove_goal('G1','stepCertificate')
b.step(1,'paperProof','theorem paperProof','Reflexivity.',through='intro n; rfl')
assert not b.remaining()["goal_proofs"]
b.save(preflight=False)
"""
        trial=subprocess.run([sys.executable,"-c",script],cwd=self.work,capture_output=True,text=True)
        self.assertEqual(trial.returncode,0,trial.stderr)
        basis={"interface_receipt_sha256":"interface_checks","base_sha256":digest(self.base),
               "carried_steps":[],"statement_files":{}}
        out,_=author_index.expand(load_json(self.work/"candidate.json"),self.work,self.paper,
                                  template=self.base,handoff=basis)
        self.assertEqual(out,self.full)
        result=subprocess.check_output([sys.executable,"mpv_finish.py","--open-premises","N2"],cwd=self.work)
        self.assertEqual(json.loads(result),[])
        self.assertEqual(self.base,load_json(self.work/"candidate-template.json"))

    def test_continued_preflight_traces_cross_section_gaps_without_acceptance(self):
        from mathpaperverifier.components.author_remaining import prepare, preview_continued
        src = self.context.inputs["inventory"]
        src["manifest"] = {"sha256":"v2"}
        job = Task("working_draft","worker",3,role="working_draft",options={"resume_unfinished":True})
        req = {"instructions":""}
        prepare(self.context, job, req)
        self.assertIn("--compiled-dependencies",req["lean_dependency_preflight"]["command"])
        packet = {"inventory_sha256":"v2","candidate":self.index}
        self.assertFalse(preview_continued(self.work,src,packet,False,lambda: True)["compiled"])
        with patch("mathpaperverifier.components.evidence_diagnostics.inspect",
                   return_value={"ok":False, "compiled":True, "errors":[{"path":["a","b"]}]}) as read:
            out = preview_continued(self.work,src,packet,True,lambda: True)
            self.assertFalse(out["ok"] or out["publication"] or out["acceptance_inherited"])
            self.assertTrue(out["advisory_only"] and out["compiled"])
            self.assertEqual(out["errors"][0]["path"], ["a","b"])
            self.assertEqual(len(read.call_args.args[2]["mappings"]),2)
            with self.assertRaisesRegex(ContractError, "another inventory"):
                preview_continued(self.work,src,{**packet,"inventory_sha256":"other"},True,lambda:True)
            with self.assertRaisesRegex(ContractError, "stopped"):
                preview_continued(self.work,src,packet,False,lambda:False)
            self.assertEqual(read.call_count,1)

    def test_finish_provisional_stays_on_the_working_snapshot(self):
        import subprocess,sys
        from mathpaperverifier.components.author_remaining import prepare
        self.context.inputs["inventory"]["manifest"]={"sha256":"v2"}
        request={"instructions":""}
        job=Task("working_draft","worker",3,role="working_draft",options={"resume_unfinished":True})
        prepare(self.context,job,request)
        cmd=[sys.executable,"-c","from mpv_finish import Finish; b=Finish(); b.node(1,'admissible'); b.save()"]
        subprocess.run(cmd,cwd=self.work,check=True)
        packet=load_json(self.work/"working-statements.json")
        self.assertEqual(packet["inventory_sha256"],"v2")
        self.assertEqual(packet["candidate"]["nodes"],{"D":{"statement":"admissible"}})
        self.assertFalse((self.work/"candidate.json").exists())
        packet["inventory_sha256"]="other-version"
        write_json(self.work/"continued-index.json",packet)
        self.assertNotEqual(subprocess.run(cmd,cwd=self.work,capture_output=True).returncode,0)

    def test_first_turn_aliases_only_relocate_identical_handoff_rows(self):
        from mathpaperverifier.components.native_brief import author_questions
        questions=[{"assignment":"q","items":{"A":"B"},"reason":"pending"}]
        candidate={"local_evidence":{"open_author_questions":questions}}
        request={"pending_author_sections":"pending-author-sections.json",
                 "source_drafts":{"primary_draft":{"source_candidate":candidate}}}
        write_json(self.work/"pending-author-sections.json",questions)
        brief=author_questions(self.work,request)
        local=brief["source_drafts"]["primary_draft"]["source_candidate"]["local_evidence"]["open_author_questions"][0]
        self.assertEqual(local["reason"],"pending")
        self.assertNotIn("items",local)
        self.assertEqual(questions[0]["items"],{"A":"B"})
        write_json(self.work/"pending-author-sections.json",[{"assignment":"q","items":{"A":"C"}}])
        self.assertEqual(author_questions(self.work,request),request)

    def test_index_yields_ordinary_complete_candidate(self):
        candidate, receipt = author_index.expand(self.index, self.work, self.paper)
        self.assertEqual(candidate, self.full)
        self.assertFalse(receipt["acceptance_inherited"])
        validate_project_candidate(candidate, Task("job", "test", 4, role="proofs"), self.context)
        no_route, _ = author_index.expand({**self.index, "steps": []}, self.work, self.paper)
        with self.assertRaisesRegex(ContractError, "inference coverage"):
            validate_project_candidate(no_route, Task("job", "test", 4, role="proofs"), self.context)
        legacy = author_index.continued_index(self.full)
        result, receipt = author_index.expand(legacy, self.work, self.paper)
        self.assertEqual(result, self.full)
        self.assertEqual((receipt["fragments_located"], receipt["explicit_ranges"]), (0, 1))

    def test_continuation_suggests_only_unchanged_rows_without_auto_submitting(self):
        self.context.inputs["inventory"]["manifest"] = {"sha256": "new"}
        self.context.inputs["primary_draft"] = {"attempt": "old"}
        def seed(proxy, context, prior, candidate):
            self.assertEqual(proxy.options["target_nodes"], ["D", "T"])
            candidate.update(self.full)
            return {"nodes": ["D", "T"], "source_attempt": prior["attempt"]}
        task = Task("working_draft", "worker", 3, role="working_draft")
        with patch("mathpaperverifier.components.working_statements.seed_working_mappings", side_effect=seed):
            result = seed_continued_index(task, self.context)
            packet = load_json(self.work / result["template"])
            self.assertEqual(packet["inventory_sha256"], "new")
            candidate, _ = author_index.expand(packet["candidate"], self.work, self.paper)
            self.assertEqual(candidate, self.full)
            self.assertFalse((self.work / "working-statements.json").exists())
            self.file.write_text("\n" + self.file.read_text())
            self.assertIsNone(seed_continued_index(task, self.context))

    def test_formal_preview_and_proof_handoff_share_the_same_expansion(self):
        from mathpaperverifier.components.preflight import preview_lean_candidate
        from shutil import copytree

        run = self.work / "run"
        attempt = "proofs"
        work = run / "work" / attempt
        copytree(self.work / "project", work / "project")
        task = Task("writer", "worker", 4, role="proofs")
        refs = {name: {"attempt": name, "manifest_sha256": name} for name in ("inventory", "interface_checks")}
        write_json(work / "controller-context.json", {"task": task.json(), "inputs": refs})
        write_json(run / "request.json", {})
        basis = {"interface_receipt_sha256": "interface_checks", "base_sha256": digest(self.base),
                 "carried_steps": [], "statement_files": {}}
        write_json(work / proof_delta.HANDOFF, basis)
        write_json(work / proof_delta.TEMPLATE, self.base)
        write_json(work / "lean-index-template.json", author_index.starter(self.base))
        write_json(work / "request.json", {"lean_index": "lean-index-template.json",
                   "proof_handoff": {"file": proof_delta.HANDOFF, "sha256": digest(basis)}})
        write_json(work / "candidate.json", {**self.index, "base_sha256": digest(self.base)})
        def record(name):
            data = self.paper if name == "inventory" else {"local_bindings": {}}
            return {"manifest": {"sha256": name}, "result": {"data": data}}
        with patch("mathpaperverifier.core.store.Store") as store:
            store.return_value.attempt_current.return_value = True
            store.return_value.committed_attempt.side_effect = record
            preview = preview_lean_candidate(run, attempt, "candidate.json")
            self.assertTrue(preview["ok"])
            self.assertFalse(preview["publication"])
            write_json(work / proof_delta.HANDOFF, {**basis, "interface_receipt_sha256": "old"})
            with self.assertRaisesRegex(ContractError, "handoff changed"):
                preview_lean_candidate(run, attempt, "candidate.json")

    def test_draft_positions_move_only_inside_the_same_named_declaration(self):
        from mathpaperverifier.components.statement_anchors import capture
        base,_ = author_index.expand(self.index,self.work,self.paper)
        anchors = capture(self.work,base)
        original = self.file.read_text()
        approved = digest(base)
        compact = author_index.starter(base)
        def apply():
            return author_index.expand(compact,self.work,self.paper,template=base,draft_anchors=anchors)
        self.file.write_text("-- leading lines\n\n"+original)
        changed,report = apply()
        self.assertCountEqual(report["relocated_draft_statements"],["T","D"])
        self.assertEqual(len(report["relocated_draft_steps"]),1)
        self.assertEqual(changed["proof_steps"][0]["start_line"],7)
        self.assertEqual(digest(base),approved)
        self.assertFalse(report["acceptance_inherited"])
        self.file.write_text(original.replace("intro n; rfl","intro n; exact rfl"))
        with self.assertRaisesRegex(ContractError,"T / s1"):
            apply()
        compact["steps"]=[{**self.index["steps"][0],"through":"intro n; exact rfl"}]
        self.assertFalse(apply()[1]["relocated_draft_steps"])
        with self.assertRaisesRegex(ContractError,"Stale"):
            author_index.expand(compact,self.work,self.paper,template=base,
                                draft_anchors={**anchors,"base_sha256":"different"})

    def test_declined_fragment_is_never_reinstated_and_reselected_range_is_not_mutated(self):
        from mathpaperverifier.components.statement_anchors import capture
        base,_ = author_index.expand(self.index,self.work,self.paper)
        initial = base.pop("proof_steps")
        base["proof_steps"] = []
        write_json(self.work/"reopened-locals.json",{"rows":[{"steps":initial}]})
        anchors = capture(self.work,base)
        compact = author_index.starter(base)
        self.file.write_text("\n"+self.file.read_text())
        def apply():
            return author_index.expand(compact,self.work,self.paper,template=base,draft_anchors=anchors)
        self.assertFalse(apply()[0]["proof_steps"])
        compact["steps"]=initial
        first=apply()
        self.assertEqual(first[0]["proof_steps"][0]["start_line"],6)
        self.assertEqual(initial[0]["start_line"],5)
        self.assertEqual(first,apply())

    def test_local_reselection_never_expands_the_scope_of_a_premise(self):
        from mathpaperverifier.components import draft_rebase, author_remaining, evidence_author
        self.paper["nodes"][1]["proof_steps"][0]["premises"] = ["h", "earlier"]
        self.paper["premises"] = [{"id":"h","kind":"hypothesis"},
                                  {"id":"earlier","kind":"earlier_result","claim":"Old claim"}]
        goal = "local:reflexivity"
        use = {"goals":[goal],"premise":"earlier","proposition":"stepGoal","proof":"stepCertificate"}
        draft, _ = author_index.expand({**self.index,"premises":[use]}, self.work,self.paper)
        revised = deepcopy(self.paper)
        revised["nodes"][1]["clauses"][0]["claim"] = "A new statement."
        impacted = {"statement":[{"node":"T","trigger":"T"}],"proof":[]}
        def offer():
            draft_rebase.offer(self.work,self.paper,revised,impacted,draft,self.work/"project",lambda _:True,{"T"})
        offer()
        plan = {"nodes":[{"key":"N1","id":"T"}],"goals":[{"key":"G2","id":goal,"owner":"N1"}],
                "premises":[{"key":"P1","id":"h"},{"key":"P2","id":"earlier"}],"steps":[],
                "completion":{"goal_names":["G2"],"steps":[],"premise_uses":[["P2","G2"]]}}
        plan["basis_sha256"] = digest(plan)
        write_json(self.work/"evidence-plan.json",plan)
        write_json(self.work/"lead-symbols.json",{})
        self.assertEqual(set(author_remaining.local_menu(self.work,revised,plan)),{"G2","P2/G2"})
        with patch.object(evidence_author, "__file__",str(self.work/"mpv_bind.py")):
            writer=evidence_author.Bind()
        with self.assertRaises(ValueError):
            writer.reconsider("P2/G2")
        writer.reconsider("G2")
        self.assertFalse(writer.index["premises"])
        with self.assertRaises(ValueError):
            writer.reconsider("P2/G2","P1/G2")
        self.assertFalse(writer.index["premises"])
        writer.reconsider("P2/G2")
        self.assertEqual(writer.index["premises"],[use])
        with self.assertRaises(ValueError):
            writer.reconsider("P2/G2")
        plan["completion"]["premise_uses"]=[]
        self.assertNotIn("P2/G2",author_remaining.local_menu(self.work,revised,plan))
        revised["premises"][1]["claim"]="A different claim."
        options=[]
        draft_rebase.suggestions(self.paper,revised,{"T":{}},draft,self.work/"project",lambda _:True,fragments=options)
        self.assertFalse(options)

    def test_partial_index_keeps_goals_open_and_never_fabricates_evidence(self):
        self.paper["nodes"][1]["proof_steps"][0]["premises"] = ["h", "earlier"]
        self.paper["premises"] = [{"id": "h", "kind": "hypothesis"}, {"id": "earlier", "kind": "earlier_result"}]
        minimal = {**author_index.starter(), "nodes": {"T": "paperStatement"}}
        candidate, _ = author_index.expand(minimal, self.work, self.paper)
        self.assertEqual([r["status"] for r in candidate["mappings"]], ["pending"])
        self.assertEqual(candidate["local_checks"], [])
        self.assertEqual(candidate["proof_steps"], [])
        uses = candidate["local_contexts"][0]["premises"]
        self.assertEqual([r["mode"] for r in uses], ["original_hypothesis", "open"])
        self.assertFalse(any(r["certificate"] for r in uses))
        binding = {"goals": "all_assigned_uses", "premise": "earlier", "proposition": "stepGoal", "proof": "stepCertificate"}
        candidate, receipt = author_index.expand({**minimal, "premises": [binding]}, self.work, self.paper)
        self.assertEqual(receipt["premise_uses_bound"], 1)
        self.assertEqual(candidate["local_contexts"][0]["premises"][1]["certificate"]["proof"], "stepCertificate")
        with self.assertRaisesRegex(ContractError, "original hypothesis"):
            author_index.expand({**minimal, "premises": [{**binding, "premise": "h"}]}, self.work, self.paper)

    def test_compiled_basis_relocation_and_stale_or_partial_rejection(self):
        idx = {**self.index, "base_sha256": digest(self.base)}
        basis = {"base_sha256": digest(self.base), "carried_steps": [], "statement_files": {}}
        result, receipt = author_index.expand(idx, self.work, self.paper, template=self.base, handoff=basis)
        self.assertEqual(result, self.full)
        self.assertEqual(receipt["updated_records"], 5)
        with self.assertRaises(ContractError):
            author_index.expand(idx, self.work, self.paper, template=self.full, handoff=basis)
        with self.assertRaisesRegex(ContractError, "Unassigned"):
            author_index.expand(idx, self.work, self.paper, ["T"], template=self.base, handoff=basis)
        basis["base_sha256"] = digest(self.full)
        with self.assertRaisesRegex(ContractError, "explicit proof-step update"):
            author_index.expand(author_index.starter(self.full), self.work, self.paper, template=self.full, handoff=basis)
        step, = self.full["proof_steps"]
        basis["carried_steps"].append({**step, "lines": self.file.read_text().splitlines()[step["start_line"]-1:step["end_line"]]})
        self.file.write_text("\n" + self.file.read_text())
        basis["statement_files"] = {step["file"]: "old"}
        result, receipt = author_index.expand(author_index.starter(self.full), self.work, self.paper,
                                              template=self.full, handoff=basis)
        self.assertEqual(receipt["relocated_proof_steps"], 1)
        self.assertEqual(result["proof_steps"][0]["start_line"], step["start_line"] + 1)

    def test_repeated_lean_code_requires_an_explicit_unique_current_occurrence(self):
        decl = {"code":"theorem t := by\n  exact p\n  exact p\n  rw [h,h]\n  -- exact p\n",
                "file":"Paper.lean", "start_line": 18}
        step = {"node":"T","step":"case","owner":"t","fragment":"exact p","explanation":"Second branch."}
        def read(**options):
            return author_index._step({"t":[decl]}, {**step,**options})
        with self.assertRaisesRegex(author_index.FragmentLocationError, "Matching lines"):
            read()
        self.assertEqual(read(at_line=20)["start_line"], 20)
        with self.assertRaises(author_index.FragmentLocationError):
            read(at_line=18)
        with self.assertRaises(author_index.FragmentLocationError):
            read(at_line=21,fragment="h")
        with self.assertRaisesRegex(ContractError,"comment"):
            read(at_line=22)

    def test_ambiguous_or_unassigned_evidence_fails_closed(self):
        for override in ({"goals": {"unknown": "stepGoal"}}, {"nodes": {"D": {"proved": "admissible"}}},
                         {"steps": self.index["steps"] * 2}, {"nodes": {"T": "missing"}}):
            with self.subTest(fields=override.keys()), self.assertRaises(ContractError):
                author_index.expand({**self.index, **override}, self.work, self.paper)
        self.file.write_text(self.file.read_text().replace("intro n; rfl", "intro n; rfl -- comment rfl"))
        for fragment in ["rfl", "comment", "missing"]:
            bad = deepcopy(self.index)
            bad["steps"][0].pop("through")
            bad["steps"][0]["fragment"] = fragment
            with self.subTest(fragment=fragment), self.assertRaises(ContractError):
                author_index.expand(bad, self.work, self.paper)
        self.file.with_name("Additional.lean").write_text("def admissible := 0")
        with self.assertRaisesRegex(ContractError, "ambiguous declaration"):
            author_index.expand(self.index, self.work, self.paper)

    def test_draft_submission_is_bound_to_inventory_and_live_receipt(self):
        root = self.work / "history"
        store = Store(root)
        task = Task("inventory", "worker", 2)
        store.initialize([task])
        attempt = store.claim(task, {})
        artifact = root / "inventory"
        write_json(artifact / "controller-context.json", {"task": task.json(), "inputs": {"intake": {"manifest_sha256": "edition"}}})
        files = tree_manifest(artifact)
        checksum = digest(files)
        store.commit(task, attempt, Result(self.paper), artifact.name, {"files": files, "sha256": checksum})
        self.context.run = root
        self.context.inputs["intake"] = {"manifest": {"sha256": "edition"}}
        props = early_author.write_source_obligations(store.committed_attempt(attempt), {"attempt": "checks"}, self.work)
        packet = load_json(Path(props["file"]))
        self.assertEqual(packet["working_template"]["inventory_sha256"], checksum)
        self.assertEqual(packet["checklist"]["nodes"][1]["inference_sources"][0]["step"], "s1")
        write_json(self.work / "working-statements.json", {**packet["working_template"], "candidate": self.index})
        live = working_layout_feedback(self.work, self.paper, {"1": "PaperOrder/Section01.lean"},
                                       packet["inventory"], "provisional")
        self.assertEqual(live["index"]["goals_bound"], 1)
        record = record_primary_candidate(self.context, retained_sources={"PaperOrder/Section01.lean": file_binding(self.file)["sha256"]})
        self.assertTrue(record["complete"])
        self.assertEqual(load_json(self.work / record["candidate"]), self.full)
        self.context.inputs["intake"]["manifest"]["sha256"] = "different"
        with self.assertRaisesRegex(ContractError, "manuscript"):
            record_primary_candidate(self.context)

    def test_layout_detects_import_cycle_without_source_edits(self):
        self.file.write_text("import PaperOrder.Section02\n" + self.file.read_text())
        self.file.with_name("Section02.lean").write_text("def aux := 1\n")
        before = tree_manifest(self.work / "project")
        report = relocation_plan(self.work / "project", self.full["mappings"], self.paper, {"1": "PaperOrder/Section02.lean"})
        group, = report["groups"]
        self.assertTrue(group["import_would_cycle"])
        self.assertIsNone(group["possible_import"])
        self.assertEqual({x["part"] for x in group["items"]}, {"statement", "proof"})
        self.assertEqual(tree_manifest(self.work / "project"), before)

    def test_formal_checkpoint_batches_lake_and_isolates_stale_module(self):
        store = Store(self.work)
        task = Task("proof-session", "author", 4, role="proofs")
        store.initialize([task])
        store.control("running")
        attempt = store.claim(task, {})
        self.context.attempt = attempt
        self.context.inputs["intake"] = {"manifest": {"sha256": "edition"}}
        project_root = self.work / "project"
        products = project_root / ".lake/build/lib/lean"
        products.mkdir(parents=True)
        for module in "ABC":
            (project_root / (module + ".lean")).write_text("def name" + module + " := 1\n")
            (products / (module + ".olean")).write_bytes(b"mock")
        def fake_lake(argv, *args, **kwargs):
            if "+C" in argv:
                raise ProcessFailure("stale")
            return {"ended": 1.5}
        with patch("mathpaperverifier.components.lean.tools_for", return_value=("lean", "lake")), \
             patch("mathpaperverifier.components.early_author.execute", side_effect=fake_lake) as lake:
            seen = {}
            early_author.observe_lake_sources(self.context, seen, lambda: False, job=task.id)
            self.assertEqual(lake.call_args_list[0].args[0][-3:], ["+A", "+B", "+C"])
            count = lake.call_count
            early_author.observe_lake_sources(self.context, seen, lambda: False, job=task.id)
            self.assertEqual(lake.call_count, count)
        visible = early_author.available_source_checkpoints(self.work, "edition", store)
        self.assertEqual(set(visible), {"A", "B"})
        self.assertEqual(visible["A"]["job"], task.id)
        self.assertEqual(early_author.available_source_checkpoints(self.work, "edition", store, exclude_attempt=attempt), {})
        self.assertEqual(early_author.available_source_checkpoints(self.work, "other", store), {})
