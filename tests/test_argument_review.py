"""Real controller, disposable synthetic evidence, no native process or verdict."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import importlib.util
import json
import unittest
from unittest.mock import patch

from fixture_support import PAPER, inventory, span
import test_step2_evidence
from mathpaperverifier.components import argument_book as book, argument_review as ar, codex
from mathpaperverifier.components import graph_progress, graph_review as graph, graph_delta, review_transport as wire
from mathpaperverifier.core.contracts import Context, ContractError, Task, digest, load_json, write_json
from mathpaperverifier.core.policy import graph_match_binding
from mathpaperverifier.core.schemas import SCHEMAS, validate
from mathpaperverifier.core.source import tex_references
from mathpaperverifier.project import normalized_request


class ArgumentReviewTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.work = Path(scratch.name)
        view = self.work/"view"
        view.mkdir()
        (view/"paper.tex").write_text(PAPER+"\nUsing \\ref{def:source}.\n")
        ref, = tex_references(view)
        self.inputs = test_step2_evidence.StepTwoEvidenceTest().inputs(inventory())
        for name,r in self.inputs.items():
            r.update(artifact=scratch.name,attempt=name)
        self.inputs["intake"]["result"] = {"data":dict(view="view",pdfs=[],source_view=["paper.tex"],
                                                       candidates=[],cross_reference_candidates=[ref])}
        census = self.inputs["independent_inventory"]["result"]["data"]
        refrow = dict(target=ref["target"], role="statement", source=ref["source"])
        census.update(census_kind="source-first/1",references=[refrow])
        self.refs = self.inputs["inventory_checks"]["result"]["data"]["cross_references"]
        self.refs.append(dict(node="T",candidate=ref,resolution=dict(**refrow,command="ref",node="T",use=None,
                                                                      reason="Uses the definition.",resolved_node="D")))
        self.observation = census["nodes"][1]
        self.observation["clauses"].append(dict(id="second",source=span(3),claim="Second synthetic clause."))
        self.inputs["inventory"]["result"]["data"]["nodes"][1]["required_checks"].append(
            dict(id="another", claim="Second synthetic goal.",kind="statement_clause",source=span(3)))
        self.keys = {("T","inventory"),("T","dependencies"),("T/"+ref["id"],"dependency_role"),
                     ("census-reference:1","dependency_role"),("census:T/clause:T:claim","coverage"),
                     ("census:T/clause:second","coverage")}
        self.index = wire.checklist(self.keys)
        self.reading = graph_progress.reading_order(self.index, {}, {})
        self.ids = {(r["item"],r["aspect"]):r["id"] for r in self.index["rows"]}
        self.packet = self.plan()
        self.payload = self.answer()

    def plan(self, delta=None):
        return ar.Arguments(self.inputs).packet(self.index,delta,self.reading,scope="source-1",
                                                attempt="synthetic",prior=[],impact=None)

    def answer(self):
        data = dict(checklist_sha256=self.index["sha256"],argument_sha256=self.packet["sha256"],
                    checks=[[i,"consistent",a+" synthetic evidence"] for (n,a),i in self.ids.items() if n=="T"],
                    census_matches=[],argument_reviews=[],findings=[],repair_decisions=[],proof_assessments=[],
                    verdict="passed",reason="Synthetic transport.")
        for u in self.packet["units"]:
            vote = dict(unit=u["unit"],ids=list(u["ids"]),decision="consistent",reason="Synthetic reason.")
            if u["kind"]=="occurrence":
                vote.update(role="statement",target="def:source")
            else:
                vote.update(owner="T",links=[dict(id=i,checks=[name],evidence="Evidence "+name)
                            for i,name in zip(u["ids"],["another","local:reflexivity"],strict=True)])
            data["argument_reviews"].append(vote)
        return data

    def run_wire(self, value):
        schema = wire.schema(SCHEMAS["graph_review"],link_census=True)
        validate(value,ar.extend_schema(schema))
        compact, votes = ar.expand(value,self.packet,self.index,None)
        validate(compact,schema)
        result = wire.expand(compact,self.index)
        validate(result,SCHEMAS["graph_review"])
        return result,votes

    def prepare(self):
        opts = {"argument_sha256":self.packet["sha256"]}
        obs = graph.observation_ids(self.keys)
        write_json(self.work/ar.PACKET,self.packet)
        write_json(self.work/"source-round.json",self.reading)
        write_json(self.work/"review-index.json",self.index)
        write_json(self.work/"request.json",{"task":{"role":"graph_review","options":opts}})
        write_json(self.work/"review-template.json",dict(checks=self.index["rows"],matches=[dict(observed=i) for i in obs]))
        write_json(self.work/"census-matching.json",graph_match_binding(self.inputs,obs))

    def preflight(self, answer):
        write_json(self.work/"candidate.json",answer)
        return wire.preflight_graph_candidate(self.work,"candidate.json")

    def test_two_joint_claims_reconstruct_six_distinct_rows(self):
        self.assertEqual([u["kind"] for u in self.packet["units"]],["occurrence","correspondence"])
        out,votes = self.run_wire(self.payload)
        self.assertEqual({(x["item"],x["aspect"]) for x in out["checks"]},self.keys)
        self.assertEqual(len(out["checks"]),6)
        self.assertEqual(len(out["matches"]),2)
        self.assertTrue(all(r["checks"][0] in r["reason"] for r in out["matches"]))
        self.assertEqual(ar.receipt(self.packet,votes,self.index,"synthetic")["counts"],
                         dict(individual=2,questions=2,checks=4))
        self.prepare()
        self.assertTrue(self.preflight(self.payload)["ok"])

    def test_reject_spliced_repeated_incomplete_and_blank(self):
        for change in [
                lambda a:a.update(argument_sha256="wrong"),
                lambda a:a["argument_reviews"][0].update(target="other"),
                lambda a:a["argument_reviews"][0].update(role="proof"),
                lambda a:a["argument_reviews"][0].update(decision="gap"),
                lambda a:a["argument_reviews"][0].update(reason="   "),
                lambda a:a["argument_reviews"][0]["ids"].reverse(),
                lambda a:a["argument_reviews"][1]["links"].pop(),
                lambda a:a["argument_reviews"][1]["links"][0].update(evidence=" "),
                lambda a:a["argument_reviews"].append(a["argument_reviews"][0]),
                lambda a:a["checks"].append([a["argument_reviews"][0]["ids"][0],"consistent","duplicate"]),
                lambda a:a["checks"].pop()]:
            copy = deepcopy(self.payload)
            change(copy)
            with self.subTest(change=change), self.assertRaises(ContractError):
                self.run_wire(copy)

    def test_cannot_reuse_or_steal_a_certificate_even_on_return(self):
        self.prepare()
        self.payload["verdict"]="needs_revision"
        for wrong in [["unknown"],["local:reflexivity"],[]]:
            self.payload["argument_reviews"][1]["links"][0]["checks"]=wrong
            with self.assertRaises(ContractError):
                self.preflight(self.payload)

    def test_ambiguous_reference_and_different_role_remain_individual(self):
        self.refs[0]["resolution"]["role"]="proof"
        self.assertEqual([u["kind"] for u in self.plan()["units"]],["correspondence"])
        self.refs[0]["resolution"]["role"]="statement"
        self.refs.append(dict(self.refs[0],node="D"))
        self.assertEqual([u["kind"] for u in self.plan()["units"]],["correspondence"])

    def test_stale_reading_or_assignment_and_competing_correspondences(self):
        self.prepare()
        write_json(self.work/"source-round.json",{})
        with self.assertRaises(ContractError):
            self.preflight(self.payload)
        self.prepare()
        write_json(self.work/ar.PACKET,dict(self.packet,scope="other"))
        with self.assertRaises(ContractError):
            self.preflight(self.payload)
        self.prepare()
        b=load_json(self.work/"census-matching.json")
        b["retained_sibling_checks"]={"T/clause:T:claim":{"sibling":["another"]}}
        write_json(self.work/"census-matching.json",b)
        with self.assertRaises(ContractError):
            self.preflight(self.payload)

    def test_split_occurrence_preserves_gap_finding_and_another_joint_answer(self):
        self.prepare()
        first,second=self.payload["argument_reviews"].pop(0)["ids"]
        self.payload["checks"].extend([[first,"gap","Disputed use."],[second,"consistent","Registered reading."]])
        self.payload.update(verdict="needs_revision",findings=[dict(id="test",node="T",kind="inventory",
            scope="source",component=None,step=None,use=None,contribution=None,source=span(3),
            certificate=None,claim="Incorrect use.")])
        out,_=self.run_wire(self.payload)
        self.assertEqual(out["findings"],self.payload["findings"])
        self.assertEqual(sum(r["decision"]=="gap" for r in out["checks"]),1)
        self.assertTrue(self.preflight(self.payload)["ok"])
        with self.assertRaises(ContractError):
            self.preflight(dict(self.payload,verdict="passed"))

    def test_effect_retains_each_earlier_reason_and_forbids_other_context(self):
        raw,_=self.run_wire(self.payload)
        items=[]
        for m in raw["matches"]:
            key="census:"+m["observed"],"coverage"
            items.append(dict(id=self.ids[key],previous=next(r for r in raw["checks"] if r["item"]==key[0]),
                              previous_match=m,guards=[],previous_binding="before",current_binding="after"))
        body=dict(checklist_sha256=self.index["sha256"],groups=[dict(group=3,items=items,changes=[1])])
        delta=dict(body,sha256=digest(body))
        p=self.plan(delta)
        first,effect=p["units"]
        self.assertEqual(effect["kind"],"effect")
        answer=self.payload["argument_reviews"][1]
        del answer["links"],answer["owner"]
        answer.update(group=3,reason="Impact example.")
        self.payload.update(argument_sha256=p["sha256"])
        lower,_=ar.expand(self.payload,p,self.index,delta)
        expanded,_=graph_delta.expand(wire.expand(lower,self.index),delta,self.index)
        for m in expanded["matches"]:
            self.assertIn("Impact example.",m["reason"])
            self.assertIn(m["checks"][0],m["reason"])
        answer.update(group=4)
        with self.assertRaises(ContractError):
            ar.expand(self.payload,p,self.index,delta)
        answer.update(group=3,decision="valid")
        lower,_=ar.expand(self.payload,p,self.index,delta)
        with self.assertRaises(ContractError):
            graph_delta.expand(wire.expand(lower,self.index),delta,self.index)

    def test_exact_overlapping_unicode_source_slices(self):
        view=self.work/"view"
        (view/"unicode.tex").write_text("αβγδεζ\n")
        passages={str(i):dict(file="unicode.tex",start_line=1,end_line=1,excerpt=s)
                  for i,s in enumerate(["αβγ","βγδ","εζ"])}
        blocks=list(book.blocks(passages,view))
        self.assertEqual(len(blocks),1)
        self.assertEqual(blocks[0]["text"],"αβγδεζ")
        self.assertEqual(len(blocks[0]["passages"]),3)

    def test_adapter_request_helper_preflight_and_decode_with_transport_disabled(self):
        self.prepare()
        task=Task("graph_review","codex.exec",2,role="graph_review",options={
            "graph_review_scope":"source-1","instructions":"Synthetic transport test.",
            "argument_sha256":self.packet["sha256"],"assigned_graph_rows":sorted(self.keys),
            "assigned_census":graph.observation_ids(self.keys),"source_reader_only":True})
        cfg=normalized_request(dict(title="Synthetic",source_root=str(self.work/"view"),
                                    entrypoint="paper.tex",fresh_manuscript=True,lean_project=str(self.work),workers=6))
        cfg["rework"]=[]
        ctx=Context(self.work,self.work,"synthetic",cfg,self.inputs,lambda:False,lambda *_:None)
        def transport(*args, **kwargs):
            # Exercise the actual copied helper without executing the CLI or launching a worker.
            request=load_json(self.work/"request.json")
            self.assertIn(book.FILE,kwargs["stdin"])
            self.assertIn("r.correspond(",request["instructions"])
            spec=importlib.util.spec_from_file_location("unit_review",self.work/"mpv_review.py")
            helper=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(helper)
            r=helper.Review()
            self.assertIn("Synthetic",r.reading(1,1).replace("synthetic","Synthetic"))
            records = r.once().splitlines()
            self.assertEqual(sorted(int(row.split(" ",1)[0]) for row in records),
                             list(range(1,1+len((self.work/book.FILE).read_text().splitlines()))))
            q=helper.Review()
            q.problem(1,"T","consistent","Both parts follow the same synthetic definition.",
                      [(1,"Uses D."),(2,"Both clauses accounted for."),
                       (5,["another"],"First statement"),(6,["local:reflexivity"],"Second statement")])
            occ=self.payload["argument_reviews"][0]
            q.occurrence(occ["unit"],occ["ids"],occ["decision"],occ["target"],occ["role"],occ["reason"])
            q.save("passed","Synthetic problem transport.",preflight=False)
            self.assertTrue(wire.preflight_graph_candidate(self.work,"candidate.json")["ok"])
            with self.assertRaises(ValueError):
                q.once(1,0)
            for i,decision,reason in self.payload["checks"]:
                r.check(i,decision,reason)
            a,b=self.payload["argument_reviews"]
            r.occurrence(a["unit"],a["ids"],a["decision"],a["target"],a["role"],a["reason"])
            r.correspond(b["unit"],b["decision"],b["owner"],b["reason"],
                         [(e["id"],e["checks"],e["evidence"]) for e in b["links"]])
            r.save("passed","Synthetic transport.",preflight=False)
            self.assertTrue(wire.preflight_graph_candidate(self.work,"candidate.json")["ok"])
            write_json(self.work/"response.json",dict(outcome="complete",payload_path="candidate.json",
                                                     reason="Synthetic transport",rework_category=None))
        # This fixture does not enter the engine, store or publication path.
        with patch.object(codex,"execute",side_effect=transport), patch.object(codex,"codex_observation",
                return_value=dict(sessions=["synthetic-unit-fixture"],completed=True,usage={})):
            result=codex.CodexExec({"executable":"disabled"})._execute_single(task,ctx)
        self.assertEqual(result.data,self.run_wire(self.payload)[0])
        self.assertEqual(load_json(self.work/ar.RECEIPT)["counts"],dict(individual=2,checks=4,questions=2))

    def test_colocation_only_moves_read_only_work_and_preserves_forced_work(self):
        args=ar.Arguments(self.inputs)
        protected={("task_scope","coverage")}
        assignment={"source-1":{("D","inventory"),("T","inventory")},
                    "source-2":{("D","dependencies"),("T","dependencies")},
                    "reconciliation":protected}
        with patch.object(ar,"review_load",return_value=10):
            plan=args.distribute(assignment,{},lambda rows:True)
        self.assertEqual(plan["reconciliation"],protected)
        self.assertEqual({frozenset(plan[k]) for k in ("source-1","source-2")},
                         {frozenset((n,a) for a in ("inventory","dependencies")) for n in ("D","T")})
        self.assertEqual(args.distribute(assignment,{},lambda rows:("D","inventory") in rows),assignment)
        with patch.object(ar,"review_load",side_effect=[10,10,8,12]):
            self.assertEqual(args.distribute(assignment,{},lambda rows:True),assignment)

    def test_lone_observation_risk_scope_and_ambiguous_locations_do_not_imply_matches(self):
        self.observation["risks"]=[dict(id="r1"),dict(id="r2")]
        registry=self.inputs["inventory"]["result"]["data"]
        registry["nodes"].append(dict(registry["nodes"][-1],id="Other"))
        args=ar.Arguments(self.inputs)
        self.assertNotIn("T",args.routing)
        self.assertEqual(args.anchor(("census:T","coverage")),("observation","T"))
        keys={("census:T/risk:r1","coverage"),("census:T/risk:r2","coverage"),
              ("T","inventory"),("T","dependencies"),("census:T","coverage"),
              ("task_scope","coverage"),("census-section:1","coverage")}
        self.index=wire.checklist(keys)
        self.reading=graph_progress.reading_order(self.index,{}, {})
        self.assertEqual(self.plan()["units"],[])

    def test_no_joint_choices_requires_every_individual_judgment(self):
        # Supplying no joint votes must still require all explicit judgments.
        full,_=ar.expand(self.payload,self.packet,self.index,None)
        self.assertNotIn("argument_reviews",full)
        self.prepare()
        self.assertTrue(self.preflight(full)["ok"])
        full["checks"].pop()
        with self.assertRaises(ContractError):
            self.preflight(full)

    def test_large_book_uses_header_only_and_a_modified_file_is_never_inlined(self):
        from mathpaperverifier.components.native_brief import review_material, PAIR_LIMIT
        from mathpaperverifier.core.files import file_binding
        path=self.work/book.FILE
        head=dict(checklist_sha256=self.index["sha256"],cards=[[2,2]])
        path.write_text(json.dumps(head)+"\n"+json.dumps({"text":"x"*PAIR_LIMIT})+"\n")
        req=dict(task=dict(role="graph_review"),graph_assignment=dict(checklist_sha256=self.index["sha256"]),
                 argument_book=dict(file=book.FILE,sha256=file_binding(path)["sha256"]))
        packet={}
        review_material(self.work,req,packet)
        self.assertEqual(packet,{"argument_book_index":head})
        path.write_text('{"foreign":true}\n')
        packet={}
        review_material(self.work,req,packet)
        self.assertEqual(packet,{})
