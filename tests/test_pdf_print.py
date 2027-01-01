"""The optional second extraction verifies physical positions only."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.pdf_anchors import check_pdf_anchors, verified_request
from mathpaperverifier.core.pdf_print import freeze_print_order, Vocabulary, PageText, Unsupported


class PrintOrderTest(unittest.TestCase):
    passage = r"The next identity is $a \cup b \subseteq c$ for this construction."
    printed = "The next identity is a ∪ b ⊆ c for this construction."

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.view = Path(tmp.name)
        (self.view/"paper.pdf").write_bytes(b"synthetic")
        self.pages = self.view/"paper.pdf.pages"
        self.pages.mkdir()
        self.pdf = {"source":"paper.pdf", "pages":2}
        self.node = {"id":"A", "printed_number":None, "tex_label":None, "proof_source":None,
                     "pdf_location":{"file":"paper.pdf","page":1,"box":None}, "proof_pdf_location":None}
        self.set_text(self.passage)
        for n in (1, 2):
            (self.pages/f"{n:04}.txt").write_text("Synthetic layout with split symbols.")

    def set_text(self, text, preamble=""):
        lines = len(preamble.splitlines())
        (self.view/"paper.tex").write_text(preamble + text)
        self.node["source"] = {"file":"paper.tex", "start_line":lines+1,
                               "end_line":lines+len(text.splitlines()), "excerpt":text}

    def freeze(self, a, b):
        self.pdf["print_order"] = freeze_print_order(self.view, "paper.pdf", 2, (a+"\f"+b+"\f").encode())

    def run_check(self):
        return check_pdf_anchors({"nodes":[self.node]}, self.view, [self.pdf])["bindings"]["A"]["statement"]

    def test_upgrade_only_with_measured_bytes_and_exact_source(self):
        self.assertEqual(self.run_check()["status"], "unresolved")
        self.freeze("other page", self.printed)
        row = self.run_check()
        self.assertEqual((row["method"],row["start_page"],row["end_page"]), ("print-passage",2,2))
        self.assertEqual(self.node["pdf_location"]["page"],1)
        finding = {"node":"A","kind":"inventory","scope":"source","source":self.node["source"],
                   "pdf_locator_parts":["statement"],
                   "pdf_locator_ranges":[{"part":"statement","file":"paper.pdf","start_page":2,"end_page":2}]}
        self.assertTrue(verified_request(finding, {"A":{"statement":row}}, self.view))
        self.set_text(self.passage, "A new hypothesis.\n")
        self.assertFalse(verified_request(finding, {"A":{"statement":self.run_check()}}, self.view))
        self.pdf.pop("print_order")
        self.assertEqual(self.run_check()["status"], "unresolved")

    def test_duplicated_across_pages_or_within_page(self):
        self.freeze(self.printed, self.printed)
        self.assertEqual(self.run_check()["status"],"unresolved")
        self.assertEqual(len(list(PageText(self.printed+" "+self.printed).occurrences(
            self.printed.replace(" ","")))),2)

    def test_altered_operator_and_unknown_macro(self):
        self.freeze("other page",self.printed.replace("∪","∩"))
        self.assertEqual(self.run_check()["status"], "unresolved")
        self.set_text(self.passage.replace(r"\cup",r"\alias"),
                      "\\newcommand{\\alias}{\\cap}\n\\renewcommand{\\alias}{\\cup}\n")
        self.assertEqual(self.run_check()["status"], "unresolved")

    def test_digest_of_both_pages_and_pdf_required(self):
        with self.assertRaises(ContractError):
            freeze_print_order(self.view,"paper.pdf",2,b"only one page")
        self.freeze("page",self.printed)
        (self.view/"paper.pdf").write_bytes(b"different")
        with self.assertRaises(ContractError):
            self.run_check()
        (self.view/"paper.pdf").write_bytes(b"synthetic")
        (self.pages/"print-order.raw").write_bytes(b"altered\ftext\f")
        with self.assertRaises(ContractError):
            self.run_check()

    def test_distinct_complete_boundaries_in_source_order(self):
        start = "The beginning of this unique proof identifies a distinct premise."
        (self.pages/"0001.txt").write_text(start)
        self.set_text(start+"\n"+self.passage)
        self.freeze(start,self.printed)
        row = self.run_check()
        self.assertEqual((row["method"],row["start_page"],row["end_page"]), ("print-boundaries",1,2))
        (self.pages/"0001.txt").write_text("A different layout.")
        (self.pages/"0002.txt").write_text(start)
        self.assertEqual(self.run_check()["status"], "unresolved")

    def test_mid_sentence_page_turn_requires_both_exact_fragments_and_number(self):
        first = "This particular construction starts with the indexed family. We use these equations"
        last = "and ends with the unique system of equalities for the remaining variables."
        (self.pages/"0001.txt").write_text(first)
        self.set_text(first.replace(". We",".\nWe")+" "+last)
        self.freeze(first+"\n1",last)
        row = self.run_check()
        self.assertEqual((row["method"],row["start_page"],row["end_page"]),("print-adjacent-pages",1,2))
        for a,b in ((first+"\n8",last),(first+"\n1",last.replace("equalities","inequalities")),
                    (first+"\n1","additional text "+last),(last+"\n"+first+"\n1",last),
                    (first+" 1",last)):
            self.setUp()
            (self.pages/"0001.txt").write_text(first)
            self.set_text(first.replace(". We",".\nWe")+" "+last)
            self.freeze(a,b)
            self.assertEqual(self.run_check()["status"],"unresolved")

    def test_unique_equation_label_and_number(self):
        eq = r"\begin{equation}alpha+beta=gamma\label{eq:a}\end{equation}"
        page = PageText("alpha+beta=gamma (2.4)")
        self.assertEqual(Vocabulary(eq, [page], {}, {}).equation("eq:a"), "2.4")
        for raw, pages, tags in [(eq,[page,page],{}),(eq+eq,[page],{}),
                                 (eq,[page],{"2.4":[{"page":2}]})]:
            with self.assertRaises(Unsupported):
                Vocabulary(raw,pages,{},tags).equation("eq:a")

