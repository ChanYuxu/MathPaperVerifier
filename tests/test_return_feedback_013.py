"""Same-draft author feedback preserves history and uses the existing proof delta."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from mathpaperverifier.components import author_returns as ar, proof_delta as pd
from mathpaperverifier.components.review_reading import index_previous_work
from mathpaperverifier.core.author_reuse import previous_feedback
from mathpaperverifier.core.contracts import Task, digest, load_json, write_json
from mathpaperverifier.core.files import tree_manifest


class ProofStepReturns(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.project = self.work / "project"
        self.project.mkdir()
        self.path = self.project / "Example.lean"
        self.text = "theorem old : True := trivial\ntheorem good : True := trivial\ntheorem goal : True := good\n"
        self.path.write_text(self.text)
        self.step = dict(node="T",step="s",file="Example.lean",start_line=1,end_line=1,
                         declarations=["old"],explanation="old context")
        self.source = dict(file="paper.tex",start_line=9,end_line=10,excerpt="In the ambient ring.")
        self.inventory = {"nodes":[{"id":"T","proof_steps":[{"id":"s","claim":"ambient equality","source":self.source}]}]}
        self.template = {"project":"project","modules":["Example"],"local_checks":[],"local_goals":[],
                         "local_contexts":[],"repairs":[],"proof_steps":[self.step],
                         "mappings":[{"node":"T","proof":"goal","file":"Example.lean","status":"proved"}]}
        audit = {"ok":True,"project":"project","source_manifest":tree_manifest(self.project),
                 "proof_step_bindings":[{**self.step,"mapping":self.step,"owner":"old",
                                         "source_sha256":digest(self.text.splitlines()[0])}],
                 "checked_certificates":[],"open_contexts":[]}
        self.checked = {"result":{"data":audit},"artifact":str(self.work),"manifest":{"sha256":"interface"}}
        self.resumed = {"unaccepted_candidate":False,"candidate":deepcopy(self.template),"previous_feedback":1,"attempt":"draft"}
        self.task = Task("author","codex",4,role="proofs",options={"target_nodes":["T"]})
        self.issue = {"id":"one","kind":"proof","node":"T","step":"s","scope":"proof_step",
                      "claim":"Compare good and old. Do not use absent.","source":self.source}
        self.rows = {"goal":{"dependencies":["good"]},"good":{"source_file":"Example.lean","is_proof":True,
                     "source_range":[2,0,2,len(self.text.splitlines()[1])]},"absent":{"is_proof":True}}
        self.history = [{"event":4,"target":"author","review":{"task":"previous","peer_reviews":["past"],
                             "mathematical_rework_nodes_by_category":{"proof":["previous-node"]}}},
                        {"event":8,"target":"author","review":{"task":"final_review/correspondence",
                             "manifest_sha256":"review","artifact":"/untrusted/location"}}]

    def basis(self):
        return pd.exact_return(self.template,self.checked,self.work,self.resumed)

    def test_only_exact_request_and_prefix_can_annotate_old_events(self):
        old = {"context":{"request_sha256":"a","rework":self.history[:1]}}
        new = {"context":{"request_sha256":"a","rework":self.history}}
        self.assertEqual(previous_feedback(old,new),1)
        self.assertEqual(previous_feedback(old,old),0)
        new["context"]["request_sha256"]="b"
        self.assertEqual(previous_feedback(old,new),0)
        new["context"].update(request_sha256="a",rework=self.history[::-1])
        self.assertEqual(previous_feedback(old,new),0)

    def test_only_exact_complete_checked_tree_can_offer_delta(self):
        self.assertEqual(len(self.basis()["carried_steps"]),1)
        extra=self.project/"Another.lean"
        extra.write_text("def extra := 1")
        self.assertIsNone(self.basis())
        extra.unlink()
        self.path.write_text(self.text+"-- edited")
        self.assertIsNone(self.basis())
        self.path.write_text(self.text)
        self.resumed["unaccepted_candidate"]=True
        self.assertIsNone(self.basis())
        self.resumed["unaccepted_candidate"]=False
        self.checked["result"]["data"]["proof_step_bindings"]=[]
        self.assertIsNone(self.basis())

    def test_every_finding_needs_an_exact_source_and_reachable_compiler_range(self):
        def compute(row):
            with patch.object(ar,"checked_catalogue",return_value=self.rows):
                return ar.locator_packet([row],self.inventory,self.template,self.checked,self.project,self.basis())
        packet=compute(self.issue)
        self.assertEqual(packet["findings"][0]["mentioned"],
                         [{"name":"good","file":"Example.lean","start_line":2,"end_line":2}])
        self.assertEqual(packet["delta_format"]["updates"]["proof_steps"],[])
        self.assertIsNone(compute({**self.issue,"source":{**self.source,"start_line":8}}))
        self.assertIsNone(compute({**self.issue,"scope":"statement"}))
        self.assertIsNone(compute({**self.issue,"claim":"absent"}))
        self.assertEqual(self.template,self.resumed["candidate"])

    def test_real_source_only_displays_new_action_and_keeps_history_readable(self):
        req={"previous_attempts":deepcopy(self.history),"task":{"id":"author"},"instructions":""}
        context=SimpleNamespace(work=self.work,inputs={"inventory":{"result":{"data":self.inventory}},
                                                       "interface_checks":self.checked})
        with (patch.object(ar,"verified_findings",return_value=[self.issue]),
              patch.object(ar,"checked_catalogue",return_value=self.rows)):
            ar.prepare_feedback(self.task,context,req,self.resumed,self.basis(),self.template)
        index_previous_work(self.work,req)
        self.assertEqual(req["changes_since_draft"]["events"],[8])
        self.assertEqual([i["node"] for i in req["revision_assignments"]],["T"])
        self.assertEqual(req["step_return"]["steps"],1)
        self.assertEqual(load_json(self.work/req["previous_attempts"][0]["record_file"]),self.history[0])
        self.assertEqual(req["previous_attempts"][1],self.history[1])
        self.assertEqual(self.template,self.resumed["candidate"])

    def test_expired_review_wrong_inventory_and_untrusted_artifact_path(self):
        review=self.work/"published"
        review.mkdir()
        result={"outcome":"needs_revision","data":{"findings":[self.issue]}}
        identity={"attempt":"i","manifest_sha256":"h"}
        write_json(review/"component-result.json",result)
        write_json(review/"controller-context.json",{"context":{"request_sha256":"r"},"inputs":{"inventory":identity},
                  "task":{"id":"final_review/correspondence","role":"final_review"}})
        write_json(self.work/"controller-context.json",{"context":{"request_sha256":"r"}})
        files=tree_manifest(review)
        record={"result":result,"artifact":str(review),"manifest":{"files":files,"sha256":digest(files)}}
        change=deepcopy(self.history[-1])
        item={"attempt":"i","manifest":{"sha256":"h"}}
        context=SimpleNamespace(work=self.work,run=self.work,inputs={"inventory":item})
        with patch.object(ar,"Store") as store:
            store.return_value.revision_submission.return_value=record
            self.assertEqual(ar.verified_findings(context,change),[])
            change["review"]["manifest_sha256"]=digest(files)
            self.assertEqual(ar.verified_findings(context,change),[self.issue])
            item["attempt"]="different"
            self.assertEqual(ar.verified_findings(context,change),[])
            item["attempt"]="i"
            write_json(self.work/"controller-context.json",{"context":{"request_sha256":"other"}})
            self.assertEqual(ar.verified_findings(context,change),[])

    def test_documentary_return_only_for_exactly_the_named_disjoint_steps(self):
        from mathpaperverifier.components.citation_returns import unchanged_background
        before=self.template
        after=deepcopy(before)
        after["proof_steps"][0].update(declarations=["good"],start_line=2,end_line=2)
        use={"id":"ref","node":"T","step":"other","role":"background"}
        def eligible(row=use,updates=after,items=None):
            return unchanged_background([row],before,updates,[self.issue] if items is None else items)
        self.assertTrue(eligible())
        self.assertFalse(eligible({**use,"step":"s"}))
        self.assertFalse(eligible({**use,"step":None}))
        self.assertFalse(eligible({**use,"role":"proof"}))
        self.assertFalse(eligible(items=[{**self.issue,"kind":"citation"}]))
        self.assertFalse(eligible(items=[self.issue,{**self.issue,"step":"another"}]))
        self.assertFalse(eligible(updates={**after,"repairs":[{"id":"repair"}]}))
        self.assertFalse(eligible(updates={**after,"local_checks":[{"id":"new"}]}))
        self.assertFalse(eligible(updates=before))
        self.assertFalse(eligible(updates={**after,"proof_steps":[]}))
        self.assertFalse(eligible(items=[]))

