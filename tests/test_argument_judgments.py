"""Independent positive conclusions must still reconstruct the full review."""
from copy import deepcopy
from itertools import permutations
from unittest import TestCase

import test_argument_review
import test_source_arguments
from fixture_support import span
from mathpaperverifier.components import argument_judgment as cases, argument_review as ar
from mathpaperverifier.components import author_sites, graph_author
from mathpaperverifier.core.contracts import ContractError, load_json, write_json


class JudgmentTests(TestCase):
    def setUp(self):
        self.f = f = test_argument_review.ArgumentReviewTest()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.prepare()
        self.parts = [(1, 1), (2, "Both clauses are registered."),
                      ([3, 4], "def:source", "statement", 1, "The independent occurrence is in T."),
                      (5, ["another"], 2), (6, ["local:reflexivity"], 3, "The second witness.")]
        self.facts = ["The displayed domain uses D.", "First clause is explicit.", "Second clause is explicit."]

    def reviewer(self):
        f = self.f
        r = graph_author.Review.__new__(graph_author.Review)
        r.root = f.work
        r.binding = load_json(f.work/"census-matching.json")
        r.names = {1:"T"}
        r.rows = {r["id"]:r for r in f.index["rows"]}
        r.data = {**deepcopy(f.payload), "checks":[], "argument_reviews":[]}
        return r

    def answer(self):
        r = self.reviewer()
        r.justify(1, 1, "consistent", self.facts, self.parts)
        self.assertFalse(r.rows)
        return r.data

    def test_one_argument_six_explicit_consequences(self):
        f = self.f
        a = self.answer()
        self.assertTrue(f.preflight(a)["ok"])
        out, answers = f.run_wire(a)
        self.assertEqual(len(out["checks"]),6)
        self.assertEqual({r["reason"] for r in out["matches"]}, {self.facts[1],"The second witness."})
        reasons = {(r["item"],r["aspect"]):r["reason"] for r in out["checks"]}
        for key, i in f.ids.items():
            if i in [1,3]:
                self.assertEqual(reasons[key], self.facts[0])
            if i == 4:
                self.assertIn("independent occurrence",reasons[key])
        rec = ar.receipt(f.packet,answers,f.index,"synthetic")
        self.assertEqual(rec["counts"],dict(questions=1,checks=6,individual=0))
        self.assertEqual(rec["joint"][0]["answer"]["reason"]," ".join(self.facts))

    def test_move_disputed_clause_out_of_positive_argument(self):
        f = self.f
        r = self.reviewer()
        r.justify(1,"T","consistent",self.facts[:2],self.parts[:-1])
        self.assertEqual(set(r.rows),{6})
        r.match(6,"gap","The second clause requires an extra hypothesis.","T",["local:reflexivity"])
        r.data.update(verdict="needs_revision",findings=[dict(id="gap",node="T",kind="inventory",
            scope="source",component=None,step=None,use=None,contribution=None,source=span(3),
            certificate=None,claim="Missing hypothesis.")])
        out, answers = f.run_wire(r.data)
        self.assertEqual(sum(r["decision"]=="gap" for r in out["checks"]),1)
        self.assertEqual(out["findings"],r.data["findings"])
        self.assertNotIn(6,answers[0]["ids"])
        self.assertTrue(f.preflight(r.data)["ok"])

    def test_reject_wrong_owner_witness_disposition_reference_and_reuse(self):
        for change in [
            lambda a:a.update(owner="D"),lambda a:a.update(case=2),lambda a:a.update(group=1),
            lambda a:a.update(decision="gap"),lambda a:a.update(reason=" "),lambda a:a["ids"].reverse(),
            lambda a:a["parts"].pop(),lambda a:a["parts"][0].update(evidence=" "),
            lambda a:a["parts"][2].update(role="proof"),lambda a:a["parts"][2].update(target="def:other"),
            lambda a:a["parts"][2].update(second=" "),lambda a:a["parts"][2].update(ids=[3]),
            lambda a:a["parts"][3].update(checks=["missing"]),lambda a:a["parts"][3].update(checks=[]),
            lambda a:a["parts"][3].update(checks=["local:reflexivity"]),
            lambda a:a["parts"][4].update(mapping=" ") ]:
            a=self.answer()
            change(a["argument_reviews"][0])
            with self.subTest(change=change),self.assertRaises(ContractError):
                self.f.preflight(a)
        a=self.answer()
        a["checks"].append([1,"consistent","duplicate"])
        with self.assertRaises(ContractError):
            self.f.run_wire(a)
        b=load_json(self.f.work/"census-matching.json")
        b["retained_sibling_checks"]={"T/clause:T:claim":{"sibling":["another"]}}
        write_json(self.f.work/"census-matching.json",b)
        with self.assertRaises(ContractError):
            self.f.preflight(self.answer())

    def test_bad_helper_call_is_atomic_and_no_stale_table(self):
        r=self.reviewer()
        for parts in [self.parts[1:], self.parts*2, [(1,1)], [(1,1),(2,0)], [(1,1),(2,4)],
                      [(1,1),([3],"def:source","statement",1)], [(1,1),(5,["unknown"],2)]]:
            with self.assertRaises(ValueError):
                r.justify(1,"T","consistent",self.facts,parts)
            self.assertEqual(len(r.rows),6)
        write_json(self.f.work/ar.PACKET,{})
        with self.assertRaises(ValueError):
            r.justify(1,"T","consistent",self.facts,self.parts)

    def test_changed_context_requires_same_witness_and_no_dispute(self):
        f=self.f
        args=ar.Arguments(f.inputs)
        keys={i:k for k,i in f.ids.items()}
        old={i:(7,dict(previous=dict(item=k,aspect=a,decision="consistent"),guards=[]))
             for i,(k,a) in keys.items()}
        old[5][1]["previous_match"]=dict(observed=keys[5][0][7:],node="T",checks=["another"])
        old[6][1]["previous_match"]=dict(observed=keys[6][0][7:],node="T",checks=["local:reflexivity"])
        def plan(scope="source-1"):
            return cases.plan(args,f.packet["cards"],keys,old,scope)
        self.assertEqual(plan("adjudication"),[])
        current=plan()[0]
        self.assertEqual(cases.members(current),set(keys))
        answer=dict(self.answer()["argument_reviews"][0],group=7)
        def expand():
            cases.lower(answer,{1:current},{r["id"]:r for r in f.index["rows"]},
                        {i:v for i,(_,v) in old.items()},dict(checks=[],census_matches=[]))
        expand()
        old[6][1]["previous_match"]["checks"]=["another"]
        with self.assertRaises(ContractError):
            expand()
        for flag in ["alternative","owner_review","reopened_roles"]:
            old[5][1][flag]=True
            self.assertNotIn(5,cases.members(plan()[0]))
            old[5][1].pop(flag)
        old[1][1]["guards"]=["objection"]
        self.assertTrue({1,3,4}.isdisjoint(cases.members(plan()[0])))

    def test_conflicting_reference_never_becomes_a_singleton(self):
        self.f.refs[0]["resolution"]["role"]="proof"
        self.assertEqual(self.f.plan()["cases"][0]["references"],[])


class FirstDeliveryTests(TestCase):
    def test_exhaustive_three_by_three_witness(self):
        for mask in range(512):
            edges={i:[j for j in range(3) if mask&(1<<(3*i+j))] for i in range(3)}
            optimum=max(sum(k in edges[i] for i,k in enumerate(p)) for p in permutations(range(3)))
            hint=author_sites.deficit(edges)
            if optimum==3:
                self.assertIsNone(hint)
            else:
                neighborhood={k for i in hint["clauses"] for k in edges[i]}
                self.assertEqual(hint["available"],sorted(neighborhood))
                self.assertEqual(hint["shortfall"],3-optimum)
                self.assertEqual(hint["shortfall"],len(hint["clauses"])-len(neighborhood))

    def test_named_outputs_do_not_grant_permissions_to_siblings(self):
        t=test_source_arguments.ArgumentTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        n=t.n
        uses=[n.consume("h","n","Apply hypothesis",direct=[],goals=["left","right"]),
              n.consume(n.use("D","Expand",kind="definition"),"D",direct=["D"],goals=["right"])]
        outputs=[("left",4,"Lower",[]),("right",4,"Upper",[])]
        before=deepcopy(t.r.data)
        for wrong in [outputs[:1],outputs*2,[("other",4,"Other",[]),*outputs]]:
            with self.assertRaises(ValueError):
                n.derive("s",4,"bounds",uses=uses,outputs=wrong)
            self.assertEqual(before,t.r.data)
        names=n.derive("s",4,"bounds",uses=uses,outputs=outputs)
        permissions={c["id"]:c["allowed_dependencies"] for c in n.row["required_checks"]}
        self.assertEqual(permissions[names["left"]],[])
        self.assertEqual(permissions[names["right"]],["D"])
        self.assertEqual(n.row["proof_steps"][0]["input_uses"][1]["goals"],[names["right"]])

    def test_precise_locations_survive_repeated_text_and_ambiguous_owners(self):
        from test_source_coverage import SourceCoverageTest, passage
        ctx=SourceCoverageTest()
        ctx.setUp()
        self.addCleanup(ctx.doCleanups)
        first,second=passage("a→b"),passage("a→b",4)
        full=passage("a→b a→b")
        t=dict(id="T",source=full,required_checks=[
            dict(id="a",kind="statement_clause",source=first),
            dict(id="b",kind="statement_clause",source=first)])
        ref=dict(node="T",source=first,target="X",role="statement")
        inv=dict(nodes=[t],references=[ref])
        observation=dict(id="obs",source=full,clauses=[dict(id="A",source=first),dict(id="B",source=second)])
        refs=[dict(target="X",role="proof",source=second)]
        census=dict(nodes=[observation],references=refs)
        previous=deepcopy([inv,census])
        result=author_sites.compare(inv,census,ctx.root,{})
        self.assertEqual(previous,[inv,census])
        self.assertTrue(result["advisory_only"])
        self.assertEqual([s["rule"] for s in result["sites"]],["distinct_clauses"])
        self.assertEqual(result["sites"][0]["clauses"],["B"])
        t["required_checks"][1]["source"]=second
        self.assertFalse(author_sites.compare(inv,census,ctx.root,{})["sites"])
        refs[0]["source"]=first
        self.assertEqual(author_sites.compare(inv,census,ctx.root,{})["sites"][0]["rule"],"reference_role")
        inv["references"].append(dict(ref,node="S"))
        inv["nodes"].append(dict(t,id="S"))
        t["required_checks"].pop()
        self.assertFalse(author_sites.compare(inv,census,ctx.root,{})["sites"])

    def test_mixed_risks_and_inferences_remain_advisory(self):
        from test_source_coverage import SourceCoverageTest, passage
        ctx=SourceCoverageTest()
        ctx.setUp()
        self.addCleanup(ctx.doCleanups)
        first,second=passage("a→b"),passage("a→b",4)
        full=passage("a→b a→b")
        checks=[dict(id="a",kind="proof_step",step="s",source=first)]
        owner=dict(id="T",source=full,required_checks=checks,proof_steps=[dict(id="s",source=full)])
        obs=dict(id="obs",source=full,risks=[dict(id="R",kind="boundary",source=second)],
                 proof_steps=[dict(id="1",source=first),dict(id="2",source=second)])
        def review():
            return author_sites.compare(dict(nodes=[owner]),dict(nodes=[obs]),ctx.root,{"obs":owner})
        r=review()
        self.assertEqual({q["rule"] for q in r["sites"]},{"local_risk","inference_outputs"})
        from mathpaperverifier.components.source_author import Registry
        reg=Registry.__new__(Registry)
        report=dict(independent_census_preview=dict(author_sites=r))
        self.assertEqual(reg.pressure(report,"T"),r["sites"])
        self.assertFalse(reg.pressure(report,"Z"))
        self.assertFalse(reg.pressure({}))
        checks.append(dict(id="b",kind="representative_instance",step="s",source=second))
        self.assertFalse(review()["sites"])
