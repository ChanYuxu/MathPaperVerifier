"""Roadmap references cannot vanish at assembly or acquire operative roles."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.source import reference_coverage, tex_references, verify_references


class OccurrenceChecks(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.intro = r"See \ref{L} and \ref{L}, following \cite{K}."
        (self.root/"paper.tex").write_text(self.intro + "\nTheorem.\n")
        self.refs = tex_references(self.root)
        self.node = dict(id="T",tex_label=None,scope_role="target",proof_source=None,sources=[],
                         source=dict(file="paper.tex",start_line=2,end_line=2,excerpt="Theorem."))
        self.row = dict(node="T",role="background",command="ref",target="L",resolved_node=None,
                        use=None,source=self.refs[0]["source"],reason="Outline.")
        self.data = {"nodes":[self.node],"references":[self.row]}

    def test_outline_adds_only_registered_site_without_changing_sources(self):
        snapshot = deepcopy(self.data)
        self.assertEqual(reference_coverage(self.data,self.root,self.refs),[])
        evidence, = verify_references(self.data,self.root,self.refs)
        self.assertEqual(evidence["candidate"],self.refs[0])
        self.assertEqual(self.data,snapshot)
        self.data["references"].append(dict(self.row,source=self.refs[1]["source"]))
        result = verify_references(self.data,self.root,self.refs)
        self.assertEqual([r["candidate"] for r in result],self.refs[:2])

    def test_operative_or_stale_or_partial_site_stops_early(self):
        for changes in (dict(role="proof"),dict(role="statement"),dict(command="eqref"),dict(target="other"),
                        dict(source=dict(file="paper.tex",start_line=1,end_line=1,excerpt="See "+r"\ref{L}")),
                        dict(source=dict(file="paper.tex",start_line=1,end_line=1,excerpt="See "+r"\ref{"))):
            with self.subTest(changes):
                data = dict(self.data,references=[dict(self.row,**changes)])
                gap, = reference_coverage(data,self.root,self.refs)
                self.assertEqual(gap["occurrences"],[])
                errors = []
                self.assertEqual(verify_references(data,self.root,self.refs,problems=errors),[])
                self.assertEqual(errors,[gap])
                with self.assertRaises(ContractError):
                    verify_references(data,self.root,self.refs)

    def test_one_row_cannot_cover_two_identical_printed_references(self):
        whole = dict(file="paper.tex",start_line=1,end_line=1,excerpt=self.intro.split(",")[0])
        self.node["sources"] = [dict(role="context",span=whole)]
        self.row["source"] = whole
        gap, = reference_coverage(self.data,self.root,self.refs)
        self.assertCountEqual(gap["occurrences"],[r["id"] for r in self.refs[:2]])
        with self.assertRaises(ContractError):
            verify_references(self.data,self.root,self.refs)

    def test_outline_citation_requires_a_checked_application(self):
        self.row.update(command="cite",target="K",source=self.refs[2]["source"],use="u")
        with self.assertRaisesRegex(ContractError,"key, node and role"):
            verify_references(self.data,self.root,self.refs)
        self.data.update(citation_uses=[dict(id="u",node="T",role="background",external="E",
                                             source=self.row["source"])],
                         external_results=[dict(id="E",bibliographic_key="K")])
        evidence, = verify_references(self.data,self.root,self.refs)
        self.assertEqual(evidence["candidate"],self.refs[2])
        self.data["citation_uses"][0]["role"] = "proof"
        with self.assertRaises(ContractError):
            verify_references(self.data,self.root,self.refs)
