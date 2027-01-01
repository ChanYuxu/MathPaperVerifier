"""Synthetic boundary cases for P0/P1/P2. Does not run manuscript agents."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from fixture_support import inventory
from mathpaperverifier.components.author_index import starter
from mathpaperverifier.components.core_contract import joint_file
from mathpaperverifier.components.final_delta import history_trace, history_rechecks
from mathpaperverifier.components.kernel_feedback import interruption_history
from mathpaperverifier.components.literature_revision import revision_scope
from mathpaperverifier.components.local_offers import transfer_scope, statement_index
from mathpaperverifier.core.contracts import ContractError, write_json
from mathpaperverifier.runtime.branch_reviews import revision_assignments
from mathpaperverifier.runtime.handoff_timing import profile
from mathpaperverifier.runtime.review_queue import unlock_order


class Boundaries(TestCase):
    def test_previous_proof_never_travels_with_statement(self):
        old = inventory()
        curr = deepcopy(old)
        node = curr["nodes"][-1]
        nid = node["id"]
        node["proof_source"] = dict(node["source"],excerpt="Another proof.")
        self.assertIn(nid,transfer_scope(old,curr,[nid]))
        index = starter()
        index["nodes"][nid]={"proved":"Paper.Target"}
        index["goals"]["local:reflexivity"]={"proved":"Paper.Local"}
        index["steps"]=[{"node":nid}]
        index["premises"]=[{"proof":"old"}]
        reduced = statement_index(index,curr,[nid])
        self.assertEqual(reduced["nodes"],{nid:"Paper.Target"})
        self.assertFalse(reduced["premises"] or reduced["steps"])
        self.assertEqual(reduced["goals"],{"local:reflexivity":"Paper.Local"})
        node["source"] = dict(node["source"],excerpt="Changed statement.")
        self.assertNotIn(nid,transfer_scope(old,curr,[nid]))

    def test_one_file_requires_identical_pins_and_no_dependency_or_overlap(self):
        def spec(n,line):
            return dict(file="x",inputs={"x":"sha"},intake_sha256="frozen",exact_range=True,
                        spans=[dict(file="tex",start_line=line,end_line=line)],
                        names=[n],targets=[n],requires=[])
        a,b = spec("A",4),spec("B",6)
        self.assertTrue(joint_file(a,b))
        for override in (dict(names=["A"]),dict(targets=["A"]),dict(requires=["A"]),
                         dict(spans=a["spans"]),dict(inputs={"x":"other"}),dict(exact_range=False),
                         dict(intake_sha256="other")):
            self.assertFalse(joint_file(a,{**b,**override}))

    def test_independent_diagnoses_preserved_for_one_target(self):
        record = dict(event=7,review=dict(task="peer",manifest_sha256="sha",
                      mathematical_rework_nodes_by_category={"backtranslation":["A"],"proof":["A","B"]}))
        assignments=revision_assignments([record,record])
        self.assertEqual({(r["category"],r["node"]) for r in assignments},
                         {("backtranslation","A"),("proof","A"),("proof","B")})
        self.assertTrue(all(len(r["evidence"])==1 for r in assignments))

    def test_use_scoped_prior_preserves_statement_and_document_identity(self):
        prior = dict(id="P", title="Original work", edition="e1",statement_source=dict(file="p.pdf",page=4))
        claim = dict(id="C",claim="Main",nodes=["N"])
        units = {"C/P":dict(nodes=["N"],evidence=dict(author_claim=claim,prior=prior,
                          files=dict(statement_source={"sha256":"sha"})))}
        review = dict(findings=[dict(id="F",component="prior:C/P",node="N",kind="literature",
                                      scope="contribution",contribution="C")],checks=[])
        trace=history_trace(units,review,set(),history_rechecks(units,review,set()))
        self.assertEqual(trace["C/P"]["reason"],"specific_objection")
        data=dict(contributions=[claim],citation_uses=[dict(id="X",node="N",premises=["A"]),
                                                      dict(id="Y",node="another")])
        record=dict(claims=[dict(id="C",priors=[prior])],comparisons=[])
        scope=revision_scope(record,data,trace,{"p.pdf":"sha"})
        self.assertFalse(scope["inherited_verdict"])
        self.assertEqual([r["id"] for r in scope["targets"]["C/P"]["possible_uses"]],["X"])
        with self.assertRaises(ContractError):
            revision_scope(record,data,trace,{"p.pdf":"changed"})

    def test_interrupted_build_not_counted_as_mathematical_failure(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            project=root/"project"
            project.mkdir()
            for t,target,code in [(1,"X.lean",-15),(2,"Y.lean",0),(3,"X.lean",-15),(4,"X.lean",0)]:
                folder=root/"author-feedback"/str(t)
                folder.mkdir(parents=True)
                write_json(folder/"receipt.json",dict(argv=["lean",target],cwd=str(project),ended=t,exit_code=code))
            history=interruption_history(root,project,"X.lean",through=3)
            self.assertEqual(history["consecutive_interruptions"],2)
            self.assertFalse(history["acceptance_credit"])
            self.assertEqual(interruption_history(root,project,"X.lean",through=4),{})

    def test_unlock_only_real_downstream_and_promote_old_work(self):
        graph={"A":[],"B":[],"C":["A","B"],"D":["B","done"],"E":["B"],"done":[]}
        tasks={n:SimpleNamespace(id=n,dependencies=deps) for n,deps in graph.items()}
        ready=[tasks["A"],tasks["B"]]
        def order(since):
            return [t.id for t in unlock_order(ready,tasks,[dict(id=k,state="pending") for k in graph],
                                                {"done":True},since,50,lambda t:False)]
        self.assertEqual(order({}),["B","A"])
        self.assertEqual(order({"A":1}),["A","B"])

    def test_windows_never_sum_overlap_or_infer_missing_finishes(self):
        events=[]
        for n,kind,start,end in [(1,"",0,10),(2,"core-proofs/a/",1,7),(3,"core-proofs/b/",4,12),
                                 (4,"local-evidence/team/",9,11),(5,"core-proofs/c/",2,None)]:
            events.append(dict(at=start,kind="managed_process_started",payload=dict(attempt="lead",job="primary_draft",
                          id=n,name=kind+"execution",native=True,started=start,queue_seconds=0)))
            if end is not None:
                events.append(dict(at=end,kind="managed_process_finished",payload=dict(attempt="lead",id=n,ended=end)))
        events.append(dict(at=13,kind="local_evidence_joined",payload=dict(attempt="lead")))
        info,=profile(events)
        self.assertEqual(info["core"],dict(peak=2,occupied_seconds=11,parallel_seconds=3))
        self.assertEqual(info["core_during_lead"],9)
        self.assertEqual(info["local_during_lead"],1)
        self.assertEqual(info["lead_to_join_seconds"],3)
        self.assertIsNone(info["lead_to_receipt_seconds"])


class OfferLifecycle(TestCase):
    def test_real_store_and_closure_reject_after_join(self):
        from dataclasses import replace
        from unittest.mock import patch
        import test_parallel_evidence
        from mathpaperverifier.components import evidence_work, local_offers, passive_sections
        from mathpaperverifier.core.files import freeze_tree
        from mathpaperverifier.core.contracts import Result, Task, digest
        from mathpaperverifier.core.review_reuse import sessions
        from mathpaperverifier.core.store import Store
        from mathpaperverifier.workflow import early_statement_tasks
        f=test_parallel_evidence.IndependentBindings()
        f.setUp()
        self.addCleanup(f.doCleanups)
        store=Store(f.root/"fixture")
        primary=Task("primary_draft","lean.support-draft",2)
        store.initialize([primary])
        aid=store.claim(primary,{})
        lead=store.run/"work"/aid
        project=lead/"project"
        freeze_tree(f.folder/"base",project)
        write_json(lead/"execution/stdout.jsonl",{"type":"thread.started","thread_id":"lead-fixture"})
        packet=next(p for p in f.plans if f.file in p["editable"])
        packet["basis"].update(intake="i",source_attempt="v",inventory_manifest="m",checks_attempt="c")
        packet["basis_sha256"]=digest({k:v for k,v in packet.items() if k!="basis_sha256"})
        work,payload=f.team(1,packet)
        edits=evidence_work.additions(work,f.folder/"base",packet)
        inputs={"inventory":{"result":{"data":f.paper},"manifest":{"sha256":"m"},"attempt":"v"},
                "intake":{"result":{"data":{"baseline":"base"}},"manifest":{"sha256":"i"},"artifact":str(f.folder)},
                "inventory_checks":{"attempt":"c"}}
        def emit(kind,row):
            store.event(kind,dict(row,attempt=aid,job=primary.id))
        ctx=replace(f.context,run=store.run,work=lead,inputs=inputs,emit=emit)
        group=lead/"early-local-evidence"/f.frozen["sha256"]
        freeze_tree(project,group/"base")
        local_offers.offer(ctx,group,1,packet,(Result(payload,session_id="fixture-local"),edits,None),
                           f.frozen,"lead-fixture",["fixture-core"],early=True)
        layout={"1":"PaperOrder/Section01.lean","2":f.file}
        plan,task,*_=early_statement_tasks(dict(section="2",fingerprint="x",targets=["T"],planned_files=layout),
                  dict.fromkeys(("intake","inventory","inventory_checks","graph_review"),{}),
                  dict(role_bindings={},component_bindings={},agent_component="fixture"))
        completed={plan.id:{"result":{"data":{"module_layout":layout}}}}
        service=passive_sections.PassiveSections(store,{})
        with patch("mathpaperverifier.components.section_statements.pinned_inputs",return_value=inputs):
            chosen=service.select([task],completed)
        self.assertIn(task.id,chosen,store.events(kind="local_capture_deferred"))
        proof=chosen[task.id]
        stage=store.run/"fresh"
        stage.mkdir()
        result=passive_sections.candidate_from_checkpoint(task,replace(ctx,work=stage),proof)
        self.assertEqual(result.origin["producer_sessions"],["lead-fixture","fixture-local","fixture-core"])
        self.assertEqual(sessions({"origin":result.origin}),set(result.origin["producer_sessions"]))
        emit("local_evidence_joined",{})
        with self.assertRaises(ContractError):
            passive_sections.candidate_from_checkpoint(task,replace(ctx,work=store.run/"after-join"),proof)
