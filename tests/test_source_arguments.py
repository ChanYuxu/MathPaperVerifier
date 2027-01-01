from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fixture_support import PAPER, inventory, span
from mathpaperverifier.components import source_author as author, source_arguments as projection
from mathpaperverifier.components.argument_questions import scan
from mathpaperverifier.core.contracts import ContractError, write_json
from mathpaperverifier.core.policy import validate_inventory
from mathpaperverifier.core.source import span_binding
from mathpaperverifier.core.source_transport import SourcePointers


class ArgumentTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root/"paper.tex").write_text(PAPER)
        write_json(self.root/"source-index.json",dict(files=[dict(file=1,source="paper.tex")]))
        write_json(self.root/"request.json",dict(task={"role":"inventory"},targets=[],
                   single_registry=dict(file="paper.tex",sections=inventory()["sections"])))
        with patch.object(author,"__file__",str(self.root/"mpv_source.py")):
            self.r=author.Registry()
        self.d=self.r.node("D","definition","D",2,"1",printed="1")
        self.d.state("eq",2,"Equal",uses=[],allowed=[])
        self.n=self.r.node("T","theorem","T",3,"1",printed="2",proof_at=4)
        self.n.state("nat",3,"All n",uses=["D"],allowed=[])
        self.n.premise("h","hypothesis",3,"n natural")

    def candidate(self):
        return dict(SourcePointers(self.root,["paper.tex"]).expand(self.r.data),scope_resolution=[])

    def test_first_read_many_goals_single_use(self):
        n=self.n
        c=n.argument("s1",4,"Two bounds",inputs=["h",n.use("D","Unfold",kind="definition")],
                     goals=[(4,"Lower",[]),(4,"Upper",["D"])])
        n.argument("s2",4,"Conclude",inputs=[n.prior("s1")],allowed=[])
        n.argument("s3",4,"Apply again",inputs=[n.prior("s1"),"h"],allowed=["D"])
        self.assertEqual(len(c),2)
        x=self.candidate()
        validate_inventory(x,self.root)
        prev=deepcopy(x)
        book=projection.build(x,self.root)
        self.assertEqual(prev,x)
        t=book["arguments"]["T"]
        self.assertEqual(t["edges"],dict(statement=["D"],proof=["D"],context=[]))
        self.assertEqual(t["steps"][0]["goals"],c)
        self.assertEqual(t["checks"][c[0]]["allowed"],[])
        self.assertEqual(t["checks"][c[1]]["allowed"],["D"])
        self.assertEqual(t["checks"][t["clauses"][0]["goal"]]["allowed"],[])
        self.assertEqual(len(book["premises"]["result:T/s1"]["consumers"]),2)
        self.assertEqual(len(book["routes"]),1)
        self.assertLess(len(book["spans"]),book["locations"])
        self.assertTrue(book["advisory_only"])
        self.assertNotIn("decision",book)

    def test_failed_compilation_is_atomic(self):
        n=self.n
        for inputs,kw in [
            ([n.prior("future")],dict(allowed=[])), (["h","h"],dict(allowed=[])),
            (["missing"],dict(allowed=[])), ([n.use("T","Circular",kind="definition")],dict(allowed=[])),
            ([n.use("D","Unfold",kind="definition",occurrence="f")],dict(allowed=["T"])),
            ([n.use("D","Proof",kind="earlier_result",producer="missing")],dict(allowed=[])),
            (["h"],dict(goals=[])), (["h"],dict(goals=[(4,"A",[]),(4,"A",[])])),
            (["h"],dict()), (["h"],dict(allowed=[],goals=[]))]:
            before=deepcopy(self.r.data)
            with self.assertRaises(ValueError):
                n.argument("s",4,"Output",inputs=inputs,**kw)
            self.assertEqual(before,self.r.data)

    def test_actual_producer_and_consumer_do_not_collapse(self):
        self.d.step("selected",2,"Witness",[])
        n=self.n
        n.argument("s",4,"Apply",inputs=[n.use("D","Take its witness",kind="earlier_result",
                   producer="selected",occurrence="c",name="my-use")],allowed=[])
        p=self.r.data["premises"][-1]
        self.assertEqual(p["source"]["lines"],[4,4])
        self.assertEqual(p["supporting_sources"][0]["source"]["lines"],[2,2])
        self.assertEqual(self.r.data["references"][0]["role"],"proof")
        self.assertEqual(self.r.data["references"][0]["occurrence"],"c")
        self.assertEqual(n.row["proof_steps"][0]["premises"],["my-use"])

    def test_reject_damage_and_stale_bindings(self):
        x=inventory()
        inputs={"inventory":dict(result=dict(data=x)),
                "inventory_checks":dict(artifact=str(self.root),result=dict(data={}))}
        meta=projection.publish(self.root,x,self.root)
        inputs["inventory_checks"]["result"]["data"]["argument_index"]=meta
        self.assertEqual(projection.reader_focus(inputs,["D"],self.root),{})
        self.r.questions(dict(ok=True,argument_index=meta))
        x["nodes"][1]["proof_steps"][0]["claim"]="New meaning"
        with self.assertRaises(ContractError):
            projection.reader_focus(inputs,["D"],self.root)
        (self.root/projection.FILE).write_text("{}")
        with self.assertRaises(ContractError):
            projection.reader_focus(inputs,["D"],self.root)
        with self.assertRaises(ValueError):
            self.r.questions(dict(ok=True,argument_index=meta))

    def test_frozen_offsets_and_every_distinct_use(self):
        text="π = π\r\nβ = β"
        (self.root/"paper.tex").write_bytes(text.encode())
        sources=projection.Sources(self.root)
        q=dict(file="paper.tex",start_line=2,end_line=2,excerpt="β")
        with self.assertRaises(ContractError):
            sources.key(q)
        for pos in (0,4):
            one=dict(q,offsets=dict(start=pos,end=pos+1))
            key=sources.key(one)
            self.assertEqual(key,sources.key(one))
            b=span_binding(one,self.root)
            self.assertEqual(sources.spans[key-1]["offsets"],[b["start_offset"],b["end_offset"]])
        self.assertEqual(len(sources.spans),2)
        with self.assertRaises(ContractError):
            sources.key(dict(q,offsets=dict(start=1,end=2)))

    def test_archived_fallback_and_current_projection_match(self):
        x=inventory()
        n=x["nodes"][1]
        n["proof_steps"][0]["claim"]="Apply reflexivity."
        inputs={"inventory":dict(result=dict(data=x)),
                "inventory_checks":dict(artifact=str(self.root),result=dict(data={}))}
        before=projection.reader_focus(inputs,{"T"},self.root)
        self.assertEqual(set(before),{"T"})
        self.assertEqual(before["T"][0]["rule"],"law")
        self.assertFalse(projection.reader_focus(inputs,{"D"},self.root))
        data=inputs["inventory_checks"]["result"]["data"]
        data["argument_index"]=projection.publish(self.root,x,self.root)
        self.assertEqual(projection.reader_focus(inputs,{"T"},self.root),before)
        data["argument_index"]=projection.publish(self.root,x,self.root,regional=True)
        with self.assertRaises(ContractError):
            projection.reader_focus(inputs,{"T"},self.root)

    def test_unknown_regional_premise_cannot_clear_a_complete_index(self):
        x=inventory()
        x["nodes"][1]["proof_steps"][0]["premises"]=["in-peer"]
        regional=projection.build(x,self.root,regional=True)
        self.assertTrue(regional["regional"])
        with self.assertRaises(ContractError):
            projection.build(x,self.root)

    def test_shared_law_only_prompts_affected_steps(self):
        x=inventory()
        n=x["nodes"][1]
        n["proof_steps"]=[dict(id=str(i),source=span(4),claim="Apply antisymmetry.",premises=[str(i)])
                          for i in range(2)]
        x["premises"]=[dict(id=str(i),kind="definition",source=span(2),dependencies=["D"],node="T",
                             step=None,claim=law) for i,law in enumerate(["antisymmetry","reflexivity"])]
        flagged=dict(scan(x,lambda _:PAPER.splitlines()))
        self.assertEqual([(t["rule"],t["step"]) for t in flagged["T"]],[("law","1")])

    def test_typed_statement_inputs_are_bound_separately_from_permissions(self):
        from mathpaperverifier.core.revision import node_fingerprints
        x=self.candidate()
        n=x["nodes"][1]
        self.assertEqual(n["clauses"][0]["type_inputs"],["D"])
        self.assertEqual(n["required_checks"][0]["allowed_dependencies"],[])
        a=node_fingerprints(n,x)
        n["clauses"][0]["type_inputs"]=[]
        self.assertNotEqual(a["statement"],node_fingerprints(n,x)["statement"])
        n["clauses"][0]["type_inputs"]=["D","D"]
        with self.assertRaises(ContractError):
            validate_inventory(x,self.root)
        n["clauses"][0]["type_inputs"]=["D"]
        n["statement_dependencies"]=[]
        with self.assertRaises(ContractError):
            validate_inventory(x,self.root)

    def test_selected_producer_binds_exact_step_not_just_statement(self):
        from mathpaperverifier.core.schemas import SCHEMAS, validate
        from mathpaperverifier.components.graph_evidence import ReviewEvidence
        from test_step2_evidence import StepTwoEvidenceTest
        self.d.row.update(kind="construction",proof_source=self.r.at(2),proof_section="1")
        self.d.step("first",2,"Original construction",[])
        self.n.argument("consume",4,"Apply",inputs=[self.n.use("D","Choose the map",kind="earlier_result",
                        producer="first")],allowed=[])
        x=self.candidate()
        validate(x, SCHEMAS["inventory"])
        validate_inventory(x,self.root)
        ev=ReviewEvidence(StepTwoEvidenceTest().inputs(x))
        from mathpaperverifier.core.contracts import digest
        steps=ev.nodes["T"]["proof_steps"]
        before=digest(ev.proof_context(steps)[0])
        ev.nodes["D"]["proof_steps"][0]["claim"]="Another construction"
        self.assertNotEqual(before,digest(ev.proof_context(steps)[0]))
        support=x["premises"][-1]["supporting_sources"][0]
        support["producer"]["step"]="missing"
        with self.assertRaises(ContractError):
            validate_inventory(x,self.root)
        support["producer"]["step"]="first"
        support["source"]=span(3)
        with self.assertRaises(ContractError):
            validate_inventory(x,self.root)
