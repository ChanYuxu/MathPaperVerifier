from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mathpaperverifier.components import registry_edits
from mathpaperverifier.components.graph_review import finding_records, repeated_locator_blocker
from mathpaperverifier.core.contracts import Context, Result, Task, digest
from mathpaperverifier.core.pdf_anchors import check_pdf_anchors


TEX = r"""\begin{lemma}\label{lem:demo}
The labelled statement identifies a unique frozen paragraph near the margin.
\[
Q=R[S]/(S^2+aS+b)
\]
The final sentence ends the statement with its verified conclusion.
\end{lemma}

\begin{proof}
We first isolate a named input that is distinct from the main theorem.
Using this equality gives the first evaluation on the current page.
The final substitution identifies the required polynomial using exact data.
\end{proof}
"""


class PdfAnchorTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "view"
        self.root.mkdir()
        (self.root / "paper.tex").write_text(TEX)
        (self.root / "paper.pdf").write_bytes(b"bound PDF fixture")
        (self.root / "paper.pdf.pages").mkdir()
        self.pages = [
            "We cite Lemma 2.1 for an example in the overview.",
            "Lemma 2.1. The labelled statement identifies a unique frozen paragraph near the margin.\n"
            "Q=R[S]/(S²+aS+b)\nThe final sentence ends the statement with its verified conclusion.\n"
            "Proof. We first isolate a named input that is distinct from the main theorem.",
            "Using this equality gives the first evaluation on the current page.\n"
            "The final substitution identifies the required polynomial using exact data.",
            "Bibliography page.",
        ]
        self.pdfs = [{"source": "paper.pdf", "pages": len(self.pages)}]
        self.node = {"id": "lemma", "printed_number": "2.1", "tex_label": "lem:demo",
                     "source": self.span(1, 7), "proof_source": self.span(9, 13),
                     "pdf_location": {"file": "paper.pdf", "page": 3, "box": [0.1, 0.1, 0.9, 0.8]},
                     "proof_pdf_location": {"file": "paper.pdf", "page": 3, "box": None}}

    def span(self, start, end):
        return {"file": "paper.tex", "start_line": start, "end_line": end,
                "excerpt": "\n".join(TEX.splitlines()[start - 1:end])}

    def audit(self, *, update=False, nodes=None):
        for number, page in enumerate(self.pages, 1):
            (self.root / "paper.pdf.pages" / f"{number:04}.txt").write_text(page)
        return check_pdf_anchors({"nodes": nodes or [self.node]}, self.root, self.pdfs, update=update)

    def test_complete_clipped_equation_matches_exact_tail_and_one_tag(self):
        text = "Here is the original change\n" + r"\begin{equation}" + "\n" + r"x=u^2+v,\quad y=u-v. \label{eq:a}"
        end = "\n" + r"\end{equation}"
        (self.root/"paper.tex").write_text(text+end)
        passage = dict(file="paper.tex",start_line=1,end_line=3,excerpt=text)
        self.node.update(printed_number="4.2",tex_label="eq:a",source=passage,proof_source=passage)
        page = "Here is the original change\n       x = u2+v,   y = u−v.           (4.2)"
        self.pages[2] = page
        audit = self.audit(update=True)["bindings"]["lemma"]
        for role in ("statement","proof"):
            self.assertEqual(audit[role]["method"],"tex-entire-passage")
            self.assertEqual(audit[role]["anchors"]["entire"]["following_tex"],end)
            self.assertEqual(audit[role]["source"]["end_line"],3)
        for wrong in (page.replace("u−v","u+v"),page.replace("4.2","4.3")):
            self.pages[2] = wrong
            self.assertEqual(self.audit()["bindings"]["lemma"]["statement"]["status"],"unresolved")
        self.pages[2] = page
        (self.root/"paper.tex").write_text(text+"\n+2"+end)
        self.assertEqual(self.audit()["bindings"]["lemma"]["proof"]["status"],"unresolved")

    def test_one_tag_alignment_rejects_a_changed_line_or_an_ambiguous_number(self):
        text = r"""\begin{align}
 \alpha&=x^2+y^2,\notag\\
 \beta&=x^2-y^2. \label{eq:b}
\end{align}"""
        page = "      α = x2 + y2,\n      β = x2 − y2.                  (A.7)"
        def status(source=text):
            (self.root/"paper.tex").write_text(source)
            self.node.update(printed_number="A.7",tex_label="eq:b",proof_source=None,
                             source=dict(file="paper.tex",start_line=1,end_line=4,excerpt=source))
            return self.audit(update=True)["bindings"]["lemma"]["statement"]
        self.pages[2] = page
        result = status()
        self.assertEqual((result["method"],result["start_page"]),("tex-entire-passage",3))
        for change in (text.replace(r"\notag",""),text.replace(r"\notag",r"\intertext{test}"),
                       text.replace("x^2+y","x^3+y"),text.replace(r"\beta",r"\gamma")):
            self.assertEqual(status(change)["status"],"unresolved")
        self.pages[1] = page
        self.assertEqual(status()["status"],"unresolved")
        self.pages[1], self.pages[2] = page.splitlines()
        self.assertEqual(status()["status"],"unresolved")

    def exact_fixture(self, raw):
        from mathpaperverifier.core.pdf_exact import ExactPage
        from mathpaperverifier.core.pdf_anchors import FrozenPdfAnchors
        (self.root / "paper.tex").write_text(raw)
        for i,page in enumerate(self.pages,1):
            (self.root/"paper.pdf.pages"/f"{i:04}.txt").write_text(page)
        return ExactPage(FrozenPdfAnchors(self.root,self.pdfs), [])

    def test_short_formula_needs_exact_adjacent_words_and_a_single_occurrence(self):
        text = r"$R=\KK[a,b,c,d]$"
        excerpt = "In "+text+", put"
        raw = "\\newcommand{\\KK}{\\mathbb K}\n"+excerpt+"\n"
        self.pages[1] = "In R = K[a,b,c,d], put"
        def match(raw=raw):
            at = raw.index(text)
            return self.exact_fixture(raw).surrounding_text(
                "paper.pdf", {"file":"paper.tex","excerpt":text}, dict(start_offset=at,end_offset=at+len(text)))
        hit = match()
        self.assertEqual((hit["page"],hit["preceding_tex"],hit["following_tex"]),(2,"In ",", put"))
        self.assertIsNone(match(raw+excerpt+"\n"))
        self.assertIsNone(match(raw.replace(", put","\n, put")))
        self.pages[2] = self.pages[1]
        self.assertIsNone(match())
        self.pages[2] = ""
        self.pages[1] = "In R = K[a,b,c,e], put"
        self.assertIsNone(match())

    def test_equation_reference_without_separate_node_needs_the_original_numbered_display(self):
        claim = r"$u-vw=t$ follows from \eqref{link}"
        intro = r"Choose $\alpha,\beta\in B$ with"
        display = r"\begin{equation}"+"\n"+r"\alpha t+\beta u=1. \label{link}"+"\n"+r"\end{equation}"
        text = "\n".join([intro,display,claim])
        heading = "Choose α, β ∈ B\nwith\n     αt + βu = 1.             (4.2)"
        self.pages[0] = heading
        self.pages[2] = "So, u − vw = t follows from (4.2)."
        def match(raw=text):
            return self.exact_fixture(raw).match("paper.pdf",dict(file="paper.tex",excerpt=claim))
        found = match()
        self.assertEqual(found["page"],3)
        self.assertEqual(found["equation_origins"]["link"]["page"],1)
        self.assertIsNone(match(text+"\n"+display))
        self.assertIsNone(match(text.replace(intro,intro+"%ignored")))
        self.assertIsNone(match(text.replace("Choose","Pick")))
        self.assertIsNone(match(text.replace("beta u","beta w")))
        self.pages[0] = heading.replace("4.2","4.3")
        self.assertIsNone(match())
        self.pages[0] = heading.replace("αt","2 + αt")
        self.assertIsNone(match())
        self.pages[0] = self.pages[1] = heading
        self.assertIsNone(match())

    def test_cropped_display_needs_an_immediate_closing_delimiter(self):
        text = "Thus $p=a+b$ satisfies the identity\n"+r"\[p^2=a^2+2ab+b^2."
        self.pages[1] = "Thus p=a+b satisfies the identity p²=a²+2ab+b²."
        def match(suffix):
            return self.exact_fixture(text+suffix).surrounding_text("paper.pdf",
                {"file":"paper.tex","excerpt":text}, dict(start_offset=0,end_offset=len(text)))
        self.assertEqual(match("\n"+r"\]")["page"],2)
        for bad in (r"\end{equation}",r" x\]",r"% comment\]",r"\newpage\]"):
            self.assertIsNone(match(bad))
        self.pages[1] = self.pages[1].replace("2ab","3ab")
        self.assertIsNone(match(r"\]"))

    def test_consecutive_display_pages_must_match_every_operand_and_the_page_gap(self):
        left = "We obtain the required identity in the first algebraic presentation "+r"\[P^2=x^2+2xy+y^2.\]"
        right = "The second computation verifies the independent identity "+r"\[Q^2=x^2-2xy+y^2.\]"
        raw = left+"\n"+right
        self.pages[1] = left.replace(r"\[","").replace(r"\]","").replace("^","")+"\n  2\n"
        self.pages[2] = right.replace(r"\[","").replace(r"\]","").replace("^","")
        def match():
            return self.exact_fixture(raw).adjacent_displays("paper.pdf", {"file":"paper.tex","excerpt":raw})
        self.assertEqual([r["page"] for r in match()],[2,3])
        self.pages[1] += "extra text"
        self.assertIsNone(match())
        self.pages[1] = self.pages[1].removesuffix("extra text").replace("  2\n","  7\n")
        self.assertIsNone(match())
        self.pages[1] = self.pages[1].replace("  7\n","  2\n")
        self.pages[2] = self.pages[2].replace("-2xy","+2xy")
        self.assertIsNone(match())
        self.pages[2] = self.pages[2].replace("+2xy","-2xy")
        self.pages[3] = self.pages[2]
        self.assertIsNone(match())
        self.pages[2] = ""
        self.assertIsNone(match())

    def test_scripted_alias_sentence_and_cited_proof_have_exact_printed_anchors(self):
        aliases = "\\newcommand{\\KK}{\\mathbb K}\n\\newcommand{\\Space}{\\mathbb P}\n"
        sentence = r"This identifies the sought map into the target projective space $\Space^4_{\KK}$."
        note = r"~\cite[proof of Theorem~5.1, case~(2)]{Source}"
        citation = "The equality $f(x)=x$ follows from the uniqueness statement in Source"+note+"."
        raw = aliases+sentence+"\n"+citation+"\n"+r"\begin{thebibliography}{9}"+"\n"+r"\bibitem{Source} Text"+"\n"+r"\end{thebibliography}"
        self.pages[0] = sentence.replace(r"$\Space^4_{\KK}$","P4K")
        self.pages[1] = citation.replace(note," [1, proof of Theorem 5.1, case (2)]").replace("$","")
        self.pages[3] = "[1] Text"
        def match(s):
            return self.exact_fixture(raw).match("paper.pdf",dict(file="paper.tex",excerpt=s))
        self.assertEqual(match(sentence)["page"],1)
        self.assertEqual(match(citation)["printed_tags"],{"cite:Source":"1"})
        self.pages[0] = self.pages[0].replace("P4K","P5K")
        self.pages[1] = self.pages[1].replace("(2)","(3)")
        self.assertIsNone(match(sentence))
        self.assertIsNone(match(citation))

    def test_literal_formulas_require_every_operand_and_a_unique_rendered_location(self):
        from mathpaperverifier.core.pdf_exact import ExactPage, rendered, aliases
        from mathpaperverifier.core.pdf_anchors import FrozenPdfAnchors
        span = {"file": "paper.tex", "excerpt": r"The displayed equality $\alpha + x = y$ determines the class."}
        page = "The displayed equality α + x = y determines the class."
        (self.root / "paper.tex").write_text(span["excerpt"])
        def match():
            for i, text in enumerate(self.pages, 1):
                (self.root / "paper.pdf.pages" / f"{i:04}.txt").write_text(text)
            return ExactPage(FrozenPdfAnchors(self.root, self.pdfs), []).match("paper.pdf", span)
        self.pages[0] = page
        self.assertEqual(match()["page"], 1)
        self.pages[1] = page
        self.assertIsNone(match())
        self.pages[0] = self.pages[1] = page.replace("x", "z")
        self.assertIsNone(match())
        anchor = r"By \eqref{intro} the given polynomial $x=y$ vanishes."
        self.assertIsNone(rendered(anchor, {}, {}))
        self.assertEqual(rendered(anchor, {"intro": "(1.1)"}, {})[1], {"intro": "(1.1)"})
        self.assertEqual(aliases("\\newcommand{\\aa}{\\alpha}\n\\renewcommand{\\aa}{x}"), {})

    def test_named_reference_requires_the_unique_printed_heading_and_not_just_a_number(self):
        from mathpaperverifier.core.pdf_exact import ExactPage
        from mathpaperverifier.core.pdf_anchors import FrozenPdfAnchors
        claim = r"Lemma~\ref{lem:demo} now yields the equality $D = x\partial_t-y\partial_z$."
        (self.root / "paper.tex").write_text(TEX + "\n" + claim)
        self.pages[2] = "Lemma 2.1 now yields the equality D = x∂t − y∂z."
        def match():
            for i,text in enumerate(self.pages,1):
                (self.root / "paper.pdf.pages" / f"{i:04}.txt").write_text(text)
            return ExactPage(FrozenPdfAnchors(self.root, self.pdfs), [self.node]).match(
                "paper.pdf", {"file":"paper.tex","excerpt":claim})
        self.assertEqual(match()["page"], 3)
        self.pages[2] = self.pages[2].replace("−", "+")
        self.assertIsNone(match())
        self.pages[2] = self.pages[2].replace("+", "−")
        self.pages[3] = "Lemma 2.1. A second different heading."
        self.assertIsNone(match())
        self.pages[3] = "Bibliography"
        self.pages[1] = self.pages[1].replace("Lemma 2.1.", "Lemma 2.2.")
        self.assertIsNone(match())

    def test_literal_bibliographic_locator_rejects_changed_notes_and_custom_numbers(self):
        from mathpaperverifier.core.pdf_exact import ExactPage
        from mathpaperverifier.core.pdf_anchors import FrozenPdfAnchors
        excerpt = (r"Alpha and Beta~\cite[\S2]{AB} stated the earlier question in terms of all standard "
                   "examples in the first subdivision of the general problem.")
        body = excerpt + "\n" + "\n".join((r"\begin{thebibliography}{9}",r"\bibitem{AB} Alpha and Beta",
                                          r"\end{thebibliography}"))
        (self.root / "paper.tex").write_text(body)
        self.pages[0] = excerpt.replace(r"~\cite[\S2]{AB}", " [1, §2]")
        self.pages[3] = "[1] Alpha and Beta"
        def match():
            for i,text in enumerate(self.pages,1):
                (self.root / "paper.pdf.pages" / f"{i:04}.txt").write_text(text)
            return ExactPage(FrozenPdfAnchors(self.root, self.pdfs), []).match(
                "paper.pdf", {"file":"paper.tex","excerpt":excerpt})
        self.assertEqual(match()["printed_tags"], {"cite:AB":"1"})
        self.pages[0] = self.pages[0].replace("§2", "§3")
        self.assertIsNone(match())
        self.pages[0] = self.pages[0].replace("§3", "§2")
        self.pages[3] = "[2] Alpha and Beta"
        self.assertIsNone(match())
        self.pages[3] = "[1] Alpha and Beta"
        (self.root / "paper.tex").write_text(body.replace(r"\bibitem{",r"\bibitem[7]{"))
        self.assertIsNone(match())

    def test_equation_opening_and_numbered_closing_calculation_need_both_unique_edges(self):
        from mathpaperverifier.core.pdf_exact import ExactPage
        from mathpaperverifier.core.pdf_anchors import FrozenPdfAnchors
        header = r"This follows since \begin{equation} z^2-x^2=0. \label{eq:step}\end{equation}"
        close = r"Evaluation at $W_0$ gives $A\cong B$. By \eqref{eq:step}, this proves $C\cong A$."
        span = {"file":"paper.tex", "excerpt":header + r" \[ x^2=y^2. \] " + close}
        (self.root / "paper.tex").write_text(span["excerpt"])
        tag = {"tex_label":"eq:step","printed_number":"2.2","source":{"excerpt":header}}
        self.pages[0] = "This follows since\n    z2 − x2 = 0.                 (2.2)"
        self.pages[2] = "Evaluation at W0 gives A≅B. By (2.2), this proves C≅A."
        def match():
            for i,text in enumerate(self.pages,1):
                (self.root / "paper.pdf.pages" / f"{i:04}.txt").write_text(text)
            return ExactPage(FrozenPdfAnchors(self.root, self.pdfs), [tag]).equation_edges("paper.pdf", span)
        self.assertEqual([edge["page"] for edge in match()], [1,3])
        self.pages[1] = self.pages[2]
        self.assertIsNone(match())
        self.pages[1] = ""
        self.pages[0],self.pages[2] = self.pages[2],self.pages[0]
        self.assertIsNone(match())
        self.pages[0],self.pages[2] = self.pages[2],self.pages[0]
        self.pages[2] = self.pages[2].replace("C≅A","C≅B")
        self.assertIsNone(match())

    def test_statement_and_cross_page_proof_have_separate_physical_ranges(self):
        audit = self.audit(update=True)
        statement, proof = (audit["bindings"]["lemma"][part] for part in ("statement", "proof"))
        self.assertEqual((statement["start_page"], statement["end_page"]), (2, 2))
        self.assertEqual((proof["start_page"], proof["end_page"]), (2, 3))
        self.assertEqual(statement["tex_label"], "lem:demo")
        self.assertEqual(self.node["pdf_location"], {"file": "paper.pdf", "page": 2, "box": None})
        self.assertEqual(self.node["proof_pdf_location"]["page"], 2)
        self.assertNotEqual(proof["anchors"]["start"]["page_text_sha256"], proof["anchors"]["end"]["page_text_sha256"])
        self.assertEqual(self.audit()["corrections"], [])

    def test_formula_location_can_use_only_a_verified_enclosing_page(self):
        formula = {**self.node, "id": "quotient", "source": self.span(3, 5), "proof_source": None,
                   "tex_label": None, "printed_number": None, "pdf_location": None, "proof_pdf_location": None}
        audit = self.audit(nodes=[self.node, formula], update=True)
        location = audit["bindings"]["quotient"]["statement"]
        self.assertEqual(location["method"], "contained-on-verified-page")
        self.assertEqual(location["start_page"], 2)

    def test_a_repeated_proof_endpoint_leaves_an_unverified_range(self):
        self.pages[-1] = self.pages[2]
        original = deepcopy(self.node["proof_pdf_location"])
        proof = self.audit(update=True)["bindings"]["lemma"]["proof"]
        self.assertEqual(proof["status"], "unresolved")
        self.assertIsNone(proof["anchors"]["end"])
        self.assertEqual(self.node["proof_pdf_location"], original)

    def test_mixed_prose_and_exact_display_boundaries_use_the_same_page_order(self):
        phrase = "At this prescribed point the coordinate values are"
        tex = "\n".join((phrase, r"\[", r"x=-1,\quad y=1,\quad s=1,\quad p=2,",
                         r"\qquad X=Y=0,\quad F=-1.", r"\]"))
        (self.root / "paper.tex").write_text(tex)
        self.node.update(source={"file": "paper.tex", "start_line": 1, "end_line": 1, "excerpt": phrase},
                         proof_source={"file": "paper.tex", "start_line": 1, "end_line": 5, "excerpt": tex})
        display = "x = −1, y = 1, s = 1, p = 2, X = Y = 0, F = −1."
        self.pages[2] = phrase + "\n" + display
        proof = self.audit()["bindings"]["lemma"]["proof"]
        self.assertEqual((proof["method"], proof["start_page"], proof["end_page"]), ("tex-mixed-boundaries", 3, 3))
        self.pages[2] = display + "\n" + phrase
        self.assertEqual(self.audit()["bindings"]["lemma"]["proof"]["status"], "unresolved")
        self.pages[2], self.pages[3] = phrase + "\n" + display, display
        self.assertEqual(self.audit()["bindings"]["lemma"]["proof"]["status"], "unresolved")

    def test_tagged_equation_and_printed_equivalence_identify_only_exact_ordered_boundaries(self):
        tex = "\n".join(("This implies that", r"\begin{equation}", r"U_0=pa+sb\label{eq:linear}",
                         r"\end{equation}", "The interior of the proof goes here.",
                         "Evaluation at $U_0$ therefore gives", r"$R[U]/(pU-a,sU-b)\cong R$."))
        (self.root / "paper.tex").write_text(tex + " The next assertion is separate.")
        span = {"file": "paper.tex", "start_line": 1, "end_line": 7, "excerpt": tex}
        self.node.update(source={"file": "paper.tex", "start_line": 1, "end_line": 1, "excerpt": "This implies that"},
                         proof_source=span)
        head = "This implies that\n     U0 = pa + sb              (4.8)"
        last = "Evaluation at U0 therefore gives R[U]/(pU − a,sU − b) "
        split = last + "∼\n" + " " * len(last) + "= R. The next assertion is separate."
        def run(pages):
            self.pages = list(pages)
            return self.audit()["bindings"]["lemma"]["proof"]
        result = run([head, "", split, ""])
        self.assertEqual((result["method"], result["start_page"], result["end_page"]), ("tex-rendered-boundaries", 1, 3))
        self.assertEqual(result["anchors"]["start"]["source_equation_label"], "eq:linear")
        self.assertEqual(result["anchors"]["start"]["printed_tag"], "(4.8)")
        self.assertEqual(result["source"]["end_offset"], len(tex))
        self.assertEqual(run([head, "", last + "≅ R.", ""])["status"], "verified")
        for pages in ([head, head, split, ""], [head, "", split, split], [split, "", head, ""],
                      [head.replace("pa + sb", "pa + sb + c"), "", split, ""],
                      [head, "", split.replace("sU − b", "sU + b"), ""],
                      [head, "", split.replace("= R.", " = R."), ""],
                      [head, "", last + "∼ = R.", ""]):
            with self.subTest(pages=pages):
                self.assertEqual(run(pages)["status"], "unresolved")

    def test_page_only_return_preserves_the_exact_registered_passage(self):
        from mathpaperverifier.components import inventory_delta
        from mathpaperverifier.core.contracts import ContractError
        from mathpaperverifier.core.source_transport import SourcePointers

        self.audit()
        inventory = {"nodes": [self.node], "premises": []}
        source = self.node["proof_source"]
        finding = {"kind": "inventory", "scope": "source", "node": "lemma", "source": source,
                   "pdf_locator_parts": ["proof"], "pdf_locator_ranges": [
                       {"part": "proof", "file": "paper.pdf", "start_page": 2, "end_page": 3}]}
        review = {"findings": [finding], "checks": [{"item": "lemma", "aspect": "inventory", "decision": "gap"}]}
        locks = registry_edits.locator_only_scope(review, inventory)
        self.assertEqual(locks, {"lemma": {"proof_source": source}})
        self.assertEqual(registry_edits.locator_only_scope({**review, "findings": [
            finding, {"kind": "inventory", "scope": "mathematical"}]}, inventory), {})
        self.assertFalse(registry_edits.locator_only_scope({**review, "checks": [
            {"item": "task_scope", "aspect": "coverage", "decision": "gap"}]}, inventory))
        pointers = SourcePointers(self.root, ["paper.tex"])
        self.assertEqual(inventory_delta.check_locator_scope(inventory, locks, self.root), inventory)
        changed = deepcopy(inventory)
        changed["nodes"][0]["proof_source"] = self.span(1, 13)
        with self.assertRaisesRegex(ContractError, "PDF-only revision cannot change lemma.proof_source"):
            inventory_delta.check_locator_scope(changed, locks, self.root)
        from fixture_support import inventory as fixture_inventory
        from mathpaperverifier.core.schemas import SCHEMAS
        full = fixture_inventory()
        full["nodes"][1]["proof_source"] = source
        base = {"data": full, "sha256": digest(full), "locator_only_scope": {"T": {"proof_source": source}}}
        schema = inventory_delta.schema(SCHEMAS["inventory"], base["sha256"])
        changed_packet = deepcopy(full)
        changed_packet["nodes"][1]["proof_source"] = self.span(1, 13)
        delta = {"base_sha256": base["sha256"], "edits": [
            {"field": "nodes", "row": 2, "record": changed_packet["nodes"][1]}]}
        for packet in (changed_packet, delta):
            with self.assertRaisesRegex(ContractError, "PDF-only revision cannot change T.proof_source"):
                inventory_delta.decode(packet, schema, base, pointers, [])
        self.assertEqual(inventory_delta.decode(full, schema, base, pointers, []), full)
        # A request for a strict subpassage must be reviewed as a source change.
        narrower = {**finding, "id": "new-passage", "source": self.span(10, 12)}
        intake = {"artifact": str(self.root.parent), "result": {"data": {"view": "view", "pdfs": self.pdfs}}}
        revised, applied, pending, _ = registry_edits.plan_registry_revision(
            inventory, [narrower], self.root, {"intake": intake}, lambda _: None)
        self.assertEqual(revised["nodes"][0]["proof_source"], source)
        self.assertFalse(applied)
        self.assertIn("separate source-boundary review", pending[0]["reason"])

    def test_verified_range_needs_no_author_edit_and_conflicts_keep_their_evidence(self):
        self.audit(update=True)
        registry = {"nodes": [self.node], "premises": []}
        inputs = {"intake": {"artifact": str(self.root.parent), "result": {"data": {"view": "view", "pdfs": self.pdfs}}}}
        request = {"part": "proof", "file": "paper.pdf", "start_page": 2, "end_page": 3}
        finding = {"id": "first-location", "node": "lemma", "kind": "inventory", "scope": "source",
                   "source": self.node["proof_source"], "claim": "Show the continuation on page 3.",
                   "pdf_locator_parts": ["proof"], "pdf_locator_ranges": [request]}
        same = {**finding, "id": "second-location", "claim": "Use physical pages 2 and 3."}
        contradictory = {**finding, "id": "other-location", "pdf_locator_ranges": [{**request, "end_page": 4}]}
        findings, origins = finding_records([
            ("source-1", Result({"findings": [finding]}, session_id="A")),
            ("source-2", Result({"findings": [same, contradictory]}, session_id="B")),
        ], self.root)
        self.assertEqual(len(findings), 2)
        self.assertEqual({row["session"] for row in origins[findings[0]["id"]]["reports"]}, {"A", "B"})
        new, applied, pending, _ = registry_edits.plan_registry_revision(registry, findings, self.root, inputs, lambda _: None)
        self.assertEqual(new, registry)
        self.assertEqual([row["disposition"] for row in applied], ["already_verified"])
        self.assertEqual([row["finding"] for row in pending], [findings[1]["id"]])

    def test_unique_printed_equation_tag_ignores_mentions_in_prose(self):
        equation = r"\begin{equation}" + "\n" + r"c=hG-yU\label{eq:single}" + "\n" + r"\end{equation}"
        (self.root / "paper.tex").write_text(equation)
        node = {"id": "display", "tex_label": "eq:single", "printed_number": "A.2",
                "source": {"file": "paper.tex", "start_line": 1, "end_line": 3, "excerpt": equation},
                "proof_source": None, "pdf_location": None, "proof_pdf_location": None}
        self.pages[0] = "We cite equation (A.2) for our chosen model."
        self.pages[2] = "                c = hG − yU                    (A.2)"
        audit = self.audit(nodes=[node], update=True)
        statement = audit["bindings"]["display"]["statement"]
        self.assertEqual(statement["method"], "printed-equation-tag")
        self.assertEqual((statement["start_page"], statement["end_page"]), (3, 3))
        self.assertEqual(statement["anchors"]["tag"]["matched_text"], "(A.2)")
        self.pages[3] = self.pages[2]
        self.assertEqual(self.audit(nodes=[node])["bindings"]["display"]["statement"]["status"], "unresolved")

    def test_locator_only_finding_does_not_require_a_registry_author(self):
        self.audit()
        original = {"nodes": [self.node], "premises": []}
        inputs = {"intake": {"artifact": str(self.root.parent), "result": {"data": {"view": "view", "pdfs": self.pdfs}}}}
        finding = {"id": "page", "node": "lemma", "kind": "inventory", "scope": "source",
                   "source": self.node["source"], "pdf_locator_parts": ["statement", "proof"]}
        candidate, applied, pending, corrections = registry_edits.plan_registry_revision(
            original, [finding], self.root, inputs,
            lambda value: self.assertFalse(check_pdf_anchors(value, self.root, self.pdfs)["corrections"]))
        self.assertEqual([row["finding"] for row in applied], ["page"])
        self.assertFalse(pending)
        self.assertEqual(candidate["nodes"][0]["proof_pdf_location"]["page"], 2)
        self.assertEqual(self.node["pdf_location"]["page"], 3)
        evidence = {"candidate": candidate, "applied": applied, "pending": pending, "editor_sessions": ["review"],
                    "pdf_location_corrections": corrections, "review_attempt": "review-attempt", "review_manifest": "manifest"}
        review = {"synthetic": True, "data": {"checks": [{"item": "task_scope", "decision": "gap"}]}}
        base = {"data": original, "sha256": digest(original), "attempt": "original", "producer_sessions": ["author"]}
        stage = Task("inventory", "fixture.codex", 2, role="inventory")
        context = Context(self.root.parent, self.root.parent, "new", {"rework": [{}]}, inputs,
                          lambda: False, lambda *_: None)
        with patch.object(registry_edits, "previous_inventory", return_value=base), \
             patch.object(registry_edits, "checked_revision", return_value=(evidence, review)):
            result = registry_edits.prepared_revision(stage, context)
        self.assertEqual(result.data, candidate)
        self.assertEqual(result.origin["producer_sessions"], ["author", "review"])
        lineage = set()
        with patch.object(registry_edits, "previous_inventory", return_value=base), \
             patch.object(registry_edits, "checked_revision", return_value=(evidence, review)), \
             patch.object(registry_edits, "pending_packet", return_value={"pending": ["x"]}):
            evidence["pending"] = [{"finding": "x"}]
            self.assertIsNone(registry_edits.prepared_revision(stage, context, producer_lineage=lineage))
        self.assertEqual(lineage, {"author", "review"})

    def test_cross_page_algebra_repairs_only_the_requested_registered_proof(self):
        exact = r"""In $A[W]$ one has
\[
  W-W_0=r(hW-a)+q(y^2W-b),
\]
while $hW-a=h(W-W_0)$ and $y^2W-b=y^2(W-W_0)$. Hence
\[
  (hW-a,\ y^2W-b)=(W-W_0).
\]"""
        source = "The preceding paragraph establishes the ambient equation for the construction.\n" + exact
        source += "\nThe following paragraph defines the map for the next argument."
        (self.root / "paper.tex").write_text(source)
        self.pages = [self.pages[0],
                      source.splitlines()[0] + "\nIn A[W ] one has\n W − W0 = r(hW − a) + q(y 2 W − b),",
                      "while hW − a = h(W − W0 ) and y 2 W − b = y 2 (W − W0 ). Hence\n"
                      "(hW − a, y 2 W − b) = (W − W0 ).\n" + source.splitlines()[-1],
                      self.pages[-1]]
        expected = {"file": "paper.tex", "start_line": 2, "end_line": 9, "excerpt": exact}
        self.node.update(source={"file": "paper.tex", "start_line": 1, "end_line": 1, "excerpt": source.splitlines()[0]},
                         proof_source={"file": "paper.tex", "start_line": 1, "end_line": 10, "excerpt": source},
                         sources=[{"role": "proof", "span": expected}],
                         proof_steps=[{"source": expected}], required_checks=[])
        self.audit()
        original = {"nodes": [self.node], "premises": []}
        intake = {"artifact": str(self.root.parent), "manifest": {"sha256": "frozen-intake"},
                  "result": {"data": {"view": "view", "pdfs": self.pdfs}}}
        finding = {"id": "exact-proof", "node": "lemma", "kind": "inventory", "scope": "source",
                   "source": expected, "pdf_locator_parts": ["proof"]}

        def revision(inventory):
            return registry_edits.plan_registry_revision(inventory, [finding], self.root, {"intake": intake}, lambda _: None)

        revised, applied, pending, _ = revision(original)
        self.assertEqual(revised["nodes"][0]["proof_source"], expected)
        proof = applied[0]["pdf_locators"]["proof"]
        self.assertEqual((proof["method"], proof["start_page"], proof["end_page"]), ("tex-literal-boundaries", 2, 3))
        self.assertFalse(pending)
        self.assertEqual(original["nodes"][0]["proof_source"]["start_line"], 1)
        unchanged, applied, pending, _ = revision(revised)
        self.assertEqual(unchanged, revised)
        self.assertFalse(applied)
        self.assertEqual(pending[0]["finding"], "exact-proof")
        evidence = {"intake": intake, "inventory_checks": {"result": {"data": {}}},
                    "inventory": {"result": {"data": revised}}}
        self.assertIn("lemma", repeated_locator_blocker(evidence, evidence, [finding], [{**finding, "id": "another-review"}]))
        self.assertIsNone(repeated_locator_blocker(evidence, evidence, [finding], [
            {**finding, "source": self.node["source"]}]))

        self.pages[-1] = self.pages[2]
        self.audit()
        unchanged, applied, pending, _ = revision(original)
        self.assertEqual(unchanged["nodes"][0]["proof_source"], self.node["proof_source"])
        self.assertFalse(applied)
        self.assertEqual(pending[0]["finding"], "exact-proof")

