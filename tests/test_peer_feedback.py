from contextlib import chdir
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fixture_support import inventory, project
from mathpaperverifier.components.evidence_diagnostics import peer_warnings, share_choices
from mathpaperverifier.components.source_attention import permission_rows
from mathpaperverifier.core.contracts import digest


class PeerFeedback(TestCase):
    def test_cross_team_warning_requires_exact_basis_owner_and_source(self):
        with TemporaryDirectory() as tmp:
            first, second = [Path(tmp).resolve()/f"team-0{i}" for i in (1,2)]
            for team in first,second:
                team.mkdir()
                with chdir(team):
                    project("proofs")
            paper = inventory()
            paper["nodes"][1]["required_checks"][0]["allowed_dependencies"]=[]
            source = "PaperOrder/Section01.lean"
            common = {"inventory_sha256":digest(paper),"lean_sha256":"same"}
            author = {"basis":common,"nodes":[{"id":"D"}]}
            reader = {"basis":common,"nodes":[{"id":"T"}]}
            selections = {"index":{"nodes":{"D":{"proved":"paperProof"}}}}
            checks = [{"id":"local:reflexivity","goal":"stepGoal","proof":"stepCertificate"}]
            rows = {"stepCertificate":{"dependencies":["paperProof"]},"paperProof":{"source_file":source}}
            def warnings(plan=reader,errors=()):
                return peer_warnings(second,plan,paper,{},checks,rows,errors)
            self.assertFalse(warnings())
            share_choices(first,author,selections)
            result = warnings()
            self.assertEqual(result[0]["path"],["stepCertificate","paperProof"])
            self.assertFalse(warnings(errors=result))
            self.assertFalse(warnings({**reader,"basis":{**common,"lean_sha256":"other"}}))
            self.assertFalse(warnings({**reader,"basis":{**common,"inventory_sha256":"other"}}))
            self.assertFalse(warnings({**reader,"nodes":author["nodes"]}))
            lean = second/"project"/source
            lean.write_text(lean.read_text().replace("intro n; rfl","intro n; exact rfl"))
            self.assertFalse(warnings())

    def test_which_proof_inputs_to_check_never_changes_a_permission(self):
        node = inventory()["nodes"][1]
        node.update(statement_dependencies=["base"],context_dependencies=["context"],
                    proof_dependencies=["base","context","chosen","to-compare"])
        node["required_checks"].append({"kind":"statement_clause","step":None,
                                      "id":"c","allowed_dependencies":["chosen"]})
        before = deepcopy(node)
        self.assertEqual(permission_rows(node,{})["compare_clause_proofs"],{"to-compare":["c"]})
        self.assertEqual(node,before)
