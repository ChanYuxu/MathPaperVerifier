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


class ConsumerUseTests(TestCase):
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

    def draft(self):
        n=self.n
        goals=n.reason("s1",4,"Two bounds",uses=[
            n.consume("h","n","Instantiate n",goals=[1,2],direct=[]),
            n.consume(n.use("D","Unfold D",kind="definition",name="def"),"D",direct=["D"],goals=[2])],
            goals=[(4,"Lower",[]),(4,"Upper",["D"])])
        n.reason("s2",4,"Conclude",uses=[
            n.consume(n.prior("s1"),"D applied to n","Substitute the two bounds",direct=[],through=["D"])],
            allowed=[])
        return self.candidate(),goals

    def test_bound_steps_reverse_lookup_and_no_permission_inheritance(self):
        from mathpaperverifier.core.policy import missing_input_uses
        from mathpaperverifier.core.schemas import SCHEMAS, validate
        x,goals=self.draft()
        validate(x,SCHEMAS["inventory"])
        validate_inventory(x,self.root)
        self.assertFalse(missing_input_uses(x))
        meta=projection.publish(self.root,x,self.root)
        self.assertEqual(meta["use_coverage"],dict(mapped_steps=2,checked_steps=2,steps_with_inputs=2,mapped_uses=3))
        rep=dict(ok=True,argument_index=meta)
        sites=self.r.uses_of(rep,target="D")
        self.assertEqual({(u["step"],tuple(u["use"]["direct"])) for u in sites},{("s1",("D",)),("s2",())})
        self.assertEqual(self.r.uses_of(rep,premise="h")[0]["use"]["goals"],goals)
        trace=self.r.trace_inputs(rep,"T","s2")
        first,last=trace["steps"]["s1"],trace["steps"]["s2"]
        self.assertEqual(first["by_goal"],{goals[0]:["h"],goals[1]:["h","def"]})
        self.assertEqual(first["input_uses"][1]["purpose"],"Unfold D")
        self.assertFalse(last["direct"])
        self.assertEqual(last["via"],{"D":[["step","s1"]]})
        self.assertFalse(next(iter(last["goals"].values()))["allowed"])
        with self.assertRaises(ValueError):
            self.r.uses_of(rep,premise="h",target="D")

    def test_wrong_scope_or_targets_or_invented_origin(self):
        x,goals=self.draft()
        for j,fields in [(0,dict(premise="h")),(0,dict(direct=["T"])),(0,dict(goals=[goals[0]])),
                         (0,dict(goals=["local:T/s2"])),(0,dict(goals=[])),(0,dict(through=["D"])),
                         (0,dict(goals=goals[1:]*2)),(1,dict(through=["T"])),(1,dict(through=["MISSING"])),
                         (1,dict(subject="  ")),(1,dict(purpose=" "))]:
            y=deepcopy(x)
            y["nodes"][1]["proof_steps"][j]["input_uses"][-1].update(fields)
            with self.subTest(fields=fields),self.assertRaises(ContractError):
                validate_inventory(y,self.root)
        for mode in ("missing","stale","foreign"):
            y=deepcopy(x)
            if mode=="missing":
                y["nodes"][1]["proof_steps"][0]["input_uses"].pop()
            elif mode=="stale":
                y["nodes"][1]["proof_steps"].reverse()
            else:
                y["premises"][0]["node"]="D"
            with self.subTest(mode=mode),self.assertRaises(ContractError):
                validate_inventory(y,self.root)

    def test_atomic_no_default_permission_or_ambiguous_goals(self):
        n=self.n
        value=deepcopy(self.r.data)
        for kw in [dict(goals=None,direct=[]),dict(goals=[0],direct=[]),dict(goals=[True],direct=[]),
                   dict(goals=[1],direct=["D"]),dict(goals=[1,1],direct=[])]:
            with self.subTest(kw=kw),self.assertRaises(ValueError):
                n.reason("s",4,"Goal",uses=[n.consume("h","n","Apply",**kw)],
                         goals=[(4,"Lower",[]),(4,"Upper",["D"])])
            self.assertEqual(value,self.r.data)
        with self.assertRaises(ValueError):
            n.consume("h","n",direct=[])
        with self.assertRaises(TypeError):
            n.consume("h","n","Use")

    def test_legacy_unknown_and_specialized_binding(self):
        from mathpaperverifier.core.policy import missing_input_uses
        n=self.n
        n.argument("s",4,"Claim",inputs=["h"],allowed=[])
        x=self.candidate()
        self.assertEqual(missing_input_uses(x),[dict(node="T",step="s",premises=["h"])])
        validate_inventory(x,self.root)
        self.assertNotIn("input_uses",projection.build(x,self.root)["object_uses"]["owners"]["T"]["steps"]["s"])
        with self.assertRaises(ValueError):
            n.describe("s",[])
        n.describe("s",[n.consume("h","n","Use its domain",direct=[])])
        y=self.candidate()
        self.assertFalse(missing_input_uses(y))
        validate_inventory(y,self.root)
        y["nodes"][1]["proof_steps"][0].pop("input_uses")
        self.assertEqual(x,y)

    def test_scoped_repair_cannot_erase_mapping(self):
        from mathpaperverifier.components.registry_returns import validate_repaired_bindings
        from mathpaperverifier.components.repair_author import Patch
        x,goals=self.draft()
        node=x["nodes"][1]
        edited=deepcopy(x)
        edited["nodes"][1]["proof_steps"][0].pop("input_uses")
        with self.assertRaises(ContractError):
            validate_repaired_bindings(x,edited)
        p=Patch.__new__(Patch)
        p._changes={}
        p.data={"updates":[]}
        p.job={"pending":[{"finding":{"node":"T"}}]}
        p._nodes={"T":node}
        p.relate(1,"premises",key="s1",remove=["h"])
        value=p.data["updates"][0]["value"]
        self.assertEqual([u["premise"] for u in value["input_uses"]],["def"])
        with self.assertRaises(ValueError):
            p.bind(1,"s1","h","n","Apply",goals=goals,direct=[])
        p.relate(1,"premises",key="s1",add=["h"])
        p.bind(1,"s1","h","n","Apply",goals=goals,direct=[])
        self.assertEqual(len(p.data["updates"]),1)
        edited["nodes"][1]["proof_steps"][0]=p.data["updates"][0]["value"]
        validate_repaired_bindings(x,edited)
        validate_inventory(edited,self.root)
        self.assertEqual(edited["nodes"][1]["proof_steps"][0]["input_uses"][-1]["purpose"],"Apply")

    def test_evidence_follows_the_use(self):
        from mathpaperverifier.core.obligations import proof_passages
        x,_=self.draft()
        y=deepcopy(x)
        y["nodes"][1]["proof_steps"][0]["input_uses"][0]["purpose"]="Different use"
        self.assertNotEqual(proof_passages(x,self.root),proof_passages(y,self.root))

    def test_nested_lookup_keeps_local_counterevidence(self):
        from mathpaperverifier.components.object_flow import compile_uses
        x,_=self.draft()
        d,t=x["nodes"]
        table=deepcopy(d)
        table.update(id="B",tex_label="tab:b")
        table["source"]["excerpt"]=r"\begin{tabular}"
        d["statement_dependencies"]=["B"]
        x["nodes"].append(table)
        step=t["proof_steps"][0]
        use=step["input_uses"][1]
        use["through"]=["B"]
        step["source"]["excerpt"]="Every successor is outside."
        def run():
            return compile_uses(x,lambda _:PAPER.splitlines())["owners"]["T"]
        def active():
            return {q["rule"] for q in run()["questions"]}
        self.assertIn("nested",{q["rule"] for q in run()["context"]})
        self.assertNotIn("nested",active())
        use["purpose"]="Look up a row"
        self.assertIn("nested",active())
        use["purpose"]="Inspect D"
        x["references"].append(dict(node="T",source=span(4),target="tab:b",resolved_node="B",
                                    role="proof",local_step="s1",local_premise="def"))
        self.assertTrue({"nested","occurrence_path"} <= active())
        step["source"]["excerpt"]="无英文词。"
        self.assertIn("occurrence_path",active())

    def test_joined_candidate_cannot_bypass_preflight(self):
        from mathpaperverifier.core.contracts import Context, Result, Task
        from mathpaperverifier.core.policy import validate_candidate
        x,_=self.draft()
        ctx=Context(self.root,self.root,"unit",{"fresh_manuscript":True},
                    {"intake":{"artifact":str(self.root.parent),"result":{"data":{"view":self.root.name}}}},
                    lambda:False,lambda *_:None)
        task=Task("inventory","fixture",2,role="inventory")
        result=Result(x,origin={"unit_test":"schema only"})
        validate_candidate(task,result,ctx)
        del x["nodes"][1]["proof_steps"][0]["input_uses"]
        with self.assertRaisesRegex(ContractError,"Missing object uses"):
            validate_candidate(task,result,ctx)

    def test_regional_join_qualifies_names_and_resolves_aliases_in_pairs(self):
        from mathpaperverifier.components.inventory_assembly import assemble
        from test_inventory_premise_names import candidate
        sections,draft=candidate()
        steps=draft["nodes"][1]["proof_steps"]
        for step in steps:
            step["input_uses"]=[dict(premise="shared",subject="A",purpose="Use A",goals=["g"],
                                     direct=["line:2"],through=[])]
        window=dict(file="paper.tex",start_line=1,end_line=4,index=1)
        result=assemble([(window,draft)],sections,self.root)
        steps=result["nodes"][1]["proof_steps"]
        self.assertNotEqual(steps[0]["premises"],steps[1]["premises"])
        for s in steps:
            u=s["input_uses"][0]
            self.assertEqual(s["premises"],[u["premise"]])
            self.assertEqual(u["direct"],["D"])

    def test_context_does_not_authorize_or_remove_existing_edges(self):
        x,_=self.draft()
        d,t=x["nodes"]
        table=deepcopy(d)
        table.update(id="B",tex_label="tab:b")
        table["source"]["excerpt"]=r"\begin{tabular}"
        d["statement_dependencies"]=["B"]
        x["nodes"].append(table)
        step=t["proof_steps"][0]
        step["source"]["excerpt"]="Every successor is outside."
        before=deepcopy(x)
        with patch.object(projection.Sources,"key",return_value=1):
            meta=projection.publish(self.root,x,self.root)
        self.assertEqual(x,before)
        report=dict(ok=True,argument_index=meta)
        context=self.r.object_context(report,"T")
        self.assertTrue(all(e["reason"] for e in context))
        self.assertTrue(any(e["rule"]=="nested" for e in context))
        self.assertEqual(meta["context_signals"],len(self.r.object_context(report)))
        self.assertNotIn("B",t["proof_dependencies"])
