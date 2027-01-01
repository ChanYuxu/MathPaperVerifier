"""Only synthetic graphs, author packets and sqlite records. No external workers."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import test_graph_disputes
from fixture_support import span
from mathpaperverifier.components import (author_scope, graph_continuity, graph_delta, lean_registry,
                                          preflight, repair_author, section_statements)
from mathpaperverifier.core.contracts import ContractError, Result, Task, digest
from mathpaperverifier.core.files import file_binding
from mathpaperverifier.core.registry_disputes import registry_route
from mathpaperverifier.core.store import Store


class Scope(TestCase):
    def setUp(self):
        self.f = f = test_graph_disputes.GraphReturns()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.inputs["intake"]["manifest"] = {"sha256": "edition"}
        self.finding = f.review["findings"][0]
        self.first = registry_route({},f.inputs,[dict(self.finding,source=span(3))])

    def test_separate_sites_then_repeat_is_local_and_never_credited(self):
        f = self.f
        result, receipt = f.submit(Result(f.review,session_id="judge"),{**f.prior,**self.first},True)
        self.assertEqual((result.outcome,receipt["action"],receipt["adjudicated_repairs"]),
                         ("needs_revision","revise",2))
        self.assertEqual(len(receipt["registry_repairs"]),2)
        again, held = f.submit(Result(f.review,session_id="judge2"),{**receipt,**f.prior},True)
        self.assertEqual(again.outcome,"blocked")
        self.assertEqual(held["action"],"hold")
        self.assertEqual(len(held["local_registry_hold"]["repeated"]),1)
        self.assertEqual(held["adjudicated_repairs"],2)

    def test_mixed_repeated_or_ambiguous_defects_cannot_buy_more_turns(self):
        f = self.f
        def reroute(*rows):
            return registry_route(self.first,f.inputs,rows)
        hold = reroute(self.finding, dict(self.finding,id="changed",node="D",source=span(3)))
        self.assertEqual(hold["action"],"hold")
        self.assertEqual(len(hold["local_registry_hold"]["sites"]),2)
        for bad in (dict(self.finding, source=None),dict(self.finding, node="unknown"),
                    dict(self.finding,kind="proof"),dict(self.finding,contribution="whole")):
            hold = reroute(bad)
            self.assertEqual(hold["action"],"hold")
            self.assertNotIn("local_registry_hold",hold)
        f.inputs["intake"]["manifest"]["sha256"]="other"
        self.assertNotIn("local_registry_hold",reroute(self.finding))
        self.assertEqual(reroute(self.finding)["action"],"hold")

    def test_failed_route_validation_is_a_hold(self):
        f = self.f
        with patch("mathpaperverifier.core.registry_disputes.registry_route",side_effect=ContractError("broken")):
            result, rec=f.submit(Result(f.review,session_id="judge"),f.prior,True)
        self.assertEqual((result.outcome,rec["action"]),("blocked","hold"))
        self.assertTrue(rec["adjudication_required"])
        self.assertNotIn("local_registry_hold",rec)

    def test_unmerged_inventory_proposal_quarantines_its_exact_assignments(self):
        q = dict(assignment="branch",items={"N1":"A","N2":"B","G1":"goal"},acceptance_inherited=False,
                 outcome="needs_revision",category="inventory",joined_as_text=False,validation_error="missing target")
        evidence = dict(available=True,requires_author_confirmation=["branch"],open_author_questions=[q],
                        acceptance_inherited=False)
        self.assertEqual(author_scope.held_nodes(evidence),{"A","B"})
        for change in (dict(items={}),dict(items={"N1":"A","N2":"A"}),dict(joined_as_text=True),
                       dict(validation_error=None),dict(category="proof"),dict(early_checks={"nodes":["A"]})):
            self.assertIsNone(author_scope.held_nodes({**evidence,"open_author_questions":[{**q,**change}]}))

    def test_path_specific_effects_cover_every_transferred_use(self):
        carry = {("n","coverage"):dict(key=["n","coverage"],node="A",binding="sha",reviewer={"session":"old"},
                    check={},match=None,coverage_guard=True,support_paths=[["A","one",{}],["B","two",{}]])}
        pkt = graph_continuity.impact_packet(carry,{},self.f.inputs)
        paths=[dict(owner=n,ids=[1],effect="Separate step.") for n in ["A","B"]]
        reply=dict(sha256=pkt["sha256"],confirmed=[1],reason="All uses checked.",paths=paths)
        result = Result({"checks":[dict(item="task_scope",aspect="coverage",decision="consistent")]},session_id="fresh")
        graph_continuity.confirm_impact(pkt,reply,result)
        for change in (dict(confirmed=[]),dict(paths=[]),dict(paths=paths[:1]*2),
                       dict(paths=[paths[0],dict(paths[1],ids=[2])]),dict(sha256="old")):
            with self.assertRaises(ContractError):
                graph_continuity.confirm_impact(pkt,{**reply,**change},result)
        for outcome in (replace(result,session_id="old"),replace(result,outcome="needs_revision")):
            with self.assertRaises(ContractError):
                graph_continuity.confirm_impact(pkt,reply,outcome)

    def test_shared_registry_delta_cannot_hide_an_actual_changed_use(self):
        def evidence(value, role="proof"):
            return SimpleNamespace(reference_occurrences={}, exact_evidence=lambda x:x,
                evidence_for=lambda *_: ({"role":role},{"step":"s"},
                    {"statements":[],"materials":[value],"problems":[],"contributions":[],"scope":{}}))
        args=(evidence("a"),evidence("b"),("ref","dependency_role"),None)
        self.assertEqual(graph_delta.compare_item(*args),("local",[]))
        mode, changes=graph_delta.compare_item(*args,separate_shared=True)
        self.assertEqual((mode,changes[0]["kind"]),("context","shared_registry"))
        self.assertEqual(changes[0]["before"],{"materials":["a"]})
        self.assertEqual(graph_delta.compare_item(args[0],evidence("b","statement"),*args[2:],
                                                  separate_shared=True),("local",[]))


class Author(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.store=Store(self.root)
        self.task=Task("working_draft","lean.support-draft",3,("intake","primary_draft"),
                      options={"resume_unfinished":True,"snapshot_inventory":True})
        self.graph=Task("graph_review","test",2,role="graph_review")
        self.store.initialize([self.task,self.graph])

    def test_real_wrapper_dispatch_cannot_impersonate_a_different_source(self):
        task=self.task
        self.assertTrue(preflight.working_assignment(task))
        for wrong in (replace(task,stage=4), replace(task,component="other"),
                      replace(task,role="proofs"),replace(task,dependencies=("intake",))):
            self.assertFalse(preflight.working_assignment(wrong))
        aid=self.store.claim(task,{},context={"source":1})
        provenance=dict(task=json.loads(json.dumps(task.json())),inputs={},context={"source":1})
        preflight.check_working_dispatch(self.store,aid,provenance)
        for change in (dict(task={**provenance["task"],"role":"working_draft"}),dict(context={"source":2}),
                       dict(inputs={"inventory":"new"})):
            with self.assertRaises(ContractError):
                preflight.check_working_dispatch(self.store,aid,{**provenance,**change})
        self.store.invalidate(task.id,"changed source")
        with self.assertRaises(ContractError):
            preflight.check_working_dispatch(self.store,aid,provenance)

    def test_quarantine_not_completed_not_blindly_restarted(self):
        aid=self.store.claim(self.graph,{})
        self.store.commit(self.graph,aid,Result({},outcome="blocked",message="Unresolved"),"artifacts/test",{"files":{}})
        self.store.event("registry_quarantined",{"attempt":aid})
        self.store.recover()
        self.assertEqual(self.store.jobs(only={"graph_review"})[0]["state"],"blocked")
        self.assertIsNone(self.store.committed_attempt(aid))
        self.assertNotIn("graph_review",self.store.completed())
        self.assertIsNotNone(self.store.held_graph(aid))
        self.store.invalidate("graph_review","New review input")
        self.assertEqual(self.store.jobs(only={"graph_review"})[0]["state"],"pending")

    def test_newer_unsuccessful_turn_cannot_release_primary(self):
        primary=dict(attempt="p",result={"data":{}})
        failed=dict(attempt="f",result={"session_id":"author","data":{"available":False}})
        store=SimpleNamespace(completed=lambda **_: {"primary_draft":primary,"working_draft":failed})
        self.assertEqual(author_scope.joined_author(store),(failed,None))
        failed["result"]["session_id"]=None
        self.assertEqual(author_scope.joined_author(store),(primary,set()))
        self.assertTrue(section_statements.has_graph_evidence({"manifest":{"files":{"adjudication.json":{}}},"result":{"outcome":"needs_revision"}}))

    def test_signed_catalog_rejects_mutation_and_ambiguous_names(self):
        file="draft-sources/Paper.lean"
        path=self.root/file
        path.parent.mkdir()
        path.write_text("namespace P\ndef x := 1\ndef x := 2\ndef y := 3\nend P\n")
        binding=file_binding(path)
        saved=dict(artifact=str(self.root),result={"data":{"files":[{"file":file,**binding}]}},
                   manifest={"files":{file:binding}})
        self.assertEqual(set(lean_registry.catalog(saved)),{"P.y"})
        path.write_text("def z := 0\n")
        with self.assertRaises(ContractError):
            lean_registry.catalog(saved)

    def test_step_link_is_only_an_opt_in_patch_on_an_unchanged_step(self):
        f=dict(id="q",node="A",step="S",source=span(3),claim="Q")
        step=dict(id="S",source=span(3),premises=["p"],claim="True")
        node=dict(id="A",label="A",proof_steps=[step],required_checks=[])
        inventory={"nodes":[node],"premises":[{"id":"p","claim":"P"}]}
        draft={"mappings":[],"proof_steps":[dict(node="A",step="S",file="A.lean",start_line=8,end_line=9,
                                              declarations=["helper","actual"])]}
        decls={n:dict(file="A.lean",start=i,end=i+1,signature=n) for n,i in [("helper",1),("actual",8)]}
        rows=lean_registry.candidates(inventory,inventory,draft,decls,[f])
        self.assertEqual(rows["groups"][0]["step_links"],["actual"])
        self.assertFalse(node["required_checks"])
        old=deepcopy(inventory)
        old["premises"][0]["claim"]="Changed"
        self.assertFalse(lean_registry.candidates(inventory,old,draft,decls,[])["unchecked_steps"])
        old=deepcopy(inventory)
        old["nodes"][0]["proof_steps"][0]["premises"]=[]
        self.assertFalse(lean_registry.candidates(inventory,old,draft,decls,[])["unchecked_steps"])
        helper=repair_author.Patch.__new__(repair_author.Patch)
        helper.job=dict(pending=[dict(finding=f)],base_sha256=digest(inventory),
                        lean_registry=dict(inventory_sha256=digest(inventory),**rows))
        helper.data=dict(updates=[])
        helper._changes={}
        helper._nodes={"A":node}
        helper.local_from_step(1,"C",allowed=["D"])
        self.assertEqual(helper.data["updates"][0]["value"],dict(id="C",kind="proof_step",step="S",
                         claim="True",source=span(3),allowed_dependencies=["D"]))
        with self.assertRaises(ValueError):
            helper.local_from_step(1,"D",allowed=[])
        helper._changes.clear()
        helper.job["base_sha256"]="changed"
        with self.assertRaises(ValueError):
            helper.local_from_step(1,"C",allowed=[])


class ParkedScheduler(TestCase):
    def test_resume_drains_independent_jobs_without_granting_graph_or_acceptance(self):
        from mathpaperverifier.core.contracts import write_json
        from mathpaperverifier.runtime.engine import Engine

        with TemporaryDirectory() as folder:
            run=Path(folder).resolve()
            graph=Task("graph_review","fixture",2,role="graph_review")
            sibling=Task("unrelated","fixture",3)
            next_job=Task("unrelated_followup","fixture",4,(sibling.id,))
            accept=Task("acceptance","fixture",6,(graph.id,next_job.id))
            store=Store(run)
            store.initialize([graph,sibling,next_job,accept])
            aid=store.claim(graph,{})
            failed=Result({},outcome="blocked",message="Synthetic local hold.",synthetic=True)
            store.commit(graph,aid,failed,"archived",{"files":{},"sha256":"test"})
            store.event("registry_quarantined",{"attempt":aid})
            write_json(run/"request.json",{"workers":1,"process_workers":1,"prevent_idle_sleep":False})
            engine=Engine(run,SimpleNamespace(components={}))
            dispatched=[]
            def perform(task, *args):
                dispatched.append(task.id)
                return Result({},synthetic=True),task.id,{"sha256":"test","files":{}}
            with (patch.object(engine,"verify_bindings"), patch.object(engine,"refresh"),
                  patch.object(engine,"execute",side_effect=perform)):
                self.assertEqual(engine.run_until_wait(),"blocked")
                self.assertEqual(engine.run_until_wait(),"blocked")
            self.assertEqual(dispatched,[sibling.id,next_job.id])
            self.assertEqual(set(store.completed()),set(dispatched))
            self.assertEqual(len(store.attempts(only="graph_review")),1)
            self.assertFalse(store.attempts(only="acceptance"))


class ProvisionalChecks(TestCase):
    def test_controller_wrapper_reaches_compiled_diagnostics_and_retains_failures(self):
        import shutil
        import test_author_index
        from mathpaperverifier.components.author_remaining import prepare
        from mathpaperverifier.core.contracts import write_json
        f = test_author_index.AuthorIndex()
        f.setUp()
        self.addCleanup(f.doCleanups)
        run = f.work/"run"
        store = Store(run)
        writer = Task("working_draft","lean.support-draft",3,("intake","primary_draft"),
                      options={"resume_unfinished":True,"snapshot_inventory":True})
        inventory = Task("inventory","fixture",2)
        store.initialize([inventory,writer])
        store.control("running")
        iid=store.claim(inventory,{})
        store.commit(inventory,iid,Result(f.paper,synthetic=True),"inventory",{"sha256":"sha"})
        refs={"inventory":{"attempt":iid,"manifest_sha256":"sha"}}
        aid=store.claim(writer,refs,context={})
        work=run/"work"/aid
        shutil.copytree(f.work/"project",work/"project")
        ctx=replace(f.context,run=run,work=work,inputs=store.completed(),attempt=aid)
        prepare(ctx,replace(writer,role=writer.id),{"instructions":""})
        write_json(work/"controller-context.json",{"task":writer.json(),"inputs":refs,"context":{}})
        write_json(work/"working-statements.json",{"inventory_sha256":"sha","candidate":f.index})
        with patch("mathpaperverifier.components.evidence_diagnostics.inspect",
                   return_value={"ok":False,"compiled":True,"errors":[{"missing":"T"}]}) as inspect:
            def preview():
                return preflight.preview_lean_candidate(run,aid,"working-statements.json",compiled_dependencies=True)
            item=preview()
            self.assertTrue(item["compiled"] and item["advisory_only"])
            self.assertFalse(item["ok"] or item["publication"] or item["acceptance_inherited"])
            self.assertEqual(item["errors"],[{"missing":"T"}])
            store.control("paused")
            with self.assertRaises(ContractError):
                preview()
            self.assertEqual(inspect.call_count,1)

    def test_shared_change_still_needs_each_consumers_positive_or_new_reading(self):
        import test_graph_delta
        from mathpaperverifier.components.graph_review import retained_checks
        from mathpaperverifier.components.review_transport import checklist
        f=test_graph_delta.ContextReviewTest()
        f.setUp()
        self.addCleanup(f.doCleanups)
        baseline=f.before
        for row in f.prior["source-1"]["candidate"]["matches"]:
            if row["observed"]=="T/step:s1":
                row["checks"]=["local:reflexivity"]
        revised=deepcopy(baseline)
        revised["inventory"]["result"]["data"]["materials"].append({"id":"new","nodes":[]})
        revised["inventory"]["manifest"]["sha256"]=digest(revised["inventory"]["result"])
        analysis={}
        retained=retained_checks(baseline,revised,f.prior,{"attempt":"a","artifact_sha256":"m"},
                                 analysis=analysis,section_guard=True,compare_sites=True)
        index=checklist(analysis["candidates"])
        packet=graph_delta.packet(analysis,index,{})
        self.assertTrue(packet and packet["statement_changes"])
        self.assertFalse(set(analysis["candidates"]) & retained.keys())
        self.assertTrue(all(change["kind"]=="shared_registry" for change in packet["statement_changes"]))
        answer={"context_sha256":packet["sha256"],"checks":[],"matches":[],
                "context_reviews":[dict(group=g["group"],reason="Reviewed the material scope.",
                    rows=[dict(id=i["id"],decision=i["previous"]["decision"]) for i in g["items"]])
                    for g in packet["groups"]]}
        expanded,_=graph_delta.expand(answer,packet,index)
        self.assertEqual(len(expanded["checks"]),len(index["rows"]))
        answer["context_reviews"][0]["rows"].pop()
        with self.assertRaises(ContractError):
            graph_delta.expand(answer,packet,index)
