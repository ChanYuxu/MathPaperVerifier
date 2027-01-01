"""TeX label extension must not add an inference or expand the mathematical payload."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.source import derive_local_reference_targets, tex_references, verify_references
from mathpaperverifier.core.policy import source_span


class EquationAnchor(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def fixture(self, formula=r"  x=1. \label{eq:id}", suffix=""):
        lines = ["Theorem.", r"\begin{equation}", formula, r"\end{equation}", r"Apply \eqref{eq:id}."]
        (self.root/"x.tex").write_text("\n".join(lines)+suffix)
        def at(a,b=None, excerpt=None):
            return dict(file="x.tex",start_line=a,end_line=b or a,excerpt=excerpt or "\n".join(lines[a-1:b or a]))
        refs = tex_references(self.root)
        node = dict(id="T", kind="theorem", tex_label=None, source=at(1), sources=[], proof_source=at(2,5),
                    proof_steps=[dict(id="prior",source=at(2,4),premises=[]),dict(id="apply",source=at(5),premises=["p"])],
                    scope_role="target", proof_dependencies=[])
        fact = dict(id="p", node="T", kind="earlier_result", step="prior", source=at(3,excerpt="x=1"),
                    claim="The first equation", dependencies=[])
        row = dict(node="T", role="proof", use=None, resolved_node=None, command="eqref", target="eq:id",
                   source=refs[0]["source"],local_step="apply",local_premise="p")
        return dict(nodes=[node], premises=[fact], references=[row]), refs

    def test_exact_tag_record_and_closed_use(self):
        d, refs = self.fixture()
        before = deepcopy(d)
        with self.assertRaises(ContractError):
            verify_references(d,self.root,refs)
        record, = derive_local_reference_targets(d,self.root,refs)
        extension = record["label_binding"]
        self.assertEqual(extension["before"],before["premises"][0]["source"])
        self.assertEqual(extension["after"]["excerpt"],r"x=1. \label{eq:id}")
        for which in ("before","after"):
            bound = source_span(extension[which],self.root)
            self.assertEqual(bound["excerpt_sha256"],extension[which+"_sha256"])
            self.assertEqual(bound["source_sha256"],extension["source_sha256"])
        before["premises"][0]["source"] = extension["after"]
        before["references"][0]["resolved_node"] = "T"
        self.assertEqual(d,before)
        self.assertEqual(verify_references(d,self.root,refs)[0]["scope"],"local_proof")
        self.assertEqual(derive_local_reference_targets(d,self.root,refs),[])

    def assert_held(self,d,refs):
        before = deepcopy(d)
        self.assertEqual(derive_local_reference_targets(d,self.root,refs),[])
        self.assertEqual(d,before)
        with self.assertRaises(ContractError):
            verify_references(d,self.root,refs)

    def test_do_not_extend_over_other_material(self):
        for formula in (r"x=1+y\label{eq:id}",r"x=1 \quad\label{eq:id}",r"z+x=1 \label{eq:id}",
                        r"x=1.\label{eq:alternate}",r"x=1%\label{eq:id}",r"x=1\label{eq:id} =y"):
            with self.subTest(formula=formula):
                self.assert_held(*self.fixture(formula))
        self.assert_held(*self.fixture(suffix="\n"+r"\label{eq:id}"))

    def test_require_unchanged_explicit_local_steps(self):
        cases = [
            lambda x:x["nodes"][0].update(tex_label="eq:id"),
            lambda x:x["nodes"][0]["proof_steps"][0].update(source=x["premises"][0]["source"]),
            lambda x:x["nodes"][0]["proof_steps"][1].update(premises=[]),
            lambda x:x["nodes"][0]["proof_steps"][1]["source"].update(excerpt=r"Apply \eqref"),
            lambda x:x["references"][0].update(local_step="missing"),
            lambda x:x["premises"][0].update(dependencies=["T"]),
            lambda x:x["premises"][0].update(step="apply"),
            lambda x:x["premises"][0].update(kind="hypothesis"),
            lambda x:x["premises"][0]["source"].update(offsets={"start":1,"end":4}),
        ]
        for i,change in enumerate(cases):
            with self.subTest(case=i):
                d,refs = self.fixture()
                change(d)
                self.assert_held(d,refs)
