from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fixture_support import PAPER, inventory, span
from mathpaperverifier.components import source_arguments as sa
from mathpaperverifier.components.source_author import Registry
from mathpaperverifier.components.object_flow import compile_uses, repeated_questions
from mathpaperverifier.components.argument_book import exact_census_links


class ObjectFlow(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        (self.root/"paper.tex").write_text(PAPER)
        self.r=Registry.__new__(Registry)
        self.r.root=self.root
        self.v=inventory()
        self.d,self.t=self.v["nodes"]
        self.t["proof_steps"][0]["premises"]=["use"]
        self.v["premises"]=[dict(node="T",id="use",kind="definition",claim="Defined locally",
                                step=None,dependencies=["D"],source=span(4))]
        self.t["required_checks"][0]["allowed_dependencies"]=[]

    def flow(self):
        return compile_uses(self.v,sa.Sources(self.root).lines)

    def report(self):
        return dict(ok=True,argument_index=sa.publish(self.root,self.v,self.root))

    def test_permission_is_neither_goal_nor_dependency(self):
        old=deepcopy(self.v)
        report=self.report()
        self.assertEqual(self.v,old)
        self.assertEqual(self.r.object_questions(report)[0]["rule"],"permission")
        self.assertEqual([q['rule'] for q in self.r.questions(report)],['law'])
        self.assertFalse(self.r.object_questions(report,"D"))
        self.assertIsNone(self.flow()["owners"]["T"]["clauses"]["T:claim"]["given"])
        t=self.r.trace_inputs(report,"T","s1")
        self.assertEqual(t["steps"]["s1"]["direct"],{"D":["use"]})
        self.assertEqual(t["steps"]["s1"]["goals"]["local:reflexivity"]["allowed"],[])
        self.t["required_checks"][0]["allowed_dependencies"]=["D"]
        self.assertEqual(self.r.object_questions(self.report()),[])

    def test_prior_path_is_explicit_no_transitive_permission(self):
        for i in range(2,6):
            key="s"+str(i)
            self.v["premises"].append(dict(node="T",id=key,kind="earlier_result",claim="Given",
                                   step="s"+str(i-1),dependencies=[],source=span(4)))
            self.t["proof_steps"].append(dict(id=key,source=span(4),claim="Output",premises=[key]))
        trace=self.r.trace_inputs(self.report(),"T","s5")
        self.assertEqual(len(trace["steps"]),5)
        self.assertEqual(len(trace["premises"]),5)
        self.assertEqual(trace["steps"]["s2"]["direct"],{})
        self.assertEqual(trace["steps"]["s2"]["via"],{"D":[["step","s1"]]})
        self.assertTrue(trace["advisory_only"])
        self.assertEqual(len(trace["spans"]),1)

    def test_lexical_match_never_overrides_explicit_types(self):
        self.d["label"]="Admissible number"
        self.t["statement_dependencies"]=[]
        c=self.t["clauses"][0]
        c["claim"]="Two admissible numbers are equal."
        def flagged():
            return any(q["rule"]=="term" for q in self.flow()["owners"]["T"]["questions"])
        self.assertTrue(flagged())
        c["type_inputs"]=[]
        self.assertFalse(flagged())
        del c["type_inputs"]
        self.v["nodes"].append({**self.d,"id":"other"})
        self.assertFalse(flagged())
        self.assertEqual(self.t["statement_dependencies"],[])

    def test_goals_and_actual_prior_inputs_reopen_navigation(self):
        baseline=deepcopy(self.v)
        def same():
            return repeated_questions(baseline,self.v,self.flow(),sa.Sources(self.root).lines)["unchanged"]
        self.assertEqual(same(),{"T":[0]})
        self.t["required_checks"][0]["claim"]="Stronger"
        self.assertEqual(same(),{})
        self.t["required_checks"][0]["claim"]=baseline["nodes"][1]["required_checks"][0]["claim"]
        self.d["clauses"][0]["claim"]="A changed definition"
        self.assertEqual(same(),{})

    def test_unrelated_step_does_not_suppress_or_reopen(self):
        base=deepcopy(self.v)
        self.t["proof_steps"].append(dict(id="extra",source=span(4),claim="Independent",premises=[]))
        report=self.report()
        meta=report["argument_index"]
        meta["object_delta"]=repeated_questions(base,self.v,self.flow(),sa.Sources(self.root).lines)
        self.assertEqual(self.r.object_questions(report,changes_only=True),[])
        self.assertEqual(len(self.r.object_questions(report)),1)
        meta["object_delta"]["current"]="stale"
        with self.assertRaises(ValueError):
            self.r.object_questions(report,changes_only=True)

    def test_trace_rejects_stale_file_and_foreign_steps(self):
        report=self.report()
        with self.assertRaises(ValueError):
            self.r.trace_inputs(report,"D","s1")
        (self.root/sa.FILE).write_text("{}")
        with self.assertRaises(ValueError):
            self.r.object_questions(report)

    def test_exact_internal_match_respects_target_offset_scope_and_duplicates(self):
        cmd=r"\ref{f}"
        (self.root/"paper.tex").write_text(cmd+" "+cmd)
        def extent(i):
            return dict(file="paper.tex",start_line=1,end_line=1,excerpt=cmd,
                        offsets=dict(start=i,end=i+len(cmd)))
        r=dict(source=extent(0),role="proof",target="f")
        refs=[r]
        c=dict(command="ref",target="f",source=extent(0),id="a")
        inputs={"inventory_checks":{"result":{"data":{"cross_references":[dict(node="T",candidate=c)]}}},
                "independent_inventory":{"result":{"data":{"references":refs}}}}
        def links(owners=("T",),assigned=()):
            return exact_census_links(inputs,owners,self.root,assigned)
        self.assertEqual(links(),[["T","a",1,"proof"]])
        self.assertFalse(links(["D"]))
        self.assertFalse(links(assigned={"census-reference:1"}))
        c["target"]="g"
        self.assertFalse(links())
        c["target"]="f"
        c["source"]=extent(len(cmd)+1)
        self.assertFalse(links())
        c["source"]=extent(0)
        refs.append(r.copy())
        self.assertFalse(links())

    def test_global_lookup_is_available_without_local_owner_and_does_not_drop_objections(self):
        from mathpaperverifier.components import argument_book as book, graph_author
        from mathpaperverifier.core.contracts import write_json
        from mathpaperverifier.core.files import file_binding
        from io import StringIO
        from contextlib import redirect_stdout
        row=dict(role="proof",target="criterion",source=span(4),reason="private")
        payload={"independent_inventory":{"result":{"data":{"references":[row]}}}}
        table=book.census_index(payload,self.root)
        self.assertNotIn("reason",table[0])
        path=self.root/book.CENSUS_FILE
        write_json(path,table)
        review=graph_author.Review.__new__(graph_author.Review)
        review.request=dict(argument_book=dict(census_sha256=file_binding(path)["sha256"]))
        review.root=self.root
        review.data={"findings":[]}
        self.assertEqual(review.census_at("paper.tex",4,"criterion"),table)
        self.assertEqual(review.census_at("another.tex",4),[])
        self.assertEqual(review.census_at("paper.tex",4,"else"),[])
        log=StringIO()
        with redirect_stdout(log):
            finding=review.find("F","foreign","Does the census include this?",span(4))
        self.assertIn("check_existing_census_positions",log.getvalue())
        self.assertEqual(review.data["findings"],[finding])
        path.write_text("[]")
        with self.assertRaises(ValueError):
            review.census_at("paper.tex",4)
