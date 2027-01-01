"""Synthetic evidence exercises transport, never mathematical acceptance."""
from contextlib import chdir
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fixture_support import inventory, project
from mathpaperverifier.components import author_index, continuous, preflight
from mathpaperverifier.components.author_remaining import prepare
from mathpaperverifier.components.author_scope import stable_goal_selections
from mathpaperverifier.components.native_brief import writer_focus
from mathpaperverifier.core import author_transfer as transfer
from mathpaperverifier.core.author_reuse import prepared_paper_proofs, statement_history_covered
from mathpaperverifier.core.batches import paper_layout
from mathpaperverifier.core.contracts import Context, Task, digest, load_json, write_json
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.core.store import Store


def manifest(folder):
    files = tree_manifest(folder)
    return {"files":files,"sha256":digest(files)}


def history():
    peer = {"task":"peer","manifest_sha256":"peer-sha","artifact":"archive/peer"}
    return [{"target":"writer","event":2,"reason":"Synthetic statement objection.",
             "review":{**peer, "peer_reviews":[peer],"mathematical_rework_nodes":["T"],
                       "mathematical_rework_nodes_by_category":{"statement":["T"]}}}]


class Transfer(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root/"submission"
        self.work.mkdir()
        self.output = self.root/"formal"
        self.output.mkdir()
        self.paper = inventory()
        with chdir(self.work):
            self.value = project("proofs")
        self.inputs = {"intake":{"manifest":{"sha256":"edition"}},
                       "inventory":{"manifest":{"sha256":"version"},"result":{"data":self.paper}},
                       "node_plan":{"result":{"data":{"module_layout":paper_layout(self.paper)}}}}
        self.context = Context(self.root,self.output,"demo",{"author_mode":"continuous",
                     "execution_profile":"prompt-paced"},self.inputs,lambda:False,lambda *_:None)
        self.writer = Task("writer","agent",3,role="statements",options={"paper_batch":True,"target_nodes":["D","T"]})

    def test_single_unchanged_target_on_edited_sibling(self):
        owner = self.paper["nodes"][1]
        owner["proof_steps"].append({**owner["proof_steps"][0],"id":"s2"})
        owner["required_checks"].append({**owner["required_checks"][0],"id":"sibling","step":"s2"})
        current = deepcopy(self.paper)
        current["nodes"][1]["proof_steps"][1]["claim"] = "Changed inference"
        self.assertEqual(stable_goal_selections(self.paper,current,{"T"}),{"local:reflexivity"})
        current["nodes"][1]["proof_steps"][0]["premises"] = ["new"]
        self.assertFalse(stable_goal_selections(self.paper,current,{"T"}))
        current = deepcopy(self.paper)
        current["nodes"][1]["scope_role"]="context"
        self.assertFalse(stable_goal_selections(self.paper,current,{"T"}))
        current = deepcopy(self.paper)
        current["citation_uses"].append({"id":"extra","node":"T","role":"proof","step":"s1",
             "context":[],"premises":[],"source":owner["source"],"result":"consequence"})
        self.assertEqual(stable_goal_selections(self.paper,current,{"T"}),{"sibling"})

    def rebase(self, *, held=False, duplicate=False):
        old = deepcopy(self.paper)
        if duplicate:
            (self.work/"project/Other.lean").write_text("def stepGoal := True\n")
        write_json(self.work/"working-statements-checked.json", self.value)
        info = {"intake_sha256":"edition","available":True,"continuous":True,"source_only":True,
            "native_response_complete":True,"acceptance_inherited":False,"explicit_mapping":True,
            "project_sha256":manifest(self.work/"project")["sha256"],
            "working_statements":{"candidate":"working-statements-checked.json","complete":True,
                       "inventory":digest(old),"source_attempt":"old","source_manifest":"initial"}}
        if held:
            info["local_evidence"]={"requires_author_confirmation":["branch"]}
        self.inputs["primary_draft"] = {"artifact":str(self.work),"attempt":"draft","manifest":manifest(self.work),
                                        "result":{"session_id":"synthetic-author","data":info}}
        self.paper["nodes"][1]["proof_source"]["excerpt"]="Different proof, unchanged step"
        prior = {"manifest":{"sha256":"initial"},"result":{"data":old}}
        with patch.object(Store,"committed_attempt",return_value=prior):
            return continuous.adopt_source(self.writer,self.context)

    def test_complete_rebase_drops_proof_not_statement_and_retains_producer(self):
        result = self.rebase()
        self.assertIsNotNone(result)
        self.assertEqual(result.data["local_goals"],self.value["local_goals"])
        for key in ("proof_steps","local_checks"):
            self.assertEqual(result.data[key],[])
        self.assertEqual(result.data["mappings"][1]["status"],"pending")
        self.assertIsNone(result.data["mappings"][1]["proof"])
        self.assertIn("synthetic-author",result.origin["producer_sessions"])
        self.assertFalse(load_json(self.output/"author-capture.json")["acceptance_inherited"])

    def test_no_rebase_on_hold_or_ambiguous_name(self):
        self.assertIsNone(self.rebase(held=True))
        self.paper = inventory()
        self.inputs["inventory"]["result"]["data"]=self.paper
        self.assertIsNone(self.rebase(duplicate=True))
        self.assertFalse((self.output/"project").exists())

    def test_line_only_delta_not_acceptance(self):
        current=deepcopy(self.value)
        current["mappings"][1]["start_line"]+=1
        current["proof_steps"][0]["explanation"]="Other interpretation."
        changed=transfer.delta(self.value,current)
        self.assertEqual(changed["mappings"]["coordinates_only"],[("T",)])
        self.assertFalse(changed["proof_steps"]["coordinates_only"])
        current["proof_steps"]*=2
        self.assertTrue(transfer.delta(self.value,current)["proof_steps"]["ambiguous"])

    def test_globally_visible_gaps_even_with_all_mapping_names(self):
        self.value["local_checks"]=[]
        self.value["proof_steps"]=[]
        self.value["mappings"][1]["construction"]="paperStatement"
        self.assertEqual(len(preflight.conflicting_witnesses(self.value["mappings"])),1)
        gaps=transfer.delivery_gaps(self.paper,self.value)
        self.assertEqual(gaps["proof"]["T"],[["step","s1"],["certificate","local:reflexivity"]])
        self.assertFalse(gaps["approval"])

    def test_universe_advice_does_not_judge(self):
        f = self.work/"project/PaperOrder/Section01.lean"
        f.write_text("def small {B : Type} : Prop := True\n"
                     "def anySize (B : Type u) : Prop := True -- (R : Type)\n"
                     "def alsoAny (B : Type*) : Prop := True\n")
        out=preflight.universe_advice(self.work/"project",
             {"local_goals":[{"goal":n,"id":n} for n in ("small","anySize","alsoAny")]})
        self.assertEqual([r["declaration"] for r in out["fixed_type_binders"]],["small"])
        self.assertTrue(out["advisory_only"])

    def test_writer_tool_answers_an_objection_even_when_all_names_present(self):
        write_json(self.work/"candidate-template.json",self.value)
        write_json(self.work/"lean-index-template.json",author_index.starter(self.value))
        self.context.work=self.work
        self.context.config.update(rework=history())
        req={"instructions":"","lean_index":"lean-index-template.json"}
        prepare(self.context,self.writer,req)
        self.assertIn("R1",next(row[-1] for row in writer_focus(self.work,req)["rows"] if row[1]=="T"))
        script="""from mpv_finish import Finish
b=Finish()
assert b.returned("N2")["previous"]["proof_steps"][0]["step"]=="s1"
assert b.returned()["questions"][0]["key"]=="R1"
try:
    b.save(preflight=False,proof_answers={"R1":" "})
except ValueError:
    pass
else:
    raise AssertionError("blank response")
b.save(preflight=False,proof_answers={"R1":"Synthetic response for the T step."})
"""
        subprocess.run([sys.executable,"-c",script],cwd=self.work,check=True)
        index=load_json(self.work/"candidate.json")
        value,_=author_index.expand(index,self.work,self.paper,template=self.value)
        self.assertEqual(value,self.value)
        self.assertIsNotNone(transfer.receipt(history(),"writer",index,value,self.work/"project"))
        self.assertIsNone(transfer.receipt(history()*2,"writer",index,value,self.work/"project"))

    def joint(self):
        jobs = [self.writer, Task("peer","agent",4,("proof","proof_check"),"proof_review",
                    {"input_aliases":{"proofs":"proof"},"target_nodes":["T"]})]
        Store(self.root).initialize(jobs)
        task = Task("proof","agent",4,role="proofs",options={"paper_batch":True,"target_nodes":["D","T"],
                    "local_statement_reviews":["direct","roundtrip"],"rolling_author":True,"base_job":"statements",
                    "input_aliases":{"statements":"writer","interface_checks":"check"}})
        self.context.config["rework"]=history()
        write_json(self.work/"controller-context.json",{"task":self.writer.json(),"context":{"rework":history()}})
        index = {**author_index.starter(self.value),"return_response":{"answers":{"R1":"Synthetic response."},
                                                                     "history_sha256":digest(history())}}
        write_json(self.work/"candidate.json",index)
        receipt=transfer.receipt(history(),"demo",index,self.value,self.work/"project")
        write_json(self.work/transfer.RECEIPT,receipt)
        self.inputs["statements"]={"attempt":"latest","result":{"data":self.value,"outcome":"complete",
                "session_id":"demo","synthetic":False,"origin":None},"manifest":manifest(self.work),"artifact":str(self.work)}
        self.inputs["interface_checks"]={"result":{"data":{"ok":True,"mappings":[{**m,"proof_file":m["file"]}
                                                       for m in self.value["mappings"]]}}}
        for key in task.options["local_statement_reviews"]:
            self.inputs[key]={"result":{"data":{"verdict":"passed"}}}
        return task

    def test_joint_return_resubmits_only_candidate_and_needs_current_passes(self):
        task=self.joint()
        self.assertTrue(statement_history_covered(task,self.context))
        self.inputs["direct"]["result"]["data"]["verdict"]="blocked"
        self.assertIsNone(prepared_paper_proofs(task,self.context))
        self.inputs["direct"]["result"]["data"]["verdict"]="passed"
        result=prepared_paper_proofs(task,self.context)
        self.assertTrue(result.origin["same_run_prepared_proofs"])
        self.assertEqual(self.value,result.data)
        self.assertNotIn("verdict",result.data)

    def test_edited_evidence_reopens_the_author_turn(self):
        task=self.joint()
        self.context.config["rework"][0]["reason"]="New question"
        self.assertFalse(statement_history_covered(task,self.context))
        self.context.config["rework"]=history()
        self.inputs["statements"]["result"]["synthetic"]=True
        self.assertFalse(statement_history_covered(task,self.context))
        self.inputs["statements"]["result"]["synthetic"]=False
        task.options["target_nodes"]=["D"]
        self.assertFalse(statement_history_covered(task,self.context))
        task.options["target_nodes"]=["D","T"]
        path=self.work/"project/Main.lean"
        path.write_text(path.read_text()+"-- later edit\n")
        self.assertIsNone(prepared_paper_proofs(task,self.context))

    def test_missing_or_changed_response_cannot_skip_writer(self):
        task=self.joint()
        write_json(self.work/"candidate.json",{})
        self.assertFalse(statement_history_covered(task,self.context))

    def test_paper_reentry_needs_the_same_scope_and_graph(self):
        task=self.joint()
        task.options["input_aliases"]["statements"]="writer"
        now={"task":self.writer.json(),"inputs":{k:{"attempt":k} for k in ("node_plan","intake","inventory")},
             "context":{"rework":history()}}
        old={"task":task.json(),"context":{},"inputs":deepcopy(now["inputs"])}
        plan={"previous_job":"proof"}
        self.assertTrue(transfer.same_paper_return(old,now,plan,self.value))
        old["inputs"]["inventory"]["attempt"]="stale"
        self.assertFalse(transfer.same_paper_return(old,now,plan,self.value))
        old["inputs"]=now["inputs"]
        task.options["target_nodes"]=["D"]
        old["task"]=task.json()
        self.assertFalse(transfer.same_paper_return(old,now,plan,self.value))

    def test_return_restores_only_the_checked_parent_or_exact_proof_tree(self):
        from mathpaperverifier.core.author_reuse import continuation_candidate
        task=self.joint()
        old_input={k:{"attempt":k,"manifest_sha256":k} for k in ("inventory","intake","node_plan","primary_draft")}
        prior={"task":task.json(),"inputs":{**old_input,"statements":{"attempt":"parent","manifest_sha256":"parent"}},
               "context":{"rework":[]}}
        write_json(self.work/"controller-context.json",prior)
        saved=self.inputs["statements"]
        saved.update(manifest=manifest(self.work))
        self.context.config["author_continuation"]={"previous_job":"proof","author_key":"paper",
                            "previous_attempt":"latest","session_id":"demo"}
        target={"task":self.writer.json(),"inputs":old_input,"context":{"rework":history()},
                "branch_base":{"path":"test-parent","manifest":manifest(self.work/"project")}}
        path=self.output/"controller-context.json"
        def restore():
            write_json(path,target)
            return continuation_candidate(self.writer,self.context)
        with patch.object(Store,"committed_attempt",side_effect=lambda aid:saved if aid=="latest" else None):
            self.assertTrue(restore()["proof_return"])
            target["branch_base"]["manifest"]["files"]["Main.lean"]["bytes"]+=1
            self.assertIsNone(restore())
            target.pop("branch_base")
            target["inputs"]["inventory"]["manifest_sha256"]="changed"
            self.assertIsNone(restore())

    def test_ambiguous_or_other_proof_reviews_require_fresh_assignment(self):
        task=self.joint()
        saved=self.inputs["statements"]
        specs={"peer":{"stage":4,"dependencies":["proof"],"role":"proof_review",
                       "options":{"input_aliases":{"proofs":"proof"},"target_nodes":["T"]}}}
        self.assertTrue(transfer.joint_return(task,saved,history(),specs))
        for key, value in (("role","final_review"),("stage",5),("dependencies",[])):
            alternate=deepcopy(specs)
            alternate["peer"][key]=value
            self.assertFalse(transfer.joint_return(task,saved,history(),alternate))
        for changed in ({}, {"proof":["T"]}, {"statement":["D"]}, {"statement":["T"],"proof":["T"]}):
            modified=history()
            modified[0]["review"]["mathematical_rework_nodes_by_category"]=changed
            self.assertFalse(transfer.joint_return(task,saved,modified,specs))
        self.assertTrue(transfer.joint_return(task,saved,history(),specs))
        saved["result"]["data"]["proof_steps"][0]["explanation"]="Different response"
        self.assertFalse(transfer.joint_return(task,saved,history(),specs))

    def test_no_approval_when_feedback_is_unscoped(self):
        focus=transfer.revision_focus({"basis_sha256":"basis","nodes":[],"steps":[],"goals":[]},
                      [{"event":7,"review":{}},{"event":8,"review":{"task":"audit"}}])
        self.assertEqual(focus["unscoped"],["R1","R2"])
        self.assertEqual(focus["nodes"],{})
        self.assertIs(focus["approval"],False)

    def test_direct_local_objection_and_self_return_need_sealed_resubmission(self):
        task=self.joint()
        base=history()
        ctl=base[0]["review"]
        ctl["mathematical_rework_nodes_by_category"]={"proof":["T"]}
        direct={"stage":3,"role":"statement_review","options":{"target_nodes":["T"]}}
        prev=Task("previous-proof","agent",4,role="proofs",options=task.options)
        ids={k:{"attempt":k,"manifest_sha256":"digest-"+k}for k in ("intake","inventory","node_plan")}
        archived=self.root/"first-proof"
        archived.mkdir()
        submission={"outcome":"needs_revision","rework_category":"statement","session_id":"demo",
                    "retry_self":False,"synthetic":False,"data":deepcopy(self.value)}
        write_json(archived/"component-result.json",submission)
        write_json(archived/"controller-context.json",{"task":prev.json(),"inputs":ids,"context":{"rework":base}})
        proof={"result":submission,"manifest":manifest(archived),"artifact":str(archived)}
        notice={"task":prev.id,"manifest_sha256":proof["manifest"]["sha256"],"artifact":str(archived),
                "peer_reviews":[],"mathematical_rework_nodes":[]}
        changes=base+[{"target":"writer","event":4,"review":notice}]
        saved=self.inputs["statements"]
        saved["result"]["continuation"]={"previous_attempt":"prior","previous_job":prev.id}
        specs={"peer":direct,prev.id:load_json(archived/"controller-context.json")["task"]}
        store=Store(self.root)
        def resubmit(records,bindings):
            index={**author_index.starter(self.value),"return_response":{"answers":dict.fromkeys(
                [c["key"] for c in transfer.requests(records)],"Corrected argument and locations."),
                "history_sha256":digest(records)}}
            write_json(self.work/"controller-context.json",{"task":self.writer.json(),"inputs":bindings,
                                                            "context":{"rework":records}})
            write_json(self.work/"candidate.json",index)
            write_json(self.work/transfer.RECEIPT,transfer.receipt(records,"demo",index,self.value,self.work/"project"))
            saved["manifest"]=manifest(self.work)
        def carry(events=changes):
            return transfer.joint_return(task,saved,events,specs,store=store)
        with patch.object(store,"revision_submission",return_value=proof):
            resubmit(base,ids)
            self.assertTrue(carry(base))
            self.assertFalse(carry())
            resubmit(changes,ids)
            self.assertTrue(carry())
            with patch.dict(saved["result"],session_id="other"):
                self.assertFalse(carry())
            with patch.dict(saved["result"]["continuation"],previous_job="other"):
                self.assertFalse(carry())
            with patch.dict(specs[prev.id],role="proof_review"):
                self.assertFalse(carry())
            with patch.dict(direct["options"],target_nodes=["D"]):
                self.assertFalse(carry())
            with patch.dict(proof["manifest"],sha256="stale"):
                self.assertFalse(carry())
            resubmit(changes,{**ids,"inventory":{"attempt":"other"}})
            self.assertFalse(carry())
            resubmit(changes,ids)
            self.assertTrue(carry())
            write_json(archived/"component-result.json",{**submission,"outcome":"complete"})
            self.assertFalse(carry())
