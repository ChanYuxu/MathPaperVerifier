"""Frozen notation and author-side checks never manufacture mathematical decisions."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fixture_support import PAPER, inventory, span
from mathpaperverifier.components.inventory_first_pass import (
    census_notes, derive_reference_edges, edge_hints, notation_index, preflight_notes, window_notations,
)
from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.source import tex_references, verify_references


class FirstPass(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.view = Path(tmp.name)
        self.tex = self.view / "paper.tex"
        self.tex.write_text(PAPER)

    def test_census_reference_questions_never_reclassify_an_occurrence(self):
        census = {"nodes":[],"references":[dict(role=role,source=span(i),target="x",reason=why)
                    for i,(role,why) in enumerate([("proof","Used inside the lemma."),
                             ("proof","Credits the source. The local proof gives a derivation."),
                             ("statement","Distinguishes two conventions."),
                             ("background","Used to obtain the map.")],1)]}
        before = deepcopy(census)
        notes = census_notes(census,self.view,["paper.tex"])
        self.assertEqual(notes["reference_contributions"],[
            {"number":i,"file":"paper.tex","lines":[i,i]} for i in (2,3,4)])
        self.assertTrue(notes["advisory_only"])
        self.assertEqual(before,census)

    def test_source_only_census_prompts_keep_prose_and_compound_bridges_distinct(self):
        text = [r"\begin{document}", r"% see \ref{A} with $X$", r"As in \ref{A}, the maps on $X$",
                "have a common inverse.", "", r"Let $Y=X/H$ and specialize \eqref{B}.",
                r"\begin{thebibliography}{10}", r"Ignore \ref{C} in $X$.", r"\end{document}"]
        self.tex.write_text("\n".join(text))
        source = {"file":"paper.tex", "start_line":6, "end_line":6, "excerpt":text[5]}
        node = {"id":"Y", "source":source, "proof_steps":[], "risks":[],
                "clauses":[{"source": source}, {"source": source}]}
        snapshot = deepcopy(node)
        notes = census_notes({"nodes":[node]}, self.view, ["paper.tex"])
        self.assertEqual(notes["uncovered_reference_paragraphs"], [{"file":"paper.tex", "lines":[3,4]}])
        self.assertEqual(notes["compound_transitions"][0]["item"], "Y")
        self.assertTrue(notes["advisory_only"])
        self.assertEqual(node, snapshot)
        node["proof_steps"].append({"source":source})
        self.assertFalse(census_notes({"nodes":[node]},self.view,["paper.tex"])["compound_transitions"])

    def test_proof_steps_do_not_hide_a_separately_used_object_or_late_consequence(self):
        lines = [r"\begin{document}", "We need the factorization.", r"Put $Q=X/Y$.",
                 r"Let $f$ be the projection.", "It is surjective.", "End of the argument.", "",
                 r"Thus $Q$ has a universal property.", r"\begin{thebibliography}{1}", r"For $Y$.", r"\end{document}"]
        self.tex.write_text("\n".join(lines))
        def span(i, j):
            return dict(file="paper.tex", start_line=i, end_line=j, excerpt="\n".join(lines[i-1:j]))
        record = {"nodes": [{"id": "P", "source": span(2, 6), "proof_steps": [{"source": span(3, 8)}],
                             "clauses": [], "risks": []}]}
        saved = deepcopy(record)
        notes = census_notes(record, self.view, ["paper.tex"])
        self.assertEqual(notes["nested_candidates"][0]["inspect_lines"], [3, 4])
        self.assertEqual(notes["outside_observed_statements"], [{"file": "paper.tex", "lines": [8, 8]}])
        self.assertTrue(notes["advisory_only"])
        self.assertEqual(record, saved)

    def test_prose_definitions_are_visible_before_other_authors_submit(self):
        self.tex.write_text(
            r"""Here $\KK^{[m]}$ denotes a polynomial ring.
We use \(Q(x,y)\) for notation.
The function $Q(X,Y)$ stands for a transformation.
% $A(x,y)$ denotes its inverse.
$a\cong\KK^{[b-1]}$, $Q(x,z)$, $Q(x,y,z)$.
$Q(z,t)$ % Q(x,y)
""")
        notes = notation_index(self.view, ["paper.tex"])
        self.assertEqual([x["line"] for x in notes], [1, 3])
        self.assertEqual([x["use_lines"] for x in notes], [[5], [2, 5, 6]])
        area = {"file": "paper.tex", "start_line": 5, "end_line": 5}
        self.assertEqual([x["use_lines"] for x in window_notations(notes, area)], [[5], [5]])
        self.assertFalse(window_notations(notes, {**area, "file": "other.tex"}))

    def test_rendered_page_navigation_uses_the_frozen_edition_only(self):
        from mathpaperverifier.components.graph_brief import page_index
        source = {"view":"view", "pdfs":[{"source":"v/abc.pdf","pages":1,"images":["images/page-1.png"]}]}
        inputs = {"intake":{"artifact":str(self.view), "result":{"data":source}}}
        text = self.view/"view/v/abc.pdf.pages/0001.txt"
        text.parent.mkdir(parents=True)
        text.write_text("Source text")
        image = self.view/"images/page-1.png"
        image.parent.mkdir()
        image.touch()
        self.assertEqual(page_index(inputs),[{"file":"v/abc.pdf","physical_page":1,
                                            "rendered":str(image.resolve()), "text":str(text.resolve())}])
        source["pdfs"][0]["pages"] = 2
        with self.assertRaises(ContractError):
            page_index(inputs)

    def test_reverse_use_distinguishes_exact_offsets_proof_and_statement(self):
        inv = inventory()
        origin, target = inv["nodes"]
        target["statement_dependencies"] = []
        origin["sources"] = [{"role":"use", "span": span(3)}, {"role":"use", "span": span(4)}]
        before = deepcopy(inv)
        notes = edge_hints(inv, self.view)
        self.assertEqual([(x["node"], x["role"], x["target"]) for x in notes], [("T","statement","D")])
        self.assertEqual(before, inv)
        self.assertEqual(edge_hints(inv, self.view, targets=["D"]), [])
        target["statement_dependencies"] = ["line:2"]
        self.assertFalse(edge_hints(inv, self.view))
        target["proof_dependencies"] = []
        self.assertEqual(edge_hints(inv, self.view)[0]["role"], "proof")
        target["source"] = {**span(3), "excerpt": "Every natural number"}
        target["statement_dependencies"] = []
        origin["sources"] = [{"role":"use", "span": {**span(3), "excerpt": "admissible"}}]
        self.assertFalse(edge_hints(inv, self.view))

    def test_passage_hints_bind_exact_text_and_only_prompt_the_owner(self):
        x = inventory()
        t = x["nodes"][1]
        t["source"] = {**span(3), "excerpt":"admissible"}
        x["excluded"] = [{"source":{**span(3), "excerpt":"natural number"}}]
        t["proof_steps"].append({"id":"s2", "source":span(3), "premises":[]})
        x["premises"] = [{"id":"p","node":"T","kind":"hypothesis","step":"s1","dependencies":[]}]
        before = deepcopy(x)
        hints = preflight_notes(x,self.view)["item_hints"][-1]
        self.assertNotIn("statement_in_exclusion", hints)
        self.assertEqual(hints["check_separate_proof_passage"], ["s2"])
        self.assertEqual(hints["hypotheses_with_introducing_step"], ["p"])
        self.assertEqual(x, before)
        t["sources"] = [{"role":"proof", "span":span(3)}]
        x["excluded"][0]["source"] = span(3)
        hints = preflight_notes(x,self.view)["item_hints"][-1]
        self.assertNotIn("check_separate_proof_passage", hints)
        self.assertEqual(hints["statement_in_exclusion"], [[3,3]])
        self.assertEqual(preflight_notes(x,self.view,targets={"D"})["item_hints"][0]["node"],"D")

    def test_cross_line_proof_sentence_remains_an_author_choice(self):
        text = [r"By \ref{main} the dimension is", "four. The second assertion follows."]
        self.tex.write_text(PAPER + "\n".join(text))
        part = lambda i:dict(file="paper.tex",start_line=i+5,end_line=i+5,excerpt=text[i])
        x = inventory()
        t = x["nodes"][1]
        t["proof_source"] = dict(file="paper.tex",start_line=5,end_line=6,excerpt="\n".join(text))
        t["proof_steps"] = [dict(id=str(i),source=part(i),premises=[]) for i in range(2)]
        hint = preflight_notes(x,self.view)["item_hints"][-1]
        self.assertEqual(hint["split_proof_sentence"], [["0","1"]])
        self.assertNotIn("check_separate_proof_passage", hint)

    def test_material_steps_are_hints_only_and_keep_missing_origins_visible(self):
        inv = inventory()
        target = inv["nodes"][1]
        target["proof_steps"][0]["premises"] = ["p"]
        target["proof_steps"].append({"id":"s2", "source":span(4), "premises":[]})
        inv["premises"] = [{"id":"p", "node":"T", "kind":"earlier_result", "step":"s1", "dependencies":[]}]
        before = deepcopy(inv)
        notes = preflight_notes(inv, self.view)
        self.assertTrue(notes["advisory_only"])
        first, second = notes["item_hints"][-1]["steps"]
        self.assertEqual(first["origin_not_earlier"], ["p"])
        self.assertEqual(first["permissions_to_compare"], {"local:reflexivity":["D"]})
        self.assertTrue(second["no_registered_inputs"] and second["no_step_goal"])
        self.assertEqual(before, inv)
        target["proof_steps"][0]["premises"] = ["other-author"]
        first = preflight_notes(inv, self.view)["item_hints"][-1]["steps"][0]
        self.assertEqual(first["check_at_join"], ["other-author"])

    def test_permission_paths_only_use_registered_earlier_results(self):
        from mathpaperverifier.components.source_attention import indirect_permissions
        from copy import deepcopy
        goal = {"id": "end", "step": "last", "allowed_dependencies": ["A", "B"]}
        node = {"id": "n", "proof_steps": [{"id": "s", "premises": ["ab"]},
                {"id": "t", "premises": ["s0"]}, {"id": "last", "premises": ["t0", "a"]}],
                "required_checks": [goal]}
        origins = {"ab": [{"dependencies": ["A", "B"]}], "a": [{"dependencies": ["A"]}],
                   "s0": [{"node": "n", "kind": "earlier_result", "step": "s"}],
                   "t0": [{"node": "n", "kind": "earlier_result", "step": "t"}]}
        before = deepcopy((node, origins))
        self.assertEqual(indirect_permissions(node, origins), [
            {"check": "end", "step": "last", "dependency": "B", "via_premises": ["t0", "s0", "ab"]}])
        self.assertEqual((node, origins), before)
        for changes in ({"step": "last"}, {"step": "t"}, {"node": "elsewhere"}, {"kind": "assumption"}):
            altered = {**origins, "s0": [dict(origins["s0"][0], **changes)]}
            self.assertEqual(indirect_permissions(node, altered), [])
        for unresolved in ([], origins["s0"] * 2):
            self.assertEqual(indirect_permissions(node, {**origins, "s0": unresolved}), [])

    def test_foundational_cone_uses_only_bound_statement_and_context_edges(self):
        from mathpaperverifier.components.source_attention import consumers, priority_rows
        base, theorem = inventory()["nodes"]
        base["required_checks"] = []
        theorem["statement_dependencies"] = ["line:2"]
        context = {**theorem, "id": "C", "statement_dependencies": [], "context_dependencies": ["T"]}
        extra = {**context, "id": "X", "context_dependencies": [], "proof_dependencies": ["D"]}
        nodes = [base, theorem, context, extra]
        self.assertEqual(consumers(nodes), {"D": 2, "T": 1})
        self.assertEqual(priority_rows(nodes)[0]["node"], "D")
        self.assertEqual(priority_rows(nodes, targets={"T"}), [])
        extra["source"] = base["source"]
        self.assertNotIn("D", consumers(nodes))

    def test_certificate_suggestions_distinguish_the_written_inference_from_its_statement(self):
        from mathpaperverifier.components.inventory_first_pass import inference_attention
        from mathpaperverifier.components.source_author import Node
        node = {"id":"owner","proof_steps":[],"required_checks":[]}
        from types import SimpleNamespace
        n = Node(SimpleNamespace(at=lambda x:x), node)
        line = {**span(4), "excerpt": r"By \eqref{A}, \[a+b=0.\]"}
        n.step("a", line, "Calculate from A.", ["p","q"])
        n.check("statement", "statement_clause", line, "Equality.")
        n.step("b", span(4), "Substitute the result.", ["input"])
        origins = {"input":[{"node":"owner","step":"a"}]}
        before = deepcopy(node)
        cues = inference_attention(node, {None:[node["required_checks"][0]]}, origins)
        self.assertEqual(before, node)
        self.assertEqual(cues[0]["consumers"], ["b"])
        self.assertIn("display", cues[0]["compare"])
        self.assertIn("combined_inputs", cues[0]["compare"])
        self.assertEqual(cues[1]["compare"], ["conclusion"])
        n.local("a", allowed=["A"], claim="Calculate, retaining the common factor.")
        with self.assertRaises(ValueError):
            n.local("a", allowed=["A"])
        self.assertEqual(node["required_checks"][-1]["id"], "local:owner/a")
        n.step("z", span(4), "Cancel.", ["input"], local=True, allowed=[])
        self.assertEqual(node["required_checks"][-1]["claim"], "Cancel.")
        self.assertEqual(node["required_checks"][-1]["allowed_dependencies"], [])
        self.assertFalse(inference_attention(node, {"a":[1],"z":[1]}, origins))

    def test_permission_contrasts_do_not_change_the_authors_edges(self):
        x = inventory()
        node = x["nodes"][1]
        node["proof_steps"][0]["premises"] = ["input"]
        node["proof_dependencies"].append("A")
        x["premises"] = [{"id":"input","node":"T","kind":"earlier_result","step":None,"dependencies":["D","A"]}]
        node["required_checks"].append({**node["required_checks"][0], "id":"other", "step":None})
        original = deepcopy(x)
        row = preflight_notes(x, self.view)["item_hints"][-1]
        self.assertEqual(row["permission_differences"][0]["premise_dependencies_not_listed"], ["A"])
        self.assertEqual(row["same_permissions_across_steps"][0]["allowed"], ["D"])
        self.assertEqual(x, original)

    def references(self):
        labels = [r"\label{source} A definition.", r"See \ref{source}."]
        self.tex.write_text("\n".join(labels) + "\n")
        refs = tex_references(self.view)
        source = lambda i: {"file":"paper.tex","start_line":i,"end_line":i,"excerpt":labels[i-1]}
        nodes = [{"id":n,"source":source(i),"proof_source":None,"sources":[],"tex_label":"source" if i==1 else None,
                  "statement_dependencies":[],"proof_dependencies":[],"context_dependencies":[]} for i,n in enumerate(["D","T"],1)]
        row = {"node":"T","role":"statement","resolved_node":"D","command":"ref","source":refs[0]["source"],
               "target":"source", "use":None}
        return {"nodes":nodes,"references":[row]}, refs

    def test_one_exact_authored_occurrence_projects_only_the_declared_role(self):
        inv, refs = self.references()
        with self.assertRaises(ContractError):
            verify_references(inv, self.view, refs)
        result = derive_reference_edges(inv, self.view, refs)
        self.assertEqual([row["occurrence"] for row in result], [refs[0]["id"]])
        self.assertEqual(inv["nodes"][1]["statement_dependencies"], ["D"])
        self.assertFalse(inv["nodes"][1]["proof_dependencies"])
        self.assertEqual(derive_reference_edges(inv, self.view, refs), [])
        self.assertEqual(len(verify_references(inv, self.view, refs)), 1)

    def test_unknown_local_background_cycle_and_ambiguous_targets_never_project(self):
        for change in (lambda i: i["references"][0].update(resolved_node=None),
                       lambda i: i["references"][0].update(role="background"),
                       lambda i: i["references"][0].update(local_step="ambiguous"),
                       lambda i: i["references"].append(deepcopy(i["references"][0])),
                       lambda i: i["nodes"][0].update(proof_dependencies=["T"]),
                       lambda i: i["nodes"][0]["source"].update(excerpt="A definition."),
                       lambda i: self.tex.write_text(self.tex.read_text() + r"\label{source}")):
            inv, refs = self.references()
            change(inv)
            before = deepcopy(inv)
            self.assertFalse(derive_reference_edges(inv, self.view, refs))
            self.assertEqual(before, inv)
