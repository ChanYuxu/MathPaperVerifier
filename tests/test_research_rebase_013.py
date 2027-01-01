"""No model calls. A registry return invalidates judgments but can keep primary research."""
import copy
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock
from mathpaperverifier.components.literature_draft import stage_rebased_search
from mathpaperverifier.core.contracts import ContractError, Task, digest, load_json, write_json
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.pipeline import controller, planning
from mathpaperverifier.workflow import paper_tasks
from mathpaperverifier.readmodel import selection


class ResearchRebase(TestCase):
    def setUp(self):
        self.run = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.work = self.run / "new"
        self.work.mkdir()
        self.records = {}
        self.script = dict(execution="pipelined", check_novelty=True, novelty_mode="research")
        self.intake = dict(attempt="edition-1", manifest=dict(sha256="same"))
        paper = dict(contributions=[dict(id="c", claim="base")], problems=[], nodes=[dict(id="n")],
                     references=[dict(use="x", target="y")])
        old = self.publish("inventory", paper, intake=self.intake)
        new = copy.deepcopy(paper)
        new["nodes"].append(dict(id="added"))
        new["references"][0]["target"] = "z"
        self.current = dict(attempt="new-registry", result=dict(data=new))
        checks = self.publish("inventory_checks", {}, intake=self.intake, inventory=old)
        self.prior = self.publish("literature", dict(claims=[], comparisons=[], searches=[dict(query="base")],
                                       problem_reviews=[dict(source=dict(file="sources/paper.pdf"))]),
                                  intake=self.intake, inventory=old, inventory_checks=checks)
        review = self.publish("graph_review", dict(findings=[dict(id="a",kind="literature",claim="exact"),
                                                            dict(id="b",kind="inventory",claim="other")]),
                              intake=self.intake, inventory=old)
        self.event = dict(target="inventory", reopened={k:dict(attempt=v["attempt"], state="done")
                              for k,v in self.records.items() if k!="graph_review"},
                          review=dict(artifact=review["artifact"], task="graph_review",
                                      manifest=dict(sha256=review["manifest"]["sha256"])))
        self.store = SimpleNamespace(rework_instructions=lambda:[dict(payload=self.event)],
                                     committed_attempt=self.records.get,
                                     revision_submission=lambda ident,name:self.records[ident])
        self.context = SimpleNamespace(run=self.run, work=self.work, config=self.script,
                                       inputs=dict(intake=self.intake,inventory=self.current),emit=Mock())

    def publish(self, name, candidate, **inputs):
        root = self.run/"artifacts"/name
        root.mkdir(parents=True)
        if name == "literature":
            (root/"sources").mkdir()
            (root/"sources/paper.pdf").write_bytes(b"%PDF-1.4")
            (root/"execution").mkdir()
            (root/"execution/notes.txt").write_text("private")
        write_json(root/"controller-context.json", dict(task=dict(id=name,role=name),inputs={
                   k:dict(attempt=v["attempt"],manifest_sha256=v["manifest"]["sha256"]) for k,v in inputs.items()}))
        result = dict(data=candidate, outcome="complete", session_id="fixture-only-"+name, synthetic=False)
        write_json(root/"component-result.json",result)
        files = tree_manifest(root)
        self.records[name] = dict(attempt=name,artifact=str(root),result=result,
                                  manifest=dict(files=files,sha256=digest(files)))
        return self.records[name]

    def offer(self):
        return stage_rebased_search(self.context,store=self.store)

    def test_search_and_attached_objections_only(self):
        original = copy.deepcopy(self.prior)
        note = self.offer()
        self.assertFalse(note["verdict_inherited"] or note["comparison_projects_inherited"])
        self.assertEqual(note["changes"]["nodes"],["added"])
        self.assertEqual(note["changes"]["references"],["x"])
        self.assertEqual(note["queries"],1)
        candidate = load_json(self.work/note["candidate"])
        source = self.work/candidate["problem_reviews"][0]["source"]["file"]
        self.assertEqual(source.parent.name,"history-documents")
        self.assertEqual(source.read_bytes(),b"%PDF-1.4")
        self.assertNotIn("execution",[p.name for p in self.work.iterdir()])
        self.assertEqual([i["id"] for i in load_json(self.work/note["attention"])],["a"])
        self.assertEqual(self.prior,original)
        source.write_bytes(b"edited")
        self.assertEqual((Path(self.prior["artifact"])/"sources/paper.pdf").read_bytes(),b"%PDF-1.4")

    def test_reject_changed_primary_bytes_and_objections(self):
        path=Path(self.prior["artifact"])/"sources/paper.pdf"
        original=path.read_bytes()
        path.write_bytes(b"forged")
        with self.assertRaises(ContractError):
            self.offer()
        path.write_bytes(original)
        self.event["review"]["manifest"]["sha256"]="wrong"
        with self.assertRaises(ContractError):
            self.offer()
        self.assertFalse(list(self.work.iterdir()))

    def test_only_untrusted_drafts_from_the_same_edition_and_scope(self):
        for change in [dict(check_novelty=False),dict(execution="legacy"),dict(novelty_mode="formal")]:
            self.context.config = dict(self.script,**change)
            self.assertIsNone(self.offer())
        self.context.config = self.script
        self.context.inputs["intake"]=dict(self.intake,attempt="other")
        self.assertIsNone(self.offer())
        self.context.inputs["intake"]=self.intake
        self.prior["result"]["synthetic"]=True
        self.assertIsNone(self.offer())
        self.prior["result"]["synthetic"]=False
        self.prior["result"]["data"]["comparisons"]=[dict(project="lean")]
        self.assertIsNone(self.offer())
        self.assertFalse(list(self.work.iterdir()))

    def test_early_research_final_reader_waits_for_stable_scope_only(self):
        tasks=controller.tasks_for_mode(paper_tasks(scheduled_reviews=True),self.script)
        lit=next(t for t in tasks if t.id=="literature")
        review=next(t for t in tasks if t.id=="final_review/literature")
        self.assertNotIn("graph_review",review.dependencies)
        self.assertEqual(controller.select([lit,review],self.script,{},'delivery'),[lit])
        self.assertEqual(controller.select([review],self.script,{"graph_review"},'delivery'),[review])
        self.assertEqual(planning.summary(tasks)["scheduling_only"][review.id],"graph_review")
        self.assertEqual(planning.summary(tasks)["on_return_only"][lit.id],"graph_review")
        for generation in [1,2,3]:
            self.assertEqual(controller.select([lit,review],self.script,{},'delivery',
                                               generations={lit.id:generation}),[])
            self.assertEqual(controller.select([lit,review],self.script,{"graph_review"},'delivery',
                                               generations={lit.id:generation}),[lit,review])
        with self.assertRaises(ContractError):
            planning.validate_tasks([Task("a","c",3,options={"phase_gate":"unknown"})],Mock())
        with self.assertRaises(ContractError):
            planning.validate_tasks([Task("a","c",3,options={"phase_gate":"b"}),Task("b","c",3,("a",))],Mock())

    def test_early_receipt_is_excluded_from_final_evidence_selection(self):
        def ids(*keys):
            return selection(self.run, jobs=[dict(id=k,state="done",spec={"options":{},"component":"component"},
                                                   artifact_manifest={"sha256":k}) for k in keys])[0]
        self.assertEqual(ids("citation_sources","inventory"),{"citation_sources","inventory"})
        self.assertEqual(ids("citation_sources","inventory","citations"),{"inventory","citations"})
        self.assertEqual(ids("citation_sources","delivery"),{"delivery"})
