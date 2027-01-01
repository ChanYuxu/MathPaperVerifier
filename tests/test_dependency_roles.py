"""Synthetic first-reading, review and repair boundaries for declaration roles."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
import subprocess
import sys

from fixture_support import PAPER, inventory, span
from mathpaperverifier.components import source_author as author, source_arguments as sa, repair_author
from mathpaperverifier.components.graph_brief import brief_value
from mathpaperverifier.components.graph_evidence import ReviewEvidence
from mathpaperverifier.components.inventory_assembly import assemble
from mathpaperverifier.components.object_flow import compile_uses, repeated_questions
from mathpaperverifier.components.reading_tables import compact, restore
from mathpaperverifier.components.registry_returns import validate_repaired_bindings
from mathpaperverifier.components.source import derive_clause_checks
from mathpaperverifier.core.contracts import ContractError, write_json
from mathpaperverifier.core.dependency_roles import missing_roles, preflight_roles
from mathpaperverifier.core.policy import validate_inventory
from mathpaperverifier.core.revision import node_fingerprints
from mathpaperverifier.core.schemas import SCHEMAS, validate
from mathpaperverifier.core.source_transport import SourcePointers


class DependencyRoles(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        (self.path/"paper.tex").write_text(PAPER)
        write_json(self.path/"source-index.json",dict(files=[dict(file=1,source="paper.tex")]))
        write_json(self.path/"request.json",dict(task={"role":"inventory"},targets=[],
                   single_registry=dict(file="paper.tex",sections=inventory()["sections"])))
        with patch.object(author,"__file__",str(self.path/"mpv_source.py")):
            self.r=author.Registry()
        for d in ("X","Y","Context","Aux","F"):
            n=self.r.node(d,"definition",d,2,"1",tex="def"+d)
            n.state(d+"1",2,"Definition",uses=[],defines=["X"] if d=="F" else [],allowed=[])
        t=self.r.node("T","theorem","Output",3,"1",proof_at=4,printed="2")
        t.state("body",3,"A map to Y",uses=["Y"],defines=["F"],via=[("X","F")],
                background=["Context"],local=["Aux"],allowed=["Y","Aux"])
        t.state("type",3,"The output belongs to Y",uses=["Y"],allowed=["Aux"])
        t.reason("s",4,"Unfold F",uses=[t.consume(t.use("F","Unfold F",kind="definition",name="p"),
                 "map",direct=["F"])],allowed=["F"])
        self.t=t
        self.lines=sa.Sources(self.path).lines

    def draft(self):
        return dict(SourcePointers(self.path,["paper.tex"]).expand(deepcopy(self.r.data)),scope_resolution=[])

    def check(self,x):
        validate(x,SCHEMAS["inventory"])
        validate_inventory(x,self.path)

    def report(self,x):
        return dict(ok=True,argument_index=sa.publish(self.path,x,self.path))

    def test_index_reuse_still_verifies_bytes_and_isolates_nested_results(self):
        rep = self.report(self.draft())
        path = self.path / "source-arguments.json"
        raw = path.read_bytes()
        with patch.object(author.json, "loads", wraps=json.loads) as decoder:
            first = self.r.roles(rep, "T")
            first["inputs"]["X"]["via"][0][1] = "edited"
            self.assertEqual(self.r.roles(rep, "T")["inputs"]["X"]["via"], [["body", "F"]])
            self.r.trace_inputs(rep, "T", "s")["steps"]["s"]["inputs"].clear()
            self.assertTrue(self.r.trace_inputs(rep, "T", "s")["steps"]["s"]["inputs"])
            self.assertEqual(decoder.call_count, 1)
            path.write_bytes(raw.replace(b'"T"', b'"Z"'))
            with self.assertRaisesRegex(ValueError, "Refresh"):
                self.r.roles(rep, "T")
            path.write_bytes(raw)
            wrong = deepcopy(rep)
            wrong["argument_index"]["inventory_sha256"] = "other"
            with self.assertRaisesRegex(ValueError, "Different inventory"):
                self.r.roles(wrong, "T")
            path.write_bytes(raw + b" ")
            revised = deepcopy(rep)
            revised["argument_index"]["sha256"] = author.hashlib.sha256(path.read_bytes()).hexdigest()
            self.r.roles(revised, "T")
            self.assertEqual(decoder.call_count, 2)

    def test_roles_bind_different_sites_and_no_transitive_permission(self):
        x=self.draft()
        self.check(x)
        self.assertFalse(missing_roles(x))
        n=x["nodes"][-1]
        self.assertEqual(n["statement_dependencies"],["Y","F"])
        self.assertEqual(n["proof_dependencies"],["F"])
        self.assertEqual(n["context_dependencies"],["Context"])
        rep=self.report(x)
        self.assertEqual(rep["argument_index"]["role_coverage"],dict(mapped=7,clauses=7))
        info=self.r.roles(rep,"T")
        self.assertFalse(info["unknown"])
        inputs=info["inputs"]
        self.assertEqual(inputs["X"],dict(via=[["body","F"]]))
        self.assertEqual(inputs["F"]["definition"],["body"])
        self.assertEqual(inputs["F"]["proof"],[["s","p"]])
        self.assertEqual(inputs["Y"]["statement"],["body","type"])
        self.assertEqual(inputs["Context"]["background"],["body"])
        self.assertEqual(inputs["Aux"]["check_only"],["body"])
        self.assertEqual(len(inputs["Aux"]["permitted"]),2)
        self.assertNotIn("registered",inputs["Aux"])
        self.assertEqual(self.r.roles(rep,"T","Y")["inputs"],{"Y":inputs["Y"]})
        self.assertEqual(n["required_checks"][0]["allowed_dependencies"],["F"])

    def test_duplicate_disjointness_permission_and_provider_fail_closed(self):
        for fields in (dict(uses=["Y","Y"]),dict(uses=["T"]),dict(uses=["Y"],background=["Y"]),
                       dict(uses=[],local=["F"]),dict(uses=[],via=[("X","F")]),
                       dict(uses=["F"],via=[("X","F"),("X","F")]),
                       dict(uses=["Y"],defines=["Aux"],local=["Aux"])):
            before=self.draft()
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                self.t.classify("body",**fields)
            self.assertEqual(self.draft(),before)
        for edit in ("broken-path","missing-role","unbound","extra","hidden-context","share","permission",
                     "double-local","self","duplicate","proof","duplicate-via","unknown-key","empty-role"):
            x=self.draft()
            n=x["nodes"][-1]
            c=n["clauses"][0]
            r=c["roles"]
            if edit=="broken-path":r["via"][0]["provider"]="Y"
            if edit=="missing-role":del n["clauses"][1]["roles"]
            if edit=="unbound":n["statement_dependencies"].append("X")
            if edit=="extra":n["statement_dependencies"].remove("F")
            if edit=="hidden-context":n["context_dependencies"]=[]
            if edit=="share":n["clauses"][1]["check"]=c["check"]
            if edit=="permission":r["check_only"]=["X"]
            if edit=="double-local":r["check_only"].append("Y")
            if edit=="self":r["background"].append("T")
            if edit=="duplicate":r["definition"].append("F")
            if edit=="proof":n["proof_dependencies"].append("Y")
            if edit=="duplicate-via":r["via"]*=2
            if edit=="unknown-key":r["extra"]=[]
            if edit=="empty-role":del r["via"]
            with self.subTest(edit=edit),self.assertRaises(ContractError):
                self.check(x)

    def test_detect_both_missing_kinds_and_multiple_invalid_owners_together(self):
        x=self.draft()
        flags=dict(require_input_uses=True,require_clause_roles=True)
        self.assertIsNone(preflight_roles(x,flags))
        del x["nodes"][-1]["proof_steps"][0]["input_uses"]
        del x["nodes"][1]["clauses"][0]["roles"]
        x["nodes"][-1]["proof_dependencies"].append("Y")
        x["nodes"][0]["context_dependencies"].append("Y")
        r=preflight_roles(x,flags)
        self.assertFalse(r["publication"])
        self.assertEqual(r["missing_clause_roles"],[dict(node="Y",clause="Y1")])
        self.assertEqual(r["missing_input_uses"][0]["step"],"s")
        self.assertEqual([a["node"] for a in r["invalid_clause_roles"]],["X","T"])
        self.assertEqual(author.first_read(r)["urgent"]["invalid_clause_roles"],r["invalid_clause_roles"])
        with self.assertRaises(ValueError):
            self.r.role_questions(r)

    def test_no_permission_widening_or_role_stripping_during_repair(self):
        x=self.draft()
        y=deepcopy(x)
        c=y["nodes"][-1]["clauses"][0]
        c["check"]=None
        with self.assertRaises(ContractError):
            derive_clause_checks(y)
        y=deepcopy(x)
        for c in y["nodes"][-1]["clauses"]:
            del c["roles"]
            del c["type_inputs"]
        with self.assertRaisesRegex(ContractError,"removed the dependency roles"):
            validate_repaired_bindings(x,y)

    def test_legacy_absence_is_not_a_negative_claim(self):
        x=inventory()
        self.check(x)
        self.assertIsNone(preflight_roles(x,{}))
        self.assertEqual(len(missing_roles(x)),2)
        self.assertEqual(self.r.roles(self.report(x),"T")["unknown"],["T:claim"])

    def test_aliases_in_body_background_local_and_via_resolve_after_join(self):
        x=self.draft()
        n=x["nodes"][-1]
        label=lambda k:"label:def"+k
        for k in ("statement_dependencies","context_dependencies","proof_dependencies"):
            n[k]=list(map(label,n[k]))
        for c in n["clauses"]:
            c["type_inputs"]=list(map(label,c["type_inputs"]))
            for field in ("definition","background","check_only"):
                c["roles"][field]=list(map(label,c["roles"][field]))
            for via in c["roles"]["via"]:
                via.update(target=label("X"),provider=label("F"))
        for g in n["required_checks"]:
            g["allowed_dependencies"]=list(map(label,g["allowed_dependencies"]))
        pre=x.pop("sections")
        x["sections"]=[]
        self.assertIsNone(preflight_roles(x,dict(require_clause_roles=True),regional=True))
        z=assemble([({"file":"paper.tex","index":1,"start_line":1,"end_line":4},x)],pre,self.path)
        self.check(z)
        self.assertEqual(z["nodes"][-1],self.draft()["nodes"][-1])

    def test_patch_preserves_sibling_and_composes_inside_exported_helper(self):
        x=self.draft()
        for src,dst in ((author,"mpv_source.py"),(repair_author,"mpv_patch.py")):
            (self.path/dst).write_bytes(Path(src.__file__).read_bytes())
        for legacy in (False,True):
            y=deepcopy(x["nodes"][-1])
            if legacy:
                del y["clauses"][0]["roles"]
            write_json(self.path/"draft.json",y)
            result=subprocess.run([sys.executable,"-c",'''
from mpv_patch import Patch
import json
p=Patch.__new__(Patch)
p.job={"pending":[{"finding":{"node":"T"}}]}
p._nodes={"T":json.load(open("draft.json"))}
p._changes={}
p.data={"updates":[]}
p.change(1,"clauses","body",claim="Clarified.")
p.classify(1,"body",uses=[],defines=["F"],local=["Aux"])
p.classify(1,"type",uses=["X"],background=["Context"])
print(json.dumps(p.data["updates"]))
'''],cwd=self.path,text=True,capture_output=True,check=True)
            changes=json.loads(result.stdout)
            v={(u["field"],u["key"]):u["value"] for u in changes}
            self.assertEqual(v["clauses","body"]["claim"],"Clarified.")
            self.assertEqual(v["statement_dependencies",None],["F","X"])
            self.assertEqual(v.get(("context_dependencies",None),y["context_dependencies"]),["Context"])
            self.assertNotIn(("proof_dependencies",None),v)
            self.assertEqual(len(v),len(changes))
        self.t.classify("body",uses=[],defines=["F"])
        self.assertIn("Y",self.t.row["statement_dependencies"])

    def test_review_codec_retains_empty_assertions_and_provider(self):
        x=self.draft()
        lines=[{},brief_value(x["nodes"][0]),brief_value(x["nodes"][-1])]
        self.assertEqual(lines[1]["clauses"][0]["type_inputs"],[])
        self.assertEqual(lines[1]["clauses"][0]["roles"]["via"],[])
        self.assertEqual(restore(compact(lines,[]),[]),lines[1:])

    def test_local_only_fingerprint_does_not_change_imported_type(self):
        from test_step2_evidence import StepTwoEvidenceTest
        x=self.draft()
        y=deepcopy(x)
        y["nodes"][-1]["clauses"][0]["roles"]["check_only"]=[]
        self.check(y)
        census=deepcopy(x)
        def binding(data):
            inputs=StepTwoEvidenceTest().inputs(data)
            inputs["independent_inventory"]["result"]["data"]=census
            return ReviewEvidence(inputs)
        a,b=binding(x),binding(y)
        self.assertEqual(a.context({"T"}),b.context({"T"}))
        for aspect in ("dependencies","inventory"):
            self.assertNotEqual(a.binding(("T",aspect)),b.binding(("T",aspect)))
            self.assertEqual(a.binding(("F",aspect)),b.binding(("F",aspect)))
        before,after=(node_fingerprints(z["nodes"][-1],z) for z in (x,y))
        self.assertEqual({k for k in before if before[k]!=after[k]},{"proof","goal_sources"})
        self.t.classify("body",uses=["Y","F"],background=["Context"],local=["Aux"],via=[("X","F")])
        changed=self.draft()
        self.assertNotEqual(a.context({"T"}),binding(changed).context({"T"}))
        self.assertNotEqual(before["statement"],node_fingerprints(changed["nodes"][-1],changed)["statement"])

    def test_exact_reference_and_named_claim_override_local_or_indirect_labels(self):
        x=self.draft()
        x["nodes"][0]["label"]="Named type"
        x["nodes"][-1]["clauses"][0]["claim"]="The named type supplies the output."
        x["references"]=[dict(node="T",role="statement",resolved_node="Aux",source=span(3))]
        row=compile_uses(x,self.lines)["owners"]["T"]
        conflicts={target for q in row["questions"] if q["rule"]=="role_conflict" for target in q["related"]}
        self.assertEqual(conflicts,{"X","Aux"})
        self.assertNotIn("X",x["nodes"][-1]["statement_dependencies"])

    def test_context_does_not_erase_unmapped_sibling_or_weak_signal_reason(self):
        x=self.draft()
        x["nodes"][0]["label"]="Named type"
        x["nodes"][-1]["clauses"][0]["source"]=dict(span(3),excerpt="The value is a named type.")
        x["nodes"][3]["label"]="Verification aid"
        row=compile_uses(x,self.lines)["owners"]["T"]
        self.assertTrue(any(q["related"]==["Aux"] and q["parts"]==["body"] and q["reason"] for q in row["context"]))
        self.assertTrue(any(q["related"]==["Aux"] and q["parts"]==["type"] for q in row["questions"]))
        self.assertFalse(any("X" in q["related"] for q in row["questions"]))

    def test_group_navigation_reopens_site_and_keeps_distinct_math_prompts(self):
        x=self.draft()
        x["nodes"][3]["label"]="Verification aid"
        x["nodes"][-1]["required_checks"][0]["allowed_dependencies"]=[]
        rep=self.report(x)
        groups=self.r.role_questions(rep)
        self.assertEqual(len(groups),1)
        self.assertEqual(groups[0]["sites"][0]["parts"],["type"])
        self.assertTrue(any(u["rule"]=="permission" for u in self.r.object_questions(rep,exclude_roles=True)))
        def changed(y):
            delta=repeated_questions(x,y,compile_uses(y,self.lines),self.lines)
            report=self.report(y)
            report["argument_index"]["object_delta"]=delta
            return self.r.role_questions(report,changes_only=True)
        self.assertFalse(changed(x))
        for item,expected in [("body",False),("type",True)]:
            y=deepcopy(x)
            next(c for c in y["nodes"][-1]["clauses"] if c["id"]==item)["claim"]+=" Further claim."
            self.assertEqual(bool(changed(y)),expected)
        y=deepcopy(x)
        y["nodes"][3]["clauses"][0]["claim"]+=" Revised aid."
        self.assertTrue(changed(y))
        report=self.report(y)
        report["argument_index"]["object_delta"]={"current":"unrelated"}
        with self.assertRaisesRegex(ValueError,"Different role question delta"):
            self.r.role_questions(report,changes_only=True)
