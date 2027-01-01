from copy import deepcopy
import unittest

from mathpaperverifier.components.preflight import separate_step_advice


class DetachedCalculation(unittest.TestCase):
    def setUp(self):
        self.inv = {"nodes": [{"id": "N", "proof_dependencies": ["a", "b"]}]}
        self.mapping = {"N": {"proof": "main"}, "a": {"statement": "X", "proof": "A"}, "b": {"proof": "B"}}
        self.goal = {"g": {"node": "N", "step": "first", "allowed_dependencies": ["a"]}}
        self.checks = [{"id": "g", "outcome": "proved", "proof": "local"}]
        self.rows = {k: {"dependencies": []} for k in ("X", "A", "B", "main", "local", "bridge")}
        self.rows["main"]["dependencies"] = ["B"]

    def run_advice(self):
        return separate_step_advice(self.inv, self.goal, self.checks, self.mapping, self.rows)

    def test_warning_never_modifies_proof_or_dependencies(self):
        original = deepcopy((self.inv, self.goal, self.checks, self.mapping, self.rows))
        alert, = self.run_advice()
        self.assertTrue(alert["advisory_only"])
        self.assertEqual(alert["other_direct_references"], [{"node": "b", "path": ["main", "B"]}])
        self.assertEqual(original, (self.inv, self.goal, self.checks, self.mapping, self.rows))

    def test_source_reuse_finds_independent_calculations_but_never_marks_a_route_wrong(self):
        def step(owner, start, end, *, file="paper.tex", premises=()):
            return {"id":owner, "proof_steps":[{"id":"first", "source":{"file":file,"start_line":start,"end_line":end},
                                                "premises":list(premises)}]}
        self.inv["nodes"][0].update(step("N",6,6))
        self.inv["nodes"].extend([step("C",4,8),step("D",11,13,premises=["p"]),
                                  step("X",4,8,file="other.tex"),step("E",4,8),step("F",4,8)])
        self.inv["premises"] = [{"id":"p","dependencies":["N"]}]
        bindings = []
        for node in "CDXEF":
            self.mapping[node] = {"proof":node+"root"}
            self.rows[node+"root"] = {"dependencies":["bridge"]}
            bindings.append({"node":node,"step":"first","declarations":["bridge","detached"]})
        self.rows["Eroot"]["dependencies"].append("main")
        self.rows["Froot"]["dependencies"].append("local")
        self.rows["bridge"]["dependencies"] = ["Croot"]
        self.rows["detached"] = {"dependencies":[]}
        example, = separate_step_advice(self.inv,self.goal,self.checks,self.mapping,self.rows,bindings=bindings)
        self.assertTrue(example["advisory_only"])
        c,d = example["other_implementations"]
        self.assertEqual([c["node"],d["node"]], ["C","D"])
        self.assertTrue(c["enclosing_lines"])
        self.assertFalse(d["enclosing_lines"])
        self.assertEqual(d["direct_premises"], ["p"])
        self.assertEqual(c["common_helpers"], ["bridge"])
        self.assertEqual(d["mapped_paths"], [["Droot","bridge"]])
        touched = {key for x in example["shared_helper_consumers"] for key in x["nodes"]}
        self.assertEqual(touched, set("CDXEF"))

    def test_displaced_calculation_reaches_later_main_witness_and_local_checks(self):
        from mathpaperverifier.components.route_consumers import replaced_step_consumers
        before = {"proof_step_bindings":[{"node":"a","step":"s","mapping":{"declarations":["helper","unused"]}}]}
        value = {"proof_steps":[{"node":"a","step":"s","declarations":["direct"]}],
                 "local_checks":[{"outcome":"proved","id":"local","proof":"final"},
                                 {"outcome":"open","id":"not-bound","proof":"helper"}]}
        mappings = {"a":{"proof":"new"}, "b":{"proof":"final"}, "c":{"proof":"witness"}}
        rows = {k:{"dependencies":v} for k,v in {"helper":["wrapper"], "wrapper":["helper","unmapped"],
               "final":["long","wrapper"], "long":["wrapper"], "direct":[], "new":["direct"],
               "witness":["final"]}.items()}
        copy = deepcopy((before,value,mappings,rows))
        result = replaced_step_consumers(before,value,mappings,rows)
        self.assertTrue(result["advisory_only"])
        self.assertEqual(result["earlier_implementation"], [{"node":"a","step":"s","removed":["helper"]}])
        first, second = result["consumers"]
        self.assertEqual(first, {"path":["final","wrapper","helper"],"nodes":["b"],"checks":["local"]})
        self.assertEqual(second["path"], ["witness","final","wrapper","helper"])
        self.assertEqual(copy, (before,value,mappings,rows))
        self.assertIsNone(replaced_step_consumers({},value,mappings,rows))
        rows["new"]["dependencies"].append("wrapper")
        self.assertIsNone(replaced_step_consumers(before,value,mappings,rows))
        rows["new"]["dependencies"].remove("wrapper")
        value["proof_steps"].append({"node":"a","step":"second","declarations":["helper"]})
        self.assertIsNone(replaced_step_consumers(before,value,mappings,rows))

    def test_partial_views_inline_route_and_indirect_certificates(self):
        for reached in ("local", "X", "A"):
            self.rows["main"]["dependencies"] = ["bridge", "B"]
            self.rows["bridge"]["dependencies"] = [reached, "main"]
            self.assertEqual(self.run_advice(), [])
        self.rows["main"]["dependencies"] = ["B"]
        self.rows["local"]["dependencies"] = ["B"]
        self.assertEqual(self.run_advice(), [])
        self.rows["local"]["dependencies"] = []
        del self.mapping["a"]
        self.assertEqual(self.run_advice(), [])
