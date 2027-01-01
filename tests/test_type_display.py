"""Exact kernel expressions survive factoring repeated subterms for reading."""
from pathlib import Path
import subprocess
from unittest import TestCase, skipUnless

from mathpaperverifier.components.kernel_details import review_template, review_template_hash
from mathpaperverifier.components.lean import TOOLS

TEMPLATE = TOOLS / "lean_environment_audit.lean.in"
LEAN = Path.home() / ".elan/toolchains/leanprover--lean4---v4.32.0/bin/lean"


class TypeDisplay(TestCase):
    def test_only_incremental_textual_rendering_changes(self):
        final = review_template(TEMPLATE)
        draft = review_template(TEMPLATE,shared=True)
        self.assertNotIn("letDisplay",final)
        self.assertNotEqual(review_template_hash(TEMPLATE),review_template_hash(TEMPLATE,shared=True))
        self.assertEqual(final[final.index("  if rendered.contains"):],draft[draft.index("  if rendered.contains"):])
        self.assertEqual(final[:final.index("def row (env")],draft[:final.index("def row (env")])

    @skipUnless(LEAN.is_file(),"Pinned Lean fixture unavailable")
    def test_exact_reconstruction_inside_an_implicit_binder_and_an_ordinary_type(self):
        text = review_template(TEMPLATE,shared=True).split("run_cmd do",1)[0]
        text = text.replace("@@PROJECT_IMPORTS@@","")
        for entry in ("SELECTED_MODULES","INSPECTED_DECLARATIONS","STATEMENT_COMPARISONS","STATEMENT_NEGATIONS"):
            text = text.replace("@@" + entry + "@@", "#[]")
        text += r"""
open PMREnvironmentAudit
run_cmd do
  liftTermElabM do
    let small ← mkArrow (mkConst `Nat) (mkConst `Nat)
    guard <| Expr.equal small (← letDisplay small)
    let mut e := mkBVar 0
    for _ in [:12] do e := mkApp2 (mkConst `Nat.add) e e
    let body := mkApp3 (mkConst `Eq [1]) (mkConst `Nat) e e
    let t := mkForall `mpvShared0 .implicit (mkConst `Nat) body
    let marked ← letDisplay t
    guard <| marked.isForall && marked.bindingBody!.isLet
    guard <| ← isDefEq t marked
    let mut copy := marked.bindingBody!
    while copy.isLet do copy := copy.letBody!.instantiate1 copy.letValue!
    guard <| Expr.equal copy t.bindingBody!
    let closed := body.instantiate1 (mkNatLit 2)
    let mut closedCopy ← letDisplay closed
    guard <| closedCopy.isLet
    while closedCopy.isLet do closedCopy := closedCopy.letBody!.instantiate1 closedCopy.letValue!
    guard <| Expr.equal closedCopy closed
    IO.println "reconstructed"
"""
        result = subprocess.run([str(LEAN),"--stdin"],input=text,capture_output=True,text=True,timeout=60)
        self.assertEqual(result.returncode,0,result.stdout + result.stderr)
        self.assertIn("reconstructed",result.stdout)
