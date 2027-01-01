"""Offline control-flow checks with toy Lean declarations only."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import unittest

import test_core_proofs
import test_parallel_evidence
from mathpaperverifier.components import core_advance,core_queue,core_team,local_offers
from mathpaperverifier.core.contracts import ContractError,Result,digest,write_json
from mathpaperverifier.core.files import tree_manifest


class AdvanceProof(unittest.TestCase):
    def setUp(self):
        self.f=f=test_core_proofs.CoreProofs()
        f.setUp()
        self.addCleanup(f.doCleanups)
        root=f.work/"intake"
        (root/"view").mkdir(parents=True)
        spans=[]
        for j,n in enumerate(f.source["result"]["data"]["nodes"]):
            span=n["proof_source"]
            line=3*j+1
            text="\\begin{proof}\nEqual by reflexivity.\n\\end{proof}"
            spans.append(text)
            span.update(start_line=line,end_line=line+2,excerpt=text)
        (root/"view/paper.tex").write_text("\n".join(spans)+"\n")
        files=tree_manifest(root)
        f.ctx.inputs["intake"]=dict(artifact=str(root),manifest=dict(files=files,sha256=digest(files)),
                                    result=dict(data=dict(view="view")))
        self.mock=self.enterContext(patch.object(core_team.evidence_work,"latest_basis",return_value=None))

    def submit(self,key,n,line):
        core_queue.prepare(key,self.f.files[n],{("paper.tex",line):"theorem Proof."+n+" (n : Nat) : n = n"},
                           "By reflexivity.",draft=True)

    def test_parallel_before_registry_blocked_until_exact_checked_binding_and_lead_adoption(self):
        f=self.f
        self.submit("left","L",1)
        self.submit("right","R",4)
        f.team.tick(2)
        self.assertEqual(len(f.team.jobs),2,f.team.rejected)
        for j in f.team.jobs.values():
            j.future.result(timeout=90)
        f.team.tick(0)
        for j in f.team.jobs.values():
            self.assertEqual(j.state,"awaiting_binding",j.reason)
            with self.assertRaises(ValueError):
                core_queue.adopt(j.key)
        self.mock.return_value=(f.source,{})
        f.team.tick(0)
        for j in f.team.jobs.values():
            self.assertEqual(j.state,"ready",j.reason)
            self.assertNotIn("draft-",j.suffix)
            self.assertTrue((j.root/"binding.json").exists())
            core_queue.adopt(j.key)
        f.team.tick(0)
        f.team.finish()
        self.assertTrue(f.team.joined,f.team.problem)
        self.assertEqual(len(f.agent.seen),2)

    def test_reject_moved_scope_and_duplicate(self):
        f=self.f
        self.submit("left","L",1)
        self.submit("other","R",1)
        f.team.tick(0)
        self.assertIn("other",f.team.rejected)
        j=f.team.jobs["left"]
        j.state="awaiting_binding"
        j.suffix=j.spec["headers"][0]+"  exact shared n\n-- MPV_END\n"
        f.source["result"]["data"]["nodes"][0]["proof_source"]["end_line"]=2
        self.mock.return_value=(f.source,{})
        f.team.tick(0)
        self.assertEqual(j.state,"returned")
        self.assertNotIn("theorem",(f.project/f.files["L"]).read_text())

    def test_two_disjoint_inner_arguments_share_immutable_base_and_one_writer(self):
        self.check_shared_section(author_only=False)

    def test_author_only_can_join_without_registry_but_cannot_claim_nodes(self):
        self.f.ctx.config.update(execution="pipelined",author_only=True)
        self.check_shared_section(author_only=True)
        self.mock.assert_not_called()
        self.f.team.current.assert_not_called()
        self.assertNotIn("mpv:node", (self.f.project/self.f.files["L"]).read_text())
        for j in self.f.team.jobs.values():
            from mathpaperverifier.core.contracts import load_json
            binding = load_json(j.root/"binding.json")
            self.assertFalse(binding["approval"])
            self.assertTrue(binding["registry_review_required"])
            self.assertTrue(j.spec["candidate_only"])

    def test_author_only_refuses_unstaged_or_changed_source(self):
        from concurrent.futures import Future
        f=self.f
        f.ctx.config.update(execution="sequential")
        core_queue.prepare("bare",f.files["R"],{"label":"theorem Proof.R : True"},"route")
        self.submit("left","L",1)
        f.team.tick(0)
        self.assertIn("bare",f.team.rejected)
        self.assertFalse(f.team.prepared)
        j=f.team.jobs["left"]
        j.future=Future()
        j.state="running"
        j.start=0
        j.future.set_result(j.spec["headers"][0]+"  exact shared n\n-- MPV_END\n")
        f.team.tick(0)
        self.assertEqual(j.state,"ready",j.reason)
        self.assertNotIn("guide",core_queue.status()["groups"]["left"])
        self.assertIn("guide",core_queue.status(full=True)["groups"]["left"])
        core_queue.adopt("left")
        (f.work/"intake/view/paper.tex").write_text("changed")
        f.team.tick(0)
        self.assertEqual(j.state,"returned")
        self.assertNotIn("Proof.L",(f.project/f.files["L"]).read_text())
        self.assertTrue(f.team.unresolved())

    def check_shared_section(self,author_only):
        f=self.f
        text = "\\begin{proof}\nleft argument\nright argument\n\\end{proof}\n"
        root = f.work/"intake"
        (root/"view/paper.tex").write_text(text)
        files = tree_manifest(root)
        f.ctx.inputs["intake"]["manifest"] = dict(files=files,sha256=digest(files))
        for i,node in enumerate(f.source["result"]["data"]["nodes"][:2],2):
            node["section"]="l"
            node["proof_source"].update(start_line=i,end_line=i,excerpt=text.splitlines()[i-1])
            name = node["id"]
            core_queue.prepare("job-"+name.lower(),f.files["L"],
                               {("paper.tex",i,i):"theorem Proof."+name+" (n : Nat) : n = n"},
                               "By reflexivity.",draft=True)
        f.team.tick(2)
        self.assertEqual(len(f.team.jobs),2,f.team.rejected)
        for j in f.team.jobs.values():
            j.future.result(timeout=90)
        if not author_only:
            self.mock.return_value=(f.source,{})
        f.team.tick(0)
        self.assertTrue(all(j.state=="ready" for j in f.team.jobs.values()), [j.reason for j in f.team.jobs.values()])
        core_queue.adopt("job-r")
        f.team.tick(0)
        file=f.project/f.files["L"]
        self.assertNotIn("theorem",file.read_text())
        core_queue.adopt("job-l")
        f.team.tick(0)
        self.assertTrue(all(j.state=="integrated" for j in f.team.jobs.values()), f.team.jobs)
        self.assertLess(file.read_text().index("Proof.L"),file.read_text().index("Proof.R"))
        f.team.finish()
        self.assertTrue(f.team.joined,f.team.problem)

    def test_ambiguous_or_missing_literal_proof(self):
        for text in (r"\begin{proof} \input{x} \end{proof}",
                     r"\begin{proof} P \begin{proof} Q \end{proof} \end{proof}",
                     r"\begin{proof} x", r"% \begin{proof} hi \end{proof}"):
            self.assertEqual(core_advance.literal_proofs(text),{})


class LocalOffer(unittest.TestCase):
    def test_ready_branch_only_releases_exact_statement_files(self):
        from dataclasses import replace
        from mathpaperverifier.components import evidence_work as ew
        from mathpaperverifier.core.files import freeze_tree
        fixture = test_parallel_evidence.IndependentBindings()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        plan = next(p for p in fixture.plans if fixture.file in p["editable"])
        plan["basis"].update(intake="in", inventory_manifest="inv", source_attempt="i", checks_attempt="c")
        plan["basis_sha256"] = digest({k:v for k,v in plan.items() if k!="basis_sha256"})
        work, payload = fixture.team(1, plan)
        edits = ew.additions(work, fixture.folder / "base", plan)
        inputs = dict(intake=dict(manifest=dict(sha256="in")),
                      inventory=dict(result=dict(data=fixture.paper), manifest=dict(sha256="inv"), attempt="i"),
                      inventory_checks=dict(attempt="c"))
        events=[]
        ctx=replace(fixture.context, inputs=inputs, emit=lambda k,v: events.append((k,v)))
        def send(**kw):
            local_offers.offer(ctx,fixture.folder,1,plan,(Result(payload,session_id="local",**kw),edits,None),
                               fixture.frozen,"lead",[])
        send(synthetic=True)
        send(outcome="needs_revision")
        self.assertFalse(events)
        send()
        key, row = events.pop()
        self.assertEqual(key, local_offers.EVENT)
        self.assertFalse(row["approval"])
        row.update(job="primary_draft",attempt="a")
        self.assertEqual(row["producers"],["lead","local"])
        project=fixture.root/"work/a/project"
        freeze_tree(fixture.folder/"base",project)
        target=set(row["nodes"])
        self.assertTrue(target and local_offers.active(row,inputs,project,target))
        self.assertFalse(local_offers.active(row,inputs,project,target|{"unknown"}))
        self.assertFalse(local_offers.active(row,{**inputs,"inventory_checks":{"attempt":"new"}},project,target))
        check=fixture.root/"check"
        freeze_tree(fixture.root/row["root"],check/"project")
        task=SimpleNamespace(role="statements",options=dict(early_statement_section=True,target_nodes=list(target)))
        value=local_offers.explicit_offer(task,replace(ctx,work=check),row,"lead")
        self.assertEqual({m["node"] for m in value["mappings"]},target)
        task.role="proofs"
        with self.assertRaises(ContractError):
            local_offers.explicit_offer(task,replace(ctx,work=check),row,"lead")
        (project/fixture.file).write_text("def changed := true\n")
        self.assertFalse(local_offers.active(row,inputs,project,target))


class Sections(unittest.TestCase):
    def test_front_matter_is_quarantined_and_ambiguous_cases_reopen(self):
        from mathpaperverifier.components.graph_sections import _intervals
        def section(key, text, first, end, file="paper.tex"):
            return dict(id=key,source=dict(file=file,start_line=first,end_line=end,excerpt=text))
        head=section("title",r"\begin{document}",4,4)
        body=section("b",r"\section{Proof}",32,32)
        abstract=section("a",r"\begin{abstract} Text \end{abstract}",8,14)
        census={"sections":[abstract,body]}
        e=SimpleNamespace(inventory={"sections":[head,body]},census=census,
                          exact_passage=lambda x:(x["file"],x["start_line"],x["end_line"]))
        self.assertEqual(_intervals(e,{}),[("paper.tex",1,32)])
        with self.assertRaises(ContractError):
            _intervals(e,{"a":[]})
        for change in (dict(file="other.tex"),dict(end_line=32),dict(start_line=2),
                       dict(excerpt=r"\begin{abstract} \begin{abstract} X \end{abstract} \end{abstract}")):
            census["sections"][0]=dict(abstract,source={**abstract["source"],**change})
            with self.assertRaises(ContractError):
                _intervals(e,{})
