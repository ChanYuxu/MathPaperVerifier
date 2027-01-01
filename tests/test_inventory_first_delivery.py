"""First submission must surface the whole proof and its *own* reference duties."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from mathpaperverifier.components import source_author
from mathpaperverifier.components.inventory_assembly import regional_labels, regional_problems
from mathpaperverifier.components.inventory_first_pass import failed_draft_notes, preflight_notes
from mathpaperverifier.core.source import reference_coverage, tex_references
from mathpaperverifier.core.source_transport import SourcePointers
from mathpaperverifier.core.tex_proofs import named_proof_gaps


class InventoryFirstDelivery(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.lines = [r"\section{Introduction}", r"\begin{theorem}\label{t} P.\end{theorem}",
                      r"\section{Proofs}", r"\begin{proof}[Proof of Theorem~\ref{t}]",
                      r"By \ref{d} and \cite{a}, Q.", "Hence P.", r"\end{proof}", r"\label{d} D."]
        (self.root / "source-index.json").write_text(json.dumps({"files":[{"file":1, "source":"p.tex"}]}))

    def registry(self, *, single=False, fresh=True, targets=()):
        (self.root / "p.tex").write_text("\n".join(self.lines))
        self.refs = tex_references(self.root)
        window = dict(index=1, file="p.tex", start_line=1, end_line=2)
        labels = regional_labels([window], self.root, self.refs).get(1, [])
        sections = [{"id": str(i), "source": {"file": "p.tex", "start_line": i}} for i in (1, 3)]
        request = dict(targets=list(targets), scope="whole-paper", fresh_manuscript=fresh)
        if single:
            request.update(task={"role":"inventory"},
                           single_registry=dict(file="p.tex", sections=sections, labels=labels))
        else:
            request.update(task={"role":"inventory_partition"}, inventory_region=window,
                           regional_source_labels=labels, common_source_sections=sections)
        (self.root / "request.json").write_text(json.dumps(request))
        with patch.object(source_author, "__file__", str(self.root / "mpv_source.py")):
            return source_author.Registry()

    def expand(self, registry):
        return SourcePointers(self.root, ["p.tex"], self.refs).expand(registry.data)

    def test_cross_section_binding_preserves_step_and_keeps_reference_gate(self):
        for single, at in ((False, 6), (True, (5, 6)), (True, "named")):
            r = self.registry(single=single)
            n = r.node("T", "theorem", "P", 2, "1", tex="t", proof_at=at)
            n.step("s", 6, "Hence P.", [])
            self.assertEqual([x["target"] for x in r.proof_bindings["T"]["occurrences"]], ["t","d","a"])
            self.assertEqual(n.row["proof_section"], "3")
            self.assertEqual(n.row["proof_source"]["lines"], [4,7])
            self.assertEqual(n.row["proof_steps"][0]["source"]["lines"], [6,6])
            inv = self.expand(r)
            self.assertFalse(named_proof_gaps(inv, self.root))
            self.assertEqual([g["target"] for g in reference_coverage(inv, self.root, self.refs)], ["t","d","a"])
            self.assertEqual(inv["nodes"][0]["proof_dependencies"], [])

    def test_bind_explicit_producer_beside_the_use(self):
        r = self.registry()
        a = r.node("A","claim","A",2,"1",proof_at=(4,7))
        a.step("construct",5,"Construct the witness.",[])
        b = r.node("B","claim","B",7,"3")
        b.premise("x","earlier_result",7,"Use that particular witness.",deps=["A"])
        for producer,step in [("A","missing"),("B","construct"),("unknown","construct")]:
            with self.assertRaises(ValueError):
                b.support("x",producer,step,"Use the chosen construction.")
        b.support("x","A","construct","Use the chosen construction.")
        record, = r.data["premises"]
        self.assertEqual(record["source"],r.at(7))
        self.assertEqual(record["supporting_sources"][0]["source"],r.at(5))
        with self.assertRaises(ValueError):
            b.support("x","A","construct","Again.")

    def test_explicit_quotes_edits_partial_or_misaligned_scopes_do_not_expand(self):
        for request, at, claim in (({}, (6,6,"Hence P."), 2), ({"fresh":False}, 6, 2),
                                   ({"targets":["P"]}, 6, 2), ({}, 6, 1), ({}, 8, 2),
                                   ({}, {"file":1,"lines":[6,6]}, 2)):
            r = self.registry(**request)
            n = r.node("T", "theorem", "P", claim, "1", tex="t", proof_at=at)
            self.assertEqual(n.row["proof_source"], r.at(at))
            self.assertFalse(r.proof_bindings)

    def test_no_guess_on_shared_line_or_repeated_label(self):
        original = self.lines.copy()
        for change in ("trailing", "duplicate", "second_proof"):
            self.lines = original.copy()
            if change == "trailing":
                self.lines[6] += r" Also \ref{d}."
            elif change == "second_proof":
                self.lines.extend(original[3:7])
            else:
                self.lines.append(r"\label{t}")
            r = self.registry()
            with self.assertRaisesRegex(ValueError, "unique whole-line"):
                r.node("T", "theorem", "P", 2, "1", tex="t", proof_at="named")
            n = r.node("T", "theorem", "P", 2, "1", tex="t", proof_at=6)
            self.assertEqual(n.row["proof_source"]["lines"], [6,6])

    def test_invalid_raw_draft_shows_future_reference_gaps_without_mutating_anything(self):
        self.lines[6] += r" Also \ref{d}."
        r = self.registry()
        n = r.node("T", "theorem", "P", 2, "1", tex="t", proof_at=6)
        n.reference(self.refs[0]["id"], "background", "Proof heading.", target="T")
        n.step("s", 6, "Hence P.", [])
        n.row["sources"].append({"role":"proof", "span":r.at((5,6))})
        inv = self.expand(r)
        before = deepcopy(inv)
        errors = regional_problems(inv, {"1","3"}, self.root, self.refs)
        self.assertTrue(errors["missing_claims"])
        report = failed_draft_notes(inv, self.root, self.refs, errors["incomplete_named_proofs"])
        self.assertEqual([g["occurrence"] for g in report["full_proof_reference_gaps"]],
                         [ref["id"] for ref in self.refs[1:3]])
        item, = report["first_pass"]["item_hints"]
        self.assertEqual(item["compare_enclosing_proof"][0]["supplement"], [5,6])
        self.assertEqual(inv, before)
        self.assertTrue(named_proof_gaps(inv, self.root))

    def test_background_on_a_definition_is_advice_only(self):
        r = self.registry()
        n = r.node("D", "definition", "D", 5, "3", prose="D1")
        n.reference(self.refs[1]["id"], "background", "Notation", target="other")
        inv = self.expand(r)
        item, = preflight_notes(inv, self.root)["item_hints"]
        self.assertEqual(item["compare_background_context"], [{"target":"other","file":"p.tex","line":5}])
        self.assertEqual(inv["nodes"][0]["context_dependencies"], [])
        inv["nodes"][0]["context_dependencies"].append("other")
        self.assertEqual(preflight_notes(inv, self.root)["item_hints"], [])
