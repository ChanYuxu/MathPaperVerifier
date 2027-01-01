from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.manuscript import REFERENCE
from mathpaperverifier.core.revision import impact
from mathpaperverifier.core.schemas import validate
from mathpaperverifier.core.source import tex_references, verify_references
from mathpaperverifier.components.inventory_first_pass import derive_reference_edges


class EmbeddedReferenceTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "paper.tex"
        lines = [r"\begin{lemma}\label{L} Let A=X. Then P.\end{lemma}",
                 r"Use A of \ref{L}.", "Another definition."]
        self.source.write_text("\n".join(lines) + "\n")

        def make(i, name, **fields):
            span = dict(file="paper.tex", start_line=i, end_line=i, excerpt=lines[i-1])
            record = dict(id=name, source=span, kind="lemma", proof_source=None, proof_steps=[],
                          statement_dependencies=[], proof_dependencies=[], required_checks=[], sources=[],
                          tex_label=None, scope_role="target", parent_item=None)
            return {**record, **fields}
        self.parent = make(1, "lemma", tex_label="L", statement_dependencies=["A"])
        self.part = make(1, "A", kind="definition", parent_item="lemma")
        self.part["source"]["excerpt"] = "Let A=X."
        self.owner = make(2, "consumer", statement_dependencies=["A"])
        self.ref = dict(node="consumer", command="ref", source=tex_references(self.root)[0]["source"],
                        target="L", label_owner="lemma", resolved_node="A", use=None,
                        role="statement", reason="Only the definition of A is invoked.")
        self.inventory = dict(nodes=[self.parent, self.part, self.owner], references=[self.ref],
                              premises=[], citation_uses=[])

    def inspect(self):
        validate(self.ref, REFERENCE)
        return verify_references(self.inventory, self.root, tex_references(self.root))

    def test_only_the_actual_input_is_a_mathematical_dependency(self):
        binding, = self.inspect()
        self.assertEqual(binding["embedded_input"]["input_source"], self.part["source"])
        self.assertEqual(binding["embedded_input"]["label_source"], self.parent["source"])
        self.assertEqual(derive_reference_edges(self.inventory, self.root, tex_references(self.root)), [])
        self.assertEqual(self.owner["statement_dependencies"], ["A"])
        updated = deepcopy(self.inventory)
        updated["nodes"][0]["source"]["excerpt"] += " New hypothesis."
        delta = impact(self.inventory, updated)
        self.assertIn("consumer", [r["node"] for r in delta["statement"]])
        self.assertNotIn("A", [r["node"] for r in delta["statement"]])

    def test_wrong_parent_or_omitted_role_does_not_authorize_a_redirect(self):
        for row, field, bad in ((self.parent, "tex_label", "other"), (self.part, "parent_item", "other"),
                                (self.part, "kind", "lemma"), (self.ref, "role", "background"),
                                (self.ref, "reason", " "), (self.ref, "resolved_node", "lemma"),
                                (self.owner, "statement_dependencies", ["lemma"]),
                                (self.parent, "statement_dependencies", []),
                                (self.part, "source", self.parent["source"]),
                                (self.part, "source", dict(file="paper.tex", start_line=3, end_line=3,
                                                           excerpt="Another definition."))):
            with self.subTest(field=field, bad=bad):
                before = row[field]
                row[field] = bad
                with self.assertRaises(ContractError):
                    self.inspect()
                row[field] = before
        del self.ref["label_owner"]
        with self.assertRaises(ContractError):
            self.inspect()

    def test_proof_requires_a_real_use_and_rejects_unmatched_extra_site(self):
        self.ref["role"] = "proof"
        self.owner["proof_dependencies"] = ["A"]
        with self.assertRaises(ContractError):
            self.inspect()
        self.owner["proof_steps"].append(dict(id="s", source=self.owner["source"], premises=["p"]))
        self.inventory["premises"].append(dict(id="p", node="consumer", kind="definition", dependencies=["A"]))
        self.assertEqual(len(self.inspect()), 1)
        self.inventory["references"].append({**self.ref, "source": self.parent["source"]})
        with self.assertRaisesRegex(ContractError, "exactly one occurrence"):
            self.inspect()

    def test_missing_or_duplicated_printed_label_is_rejected(self):
        second = self.root / "second.tex"
        second.write_text("% comment \\label{L}\n")
        self.assertEqual(len(self.inspect()), 1)
        second.write_text("\\label{L}\n")
        with self.assertRaisesRegex(ContractError, "frozen TeX label"):
            self.inspect()
