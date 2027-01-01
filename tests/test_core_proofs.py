"""Two isolated synthetic writers, real pinned Lean, no paper or API calls."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_author_requests import fixture
from mathpaperverifier.components import core_contract, core_queue, core_team
from mathpaperverifier.core.contracts import Context, ContractError, Result, load_json, write_json
from mathpaperverifier.core.files import file_binding
from mathpaperverifier.core.review_reuse import sessions


def counter(n):
    return {"input_tokens":n,"cached_input_tokens":0,"uncached_input_tokens":n,"output_tokens":1}


def inventory():
    def node(key, section, line, deps=()):
        return dict(id=key,section=section,proof_section=None,scope_role="target",kind="theorem",
                    statement_dependencies=[], proof_dependencies=list(deps), context_dependencies=[],
                    proof_source=dict(file="paper.tex",start_line=line,end_line=line),
                    proof_steps=[], source={"start_line":line})
    return dict(nodes=[node("L","l",10),node("R","r",20),node("C","c",30,["L"])],
                sections=[dict(id=k,ordinal=i) for i,k in enumerate("lrc",1)])


class Authors:
    info=SimpleNamespace(id="synthetic.author",synthetic=True)
    supports_core_proofs=True

    def __init__(self):
        self.barrier=Barrier(2)
        self.seen=[]
        self.corrupt=False

    def execute(self,task,context):
        spec=load_json(context.work/"core-contract.json")
        self.seen.append((task.role,context.work))
        self.barrier.wait(timeout=40)
        file=context.work/"project"/spec["file"]
        file.write_text(file.read_text().replace("-- MPV_FILL","exact shared n"))
        if self.corrupt:
            (context.work/"project/PaperOrder/Support.lean").write_text("def stolen := true\n")
        return Result({"basis_sha256":spec["basis_sha256"],"guide":"Use shared reflexivity as in the source."},
                      synthetic=True,session_id="fixture-"+task.id,usage=counter(4))


class CoreProofs(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work=Path(tmp.name).resolve()
        self.project=fixture(self.work)
        self.files={}
        (self.project/"PaperOrder").mkdir()
        self.support=self.project/"PaperOrder/Support.lean"
        self.support.write_text("theorem shared (n : Nat) : n = n := rfl\n")
        for i,n in enumerate(("L","R","C"),1):
            self.files[n]=f"PaperOrder/Section{i:02}.lean"
            (self.project/self.files[n]).write_text("import PaperOrder.Support\n")
        packages=self.work/"test-packages"
        packages.mkdir()
        self.ctx=Context(self.work,self.work,"mock",{"command_timeout_seconds":60,"agent_timeout_seconds":90,
                         "packages_dir":str(packages)},
             {"intake":{"manifest":{"sha256":"source"}}},lambda:False,lambda kind,data:None)
        self.source={"result":{"data":inventory()},"manifest":{"sha256":"inv"}}
        self.agent=Authors()
        self.team=core_team.Team(self.ctx,self.agent,2)
        self.addCleanup(self.team.close)
        self.team.install(monitor=False)
        self.enterContext(patch.object(core_queue,"ROOT",self.work))
        self.enterContext(patch.object(self.team,"current",side_effect=lambda:self.source))
        write_json(self.work/"author-board.json",dict(state="candidate",inventory={"manifest_sha256":"inv"},
                   nodes=[dict(id=k,proof_file=f) for k,f in self.files.items()]))

    def offer(self,key,n):
        core_queue.submit(key,{n:f"theorem Proof.{n} (n : Nat) : n = n"},"Use the shared reflexivity lemma.")

    def test_early_contract_does_not_launch_without_board(self):
        header="theorem Early.left (n : Nat) : n = n"
        core_queue.prepare("advance",self.files["L"],{("paper.tex",10):header},"Use shared n.")
        with patch.object(core_team.evidence_work,"latest_basis",return_value=None):
            self.team.tick(2)
            self.assertFalse(self.team.jobs)
            self.assertTrue(self.team.unresolved())
            self.assertEqual(core_queue.status()["groups"]["advance"]["state"],"awaiting_inventory")
        with patch.object(core_team.evidence_work,"latest_basis",return_value=(self.source,{})):
            self.team.tick(0)
        job=self.team.jobs["advance"]
        self.assertEqual(job.spec["targets"],["L"])
        self.assertEqual(job.state,"queued")
        self.assertFalse(self.agent.seen)

    def test_prepared_rejects_ambiguous_label_import_drift_and_conflict(self):
        header="theorem Early.left (n : Nat) : n = n"
        for n in self.source["result"]["data"]["nodes"]:
            n["tex_label"]="same"
        self.enterContext(patch.object(core_team.evidence_work,"latest_basis",return_value=(self.source,{})))
        core_queue.prepare("ambiguous",self.files["L"],{"same":header},"Use shared n.")
        core_queue.prepare("draft",self.files["R"],{("paper.tex",20):header},"Use shared n.")
        self.support.write_text(self.support.read_text()+"-- changed\n")
        self.team.tick(0)
        self.assertFalse(self.team.jobs)
        self.assertIn("ambiguous",self.team.rejected["ambiguous"]["reason"])
        self.assertIn("import changed",self.team.rejected["draft"]["reason"])
        core_queue.prepare("first",self.files["L"],{("paper.tex",10):header},"Use shared n.")
        self.offer("second","L")
        self.team.tick(0)
        self.assertIn("Conflicts",self.team.rejected["second"]["reason"])

    def launch(self):
        self.offer("left","L")
        self.offer("right","R")
        self.team.tick(2)
        self.assertEqual(set(self.team.jobs),{"left","right"},self.team.rejected)
        for j in self.team.jobs.values():
            self.assertIsNotNone(j.future,j.reason)
            j.future.exception(timeout=90)
        self.team.tick(0)

    def test_real_parallel_bodies_only_and_join(self):
        self.launch()
        self.assertEqual(len(set(p for _,p in self.agent.seen)),2)
        self.assertTrue(all(role=="core_proof" for role,_ in self.agent.seen))
        for key,j in self.team.jobs.items():
            self.assertEqual(j.state,"ready",j.reason)
            self.assertNotIn("theorem",(self.project/j.spec["file"]).read_text())
            core_queue.adopt(key)
        self.source["result"]["data"]["nodes"][2]["source"]["start_line"]=33
        self.team.tick(0)
        for j in self.team.jobs.values():
            self.assertEqual(j.state,"integrated",j.reason)
            self.assertEqual((self.project/j.spec["file"]).read_text().count(j.suffix),1)
        self.team.finish()
        self.assertTrue(self.team.joined,self.team.problem)
        root=self.work/"core-proofs"
        self.assertEqual(len(list(root.glob("*/check/support-build/receipt.json"))),1)
        records=[load_json(j.root/"proof-build.json") for j in self.team.jobs.values()]
        records.append(load_json(root/"joint-check/joint.json"))
        self.assertEqual(len({r["support_key"] for r in records}),1)
        self.assertTrue(all(r["shared_imports"]==["PaperOrder.Support"] for r in records))
        row,sids,totals=self.team.account("lead",counter(2),[],False)
        self.assertFalse(row["acceptance_inherited"] or row["unresolved"])
        self.assertTrue(row["synthetic"])
        self.assertEqual(totals["usage"]["input_tokens"],10)
        self.assertEqual(len(sessions({"session_id":"lead","additional_sessions":sids})),3)
        with self.assertRaises(ContractError):
            self.team.account(sids[0],{},[],False)

    def test_same_or_dependent_proof_and_early_evidence_cannot_overlap(self):
        for group,n in [("a","L"),("b","L"),("c","C")]:
            self.offer(group,n)
        self.team.tick(0)
        self.assertEqual(set(self.team.jobs),{"a"})
        self.assertEqual(set(self.team.rejected),{"b","c"})
        self.assertFalse(self.team.reserve_early({"nodes":[{"statement_file":self.files["L"],"proof_file":None}]}))
        self.assertTrue(self.team.reserve_early({"nodes":[{"statement_file":self.files["R"],"proof_file":None}]}))
        self.offer("d","R")
        self.team.tick(0)
        self.assertIn("d",self.team.rejected)
        self.assertFalse(self.agent.seen)
        core_queue.reclaim("a","Lead takes over when no capacity is available.")
        self.team.tick(0)
        self.assertEqual(self.team.jobs["a"].state,"reclaimed")

    def test_frozen_header_and_placeholder_substitution_rejected(self):
        self.offer("a","L")
        self.team.tick(0)
        spec=self.team.jobs["a"].spec
        base=(self.project/self.files["L"]).read_text()
        good=base+core_contract.skeleton(spec).replace("-- MPV_FILL","exact shared n")
        core_contract.validate_suffix(base,good,spec)
        for bad in [good.replace("n = n","True"),good.replace("exact shared n","sorry"),
                    good+"axiom bad : False\n",good.replace("Support","Extra"),
                    good.replace("exact shared n","admit"),good.replace("node L","node R")]:
            with self.assertRaises(ContractError):
                core_contract.validate_suffix(base,bad,spec)

    def test_edit_to_dependency_or_target_before_dispatch(self):
        self.offer("a","L")
        self.team.tick(0)
        self.support.write_text("def revised := 1\n")
        self.team.tick(2)
        self.assertEqual(self.team.jobs["a"].state,"returned")
        self.assertFalse(self.agent.seen)
        self.team.finish()
        self.assertTrue(self.team.unresolved())

    def test_stale_or_tampered_branch_never_appends(self):
        self.launch()
        core_queue.adopt("left")
        core_queue.adopt("right")
        self.source["result"]["data"]["nodes"][0]["proof_source"]["start_line"]=9
        (self.team.jobs["right"].root/"proposal.lean").write_text("forged")
        self.team.tick(2)
        for j in self.team.jobs.values():
            self.assertEqual(j.state,"returned")
            self.assertNotIn("theorem",(self.project/j.spec["file"]).read_text())
        self.assertTrue(self.team.unresolved())

    def test_unauthorized_shared_edit_is_not_a_proposal(self):
        self.agent.corrupt=True
        old=file_binding(self.support)
        self.launch()
        self.assertEqual(file_binding(self.support),old)
        for j in self.team.jobs.values():
            self.assertEqual(j.state,"returned")
            self.assertIn("shared",j.reason)

    def test_cross_section_owner_and_proof_alias(self):
        inv=self.source["result"]["data"]
        inv["nodes"][0]["proof_section"]="r"
        spec=core_contract.source_scope(inv,["L"])
        self.assertEqual(spec["file"],self.files["R"])
        self.offer("a","L")
        self.team.tick(0)
        self.assertIn("a",self.team.rejected)
        inv["nodes"][0]["proof_section"]=None
        inv["nodes"][1]["proof_source"]=deepcopy(inv["nodes"][0]["proof_source"])
        self.offer("b","L")
        self.offer("c","R")
        self.team.tick(0)
        self.assertIn("c",self.team.rejected)

    def test_saturated_review_wave_extends_only_once_and_respects_budget(self):
        from mathpaperverifier.runtime.process_slots import ProcessSlots
        self.ctx.config["agent_timeout_seconds"] = 1800
        slots = ProcessSlots(8)
        self.assertFalse(slots.core_backlog())
        slots.native_active = slots.active = 7
        self.assertTrue(slots.core_backlog())
        self.offer("a","L")
        self.offer("b","R")
        self.team.tick(0)
        a,b = self.team.jobs["a"],self.team.jobs["b"]
        a.queued_at -= 121
        b.queued_at -= 121
        self.team.tick(0,backlog=slots.core_backlog())
        self.assertTrue(a.queue_extended)
        self.assertEqual(a.state,"queued")
        a.queued_at -= 87
        b.queued_at -= 181
        def dispatched(job):
            job.state = "returned"
        with patch.object(self.team,"dispatch",side_effect=dispatched) as send:
            self.team.tick(1,backlog=True)
            send.assert_called_once_with(a)
        self.assertEqual(b.state,"returned")
        self.assertGreater(b.queue_seconds,300)
        slots.congested_until = float("inf")
        self.assertFalse(slots.core_backlog())

    def test_seat_on_expiry_tick_rechecks_the_contract(self):
        self.offer("a","L")
        self.team.tick(0)
        a = self.team.jobs["a"]
        a.queued_at -= 23
        self.support.write_text("-- modified while queued")
        with patch.object(self.team,"dispatch") as send:
            self.team.tick(1)
            send.assert_not_called()
        self.assertEqual(a.state,"returned")
        self.assertNotIn("No spare",a.reason)

    def test_ready_independent_work_and_terminal_capacity_fallback(self):
        self.offer("a","L")
        self.offer("b","R")
        self.team.tick(0)
        self.team.jobs["a"].queued_at-=200
        self.team.tick(0)
        self.assertEqual(self.team.jobs["a"].state,"returned")
        self.assertEqual(self.team.jobs["b"].state,"queued")
        self.assertEqual(self.agent.seen,[])

    def test_actor_cannot_claim_repeated_theorem_or_reopen_a_taken_over_item(self):
        self.offer("a","L")
        self.team.tick(0)
        core_queue.reclaim("a","lead")
        self.team.tick(0)
        self.offer("b","L")
        (self.project/self.files["R"]).write_text("theorem Proof.R (n : Nat) : n = n := rfl\n")
        self.offer("c","R")
        self.team.tick(0)
        self.assertEqual(set(self.team.rejected),{"b","c"})

    def test_import_conflict_even_without_source_edge(self):
        (self.project/self.files["R"]).write_text("import PaperOrder.Section01\n")
        self.offer("a","L")
        self.offer("b","R")
        self.team.tick(0)
        self.assertIn("dependent",self.team.rejected["b"]["reason"])

    def test_midflight_edit_interrupts_only_the_affected_task(self):
        started,release=Event(),Event()
        def run(ctx,job,agent,cancelled,cache):
            started.set()
            release.wait(timeout=5)
            return "late proposal"
        with patch.object(core_team.core_branch,"run",side_effect=run):
            self.offer("a","L")
            self.team.tick(1)
            j=self.team.jobs["a"]
            self.assertTrue(started.wait(4))
            (self.project/self.files["R"]).write_text("def sibling := 1\n")
            self.team.tick(1)
            self.assertFalse(j.stop.is_set())
            self.support.write_text("def changed := 3\n")
            self.team.tick(1)
            self.assertTrue(j.stop.is_set())
            self.assertEqual(j.state,"invalidating")
            release.set()
            j.future.result(timeout=3)
            self.team.tick(1)
            self.assertEqual(j.state,"returned")
            self.assertFalse((j.root/"proposal.lean").exists())


class NativeBoundary(unittest.TestCase):
    from test_continuous_author import Writer as _Writer
    setUp = _Writer.setUp
    make = _Writer.make
    blank = _Writer.blank

    def test_native_roles_and_plan_are_visible_before_launch(self):
        from mathpaperverifier.components import codex
        from mathpaperverifier.core.contracts import Task
        from mathpaperverifier.core.store import Store
        from mathpaperverifier.project import normalized_request
        (self.source/"paper.tex").write_text(
            "\\documentclass{article}\n\\begin{document}\n"
            "\\section{First}\nA first proof.\n\\section{Second}\nAnother proof.\n\\end{document}\n")
        blank = self.blank()
        run, engine = self.make(lean_project=str(blank), execution_granularity="paper", author_mode="continuous",
                                source_partition_count=0, workers=8, process_workers=8, incremental_checks=True)
        self.assertEqual(engine.run_until_wait(max_actions=1),"ready")
        config=load_json(run/"request.json")
        self.assertEqual(config["core_proof_workers"],3)
        with self.assertRaises(ContractError):
            normalized_request(dict(self.raw,core_proof_workers=2))
        inputs=Store(run).completed()
        work=self.root/"lead"
        work.mkdir()
        ctx=Context(run,work,"fixture",config,inputs,lambda:False,lambda *_:None)
        adapter=codex.CodexExec({**config["codex"],"executable":"/usr/bin/false"})
        class Stop(Exception):
            pass
        with (patch.object(codex,"execute",side_effect=Stop) as launch,
              core_team.collaborating(ctx,adapter,True) as team):
            with self.assertRaises(Stop):
                adapter.execute(Task("primary_draft","lean.support-draft",2,("intake",),"primary_draft"),ctx)
            self.assertTrue((work/"mpv_core.py").is_file())
            self.assertIn("mpv_core",launch.call_args.kwargs["stdin"])
            self.assertTrue(team.thread.is_alive())
        child=self.root/"worker"
        fixture(child)
        write_json(child/"core-contract.json",{"basis_sha256":"fixture","targets":["A"]})
        ctx=Context(run,child,"fixture",config,inputs,lambda:False,lambda *_:None)
        with patch.object(codex,"execute",side_effect=Stop) as launch:
            with self.assertRaises(Stop):
                adapter.execute(Task("primary_draft/core-a","codex.exec",4,("intake",),"core_proof"),ctx)
            self.assertIn("MPV_FILL",launch.call_args.kwargs["stdin"])
            self.assertNotIn("resume",launch.call_args.args[0])
            request=load_json(child/"request.json")
            self.assertEqual(request["proof_contract"],"core-contract.json")
            self.assertEqual(request["working_project"],"project")
