import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from mathpaperverifier.components import author_index, continuous, resume_author
from mathpaperverifier.components.support_draft import open_work
from mathpaperverifier.components.working_statements import adopt_primary_candidate
from mathpaperverifier.core.contracts import Context, Result, Task, digest, write_json
from mathpaperverifier.core.review_reuse import independent_review_inputs
from mathpaperverifier.workflow import paper_tasks


class Overlap(unittest.TestCase):
    def test_only_unfinished_provisional_author_can_start_while_registry_is_under_repair(self):
        from mathpaperverifier.components.support_draft import provisional_continuation
        cfg = dict(author_mode="continuous",execution_profile="prompt-paced")
        target = Task("working_draft","lean.support-draft",3,("intake","primary_draft"),
                      options={"snapshot_inventory":True,"resume_unfinished":True})
        ready = {k:self.ctx.inputs[k] for k in ("intake","primary_draft")}
        current = {k:self.ctx.inputs[k] for k in ("inventory","inventory_checks")}
        def possible(task=target, **extra):
            return provisional_continuation(self.root, task, {**ready,**extra}, cfg)
        with patch("mathpaperverifier.components.evidence_work.latest_basis",return_value=tuple(current.values())) as old:
            self.assertEqual(possible(),current)
            self.assertEqual(set(ready),{"intake","primary_draft"})
            for name in ("citation_sources","statements","proofs","primary_draft","interface_checks"):
                self.assertFalse(possible(replace(target,id=name)))
            self.assertFalse(possible(inventory=current["inventory"]))
            self.assertFalse(possible(graph_review=object()))
            self.lead["working_statements"]["complete"] = True
            self.assertFalse(possible())
            self.lead["local_evidence"] = {"requires_author_confirmation":["disputed"]}
            self.assertEqual(possible(),current)
            old.side_effect = FileNotFoundError("missing")
            self.assertFalse(possible())
            self.lead["intake_sha256"] = "another manuscript"
            self.assertFalse(possible())
            self.assertEqual(old.call_count,3)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.inv = {"nodes":[]}
        self.lead = {"intake_sha256":"I","available":True,"files":["a.lean"],
                     "source_only":True,"acceptance_inherited":False,"continuous":True,
                     "working_statements":{"inventory":digest(self.inv),"complete":False},
                     "native_response_complete":True}
        self.result = {"session_id":"lead", "additional_sessions":["co"], "data":self.lead}
        inputs = {"primary_draft":{"result":self.result, "attempt":"p","manifest":{"sha256":"P"}},
                  "inventory":{"attempt":"v","result":{"data":self.inv}},
                  "inventory_checks":{"attempt":"c","result":{"data":{"ok":True}}},
                  "intake":{"manifest":{"sha256":"I"},"result":{"data":{}}}}
        self.pending = {"session_id":"lead","previous_attempt":"p","primary_draft_sha256":"P"}
        self.ctx = Context(self.root, self.root, "w",
                           {"author_continuation":self.pending,"author_mode":"continuous",
                            "execution_profile":"prompt-paced"},
                           inputs, lambda:False, lambda *_:None)
        self.task = Task("paper","agent",3,role="statements",options={"paper_batch":True})

    def test_optional_slot_has_no_global_dependents(self):
        options = dict(primary_author="agent",early_statement_reviewer="agent",continuous=True)
        self.assertFalse(any(t.id=="working_draft" for t in paper_tasks(**options)))
        tasks = {t.id:t for t in paper_tasks(**options,overlap_completion=True)}
        self.assertTrue(tasks["working_draft"].options["resume_unfinished"])
        self.assertTrue(tasks["working_draft"].options["snapshot_inventory"])
        self.assertEqual(tasks["working_draft"].dependencies,("intake","primary_draft"))
        self.assertFalse(any("working_draft" in t.dependencies for t in tasks.values()))

    @patch("mathpaperverifier.core.store.Store")
    def test_only_a_committed_eligible_writer_returns_during_review(self,store):
        store.return_value.completed.return_value = {}
        self.assertEqual(open_work(self.ctx)["reasons"],["unfinished"])
        self.lead["working_statements"]["complete"]=True
        self.assertIsNone(open_work(self.ctx))
        self.inv["nodes"].append("additional")
        self.assertEqual(open_work(self.ctx)["reasons"],["updated_registry"])
        self.lead["local_evidence"]={"requires_author_confirmation":True}
        self.assertIn("author_questions",open_work(self.ctx)["reasons"])
        for key in ("previous_attempt","primary_draft_sha256","session_id"):
            cfg = {"author_continuation":{**self.pending,key:"bad"}}
            self.assertIsNone(open_work(replace(self.ctx,config=cfg)))
        self.ctx.inputs["inventory_checks"]["result"]["data"]["ok"]=False
        self.assertIsNone(open_work(self.ctx))
        self.ctx.inputs["inventory_checks"]["result"]["data"]["ok"]=True
        store.return_value.completed.return_value = {"graph_review":"finished"}
        self.assertIsNone(open_work(self.ctx))
        store.return_value.completed.return_value = {}
        self.result["synthetic"]=True
        self.assertIsNone(open_work(self.ctx))

    def test_no_rollback_or_automatic_adoption_over_open_questions(self):
        later=deepcopy(self.lead)
        later.update(draft_continuation={"reasons":["author_questions"]},formal_author_required=True)
        later["working_statements"]["complete"]=True
        self.ctx.inputs["working_draft"]={"result":{"data":later,"session_id":"lead"}}
        self.assertIsNone(continuous.adopt_source(self.task,self.ctx))
        self.assertIsNone(adopt_primary_candidate(self.task,self.ctx))
        later["formal_author_required"]=False
        later["working_statements"]["inventory"]="stale"
        self.assertIsNone(adopt_primary_candidate(self.task,self.ctx))
        self.assertFalse(independent_review_inputs(self.task,Result({},session_id="co"), self.ctx))

    def test_complete_statements_do_not_hide_pending_proofs_from_the_writer(self):
        from mathpaperverifier.components.support_draft import unfinished
        self.lead["working_statements"].update(complete=True, pending_proofs=["T"])
        self.assertEqual(unfinished(self.ctx)["reasons"], ["unfinished_proofs"])
        self.lead["working_statements"]["pending_proofs"] = []
        self.assertIsNone(unfinished(self.ctx))

    def test_live_continuation_must_match_the_exact_primary_and_checked_files(self):
        from mathpaperverifier.components import passive_sections as passive
        from mathpaperverifier.components.early_author import primary_sources, publish_source_checkpoint
        from mathpaperverifier.core.contracts import ContractError
        from mathpaperverifier.core.store import Store

        store = Store(self.root / "synthetic")
        task = Task("working_draft", "lean.support-draft", 3, options={"resume_unfinished": True})
        lead = Task("primary_draft", "lean.support-draft", 2)
        store.initialize([lead, task])
        previous = store.claim(lead, {})
        store.commit(lead, previous, Result(self.lead, session_id="fixture-lead"),
                     "unused", {"files": {}, "sha256": "P"})
        refs = {"primary_draft": {"attempt": previous, "manifest_sha256": "P"},
                "intake": {"attempt": "edition", "manifest_sha256": "I"}}
        dispatch = {"task": task.json(), "inputs": refs, "context": {}}
        turn = dict(self.pending, previous_job=lead.id, previous_attempt=previous,
                    session_id="fixture-lead", primary_intake_sha256="I")
        aid = store.claim(task, refs, context={})
        work = store.run / "work" / aid
        project = work / "project"
        project.mkdir(parents=True)
        write_json(work / "controller-context.json", dispatch)
        write_json(work / "author-continuation.json", turn)
        write_json(work / "execution/stdout.jsonl", {"type": "thread.started", "thread_id": "fixture-lead"})
        file = project / "A.lean"
        file.write_text("def test := 1")
        publish_source_checkpoint(store.run, aid, "A", project, primary_sources(project, file.name),
                                  "I", store, job=task.id)
        event = store.events(kind="author_source_checkpoint")[-1]
        def identify():
            return passive.snapshot_identity(store.run, event["payload"], "I", event["seq"])
        self.assertEqual(identify(), "fixture-lead")
        for key in ("previous_attempt", "primary_intake_sha256", "primary_draft_sha256", "session_id"):
            write_json(work / "author-continuation.json", {**turn, key: "wrong"})
            with self.assertRaises(ContractError):
                identify()
        write_json(work / "author-continuation.json", turn)
        write_json(work / "controller-context.json", {**dispatch, "context": {"unbound": True}})
        with self.assertRaises(ContractError):
            identify()
        write_json(work / "controller-context.json", dispatch)
        file.write_text("def test := 2")
        with self.assertRaises(ContractError):
            identify()

    def test_explicit_partial_index_only_promotes_the_selected_proof(self):
        original=author_index.starter()
        original["nodes"]={"N":"Foo.name"}
        row=author_index.starter()
        row["nodes"]={"N":{"statement":"Foo.name","proof":"Foo.proof"}}
        packet={"inventory_sha256":"v","candidate":original}
        write_json(self.root/"continued-index.json", packet)
        write_json(self.root/"reopened-bindings.json", {"rows":[{"id":1,"proposed":row}]})
        with patch.object(resume_author,"__file__",str(self.root/"mpv_resume.py")):
            self.assertEqual(resume_author.working(1)["candidate"]["nodes"],row["nodes"])
            for keys in [(),(1,1),(4,),(True,)]:
                with self.assertRaises(ValueError):
                    resume_author.working(*keys)
            original["nodes"]["N"]="Foo.changed"
            write_json(self.root/"continued-index.json",packet)
            with self.assertRaises(ValueError):
                resume_author.working(1)
