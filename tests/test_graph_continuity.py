"""Synthetic controls for provisional coverage, adjudication and compiler budgets."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mathpaperverifier.components import graph_continuity as continuity, graph_delta, review_transport
from mathpaperverifier.core.contracts import ContractError, Result, digest
from mathpaperverifier.runtime.proof_progress import ProofProgress


class Coverage(unittest.TestCase):
    def setUp(self):
        carry = {}
        for i in [3,4]:
            key = (f"obs{i}","dependency_role")
            carry[key] = dict(key=list(key),node="T",binding="fixed",reviewer={"session":"former"},
                              check={},match=None,coverage_guard=True)
        self.packet = continuity.impact_packet(carry,{"open_sections":["a"]},{"inv":{"manifest":{"sha256":"edition"}}})
        self.answer = dict(sha256=self.packet["sha256"],confirmed=[2,1],reason="fixture: read both uses")
        self.result = Result(dict(checks=[dict(item="task_scope",aspect="coverage",decision="valid")]),session_id="new")

    def test_only_independent_complete_and_exact_confirmation(self):
        continuity.confirm_impact(self.packet,self.answer,self.result)
        for fields in (dict(confirmed=[1]),dict(confirmed=[1,1]),dict(confirmed=[True,2]),dict(confirmed=[1,3]),
                       dict(sha256="old"),dict(reason=" ")):
            with self.subTest(fields=fields), self.assertRaises(ContractError):
                continuity.confirm_impact(self.packet,{**self.answer,**fields},self.result)
        for change in (dict(session_id="former"),dict(synthetic=True),dict(session_id=None),
                       dict(continuation={"test":1}),dict(prior_producers=["author"]),dict(outcome="needs_revision"),
                       dict(data={"checks":[]})):
            row=deepcopy(self.result)
            vars(row).update(change)
            with self.subTest(change=change),self.assertRaises(ContractError):
                continuity.confirm_impact(self.packet,self.answer,row)
        with self.assertRaises(ContractError):
            continuity.confirm_impact({**self.packet,"sections":[]},self.answer,self.result)

    def test_fresh_handoff_has_no_default_vote(self):
        key=("T","dependencies")
        index=review_transport.checklist([key])
        issue={"id":"f","node":"T","claim":"fixture","source":{"file":"test"}}
        refs=[dict(id="f",node="T",finding_sha256=digest(issue),content_sha256=graph_delta.resolution_key(issue))]
        prior=dict(item="T",aspect="dependencies",decision="valid",reason="fixture source reading")
        item=dict(change="x",previous=prior,previous_match=None,guards=[],handoff=True,
                  previous_binding="same",current_binding="same",origin={"session":"older"})
        delta=dict(candidates={key:item},changes={"x":[]},contested={"x":refs})
        self.assertIsNone(graph_delta.packet(delta,index,{},findings=[]))
        packet=graph_delta.packet(delta,index,{},findings=[issue])
        response=dict(context_sha256=packet["sha256"],checks=[],matches=[],context_reviews=[
            dict(group=1,reason="Synthetic fresh reading of both passages.",rows=[dict(id=1,decision="valid")])])
        expanded,_=graph_delta.expand(response,packet,index)
        self.assertIn("Objections reviewed",expanded["checks"][0]["reason"])
        for rows in ([],[dict(id=2,decision="valid")],[dict(id=1,decision="consistent")]):
            bad=deepcopy(response)
            bad["context_reviews"][0]["rows"]=rows
            with self.assertRaises(ContractError):
                graph_delta.expand(bad,packet,index)


class CompilerSignal(unittest.TestCase):
    def event(self,i,count,line,file="T.lean"):
        return dict(type="item.completed",item=dict(type="command_execution",status="failed",id=str(i),
            command="lake env lean "+file, aggregated_output="".join(
                f"{file}:{line+k}:5: error: failure\n" for k in range(count))))

    def probe(self,rows):
        progress=ProofProgress("T.lean")
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"stdout"
            for t,event in rows:
                with path.open("a") as f:
                    f.write(json.dumps(event)+"\n")
                progress.poll(path,t)
        return progress

    def test_global_heartbeat_remains_a_failure_but_is_not_a_tactic_line(self):
        events=[(1000,self.event(1,5,8)),(1050,self.event(2,3,8)),(1150,self.event(3,1,17))]
        for _,event in events:
            event["item"]["aggregated_output"]+="T.lean:2:0: error: (deterministic) timeout at whnf\\n"
        p=self.probe(events)
        self.assertEqual(p.samples[-1],(1150,2,17))
        self.assertEqual(p.decide(1200,900),300)

    def test_monotone_bounded_one_off_credit(self):
        events=[(1000,self.event(1,6,8)),(1050,self.event(2,4,8)),(1150,self.event(3,2,17))]
        p=self.probe(events)
        self.assertEqual(p.decide(1200,50),50)
        self.assertEqual(p.decide(1300,900),50)
        self.assertEqual(self.probe(events).decide(1200,900),300)
        for t in [900,1080]:
            self.assertEqual(self.probe([(t+i*3,r) for i,(_,r) in enumerate(events)]).decide(1300,600),0)
        for bad in [self.event(2,2,17),self.event(3,2,17,"X.lean"),self.event(3,4,17),self.event(3,2,7)]:
            self.assertEqual(self.probe([*events[:2],(1150,bad)]).decide(1200,600),0)
