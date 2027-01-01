"""No registry author can edit a source-first reader's disputed role."""
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock,patch

from fixture_support import PAPER,inventory,span
import test_step2_evidence
from mathpaperverifier.components import census_recheck as census, census_references as roles
from mathpaperverifier.components.graph_evidence import ReviewEvidence
from mathpaperverifier.components.graph_review import census_extension
from mathpaperverifier.core.contracts import ContractError,Result,digest,load_json,write_json
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.runtime.branch_reviews import rework_feedback
from mathpaperverifier.runtime.engine import Engine


class ReferenceRecheck(TestCase):
    def test_census_units_cannot_overwrite_a_mandatory_risk_in_either_order(self):
        from mathpaperverifier.core.policy import census_units
        first = dict(id="A", clauses=[], risks=[dict(id="r")], proof_steps=[])
        other = dict(id="A/risk:r", clauses=[], risks=[], proof_steps=[])
        for order in ([first, other], [other, first]):
            with self.assertRaisesRegex(ContractError, "Ambiguous independent census ID"):
                census_units(dict(nodes=order))
        other["id"] = "A/risk:unrelated"
        entries = census_units(dict(nodes=[first, other]))
        self.assertEqual(len(entries), 3)
        self.assertTrue(entries["A/risk:r"]["mandatory"])

    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        view = self.root / "view"
        view.mkdir()
        (view/"paper.tex").write_text(PAPER)
        self.inputs = test_step2_evidence.StepTwoEvidenceTest().inputs(inventory())
        self.inputs["intake"].update(artifact=str(self.root),result={"data":{"view":"view"}})
        self.old = self.inputs["independent_inventory"]
        ref = dict(role="proof",reason="Prior reading",source=span(4),target="prior")
        previous = dict(self.old["result"]["data"],census_kind="source-first/1",
                        references=[ref,dict(ref,source=span(2),target="other")])
        self.old.update(attempt="initial",result=asdict(Result(previous,session_id="original")))
        self.base = previous
        a = PAPER.index(span(4)["excerpt"])
        occurrence = dict(source=span(4),target="prior",start_offset=a,end_offset=a+len(span(4)["excerpt"]),id="ref")
        self.inputs["inventory_checks"]["result"]["data"]["cross_references"] = [
            dict(node="T",candidate=occurrence,resolution={"role":"background"})]
        self.review = {"checks":[dict(item="census-reference:1",aspect="dependency_role",decision="different")],
                       "findings":[dict(node="T",source=span(4))]}
        self.scope = census.recheck_scope(self.inputs,[],references=[1])
        self.new = deepcopy(previous)
        self.new["references"][0].update(role="background",reason="Independent attribution reading.")

    def test_only_a_located_difference_on_this_occurrence_is_routed_once(self):
        self.assertEqual(roles.contested(self.inputs,self.review),[1])
        history = [{"review":{"source_census_recheck":self.scope}}]
        self.assertFalse(roles.contested(self.inputs,self.review,history))
        for sample in (dict(self.review,findings=[]),dict(self.review,findings=[dict(node="T",source=span(3))]),
                       dict(self.review,checks=[dict(self.review["checks"][0],decision="gap")])):
            self.assertFalse(roles.contested(self.inputs,sample))
        source = self.inputs["inventory_checks"]["result"]["data"]["cross_references"]
        source[0]["resolution"]["role"] = "proof"
        self.assertFalse(roles.contested(self.inputs,self.review))
        source[0]["resolution"]["role"] = "background"
        source.append(dict(source[0],candidate=dict(source[0]["candidate"],id="ambiguous")))
        self.assertFalse(roles.contested(self.inputs,self.review))

    def test_number_target_and_every_other_observation_are_frozen(self):
        def validate(candidate):
            return census.validate_supplement(candidate,self.scope,self.old["result"])
        self.assertEqual(validate(self.new),0)
        same = deepcopy(self.new)
        same["references"][0]["role"] = "proof"
        self.assertEqual(validate(same),0)
        for value in (self.base,dict(self.new,references=self.new["references"][1:]),
                      dict(self.new,nodes=self.new["nodes"]+[dict(id="extra",source=span(2))]),
                      dict(self.new,sections=[])):
            with self.assertRaises(ContractError):
                validate(value)
        for idx,key,value in [(1,"role","statement"),(0,"target","other"),(0,"source",span(3)),(0,"reason"," ")]:
            candidate = deepcopy(self.new)
            candidate["references"][idx][key] = value
            with self.assertRaises(ContractError):
                validate(candidate)

    def test_scope_and_lineage_survive_rework_and_receipt_replay(self):
        review = dict(task="graph_review",artifact="checks",manifest={"sha256":"review"},
                      census_conflict_sessions=[digest("reviewer"),digest("author")],source_census_recheck=self.scope)
        history = rework_feedback([{"seq":1,"payload":{"affected":["independent_inventory"],"review":review,
                                              "target":"independent_inventory","reason":"conflicting roles"}}],"independent_inventory")
        ctx = Mock(work=self.root,config={"rework":history})
        submit = Result(self.new,session_id="fresh")
        with patch.object(census,"prior_record",return_value=(self.scope,self.old)):
            census.prepare(ctx)
            prompt = load_json(self.root/"census-recheck.json")
            self.assertFalse(prompt["allowed_lines"])
            self.assertEqual(prompt["reference_targets"],self.scope["reference_targets"])
            self.assertNotIn("census_conflict_sessions",prompt)
            for sid in ["original","author","reviewer"]:
                with self.assertRaises(ContractError):
                    census.bind_supplement(Result(self.new,session_id=sid),ctx)
            census.bind_supplement(submit,ctx)
        submitted = {"result":asdict(submit),"artifact":str(self.root),"manifest":{"files":tree_manifest(self.root)}}
        self.assertFalse(census_extension(self.old,submitted))
        intake = self.scope["intake_sha256"]
        self.assertEqual(roles.verified_reading(self.old,submitted,intake),["census-reference:1"])
        self.assertFalse(roles.verified_reading(self.old,submitted,"wrong"))
        damaged = deepcopy(submitted)
        damaged["result"]["data"]["nodes"][0]["label"] = "changed"
        self.assertFalse(roles.verified_reading(self.old,damaged,intake))
        write_json(self.root/roles.RECEIPT,{"reader":"other"})
        self.assertFalse(roles.verified_reading(self.old,submitted,intake))

    def test_engine_reconstructs_targets_and_all_producers_before_routing(self):
        engine = object.__new__(Engine)
        engine.store = Mock()
        engine.store.completed.return_value = self.inputs
        engine.store.events.return_value = []
        self.inputs["inventory"]["result"].update(session_id="author",prior_producers=["editor"])
        review = dict(task="graph_review",artifact="checks",manifest={"sha256":"review"})
        submitted = Result(dict(self.review,source_census_recheck=self.scope),
                           outcome="needs_revision",rework_category="inventory",
                           session_id="reader",additional_sessions=["peer"],prior_producers=["prior"])
        task = Mock(id="graph_review",component="codex.exec")
        self.assertTrue(engine.rework(task,submitted,review))
        engine.store.invalidate.assert_called_once()
        self.assertEqual(engine.store.invalidate.call_args.args[0],"independent_inventory")
        history = rework_feedback([{"seq":1,"payload":{"affected":["independent_inventory"],
                    "review":engine.store.invalidate.call_args.kwargs["review"],
                    "target":"independent_inventory","reason":"conflicting roles"}}],"independent_inventory")
        payload = history[0]["review"]
        self.assertEqual(payload["source_census_recheck"],self.scope)
        self.assertEqual(payload["census_conflict_sessions"],
                         sorted(map(digest,["author","editor","reader","peer","prior"])))
        self.assertFalse(roles.contested(self.inputs,self.review,history))
        for case in (dict(self.review,findings=[]),dict(self.review,checks=[])):
            submitted.data = dict(case,source_census_recheck=self.scope)
            with self.assertRaisesRegex(ContractError,"located independent"):
                engine.rework(task,submitted,dict(review))
        engine.store.invalidate.assert_called_once()

    def test_all_consumers_are_reopened_after_a_revision(self):
        ev = ReviewEvidence(self.inputs)
        owners = {("T","dependencies"):"T",("D","inventory"):"D",("T/ref","dependency_role"):"T"}
        key = ("census-reference:1","dependency_role")
        force = roles.affected([key[0]],ev,ev,set(owners)|{key},owners,owners)
        self.assertEqual(force,{key,("T","dependencies"),("T/ref","dependency_role"),("task_scope","coverage")})
        self.assertIsNone(roles.affected(["census-reference:2"],ev,ev,set(owners),owners,owners))
