"""A maintainable source tree must not transfer a mathematical verdict."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from mathpaperverifier.pipeline.migration import compare_declarations,compare_items
from mathpaperverifier.pipeline.reorganization import layout_plan,validated_moves,move_modules
from mathpaperverifier.core.contracts import ContractError


class CheckedEditions(TestCase):
    def setUp(self):
        self.old={"N.main":{"source_file":"Paper.Body.lean","module":"Paper.Body","source_range":[1,0,1,1],
                            "source_sha256":"c","type_expr_repr":"exact type","expanded_type_expr_repr":"expanded",
                            "is_proof":True,"body_expr_repr":"actual proof","type":"printed condition",
                            "expanded_type_fingerprint":"decorated 1"}}

    def test_compare_rendering_and_real_changes_separately(self):
        def changes(**kwargs):
            after={"N.main":{**self.old["N.main"],**kwargs}}
            return compare_declarations(self.old,after)["rows"][0]["changes"]
        self.assertEqual(changes(),["exact"])
        self.assertEqual(changes(type="printed condition 2",expanded_type_fingerprint="decorated 2"),["rendering_only"])
        self.assertEqual(changes(type_expr_repr="weaker"),["type"])
        self.assertEqual(changes(expanded_type_expr_repr="weaker"),["type"])
        self.assertEqual(changes(body_expr_repr="other"),["proof"])
        self.assertEqual(changes(source_file="Paper/Header.lean"),["position"])
        self.assertIn("definition",changes(is_proof=False,body_expr_repr="other definition"))
        self.assertIn("type",changes(unsafe=True))

    def test_rename_is_a_lead_only(self):
        new={"other":self.old["N.main"],"another":self.old["N.main"]}
        report=compare_declarations(self.old,new)
        self.assertEqual(report["counts"],{"removed":1,"added":2})
        self.assertEqual(report["rows"][0]["possible_renames"],["another","other"])

    def snapshot(self):
        node={"id":"thm:stable","printed_number":"1.1","source":{"excerpt":r"\label{thm:stable}"},
              "kind":"theorem","section":"s1","proof_section":"s2"}
        row={"statement":"N.main","proof":"N.main","node":node["id"]}
        return SimpleNamespace(inventory={"nodes":[node]},rows=self.old,step="proof_checks",
            audit={"node_bindings":{row["node"]:{"proof":"p"}},"mappings":[row],"audit_summary":{"modules":["Paper.Body"]}},
            reference=lambda:{"checkpoint":"proof_checks","edition_id":"paper-v1"})

    def test_number_change_keeps_id_but_needs_review(self):
        a,b=self.snapshot(),self.snapshot()
        self.assertEqual(compare_items(a,b,True)["rows"][0]["actions"],["same_record_candidate"])
        b.inventory["nodes"][0]["printed_number"]="6.4"
        item=compare_items(a,b,True)["rows"][0]
        self.assertEqual(item["current"]["item_id"],item["before"]["item_id"])
        self.assertNotEqual(item["current"]["revision_id"],item["before"]["revision_id"])
        self.assertEqual(item["possible_correspondences"],["thm:stable"])
        self.assertEqual(item["actions"],["review_correspondence"])
        self.assertIn("inheritance_forbidden",compare_items(a,b,False)["rows"][0]["actions"])
        b.audit["node_bindings"]={}
        self.assertIn("missing_evidence",compare_items(a,b,True)["rows"][0]["actions"])

    def test_plan_freezes_edition_and_checks_collisions(self):
        plan=layout_plan(self.snapshot())
        self.assertFalse(plan["acceptance_inherited"])
        self.assertEqual(plan["modules"][0]["sections"],["s1","s2"])
        plan["modules"].append({"name":"Paper.Another"})
        for target in ("Paper.Body","Paper.another","Other.New","../New","Paper.Outer/New","Paper"):
            with self.assertRaises(ContractError):
                validated_moves(plan,{"source":plan["source"],"moves":{"Paper.Body":target}})
        with self.assertRaises(ContractError):
            validated_moves(plan,{"source":{},"moves":{"Paper.Body":"Paper.New"}})
        with self.assertRaises(ContractError):
            validated_moves(plan,{"source":plan["source"],"moves":{"Paper.Body":"Paper.New","Paper.Another":"Paper.NEW"}})

    def test_exact_bytes_and_forwarders(self):
        with TemporaryDirectory() as td:
            root=Path(td)
            (root/"Paper").mkdir()
            raw=b"module\npublic import Lean\n"
            raw2=b"import Paper.A\r\n"
            (root/"Paper/A.lean").write_bytes(raw)
            (root/"Paper/B.lean").write_bytes(raw2)
            move_modules(root,{"Paper.A":"Paper.Support.A","Paper.B":"Paper.Section01"})
            self.assertEqual((root/"Paper/Support/A.lean").read_bytes(),raw)
            self.assertEqual((root/"Paper/Section01.lean").read_bytes(),raw2)
            self.assertEqual((root/"Paper/A.lean").read_text(),"module\npublic import Paper.Support.A\n")
            self.assertEqual((root/"Paper/B.lean").read_text(),"import Paper.Section01\n")
            with self.assertRaises(ContractError):
                move_modules(root,{"Paper.A":"Paper.Section01"})

    def test_hygienic_binder_changes_are_visible_but_constants_are_not_normalized(self):
        import json
        def dag(module,constructor):
            name='inst.«_@».'+module+' "_hygCtx" "_hyg"'
            return json.dumps({"format":"lean-expr-dag/1","nodes":[[constructor,name,1,2,"Implicit"]]})
        for constructor,expected in (("lam","type_binder_names"),("letE","type_binder_names"),("const","type")):
            inputs=[{"m":{**self.old["N.main"],"type_expr_repr":dag(module,constructor)}} for module in ("A","B")]
            row=compare_declarations(*inputs)["rows"][0]
            self.assertEqual(row["changes"],[expected])
            self.assertNotEqual(row["term_hashes"]["before"],row["term_hashes"]["after"])

    def test_moved_helper_is_linked_to_its_indirect_users(self):
        from mathpaperverifier.pipeline.reorganization import consumers
        req=self.snapshot()
        req.rows={"N.main":{"dependencies":["N.middle"]},"N.middle":{"dependencies":["N.support"]},"N.support":{}}
        req.audit["checked_certificates"]=[{"id":"P","outcome":"proved","proof":"N.main"}]
        links=consumers(req,req.rows,{"N.support"})
        self.assertEqual(links["before"],links["after"])
        self.assertEqual(links["after"][0]["checks"],["P"])
        self.assertEqual(links["after"][0]["path"],["N.main","N.middle","N.support"])

