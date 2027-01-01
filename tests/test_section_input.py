from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.source import tex_references, verify_references


class SectionProofInputTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.file = self.root / "main.tex"
        self.lines = [r"\section{Setup}\label{pre}", r"\subsection{Constructions}\label{build}",
                      "Each certificate is unique.", r"\subsection{Other}", "Every table is valid.",
                      r"\section{Counting}", r"Apply Section~\ref{pre}.", "Another step."]
        self.fact = self.item("fact", 3)
        self.consumer = self.item("consumer", 7)
        self.consumer.update(proof_dependencies=["fact"], proof_steps=[
            dict(id="count", source=self.span(7), premises=["p"])])
        self.premise = dict(id="p", node="consumer", kind="earlier_result", dependencies=["fact"])
        self.row = dict(command="ref", role="proof", node="consumer", target="pre",
                        resolved_node="fact", use=None, reason="Apply certificate uniqueness.")

    def span(self, line):
        return dict(file="main.tex", start_line=line, end_line=line, excerpt=self.lines[line-1])

    def item(self, name, line):
        return dict(id=name, source=self.span(line), scope_role="target", tex_label=None, sources=[],
                    proof_dependencies=[], statement_dependencies=[], proof_source=None, proof_steps=[])

    def check(self):
        self.lines[6] = "Apply Section~\\ref{" + self.row["target"] + "}."
        self.file.write_text("\n".join(self.lines))
        self.consumer["source"] = self.span(7)
        self.consumer["proof_steps"][0]["source"] = self.span(7)
        sites = tex_references(self.root)
        self.row["source"] = sites[0]["source"]
        return verify_references(dict(nodes=[self.fact, self.consumer], premises=[self.premise],
                                      references=[self.row]), self.root, sites)

    def test_named_section_and_subsection_record_exact_input(self):
        for label, line in [("pre", 1), ("build", 2)]:
            self.row["target"] = label
            binding = self.check()[0]["section_input"]
            self.assertEqual(binding["heading_line"], line)
            self.assertEqual(binding["uses"], [dict(step="count", premise="p")])
            self.assertEqual(binding["input_source"], self.fact["source"])

    def test_adjacent_section_is_not_the_cited_one(self):
        self.row["target"] = "build"
        self.fact["source"] = self.span(5)
        with self.assertRaises(ContractError):
            self.check()

    def test_reject_ambiguous_unattached_and_commented_labels(self):
        for line in [r"\section{Setup} text \label{pre}", r"% \section{Setup}\label{pre}",
                     r"\section{Setup}\label{pre}\label{pre}", r"\section*{Setup}\label{pre}"]:
            self.lines[0] = line
            with self.assertRaises(ContractError):
                self.check()

    def test_explicit_local_use_and_dependency_are_both_required(self):
        for container, key, wrong in [(self.premise, "dependencies", []), (self.premise, "node", "fact"),
                                      (self.consumer, "proof_dependencies", []), (self.row, "reason", " "),
                                      (self.consumer["proof_steps"][0], "premises", []),
                                      (self.row, "role", "statement")]:
            saved = container[key]
            container[key] = wrong
            with self.assertRaises(ContractError):
                self.check()
            container[key] = saved
