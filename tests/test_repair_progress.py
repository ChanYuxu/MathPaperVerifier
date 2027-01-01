"""Controller-only replays. No network, model calls or manuscript publication."""
from pathlib import Path
import tempfile
from unittest import TestCase

from fixture_support import span
import test_graph_disputes
import test_research_rebase_013
from mathpaperverifier.core import disputes
from mathpaperverifier.core.contracts import ContractError, Result, Task, digest
from mathpaperverifier.core.obligations import inference_plan, inference_receipt
from mathpaperverifier.core.policy import data
from mathpaperverifier.core.registry_disputes import registry_route, review_route
from mathpaperverifier.core.repair_progress import census_progress, machine_progress
from mathpaperverifier.core.store import Store


class Progress(TestCase):
    def setUp(self):
        self.g = g = test_graph_disputes.GraphReturns()
        g.setUp()
        self.addCleanup(g.doCleanups)
        self.x = g.inputs
        self.x["intake"]["manifest"] = {"sha256":"frozen"}
        self.inv = data(self.x, "inventory")
        self.t = self.inv["nodes"][1]
        self.f = dict(g.review["findings"][0], step="s1")

    def review(self, last, *fs):
        rows = disputes.issues("graph_review", {"findings":fs}, evidence={"T":digest(self.t)})
        return review_route(last, self.x, fs, rows)

    def test_unknown_history_cannot_hide_known_findings(self):
        other = dict(self.f, kind="literature", contribution="C")
        first = self.review({}, self.f, other)
        self.assertEqual(first["unlocated_findings"], [digest(other)])
        second = dict(self.f, step=None, scope="source", source=span(3))
        self.assertEqual(self.review(dict(first, returns=1),second)["action"], "revise")
        self.assertEqual(self.review(first,self.f)["action"],"adjudicate")
        route = registry_route({}, self.x, [self.f, other])
        self.assertEqual(len(route["registry_repairs"]),1)
        self.assertEqual(registry_route(route,self.x,[second])["action"],"revise")
        self.assertEqual(registry_route(route,self.x,[self.f,other])["action"],"hold")

    def test_cross_reference_needs_one_actual_owner(self):
        rows = data(self.x,"inventory_checks")["cross_references"] = [
            dict(node="T",candidate=dict(id="ref:1",target="lem:lift"),resolution=dict(role="proof"))]
        def missing(use):
            return self.review({},dict(self.f,use=use))["unlocated_findings"]
        self.assertFalse(missing("lem:lift"))
        self.assertFalse(missing("ref:1"))
        rows.append(dict(rows[0],candidate=dict(id="ref:2",target="lem:lift")))
        self.assertTrue(missing("lem:lift"))
        self.assertTrue(missing("ref:3"))

    def test_same_line_verified_clause_siblings_and_renamed_alias(self):
        def clause(key, word):
            return dict(self.f, step=None, scope="component", component=key,
                        source=dict(span(3),excerpt=word))
        a,b = clause("a","Every"),clause("b","natural")
        self.t["clauses"] = [dict(id=f["component"], source=f["source"]) for f in (a,b)]
        first = registry_route({},self.x,[a])
        self.assertEqual(registry_route(first,self.x,[b])["action"],"revise")
        self.t["clauses"][0]["id"] = "new"
        self.assertEqual(registry_route(first,self.x,[dict(a,component="new")])["action"],"hold")

    def test_unrelated_list_order_and_reference_comments_are_not_repairs(self):
        self.t["required_checks"].append(dict(id="other",kind="statement_clause",step=None))
        self.inv["premises"].append(dict(id="p",claim="A",node="T"))
        self.t["proof_steps"][0]["premises"]=["p"]
        prior = self.review({},self.f)
        self.t["required_checks"].reverse()
        self.assertEqual(self.review(prior,self.f)["trigger"],"same_obligation")
        self.inv["premises"][0]["claim"]="B"
        self.assertEqual(self.review(prior,self.f)["site_changes"]["changed"],1)
        f = dict(self.f, step=None,scope="source")
        self.inv["references"] = [dict(node="T",target="one",role="statement",source=span(2))]
        first = registry_route({},self.x,[f])
        self.inv["references"][0]["reason"]="only a new description"
        self.assertEqual(registry_route(first,self.x,[f])["action"],"hold")
        self.t["sources"] = [dict(role="context",span=span(2))]
        self.assertEqual(registry_route(first,self.x,[f])["action"],"revise")

    def test_repeat_is_retained_while_new_site_is_dispatched(self):
        old = registry_route({},self.x,[self.f])
        fresh = dict(self.f, id="other",step=None,scope="source",source=span(3))
        review = dict(self.g.review,findings=[self.f,fresh])
        result,receipt=self.g.submit(Result(review,session_id="judge"),dict(self.g.prior,**old),True)
        self.assertEqual((result.outcome,receipt["trigger"]),("needs_revision","split_revision"))
        self.assertEqual(receipt["deferred_registry"],[digest(self.f)])
        self.assertEqual(result.data["findings"],[self.f,fresh])
        checks = [dict(item="T",aspect=a,decision="valid",reason="The current owner was rechecked.")
                  for a in ("inventory","dependencies")]
        for records, reviewer, status in [(checks[:1],"other","blocked"),(checks,"judge","blocked"),
                                          (checks,"independent","complete")]:
            answer,record = self.g.submit(Result(dict(checks=records,verdict="passed"),session_id=reviewer),receipt)
            self.assertEqual(answer.outcome,status)
            self.assertEqual("pending_registry" in record,status=="blocked")

    def test_census_limits_repeat_not_paper_length(self):
        current = {}
        for i in range(1,5):
            query = dict(scope_sha256=str(i),intake_sha256="frozen",passages=[dict(source=span(i),node="n")])
            current = census_progress(current,query)
            self.assertEqual(current["action"],"revise")
        query["passages"][0]["node"]="renamed"
        self.assertEqual(census_progress(current,query)["action"],"hold")

    def test_changed_faults_and_oscillation(self):
        last = {}
        for index in (1,2,3,4,1,2,1):
            rows=disputes.issues("proof_checks",{},evidence={"*":index})
            last=machine_progress(rows,last)
            self.assertEqual(last["action"],"hold" if len(next(iter(last["fault_history"].values())))==7 else "revise")

    def test_held_judgment_requires_a_real_dispute(self):
        held = dict(self.g.prior, action="hold",adjudication_required=True)
        self.assertTrue(disputes.adjudication_request(held))
        for change in (dict(issues=[]),dict(action="closed"),dict(adjudication_required=False)):
            self.assertFalse(disputes.adjudication_request(dict(held,**change)))

    def test_grouped_review_binds_all_uncovered_steps_without_a_new_worker(self):
        self.t["required_checks"].clear()
        self.t["proof_steps"].append(dict(self.t["proof_steps"][0],id="s2"))
        plan=inference_plan(self.inv)
        row = dict(item="T",aspect="dependencies",decision="valid",reason="Both use the same construction.")
        bound=inference_receipt(plan,[row])
        self.assertEqual(bound["groups"][0]["steps"],["s1","s2"])
        self.assertEqual(bound["groups"][0]["review_sha256"],digest(row))
        for rows in ([],[dict(row,reason="")],[dict(row,decision="not_applicable")]):
            with self.assertRaises(ContractError):
                inference_receipt(plan,rows)


class SearchDrain(TestCase):
    def setUp(self):
        self.store=Store(Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.task=Task("literature","worker",4,("inventory",),"literature",{"revision_gate":"graph_review"})
        self.store.initialize([Task("inventory","worker",2),self.task,Task("final","check",5,("literature",))])
        self.aid=self.store.claim(self.task,{})
        self.store.invalidate("inventory","correct source")
        self.store.invalidate("inventory","different owner")

    def test_detached_attempt_can_never_complete_the_current_job(self):
        self.assertTrue(self.store.attempt_current("literature",self.aid))
        self.assertFalse(self.store.commit(self.task,self.aid,Result({},session_id="test",synthetic=True),
                                           "saved",{"sha256":"hash","files":{}}))
        self.assertNotIn("literature",self.store.completed())
        self.assertTrue(self.store.committed_attempt(self.aid))
        self.assertEqual(self.store.jobs(only={"literature"})[0]["generation"],1)
        self.assertEqual([e["payload"].get("research_only") for e in self.store.events(kind="rework")],
                         [self.aid,None])

    def test_cancelled_search_does_not_halt_revision(self):
        self.assertFalse(self.store.fail(self.task,self.aid,"failed"))
        self.assertEqual(self.store.jobs(only={"literature"})[0]["state"],"pending")
        self.assertFalse(self.store.committed_attempt(self.aid))

    def test_restart_cannot_bypass_revision_gate(self):
        self.store.recover()
        row=self.store.jobs(only={"literature"})[0]
        self.assertEqual((row["state"], row["generation"]),("pending",1))
        self.assertFalse(self.store.attempt_current("literature",self.aid))

    def test_only_archived_documents_are_offered(self):
        f=test_research_rebase_013.ResearchRebase()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.event["reopened"]["literature"]["state"]="running"
        self.assertIsNone(f.offer())
        f.event["research_only"]="literature"
        note=f.offer()
        self.assertEqual(note["queries"],1)
        self.assertFalse(note["verdict_inherited"])


class Recovery(TestCase):
    def test_failed_scoped_answer_requires_new_full_judgment_and_bound_repair(self):
        import test_graph_adjudication
        from dataclasses import asdict
        from types import SimpleNamespace
        from mathpaperverifier.components import graph_continuity
        from mathpaperverifier.core.contracts import load_json, write_json
        from mathpaperverifier.core.files import tree_manifest

        fixture = test_graph_adjudication.Planner()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        prior = dict(fixture.request, action="hold", adjudication_required=True,
                     reason="Incomplete earlier answer.")
        # The failed scoped answer must not enable any retained decisions.
        fixture.request = prior
        self.assertIsNone(fixture.plan())
        work = fixture.root / "recovered"
        write_json(work/"dispute-request.json",prior)
        write_json(work/"controller-context.json",dict(task={"id":"graph_review"},inputs=fixture.refs))
        answer = dict(attempt="before", decisions=[dict(id="D1",decision="confirmed_finding",
                       evidence="paper.tex line 4", reason="Missing premise", effect="Repair the registry.")])
        write_json(work/"adjudication.json",answer)
        sid = "fixture-new-reader"
        write_json(work/"usage-observation.json",dict(completed=True,synthetic=False,sessions=[sid]))
        candidate = dict(fixture.parent["result"]["data"],verdict="completed_with_findings")
        ctx = SimpleNamespace(attempt="recovered",work=work,inputs=fixture.inputs,config={"adjudication":prior})
        result = disputes.conclude(Task("graph_review","fixture",2,role="graph_review"),ctx,
                                   Result(candidate,session_id=sid),prior,fixture.refs)
        record = load_json(work/"revision-decision.json")
        self.assertEqual(record["action"],"revise",record.get("reason"))
        self.assertEqual(result.outcome,"needs_revision")
        write_json(work/"component-result.json",asdict(result))
        def read_held():
            entries=tree_manifest(work)
            fixture.parent = dict(artifact=str(work),attempt="recovered",result=asdict(result),
                                  manifest=dict(files=entries,sha256=digest(entries)))
            fixture.revision_submission = lambda ident,job: fixture.parent
            return graph_continuity.validated_adjudication(fixture,"recovered")
        restored = read_held()
        self.assertEqual(restored["adjudication"]["outcome"],"needs_revision")
        self.assertNotIn("retained_checks",restored["adjudication"])
        write_json(work/"dispute-request.json",dict(prior,adjudication_required=False))
        with self.assertRaises(ContractError):
            read_held()
