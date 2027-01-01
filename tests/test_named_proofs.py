"""Primary TeX proof boundaries are separate from the coverage of local steps."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mathpaperverifier.components.inventory_assembly import regional_labels
from mathpaperverifier.components.inventory_delta import check_proof_tail
from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.source import tex_references
from mathpaperverifier.core.tex_proofs import named_proof_gaps, named_proofs


class ProofRanges(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.paper = self.root/"paper.tex"
        self.lines = [r"\begin{theorem}\label{t} P.\end{theorem}",
                      r"% \label{t} \begin{proof}[Proof of \ref{t}]",
                      r"\begin{proof}[Proof of Theorem~\ref{t}]",
                      r"  First. % \end{proof}", "Hence P.", r"\end{proof}"]
        self.paper.write_text("\n".join(self.lines))
        self.node = dict(id="main",scope_role="target",tex_label="t",source=self.span(1,1),
                         proof_source=self.span(5,5),sources=[dict(role="proof",span=self.span(4,4))])
        self.candidate = {"nodes":[self.node]}

    def span(self,start,end):
        return dict(file="paper.tex",start_line=start,end_line=end,excerpt="\n".join(self.lines[start-1:end]))

    def test_early_hint_and_recheck_on_full_and_sparse_authoring(self):
        windows = [{"file":"paper.tex","index":1,"start_line":1,"end_line":2},
                   {"file":"paper.tex","index":2,"start_line":3,"end_line":6}]
        hint, = regional_labels(windows,self.root,tex_references(self.root))[1]
        expected = dict(file="paper.tex",start_line=3,end_line=6)
        self.assertEqual(hint["named_proof"],expected)
        issue, = named_proof_gaps(self.candidate,self.root)
        self.assertEqual(issue["expected"],expected)
        for prior in ({},dict(nodes=[dict(self.node,proof_source=self.span(3,6))])):
            with self.assertRaisesRegex(ContractError,"main t paper.tex:3-6"):
                check_proof_tail(self.candidate,prior,self.root)
        for start,end in ((3,4),(3,6),(4,5)):
            self.node["proof_source"] = self.span(start,end)
            self.assertEqual(bool(named_proof_gaps(self.candidate,self.root)),(start,end)==(3,4))

    def test_no_inference_for_ambiguous_or_indirect_proofs(self):
        original = self.paper.read_text()
        for change in (original + "\n" + r"\label{t}",
                       original + "\n" + "\n".join(self.lines[2:]),
                       original.replace("First.",r"\begin{proof} Q. \end{proof}"),
                       original.replace("First.",r"\input{other}"),
                       original.replace("Proof of Theorem","Another proof of Theorem"),
                       original.replace("First.",r"\verb|Hi|"),
                       original.removesuffix(r"\end{proof}")):
            with self.subTest(change):
                self.paper.write_text(change)
                self.assertEqual(named_proofs(self.root),{})

    def test_unrelated_label_and_prerequisite_are_not_main_proofs(self):
        for change in ({"tex_label":"other"},{"scope_role":"prerequisite"},{"source":self.span(5,5)}):
            self.assertEqual(named_proof_gaps(dict(nodes=[dict(self.node,**change)]),self.root),[])
