"""A source marker can focus a reviewer but can never decide semantics."""
import json
from unittest import TestCase
from mathpaperverifier.components.principal_claims import compare, instructions, observations


def graph(*nodes):
    return json.dumps({"format":"lean-expr-dag/1","nodes":nodes,"root":len(nodes)-1})


def const(name):
    return ["const",chr(96)+name,[]]


def definition(*nodes):
    return {"returns_prop": True, "is_proof": False, "body_expr_repr":graph(*nodes)}


def theorem(*nodes):
    return {"is_proof": True, "type_expr_repr":graph(*nodes)}


class PrincipalFocus(TestCase):
    def setUp(self):
        self.nodes = [
            {"id":"L","kind":"claim","source":{"start_line":13,"excerpt":"Give explicit inverse maps."}},
            {"id":"C","kind":"claim","source":{"start_line":17,"excerpt":r"A\cong B\cong C\cong D"}},
            {"id":"D","kind":"definition","source":{"excerpt":"explicit maps"}},
            {"id":"P","kind":"claim","proof_source":{"excerpt":"explicit maps"},"source":{"excerpt":"It exists."}}]
        self.inventory = {"nodes":self.nodes}
        self.maps = {n["id"]:{"statement":n["id"]} for n in self.nodes}
        self.one = (const("Nonempty"),const("Type"),["app",0,1])

    def test_nested_alias_and_endpoint_only_replayed(self):
        decls = {"L":definition(const("Combined")),
                 "Combined":definition(const("And"),const("A"),["app",0,1],const("Q"),["app",2,3]),
                 "A":definition(*self.one,["forallE","x",1,2,"default"]),"C":theorem(*self.one)}
        self.maps["L"]["construction"]="witness"
        focus = compare(self.inventory,self.maps,decls)
        self.assertEqual([r["node"] for r in focus],["L","C"])
        self.assertTrue(all(r["advisory_only"] for r in focus))
        self.assertEqual(focus[0]["owners"],["A"])
        self.assertEqual(focus[0]["linked_construction"],"witness")
        self.assertEqual(focus[1]["link_markers"],3)
        self.assertEqual(focus[1]["nonempty_subexpressions"],1)
        self.assertNotIn("decision",focus[0])
        self.assertNotIn("verdict",focus[1])

    def test_chain_restored_does_not_get_endpoint_warning(self):
        decls = {"C":theorem(*self.one, const("T2"),["app",0,3],const("T3"),["app",0,5],
                               const("And"),["app",7,4],["app",8,6],["app",7,2],["app",10,9])}
        self.assertFalse(compare(self.inventory,self.maps,decls))

    def test_theorem_body_hypothesis_and_bad_alias_do_not_count(self):
        proof=theorem(*self.one,const("True"),["forallE","x",2,3,"default"])
        proof["body_expr_repr"]=graph(*self.one)
        self.assertFalse(compare(self.inventory,self.maps,{"L":proof,"C":definition(const("C"))}))
        for raw in ["not an expression", "null", graph(["app",5,8])]:
            self.assertFalse(compare(self.inventory,self.maps,{"L":{"is_proof":True,"type_expr_repr":raw}}))
        self.assertEqual([v["node"] for v in observations(self.inventory,{"L","P","D"})],["L"])

    def test_blind_role_never_receives_manuscript_hints(self):
        brief=instructions("backtranslation")
        self.assertNotIn("source",brief)
        self.assertNotIn("principal_claim_focus",brief)
        self.assertIn("Nonempty",brief)
        self.assertIn("Local lemmas",instructions("primary_draft"))
        self.assertNotIn("principal_claim_focus",instructions("primary_draft"))
        self.assertIn("principal_claim_focus",instructions("statements"))
        self.assertIn("separately",instructions("statement_review"))
        self.assertEqual(instructions("inventory"),"")

    def test_navigation_binds_blind_support_only(self):
        from mathpaperverifier.components.review_packets import blind_index
        from mathpaperverifier.core.contracts import ContractError, write_json
        from mathpaperverifier.core.files import file_binding
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            root=Path(folder)
            support={"M.d":{"lean":"def d :=\n  3","kind":"definition","body_dependencies":["Nat"]},
                     "M.t":{"kind":"theorem","type":"True","auxiliary":"not-for-index"}}
            write_json(root/"lean-support.json",support)
            write_json(root/"source.json",{"statement":"other source"})
            ref=blind_index(root,support)
            self.assertEqual(set(ref),{"file","sha256","count","bytes","support_sha256","support_bytes"})
            content=(root/ref["file"]).read_text()
            self.assertEqual([json.loads(row) for row in content.splitlines()],
                [["M.d","definition","def d :=\n  3"],["M.t","theorem",None]])
            self.assertNotIn("other source",content)
            self.assertNotIn("not-for-index",content)
            self.assertEqual(ref["support_sha256"],file_binding(root/"lean-support.json")["sha256"])
            self.assertEqual(ref["sha256"],file_binding(root/ref["file"])["sha256"])
            with self.assertRaises(ContractError):
                blind_index(root,{})

    def test_premise_only_nodes_reach_the_first_turn_with_distinct_contexts(self):
        from mathpaperverifier.components.native_brief import writer_focus
        from mathpaperverifier.components.finish_author import premise_groups
        from mathpaperverifier.core.contracts import write_json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        uses=[["P1","G1"],["P1","G2"]]
        plan={"nodes":[{"key":"N1","id":"T","statement_file":"A.lean"}],
              "goals":[{"key":"G1","owner":"N1","premises":["P1","P2"],"allowed_dependencies":["A"]},
                       {"key":"G2","owner":"N1","premises":["P1"],"allowed_dependencies":[]}],
              "premises":[{"key":"P1","id":"P","kind":"earlier_result","claim":"A holds.",
                           "uses":["G1","G2"],"at":["paper.tex",1,1],"dependencies":["A"]}],
              "steps":[],"completion":{"statements":[],"construction_objects":[],"node_proofs":[],
                                       "goal_names":[],"goal_proofs":[],"steps":[],"premise_uses":uses}}
        with TemporaryDirectory() as folder:
            work=Path(folder)
            write_json(work/"evidence-plan.json",plan)
            view=writer_focus(work,{"author_bindings":{"file":"evidence-plan.json"}})
        self.assertEqual((view["distinct_premises"],view["open_uses_before_choices"]),(1,2))
        self.assertEqual(view["rows"][0][-1],["P1/G1","P1/G2"])
        group,=premise_groups(plan,uses,["N1"])
        self.assertEqual(group["uses"][0]["other_inputs"],["P2"])
        self.assertEqual(group["uses"][1]["permitted"],[])
        self.assertEqual(premise_groups(plan,uses,["G2"])[0]["uses"],group["uses"][1:])
        self.assertFalse(premise_groups(plan,[],["G2"]))
        with self.assertRaises(ValueError):
            premise_groups(plan,uses,["G3"])
        plan["premises"][0]["uses"]=["G2"]
        with self.assertRaises(ValueError):
            premise_groups(plan,uses)

    def test_finish_binds_proofs_to_frozen_templates_without_new_claims(self):
        from mathpaperverifier.components.author_remaining import pending_proof_targets
        from mathpaperverifier.components import evidence_author, finish_author
        from mathpaperverifier.core.contracts import write_json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import subprocess, sys
        plan={"nodes":[],"steps":[],"premises":[],
              "goals":[{"key":"G1","id":"lift"},{"key":"G2","id":"other"}],
              "completion":{"goal_proofs":["G1","G2"],"template":"frozen","provisional":False}}
        template={"local_goals":[{"id":"lift","goal":"A.Goal"},{"id":"other","goal":"B.Goal"}]}
        checked={"local_bindings":{"lift":{"goal":"A.Goal","signature":"checked"},
                                   "other":{"goal":"WrongName","signature":"checked"}}}
        targets=pending_proof_targets(plan,template,checked)
        self.assertEqual(targets,{"G1":"A.Goal"})
        self.assertFalse(pending_proof_targets(plan,template,{}))
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name, module in (("mpv_bind",evidence_author),("mpv_finish",finish_author)):
                (root/(name+".py")).write_bytes(Path(module.__file__).read_bytes())
            write_json(root/"evidence-plan.json",{**plan,"proof_targets":targets})
            write_json(root/"lead-symbols.json",{})
            write_json(root/"lean-index-template.json",{"base_sha256":"frozen","goals":{}})
            script="""from mpv_finish import Finish
import json
b=Finish()
for attempt in [lambda:b.goal(1,'A.Proof'),lambda:b.prove_goal(2,'B.Proof'),lambda:b.prove_goal(1,'')]:
    try: attempt()
    except ValueError: pass
    else: raise AssertionError("a mismatched or unsupported split was accepted")
b.prove_goal('G1','A.Proof')
print(json.dumps(b.index['goals']))"""
            value=json.loads(subprocess.check_output([sys.executable,"-c",script],cwd=root))
            self.assertEqual(value,{"lift":{"statement":"A.Goal","proof":"A.Proof"}})

    def test_hypothesis_language_only_prompts_for_open_clauses_never_a_verdict(self):
        from mathpaperverifier.components.principal_claims import open_clauses
        req={str(i):{"kind":kind,"node":nid,"claim":text}
             for i,(nid,kind,text) in enumerate([
                    ("A","statement_clause","This is an assumption."),
                    ("A","statement_clause","结论成立。"),
                    ("A","statement_clause","这是前提。"),
                    ("B","statement_clause","A separate conclusion."),
                    ("B","model_bridge","This assumes X.")])}
        mappings={"A":{"statement":"a"},"B":{"statement":"b","proof":"bp"}}
        goals={k:{"goal":"G"+k} for k in req}
        report=open_clauses(req,goals,{"2"},mappings)
        self.assertTrue(report["advisory_only"])
        self.assertEqual([(c["goal"],c["assumption_language"]) for c in report["targets"]],
                         [("G0",True),("G3",False)])
        self.assertFalse(open_clauses(req,goals,{"0","2","3"},mappings))
        self.assertNotIn("verdict",report)
