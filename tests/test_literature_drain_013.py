"""A literature blocker never becomes a review receipt or approval."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from copy import deepcopy
import json
import time

from mathpaperverifier.core.contracts import ContractError, Context, Result, Task, write_json, digest
from mathpaperverifier.core.store import Store
from mathpaperverifier.runtime import literature_hold as hold
from mathpaperverifier.runtime.timing import recovery_intervals
from mathpaperverifier.components import interrupted_statement as stopped


class LocalLiteratureHold(TestCase):
    def setUp(self):
        self.issue = "c/prior:x"
        self.data={"checks":[{"item":self.issue,"aspect":a,"decision":v,"reason":"Independent evidence"}
                for a,v in (("prior_statement","unresolved"),("prior_proof","gap"),("prior_publication","consistent"))],
            "findings":[{"kind":"literature","node":"X","contribution":"c","component":"prior:"+self.issue}],
            "reason":"Edition unavailable","verdict":"blocked"}
        self.issues=[{"id":"a","target":[self.issue,"prior_statement"]},
                     {"id":"b","target":[self.issue,"prior_proof"]},
                     {"id":"c","target":["literature","X","","prior:"+self.issue,"","","c"]}]
        self.decisions=[{"id":k,"decision":v,"reason":"read","effect":"open","evidence":"page"}
                        for k,v in zip("abc",("unresolved","confirmed_finding","confirmed_finding"))]

    def test_exhaustive_not_first_exception(self):
        self.assertEqual(hold.open_rows(self.data,self.issues,self.decisions),
            [{"item":self.issue,"aspect":"prior_statement"}])
        for change in ({"decision":"resolved"},{"id":"a"},{"evidence":""},{"extra":"text"}):
            with self.subTest(change=change),self.assertRaises(ContractError):
                hold.open_rows(self.data,self.issues,self.decisions[:-1]+[{**self.decisions[-1],**change}])

    def test_omission_substitution_and_wrong_owner_are_ineligible(self):
        for mutate in (lambda d:d["checks"].pop(0),lambda d:d["checks"][1].update(decision="consistent"),
                       lambda d:d["findings"][0].update(kind="proof"),
                       lambda d:d["findings"][0].update(contribution="other"),
                       lambda d:d["checks"].append(dict(d["checks"][0])),
                       lambda d:d["checks"][2].update(decision="unresolved")):
            other=deepcopy(self.data)
            mutate(other)
            with self.assertRaises(ContractError):
                hold.open_rows(other,self.issues,self.decisions)

    def test_only_a_verified_attempt_stays_parked_on_recover(self):
        with TemporaryDirectory() as td:
            s=Store(Path(td))
            part=Task(hold.JOB,"codex.exec",5,role="final_review",options={"final_part":"literature"})
            tasks=[part,Task("other","test",3),Task("final_review","test",5,(hold.JOB,))]
            s.initialize(tasks)
            for task in tasks[:2]:
                aid=s.claim(task,{})
                if task is part:
                    scoped=aid
                s.commit(task,aid,Result(self.data,session_id=None,outcome="blocked",synthetic=True),
                         "artifacts/"+aid,{"sha256":"demo","files":{}})
            self.assertFalse(hold.park_if_verified(s,scoped))
            self.assertFalse(s.events(kind=hold.EVENT))
            event={"attempt":scoped,"manifest_sha256":"demo","job":hold.JOB,
                   "unresolved":[{"item":self.issue,"aspect":"prior_statement"}],
                   "rows":3,"issues":3,"accepted":False}
            # Crash after commit, then repeated recoveries must use one verified event.
            with patch.object(hold,"verify_hold",return_value=event):
                hold.check_parked(s)
                s.recover()
                hold.check_parked(s)
                s.recover()
            self.assertEqual(len(s.events(kind=hold.EVENT)),1)
            self.assertNotIn(hold.JOB,s.completed())
            self.assertEqual([(r["id"],r["state"]) for r in s.jobs() if r["state"]!="pending"],
                             [(hold.JOB,"blocked")])
            self.assertEqual(len(hold.notice(s,s.jobs())["pending"]),1)
            with self.assertRaises(ContractError):
                s.claim(part,{})
            # A changed or substituted historical row must not resume.
            with patch.object(hold,"verify_hold",return_value={**event,"rows":2}),self.assertRaises(ContractError):
                hold.check_parked(s)
            rows=s.jobs()
            next(j for j in rows if j["id"]==hold.JOB)["attempt"]="replacement"
            self.assertIsNone(hold.notice(s,rows))

    def test_true_wall_time_and_two_recovery_gaps(self):
        attempts=[{"started":a,"ended":b} for a,b in ((1,8),(12,21),(31,47))]
        events=[{"at":9,"kind":"adverse_graph_recovery"},{"at":26,"kind":"literature_drain_recovery"}]
        p=recovery_intervals(attempts,events,47)
        self.assertEqual((p["epochs"],p["between_seconds"],p["wall_excluding_recovery_seconds"]),(3,14,32))


class PrivateAuthorDraft(TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        self.addCleanup(t.cleanup)
        root=Path(t.name)
        self.store=Store(root)
        self.task=Task("section","codex.exec",3,role="statements", options={"paper_batch":True})
        self.store.initialize([self.task])
        self.attempt=aid=self.store.claim(self.task,{})
        self.config={"author_continuation":{"session_id":"self","previous_attempt":"lead"}}
        write_json(root/"request.json",{})
        self.controller={"task":self.task.json(),"context":{"request_sha256":digest({})},
                         "inputs":{"inventory":{"manifest_sha256":"basis"}}}
        work=self.work=root/"work"/aid
        write_json(work/"controller-context.json",self.controller)
        write_json(work/"author-continuation.json",self.config["author_continuation"])
        write_json(work/"execution/receipt.json",{"interrupted":True,"timeout":False,"ended":time.time(),"cwd":str(work)})
        (work/"execution/stdout.jsonl").write_text(json.dumps({"type":"thread.started","thread_id":"self"})+"\n")
        meta={"session_id":"self","sessions":["self"],"completed":False,"synthetic":False,"usage":{}}
        write_json(work/"usage-observation.json",meta)
        write_json(work/"candidate-template.json",{})
        self.plan={"basis":{"template":digest({}),"inventory":"basis","provisional":False}}
        self.plan["basis_sha256"]=digest(self.plan)
        write_json(work/"evidence-plan.json",self.plan)
        write_json(work/"candidate.json",stopped.author_index.starter({}))
        (work/"project").mkdir()
        (work/"project/A.lean").write_text("theorem t : True := trivial")
        (work/"project/lakefile.lean").write_text("build config")
        (work/"project/auth.json").write_text("private")
        self.store.fail(self.task,aid,"stop",interrupted=True,observation=meta)
        self.row=self.store.attempts()[0]

    def test_excludes_configuration_and_requires_an_unsubmitted_same_writer(self):
        item=stopped.proposal(self.store,self.row)
        self.assertEqual(list(item["sources"]),["A.lean"])
        self.assertFalse(item["acceptance_inherited"])
        (self.work/"response.json").write_text("{}")
        with self.assertRaises(ContractError):
            stopped.proposal(self.store,self.row)

    def test_decline_changed_author_or_scope_and_never_edit_current_project(self):
        root=self.store.run
        aid=self.store.claim(self.task,{})
        work=root/"work"/aid
        write_json(work/"controller-context.json",self.controller)
        (work/"project").mkdir()
        (work/"project/A.lean").write_text("untouched")
        logs=[]
        def send(plan,config):
            request={"instructions":""}
            ctx=Context(root,work,aid,config,{},lambda:False,lambda k,v:logs.append(k))
            stopped.offer(ctx,self.task,plan,request)
            return request
        self.assertNotIn("interrupted_statement",send(self.plan,{}))
        self.assertNotIn("interrupted_statement",send({"basis_sha256":"other"},self.config))
        self.assertFalse(send(self.plan,self.config)["interrupted_statement"]["acceptance_inherited"])
        self.assertEqual((work/"project/A.lean").read_text(),"untouched")
        self.assertTrue((work/"interrupted-statement/A.lean.txt").is_file())
        self.assertFalse((work/"candidate.json").exists())

    def test_standalone_author_tool_does_not_open_or_create_a_ledger(self):
        run = self.store.run/"detached"
        ctx = Context(run,run,"standalone",self.config,{},lambda:False,lambda *_:None)
        with patch.object(Store, "transaction", side_effect=AssertionError("Unexpected ledger access")):
            stopped.offer(ctx,self.task,self.plan,{"instructions":""})
        self.assertFalse(run.exists())

    def test_no_links_or_cross_edition_bindings(self):
        (self.work/"project/link.lean").symlink_to(self.work/"project/A.lean")
        with self.assertRaises(ContractError):
            stopped.proposal(self.store,self.row)

