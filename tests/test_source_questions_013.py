"""A source-only supplement must be traceable even without any historical comparison."""
from dataclasses import asdict
from pathlib import Path
import tempfile
import unittest

from mathpaperverifier.core.contracts import ContractError, Result, Task, write_json
from mathpaperverifier.core.files import freeze_tree
from mathpaperverifier.core.policy import challenge_evidence
from mathpaperverifier.core.store import Store
from mathpaperverifier.runtime import source_questions as sq
from mathpaperverifier.runtime.pending_evidence import supplement_requirements


class SourceQuestions(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store=Store(self.root)
        self.tasks={k:Task(k,"fixture",4)for k in ("inventory","intake","proof_checks","citations",sq.READER)}
        self.store.initialize(list(self.tasks.values()))
        self.refs={}
        self.uses=[dict(id=name,external="journal",node=node,
                        source={"file":"draft.tex","start_line":n,"end_line":n,"excerpt":"do not copy"})
                   for name,node,n in [("u","N",3),("v","M",9)]]
        self.submit("inventory",dict(citation_uses=self.uses))
        self.submit("intake",{})
        self.submit("proof_checks",{})

    def submit(self,name,data,blocked=False):
        task=self.tasks[name]
        result=Result(data,session_id="test-"+name,outcome="blocked"if blocked else "complete")
        attempt=self.store.claim(task,self.refs)
        where=self.root/"work"/attempt
        write_json(where/"component-result.json",asdict(result))
        write_json(where/"controller-context.json",{"inputs":self.refs,"task":task.json()})
        artifact=Path("artifacts")/attempt
        manifest=freeze_tree(where,self.root/artifact)
        self.store.commit(task,attempt,result,str(artifact),manifest)
        self.refs[name]={"attempt":attempt,"manifest_sha256":manifest["sha256"]}
        return self.root/artifact

    def display(self):
        return sq.notice(self.store,self.store.jobs(with_results=False,manifest_summary=True),
                         self.store.completed(only={"inventory"},manifest_summary=True)["inventory"])

    def test_unavailable_author_document_does_not_borrow_a_prior_verdict(self):
        folder=self.submit("citations",{"uses":[{"id":"u","external":"journal","source_status":"unavailable",
                        "reason":"Edition not available."},{"id":"v","external":"journal","source_status":"verified"}]},True)
        record=self.display()
        self.assertFalse(record["accepted"])
        self.assertNotIn("excerpt",record["pending"][0]["source"])
        expected,needed,receipt=supplement_requirements(self.root,"N")
        self.assertEqual((expected,needed),([],[{"item":"u","external":"journal","node":"N"}]))
        self.assertEqual(receipt,record["manifest_sha256"])
        self.assertEqual(supplement_requirements(self.root,"M"),([],[],None))
        (folder/"component-result.json").write_text("{}")
        self.assertIsNone(self.display())
        with self.assertRaises(ContractError):
            supplement_requirements(self.root,"N")

    def test_only_the_outstanding_source_aspect_reappears(self):
        self.submit("citations",{})
        checks=[{"aspect":aspect,"item":item,"decision":decision,"reason":"checked"}
                for item,aspect,decision in [("v","citation_source","unresolved"),("v","citation","unresolved"),
                                              ("u","citation_source","consistent")]]
        self.submit(sq.READER,{"checks":checks},True)
        self.assertEqual([x["item"]for x in self.display()["pending"]],["v"])
        self.assertEqual(supplement_requirements(self.root,"N"),([],[],None))
        self.assertEqual(supplement_requirements(self.root,"M")[1][0]["item"],"v")
        with self.assertRaises(ContractError):
            sq.rows(sq.READER,{"checks":[checks[0],checks[0]]},{"citation_uses":self.uses})

    def test_source_without_historical_search_requires_its_own_new_review(self):
        source={"node":"N","item":"u","external":"journal"}
        issue={"node":"N","parent_binding":"fixed","intent":"supplement","related_citations":[source]}
        def packet(checks):
            return {"attempt":"new","manifest":{"sha256":"record"},"result":{"data":{"checks":checks}}}
        def answer(i,a):
            return dict(item=i,aspect=a,decision="consistent",reason="direct comparison")
        inputs={"inventory":{"result":{"data":{"nodes":[{"id":"N","scope_role":"target","kind":"definition"}],
                                              "citation_uses":self.uses}}},
                "statement_review":packet([answer("N","direct"),answer("N","round_trip")]),
                "citations":packet([]),"final_review":packet([])}
        read=lambda:challenge_evidence(inputs,issue)
        self.assertIn("final_review/u/citation_source",read()["missing"])
        check=answer("u","citation_source")
        inputs["final_review"]=packet([check])
        self.assertFalse(read()["missing"])
        self.assertNotIn("historical_comparison",read()["judgments"])
        check["decision"]="not_applicable"
        self.assertTrue(read()["missing"])
        check["decision"]="consistent"
        inputs["final_review"]["result"]["origin"]={"kind":"inherited"}
        self.assertIn("final_review/fresh_source",read()["missing"])

