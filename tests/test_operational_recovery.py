"""No network or real models. Exercise the real preflight, CLI transport and dispatcher."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
import sys
import time

import test_engine
from mathpaperverifier.components import review_transport
from mathpaperverifier.core.contracts import (ContractError, Context, Interrupted, Result,
                                              Task, load_json, write_json)
from mathpaperverifier.core.schemas import RESPONSE
from mathpaperverifier.core.store import Store
from mathpaperverifier.runtime.recovery import coordinator, history, routing, rules, supervisor
from mathpaperverifier.runtime.engine import FrozenBindingError


def usage(n):
    return dict(input_tokens=n, cached_input_tokens=n//2, uncached_input_tokens=n-n//2, output_tokens=n//5)


class LocalRecovery(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.work=w=self.root/"worker"
        self.task=Task("graph_review","fixture",2,role="graph_review")
        self.events=[]
        self.context=Context(self.root,w,"attempt",{"recovery_mode":"auto","agent_timeout_seconds":90}, {},
            lambda:False,lambda k,v:self.events.append({"kind":k,"payload":{"attempt":"attempt",**v}}))
        idx=review_transport.checklist({("D","inventory"), ("T","inventory"), ("U","inventory")})
        write_json(w/"request.json", {"task":{"role":"graph_review"}, "graph_review_preflight":{"command":["ignored"]}})
        write_json(w/"review-index.json",idx)
        write_json(w/"review-template.json", {"checks":idx["rows"], "matches":[]})
        write_json(w/"census-matching.json", {"observations":{}, "whole":False, "checks_by_node":{}})
        self.payload=dict(verdict="passed",checklist_sha256=idx["sha256"],checks=[],census_matches=[],
                          findings=[],proof_assessments=[],repair_decisions=[],reason="fixture")
        self.response=dict(outcome="complete",payload_path="candidate.json",reason="fixture",rework_category=None)
        write_json(w/"response.json",self.response)
        self.fill(1)
        self.assignment=rules.assignment_files(w)
        self.obs=dict(session_id="own",sessions=["own"],completed=True,usage=usage(100),synthetic=False)
        self.launch=([sys.executable,"--output-last-message","unused","-"], ["stub","--output-last-message","unused","-"], {})
        self.count=0
        self.actions=[]
        self.plan="recheck_index"
        self.progress=[3]
        self.sid="own"

    def fill(self,n):
        write_json(self.work/"candidate.json",dict(self.payload,checks=[
            [i+1,"consistent","Independent synthetic reading."] for i in range(n)]))

    def process(self,argv,cwd,folder,**kwargs):
        folder.mkdir(parents=True)
        output=Path(argv[argv.index("--output-last-message")+1])
        if "resume" in argv:
            self.actions.append("owner")
            self.assertEqual(argv[-3:],["resume","own","-"])
            self.assertEqual(argv.count("resume"),1)
            self.assertEqual(kwargs["receipt_argv"][-3:],["resume","own","-"])
            self.count+=1
            self.fill(self.progress.pop(0))
            sid,n=self.sid,100+20*self.count
            write_json(output,self.response)
        else:
            self.actions.append("supervisor")
            self.assertIn("--ephemeral",argv)
            self.assertEqual(argv[argv.index("--sandbox")+1],"read-only")
            self.assertIn("--ignore-user-config",argv)
            self.assertNotIn("own",load_json(cwd/"input.json").keys())
            self.assertNotIn("Independent synthetic reading",kwargs["stdin"])
            sid,n="coordinator",15
            write_json(output,dict(action=self.plan,reason="Synthetic diagnosis."))
        log=[dict(type="thread.started",thread_id=sid),dict(type="turn.completed",usage=usage(n))]
        (folder/"stdout.jsonl").write_text("".join(json.dumps(row)+"\n" for row in log))

    def repair(self,deadline=None):
        with patch.object(coordinator,"execute",side_effect=self.process), patch.object(supervisor,"execute",side_effect=self.process):
            return coordinator.recover(self.task,self.context,self.launch,self.obs,self.assignment,RESPONSE,
                                       deadline if deadline is not None else time.monotonic()+60)

    def test_same_session_only_preserves_original_and_cumulative_usage(self):
        repaired=self.repair()
        self.assertEqual(self.actions,["owner"])
        self.assertEqual(repaired["usage"],usage(120))
        self.assertEqual(len(load_json(self.work/"recovery/1/candidate.before.json")["checks"]),1)
        self.assertEqual(self.events[-1]["payload"]["action"],"preflight_restored")
        self.assertFalse(self.events[-1]["payload"]["publication"])
        self.assertTrue(review_transport.preflight_graph_candidate(self.work,"candidate.json")["ok"])

    def test_strictly_shrinking_return_does_not_need_supervisor(self):
        self.progress=[2,3]
        self.repair()
        self.assertEqual(self.actions,["owner","owner"])

    def test_no_progress_one_diagnosis_then_stop_and_charge_once(self):
        self.progress=[1,1]
        out=self.repair()
        self.assertEqual(self.actions,["owner","supervisor","owner"])
        self.assertEqual(self.events[-1]["payload"]["action"],"review_held")
        self.assertEqual(out.usage,usage(140))
        self.assertEqual(out.session_id,"own")
        self.assertEqual(out.outcome,"blocked")
        self.assertFalse(out.retry_self)
        self.assertFalse(out.additional_sessions)
        attempts=[dict(id="attempt",usage=out.usage)]
        stats=history.summarize(self.events,attempts,set())
        self.assertEqual(stats["usage"]["input_tokens"],55)
        self.assertEqual(attempts[0]["usage"]["input_tokens"],155)
        self.assertEqual(stats["owner_turns"],2)
        self.assertNotIn("coordinator",json.dumps(stats))
        self.assertNotIn("additional_sessions",attempts[0])

    def test_bad_supervisor_action_is_never_an_approval(self):
        self.plan="approve"
        self.progress=[1]
        self.repair()
        self.assertEqual(self.actions,["owner","supervisor"])
        self.assertEqual(self.events[-1]["payload"]["action"],"review_held")
        self.assertEqual(self.events[-2]["payload"]["decision"],"hold")

    def test_healthy_no_launch(self):
        self.fill(3)
        self.repair()
        self.assertFalse(self.actions)
        self.assertFalse(self.events)

    def test_author_uses_exact_continuation_and_keeps_compilation_separate(self):
        self.task=Task("proofs","fixture",4,role="proofs")
        self.context.config["author_continuation"]={"session_id":"own"}
        self.launch=tuple([*args[:-1],"resume","own","-"] for args in self.launch[:2])+({},)
        self.context.inputs={"statement":{"manifest":{"sha256":"source"},"result":{"session_id":"own"}}}
        with patch.object(rules,"issues",side_effect=[{"finding_errors":[{"item":"N"}]},{}]):
            self.assertEqual(self.repair()["session_id"],"own")
        self.assertEqual(self.actions,["owner"])
        self.assertFalse(self.events[-1]["payload"]["publication"])

    def test_lean_declaration_transport_never_compiles_or_guesses(self):
        write_json(self.work/"candidate-schema.json",{"type":"object"})
        obj={k:[] for k in ("mappings","local_goals","local_checks","local_contexts","proof_steps","repairs")}
        obj["mappings"]=[dict(node="N",proof="not a name")]
        write_json(self.work/"candidate.json",obj)
        bad=rules.issues(self.work,{"lean_candidate_preflight":True},"candidate.json")
        self.assertEqual(bad["finding_errors"][0]["item"],"N")
        self.assertEqual(load_json(self.work/"candidate.json"),obj)

    def test_known_duplicate_skips_across_attempts(self):
        store=Store(self.root)
        store.initialize([self.task])
        self.repair()
        row=next(r["payload"] for r in self.events if r["payload"]["action"]=="review_return")
        store.event("recovery",row)
        self.work=self.root/"second"
        import shutil
        shutil.copytree(self.context.work,self.work,ignore=shutil.ignore_patterns("recovery"))
        self.context.work=self.work
        self.fill(1)
        self.repair()
        self.assertEqual(self.actions,["owner"])

    def test_deadline_cancel_off_local_and_synthetic(self):
        self.context.config["recovery_mode"]="off"
        self.repair()
        self.context.config["recovery_mode"]="local"
        self.obs["synthetic"]=True
        self.repair()
        self.obs["synthetic"]=False
        self.context.cancelled=lambda:True
        with self.assertRaises(Interrupted):
            self.repair()
        self.assertFalse(self.actions)
        self.context.cancelled=lambda:False
        self.work=self.root/"deadline"
        import shutil
        shutil.copytree(self.context.work,self.work,ignore=shutil.ignore_patterns("recovery"))
        self.context.work=self.work
        self.repair(0)
        self.assertFalse(self.actions)

    def test_local_stagnation_is_bounded(self):
        self.context.config["recovery_mode"]="local"
        self.progress=[1]
        self.repair()
        self.assertEqual(self.actions,["owner"])

    def test_bad_identity_and_tampering_stop(self):
        self.context.inputs={"author":{"result":{"session_id":"own"}}}
        with self.assertRaisesRegex(ContractError,"producer"):
            self.repair()
        self.context.inputs={}
        write_json(self.work/"request.json",{})
        with self.assertRaisesRegex(ContractError,"assignment changed"):
            self.repair()
        self.assertFalse(self.actions)

    def test_foreign_resume_is_rejected(self):
        self.sid="somebody-else"
        with self.assertRaisesRegex(ContractError,"original independent"):
            self.repair()

    def test_unchanged_hard_objections(self):
        original={"verdict":"completed_with_findings","findings":[{"id":"gap"}]}
        for changed in (dict(original,verdict="passed"), dict(original,findings=[])):
            with self.assertRaises(ContractError):
                rules.preserve_objections(original,changed)
        a={"rows":[dict(item="x",reason="A"), dict(item="y")]}
        b={"rows":[dict(item="y"), dict(item="x",reason="B")]}
        self.assertEqual(rules.fingerprint(a),rules.fingerprint(b))

    def test_json_repair_is_lossless_not_a_guess(self):
        self.fill(3)
        path=self.work/"candidate.json"
        original=path.read_bytes()
        fence=b"\x60\x60\x60json\n"+original+b"\x60\x60\x60\n"
        path.write_bytes(fence)
        self.repair()
        self.assertEqual(path.read_bytes(),original)
        self.assertEqual((self.work/"candidate.fenced.txt").read_bytes(),fence)
        self.assertFalse(self.actions)
        path.write_bytes(b'\x60\x60\x60json\n{"x":1,"x":2}\n\x60\x60\x60')
        with self.assertRaisesRegex(ContractError,"Duplicate JSON"):
            self.repair()

    def test_symlinks_cannot_redirect_repairs(self):
        outside=self.root/"other"
        outside.write_text("{}")
        with self.assertRaises(ContractError):
            (self.work/"redirect").symlink_to(outside)
            rules.unwrap(self.context,"redirect")
        self.assertEqual(outside.read_text(),"{}")


class SchedulerRecovery(TestCase):
    def setUp(self):
        case=test_engine.EngineTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.make=case.make

    def test_machine_retry_only_one_with_no_loss_of_previous_attempts(self):
        run,engine=self.make(workers=1)
        old=engine.execute
        calls=[]
        def broken_once(task,*args):
            calls.append(task.id)
            if len(calls)==1:
                raise TimeoutError("Synthetic filesystem delay")
            return old(task,*args)
        with patch.object(engine,"execute",side_effect=broken_once):
            self.assertEqual(engine.run_until_wait(max_actions=2),"ready")
        self.assertEqual(calls,["intake","intake"])
        store=Store(run)
        self.assertEqual([a["state"] for a in store.attempts()],["failed","done"])
        self.assertEqual(store.events(kind="recovery")[0]["payload"]["action"],"machine_retry")
        self.assertEqual(set(store.completed()),{"intake"})
        from mathpaperverifier.presentation import projection, write_live
        write_live(run)
        live = json.loads((run/"status.json").read_text())
        self.assertEqual(live["recovery"]["events"],[{"action":"machine_retry","job":"intake"}])
        self.assertIsNone(live["report_recovery"])
        write_json(run/"report-recovery.json", {"source":"synthetic"})
        view = projection(run)
        self.assertEqual(view["recovery"],live["recovery"])
        self.assertEqual(view["report_recovery"],{"source":"synthetic"})

    def test_no_loop_and_no_recovery_for_wrong_version(self):
        for mode,error,count in [("off", TimeoutError(),1), ("auto",TimeoutError(),2),
                                 ("auto",FrozenBindingError("Changed policy"),1)]:
            with self.subTest(mode=mode,error=error):
                run,engine=self.make(workers=1,recovery_mode=mode)
                with patch.object(engine,"execute",side_effect=error) as call:
                    self.assertEqual(engine.run_until_wait(max_actions=4),"failed")
                self.assertEqual(call.call_count,count)
                self.assertFalse(Store(run).completed())

    def test_only_unrelated_work_runs_after_a_graph_transport_hold(self):
        from mathpaperverifier.core.files import tree_manifest
        from mathpaperverifier.core.contracts import digest
        run,engine=self.make(workers=1)
        store=Store(run)
        # Synthetic independent branch and downstream gate, in a disposable ledger.
        jobs=[Task("graph_review","fixture",2,role="graph_review"),
              Task("parallel_check","fixture",3),Task("dependent","fixture",4,("graph_review",))]
        with store.transaction() as db:
            db.execute("DELETE FROM jobs")
            db.executemany("INSERT INTO jobs(id,spec,state) VALUES(?,?,'pending')",
                           [(t.id,json.dumps(t.json())) for t in jobs])
        calls=[]
        def reply(task,aid,*args):
            calls.append(task.id)
            root=run/"artifacts"/aid
            root.mkdir(parents=True)
            result=Result({},synthetic=True)
            if task.id=="graph_review":
                result=Result({"unbound_graph_judgments":[{"item":"T"}],"controller_error":"missing"},
                             outcome="blocked",message="Missing location",synthetic=True)
                write_json(root/"revision-decision.json",{"action":"hold","adjudication_required":True,
                           "issues":[],"returns":1,"previous_attempt":None})
            files=tree_manifest(root)
            return result,str(root.relative_to(run)),{"files":files,"sha256":digest(files)}
        with patch.object(engine,"execute",side_effect=reply), patch.object(engine,"refresh"):
            self.assertEqual(engine.run_until_wait(),"blocked")
        self.assertEqual(calls,["graph_review","parallel_check"])
        self.assertEqual(set(store.completed()),{"parallel_check"})
        self.assertEqual(store.jobs(only={"dependent"})[0]["state"],"pending")
        self.assertEqual(store.events(kind="recovery")[-1]["payload"]["action"],"branch_parked")

    def test_patch_is_staged_and_never_imported(self):
        from mathpaperverifier.components import review_transport
        run,engine=self.make()
        ctx=Context(run,run/"work"/"synthetic","synthetic",engine.config,{},lambda:False,lambda *_:None)
        source=Path(review_transport.__file__)
        before=source.read_bytes()
        with patch.object(supervisor,"decide") as mock:
            def proposal(context,folder,executable,packet,*args,**kwargs):
                folder.mkdir(parents=True)
                return {"action":"propose_patch","before":"def checklist(assigned):",
                        "after":"def checklist(assigned):  # isolated fixture"}
            mock.side_effect=proposal
            try:
                review_transport.checklist(None)
            except TypeError as exc:
                supervisor.propose_patch(ctx,"fixture",exc)
            self.assertTrue((ctx.work/"repair-proposal/proposal.diff").is_file())
            self.assertFalse(list((ctx.work/"repair-proposal").glob("*.py")))
            self.assertEqual(before,source.read_bytes())
            engine.verify_bindings()
