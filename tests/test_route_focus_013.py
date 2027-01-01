"""Focused repair transport gives no approval or inference authority to helpers."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from mathpaperverifier.components.lean import dependency_path
from mathpaperverifier.components.route_focus import dependencies, implicit_arguments, notices, prepare
from mathpaperverifier.components.route_choice import expand
from mathpaperverifier.core.contracts import ContractError, RevisionRequired
from mathpaperverifier.core.dispositions import check_repair_dependencies


def source(a,b):
    return {"file":"paper.tex", "start_line":a, "end_line":b}


class AuthorRouteTest(unittest.TestCase):
    def setUp(self):
        self.node={"id":"t","scope_role":"target","kind":"theorem","source":source(1,6),
                   "proof_steps":[{"id":"s"},{"id":"t2"}]}
        self.raw=b'{"mappings":[{"node":"t","proof":"proof","statement":"goal"}],"repairs":[]}'
        self.plan={"base_sha256":hashlib.sha256(self.raw).hexdigest(),
                   "targets":{"t":{"proof":"proof","statement":"goal","step_ids":["s","t2"],
                                  "local":["aux","base"],"other_project_names":["extra"]}}}
        self.row={"id":"r","node":"t","step":"s","steps":["s","t2"],"kind":"routine_completion",
                  "affected_nodes":["t"],"reason":"Insert the implicit substitution.",
                  "added":[1],"allowed":[2]}
        self.rows={name:{"module":"M","dependencies":deps}
                   for name,deps in [("proof",["goal","aux"]),("goal",[]),("aux",["base"]),("base",[])]}

    def test_advisory_is_local_to_assigned_inline_arguments(self):
        nodes=[self.node,dict(self.node,id="sep",proof_source=source(7,9)),
               dict(self.node,id="overlap",proof_source=source(6,9)),
               dict(self.node,id="one",proof_steps=[{"id":"s"}]),
               dict(self.node,id="definition",kind="definition"),
               dict(self.node,id="other"), dict(self.node,id="context",scope_role="context")]
        warnings=list(implicit_arguments({"nodes":nodes},[n["id"] for n in nodes if n["id"]!="other"]))
        self.assertEqual([(w["node"],w["overlapping_passage"]) for w in warnings],[("t",False),("overlap",True)])
        with tempfile.TemporaryDirectory() as directory:
            ctx=SimpleNamespace(config={"rework":[{"review":{}}]},run=Path(directory),work=Path(directory),
                                inputs={"inventory":{"result":{"data":{"nodes":[self.node]}}}})
            self.assertEqual(notices(ctx,["t"],[]),[])
            req={"instructions":"base"}
            prepare(SimpleNamespace(role="proofs",options={}),ctx,req,json.loads(self.raw))
            data=json.loads((ctx.work/"proof-route-focus.json").read_text())
            self.assertTrue(data["advisory_only"])
            self.assertNotIn("reader_requests",data)
            self.assertFalse((ctx.work/"mpv_route.py").exists())

    def test_expansion_preserves_declarations_and_requires_an_explicit_basis(self):
        value=expand(self.plan,self.raw,[self.row])
        self.assertEqual(value["mappings"],json.loads(self.raw)["mappings"])
        r=value["repairs"][0]
        self.assertEqual((r["added_lemmas"],r["allowed_dependencies"]),(["aux"],["base"]))
        self.assertIsNone(r["original_certificate"])
        self.assertEqual(dependencies(self.rows,"proof"),{"goal","aux","base"})
        with self.assertRaises(ValueError): expand(self.plan,self.raw+b" ",[self.row])
        for case in ([], [self.row,self.row], [{}], [None], *([dict(self.row,**change)] for change in (
                {"id":""},{"node":"not-assigned"},{"steps":["other"]},{"allowed":[]},{"added":[True]},
                {"allowed":[1,2]}, {"allowed":["bogus"]}, {"affected_nodes":"t"}, {"reason":" "},
                {"steps":[{}]},{"id":"bad","kind":"accepted"}))):
            with self.subTest(case=case),self.assertRaises(ValueError): expand(self.plan,self.raw,case)

    def test_explicit_ranges_expand_once_and_preserve_the_checked_source(self):
        target = self.plan["targets"]["t"]
        target["local"].extend(["b","c","d"])
        target["revised_source"] = source(3,5)
        row = dict(self.row,allowed=[[2,4],5])
        r = expand(self.plan,self.raw,[row])["repairs"][0]
        self.assertEqual(r["allowed_dependencies"],["base","b","c","d"])
        self.assertEqual(r["revised_source"],source(3,5))
        for bad in ([[1,5]],[[2,3],[3,5]],[[3,2]],[[0,5]],[[2,True]],[[2,10**9]],[[2,3,4]]):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                expand(self.plan,self.raw,[dict(row,allowed=bad)])

    def test_only_a_routine_completion_on_a_stepless_node_can_choose_the_node(self):
        row = dict(self.row,step=None,steps=[])
        with self.assertRaises(ValueError):
            expand(self.plan,self.raw,[row])
        self.plan["targets"]["t"]["step_ids"]=[]
        result = expand(self.plan,self.raw,[row])["repairs"][0]
        self.assertIsNone(result["step"])
        self.assertEqual(result["steps"],[])
        for override in ({"kind":"substantive_completion"},{"kind":"local_repair"},
                         {"steps":["unknown"]},{"step":""},{"affected_nodes":[]}):
            with self.subTest(override=override),self.assertRaises(ValueError):
                expand(self.plan,self.raw,[dict(row,**override)])

    def test_all_missing_local_uses_return_together_and_never_become_permissions(self):
        from mathpaperverifier.core.dispositions import repair_dependency_errors
        candidate = expand(self.plan,self.raw,[self.row])
        r = candidate["repairs"][0]
        r.update(allowed_dependencies=[],added_lemmas=[])
        candidate["repairs"].append(dict(r,id="r2"))
        errors = repair_dependency_errors(candidate,self.rows,dependency_path)
        self.assertEqual([r["repair"] for r in errors],["r","r2"])
        self.assertEqual([r["missing"] for r in errors],[["aux","base"]]*2)
        self.assertTrue(all(not r["allowed_dependencies"] for r in candidate["repairs"]))

    @patch("mathpaperverifier.core.dispositions.compiled_errors",return_value=[])
    def test_empty_allowed_list_does_not_grant_access_to_the_whole_module(self,_):
        candidate=expand(self.plan,self.raw,[self.row])
        def check():
            check_repair_dependencies(candidate,self.rows,dependency_path,project=None,owner="proof",work=None)
        check()
        repair=candidate["repairs"][0]
        repair["allowed_dependencies"]=[]
        with self.assertRaises(RevisionRequired) as ctx: check()
        self.assertEqual(ctx.exception.details["repair_position_errors"][0]["path"],["proof","aux","base"])
        for name in ("proof","goal"):
            repair["added_lemmas"]=[name]
            with self.assertRaisesRegex(ContractError,"cannot be its added lemma"): check()
