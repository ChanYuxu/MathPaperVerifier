from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fixture_support import inventory
from mathpaperverifier.components.review_fingerprints import compiled_review_fingerprints, reviewed_interface_changes
from mathpaperverifier.components.written_proofs import join_route_review, route_task
from mathpaperverifier.core.contracts import Context, ContractError, Result, Task, digest
from mathpaperverifier.core.environment import integrated_review_matches, review_inputs_match
from mathpaperverifier.core.policy import review_requirements
from mathpaperverifier.core.review_reuse import combine, dispatch, plan, previous_written_rows, repair_changes, shared_written_session, independent_review_inputs


def declaration(name, body, dependencies=None, is_proof=False):
    refs = dependencies or []
    return {"lean_name": name, "module": "Paper", "kind": "theorem" if is_proof else "def",
            "is_proof": is_proof, "type_expr_repr": "Prop" if is_proof else "Type",
            "expanded_type_expr_repr": "type", "body_expr_repr": body, "level_parameters": [],
            "type_dependencies": [], "dependencies": refs, "body_type_dependencies": [], "body_dependencies": refs}


class CompiledInputs(unittest.TestCase):
    def test_one_rejection_keeps_every_frozen_evidence_failure(self):
        from mathpaperverifier.components.frozen_interfaces import reject_compiled_changes
        from mathpaperverifier.core.contracts import RevisionRequired, load_json
        moved = [dict(node="N", declaration="Claim", actual_file="Moved.lean", expected_file="Main.lean")]
        changed = [dict(node=node, build_configuration_changed=False) for node in ("N", "Other")]
        diff = dict(declarations=[{"name": "Claim"}], existing_imports=["Dependency"], runtime=["toolchain"])
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(RevisionRequired) as caught:
                reject_compiled_changes(root, "proof", diff, moved, changed, None, None, [], [], {})
            rejection = caught.exception
            self.assertEqual(rejection.category, "proof")
            self.assertNotIn("despite matching signatures", str(rejection))
            self.assertIn("Dependency", str(rejection))
            self.assertEqual(rejection.details["findings"], [{"node":"N"}, {"node":"Other"}])
            for key, field, expected in (("frozen_location_changes", "moved", moved),
                                         ("reviewed_interface_changes", "changes", changed),
                                         ("interface_freeze_diff", "declarations", diff["declarations"])):
                self.assertEqual(load_json(root / rejection.details[key])[field], expected)
            self.assertFalse(rejection.details["frozen_interfaces_match"])

    def test_frozen_dependencies_are_checked_outside_the_current_proof_batch(self):
        declarations = [declaration("Claim", "Aux", ["Aux"]), declaration("Aux", "Type_one"),
                        declaration("Lemma", "Prop"), declaration("Certificate", "old", is_proof=True),
                        declaration("Obligation", "Aux", ["Aux"]), declaration("Independent", "Type")]
        catalogue = {"complete": True, "includes_private": True, "includes_unused": True,
                     "declarations": declarations}
        mappings = [{"node": name, "statement": name, "construction": None, "proof": "Certificate",
                     "status": "proved", "conditional_goal": None, "conditional_proof": None,
                     "conditional_parameters": []} for name in ("Claim", "Lemma", "Independent")]
        bindings = {m["node"]: {"local_goals": {}} for m in mappings}
        bindings["Lemma"]["local_goals"]["step"] = {"goal": "Obligation"}
        candidate = {"mappings": mappings, "local_checks": [], "local_contexts": [], "proof_steps": [], "repairs": []}
        with TemporaryDirectory() as d:
            root = Path(d)
            previous = {"node_bindings": bindings, "mappings": mappings,
                        "review_inputs": compiled_review_fingerprints(root, catalogue, candidate, bindings)}
            declarations[3]["body_expr_repr"] = "new proof"
            self.assertEqual(reviewed_interface_changes(root, catalogue, previous), [])
            declarations[1]["module"] = "Shared"
            changed = reviewed_interface_changes(root, catalogue, previous)
            self.assertEqual([r["node"] for r in changed], ["Claim", "Lemma"])
            self.assertEqual(changed[1]["roots"], ["Lemma", "Obligation"])
            declarations[1]["module"] = "Paper"
            self.assertEqual(reviewed_interface_changes(root, catalogue, previous), [])
            (root / "lakefile.toml").write_text('name = "new"')
            changed = reviewed_interface_changes(root, catalogue, previous)
            self.assertEqual(len(changed), 3)
            self.assertTrue(all(r["build_configuration_changed"] for r in changed))

    def test_additive_import_requires_same_toolchain_terms_and_reachable_definitions(self):
        catalogue = {"complete": True, "includes_private": True, "includes_unused": True,
                     "declarations": [declaration("Claim", "Aux", ["Aux"]),
                                      declaration("Aux", "Type_one"), declaration("Cert", "method", is_proof=True)]}
        candidate = {"local_checks": [], "local_contexts": [], "proof_steps": [], "repairs": [],
                     "mappings": [{"node": "T", "statement": "Claim", "construction": None, "proof": "Cert",
                                   "status": "proved", "conditional_goal": None, "conditional_proof": None,
                                   "conditional_parameters": []}]}
        with TemporaryDirectory() as d:
            root = Path(d)
            def evidence(source, env):
                bindings = {"T": {"local_goals": {}, "environment": {"sha256": digest(env)}}}
                return {"node_bindings": bindings, "signature": {"environment": env},
                        "review_inputs": compiled_review_fingerprints(root, source, candidate, bindings)}
            base_env = {"imports": {"A": "compiled-a"}, "executables": {"lean": "binary-hash"}, "toolchain": "pinned"}
            before = evidence(catalogue, base_env)
            extra = {**base_env, "imports": {**base_env["imports"], "Unrelated": "compiled-other"}}
            after = evidence(catalogue, extra)
            self.assertTrue(review_inputs_match(before, after, "T", "statement_review"))
            self.assertFalse(review_inputs_match(before, evidence(catalogue, {**extra, "toolchain": "other"}), "T", "statement_review"))
            self.assertFalse(review_inputs_match(before, evidence(catalogue, {**extra, "imports": {"A": "recompiled"}}), "T", "statement_review"))
            changed = deepcopy(catalogue)
            changed["declarations"][1]["body_expr_repr"] = "different definition"
            self.assertFalse(review_inputs_match(before, evidence(changed, extra), "T", "statement_review"))
            replaced = deepcopy(catalogue)
            replaced["declarations"][2]["body_expr_repr"] = "alternative method"
            self.assertTrue(review_inputs_match(before, evidence(replaced, extra), "T", "statement_review"))
            self.assertFalse(review_inputs_match(before, evidence(replaced, extra), "T", "proof_review"))
            self.assertFalse(review_inputs_match(before, {**before, "review_inputs": {}}, "T", "proof_review"))
            (root / "lakefile.toml").write_text("name = 'new-options'")
            self.assertFalse(review_inputs_match(before, evidence(catalogue, extra), "T", "backtranslation"))

    def test_merge_with_missing_witnesses_requires_the_same_complete_project(self):
        node = {"interface": "type", "proof": None, "context": "local", "status": "proved",
                "repairs": {"R": None}, "exact_fallback": None}
        def receipt(fields):
            return {"node_bindings": {"T": {"environment": {"sha256": "env"}}},
                    "review_inputs": {"schema": "compiled-review-inputs/1", "build_config": "build",
                                      "nodes": {"T": fields}}}
        before = receipt(node)
        self.assertFalse(integrated_review_matches(before, deepcopy(before), "T", "proof_review"))
        full = receipt({**node, "exact_fallback": "all-compiler-inputs-and-evidence"})
        self.assertTrue(integrated_review_matches(full, deepcopy(full), "T", "proof_review"))
        self.assertFalse(integrated_review_matches(full, receipt({**node, "exact_fallback": "different"}), "T", "proof_review"))
        self.assertFalse(integrated_review_matches(full, receipt({**node, "context": "new"}), "T", "proof_review"))
        self.assertFalse(integrated_review_matches(full, {"review_inputs": {}}, "T", "proof_review"))
        self.assertFalse(review_inputs_match(full, deepcopy(full), "T", "proof_review"))
        # A statement review's complete inputs are independent of the unavailable proof witness.
        self.assertTrue(integrated_review_matches(before, deepcopy(before), "T", "statement_review"))

    def test_final_citation_handoff_preserves_reviewed_proofs_and_source_steps(self):
        from mathpaperverifier.core.bindings import validate_integrated_interfaces
        bindings = {"T": {"environment": {"sha256": "same"}}}
        node = {"interface": "type", "context": "certs", "proof": "proof", "repairs": {}, "status": "proved"}
        previous = {"node_bindings": bindings, "review_inputs": {
            "schema": "compiled-review-inputs/1", "build_config": "build", "nodes": {"T": node}},
            "proof_step_bindings": [{"step":"s1","node":"T","owner":"P","start_offset":1,"end_offset":2,"source_sha256":"abc",
                                     "mapping":{"file":"Main.lean","declarations":["P"],"explanation":"Use the lemma."}}]}
        current = deepcopy(previous)
        task = Task("citation_checks", "lean.audit", 5)
        ctx = Context(Path("/run"), Path("/work"), "check", {}, {"proof_checks":{"result":{"data":previous}}},
                      lambda: False, lambda *_: None)
        validate_integrated_interfaces(task, Result(current), ctx)
        current["proof_step_bindings"][0]["start_offset"] = 2
        with self.assertRaises(ContractError):
            validate_integrated_interfaces(task, Result(current), ctx)
        current = deepcopy(previous)
        current["review_inputs"]["nodes"]["T"]["context"] = "replaced certificate"
        with self.assertRaises(ContractError):
            validate_integrated_interfaces(task, Result(current), ctx)
        self.assertTrue(integrated_review_matches(previous, current, "T", "backtranslation"))

    def test_reachable_kernel_rules_universes_and_lean_sources_invalidate_consumers(self):
        claim = declaration("Claim", "usesInd", ["Family"])
        ind = {**declaration("Family", None), "kind": "inductive",
               "kernel_review_info": [0, ["Family.A", "Family.B"]], "kernel_review_refs": ["Aux"]}
        aux = {**declaration("Aux", "unit"), "source_file": "Paper.lean",
               "source_range": [1, 0, 1, 12]}
        catalogue = {"complete": True, "includes_private": True, "includes_unused": True, "declarations": [claim, ind, aux]}
        candidate = {"local_checks": [], "local_contexts": [], "proof_steps": [], "repairs": [],
                     "mappings": [{"node": "T", "statement": "Claim", "construction": None, "proof": None,
                                   "status": "proved", "conditional_goal": None, "conditional_proof": None,
                                   "conditional_parameters": []}]}
        with TemporaryDirectory() as d:
            root = Path(d)
            path = root / "Paper.lean"
            path.write_text("def Aux := 1\n")
            def interface(records):
                return compiled_review_fingerprints(root, records, candidate, {"T": {"local_goals": {}}})["nodes"]["T"]["interface"]
            old = interface(catalogue)
            self.assertTrue(old)
            family = deepcopy(catalogue)
            family["declarations"][1]["kernel_review_info"] = [0, ["Family.B", "Family.A"]]
            self.assertNotEqual(old, interface(family))
            changed = deepcopy(catalogue)
            changed["declarations"][2]["level_parameters"] = ["u"]
            self.assertNotEqual(old, interface(changed))
            path.write_text("def Aux := 01\n")
            self.assertNotEqual(old, interface(catalogue))
            old_extractor = deepcopy(catalogue)
            old_extractor["declarations"][1].pop("kernel_review_info")
            self.assertIsNone(interface(old_extractor))

    def test_added_changed_removed_repairs_start_only_from_changed_consumers(self):
        def node(nid, parents=()):
            return {"id": nid, "proof_dependencies": list(parents), "statement_dependencies": [], "context_dependencies": []}
        graph = {"nodes": [node("A"), node("B"), node("C", ["A"]), node("D", ["B"])]}
        a = {"id": "a", "node": "A", "affected_nodes": ["A"], "kind": "routine_completion"}
        b = {"id": "b", "node": "B", "affected_nodes": ["B"], "kind": "routine_completion"}
        def evidence(a="aaa", b="bbb"):
            return {"review_inputs": {"nodes": {"A": {"repairs": {"a": a}}, "B": {"repairs": {"b": b}}}}}
        self.assertEqual(repair_changes(graph, graph, [a], [a,b], evidence(), evidence()), ({"B","D"}, set()))
        self.assertEqual(repair_changes(graph, graph, [a,b], [a], evidence(), evidence()), ({"B","D"}, {"B","D"}))
        self.assertEqual(repair_changes(graph, graph, [a,b], [a,b], evidence(), evidence(a="other")), ({"A","C"}, {"A","C"}))
        alternative = {**b, "kind": "alternative_proof"}
        self.assertEqual(repair_changes(graph, graph, [a], [a,alternative], evidence(), evidence()), ({"B","D"}, {"B","D"}))
        missing = {"review_inputs": {}}
        self.assertEqual(repair_changes(graph, graph, [a], [a], missing, missing), ({"A","C"}, {"A","C"}))
        self.assertEqual(repair_changes(graph, graph, [a], [a,b], evidence(), evidence(b=None)), ({"B","D"}, {"B","D"}))

    def test_written_rows_do_not_supply_a_lean_route_or_override_adverse_findings(self):
        inv = inventory()
        node = next(n for n in inv["nodes"] if n["id"] == "T")
        source = [{"item": "T", "aspect": "original_proof", "decision": "valid"},
                  {"item": "T/s1", "aspect": "original_step", "decision": "valid"}]
        review = {"checks": source, "findings": [], "proof_assessments": [{"node": "T", "original_proof": "valid"}]}
        self.assertEqual(previous_written_rows(node, review), source)
        self.assertFalse(previous_written_rows(node, {**review, "findings": [{"node": "T"}]}))
        with TemporaryDirectory() as d:
            inputs = {k: {"result": {"data": v}} for k,v in {
                "inventory": inv, "proofs": {"repairs": []}, "proof_checks": {}}.items()}
            ctx = Context(Path(d), Path(d), "now", {}, inputs, lambda: False, lambda *_: None,
                          written_history={"T": {"node":"T", "session_id":"reviewer-1", "attempt":"first",
                                                "artifact_sha256":"frozen", "synthetic":True, "rows":source}})
            t = Task("P", "codex.exec", 4, role="proof_review", options={"target_nodes":["T"]})
            assigned, receipt = route_task(t, ctx)
            remainder = review_requirements("proof_review", inputs, ["T"]) - set(map(tuple,assigned.options["approved_written_checks"]))
            self.assertIn(("T","proof_route"), remainder)
            payload = {**review,"verdict":"passed","checks":[{"item":i,"aspect":a,"decision":"valid"} for i,a in remainder]}
            joined = join_route_review(assigned, ctx, Result(deepcopy(payload), session_id="reviewer-2"), receipt)
            self.assertTrue(joined.synthetic)
            self.assertEqual(joined.reused_items[0]["scope"], "written_checks")
            self.assertEqual(len(joined.data["checks"]), len(remainder) + len(source))
            with self.assertRaises(ContractError):
                join_route_review(assigned, ctx, Result({**payload,"checks":[]}, session_id="reviewer-2"), receipt)
            with self.assertRaises(ContractError):
                join_route_review(assigned, ctx, Result(deepcopy(payload), session_id="reviewer-1"), receipt)

    def test_known_early_source_producer_is_shared_only_for_the_identical_receipt(self):
        early = {"attempt": "one", "manifest": {"sha256": "abc"},
                 "result": {"session_id": "early-reviewer", "data": {"source_only": True}}}
        task = Task("late", "codex.exec", 4, role="proof_review", options={"written_proof_job": "early"})
        src = {"attempt": "one", "artifact_sha256": "abc", "role": "written_proof_review",
               "record": "early", "session_id": "early-reviewer"}
        inputs = {"early": early}
        ctx = Context(Path("/run"), Path("/work"), "id", {}, inputs, lambda: False, lambda *_: None)
        self.assertEqual(shared_written_session(task, ctx, [src]), {"early-reviewer"})
        self.assertFalse(shared_written_session(task, ctx, [{**src, "artifact_sha256": "different"}]))
        result = Result({}, session_id="route-reviewer", reused_items=[{**src, "scope":"written_checks"}])
        self.assertTrue(independent_review_inputs(task, result, ctx))
        self.assertFalse(independent_review_inputs(task, Result({}, session_id="early-reviewer", reused_items=result.reused_items), ctx))
        inputs["proofs"] = {"result": {"session_id": "early-reviewer", "data": {}}}
        self.assertFalse(independent_review_inputs(task, result, ctx))
        self.assertFalse(shared_written_session(task, ctx, [src]))

    def test_reused_repair_decisions_are_required_in_the_full_review(self):
        row = {"node":"A","artifact_sha256":"aid","attempt":"old","record":"proof_review",
               "role":"proof_review","session_id":"independent","synthetic":True,
               "current_binding":"binding","payload":{"repair_decisions":[{"id":"repair-a","resolved":True}]}}
        joined = combine(Task("review","codex.exec",4,role="proof_review"), None, {"reused":[row],"fresh":[]})
        self.assertEqual(joined.data["repair_decisions"], [{"id":"repair-a","resolved":True}])
        self.assertEqual(joined.reused_items[0]["attempt"], "old")

    def test_normal_dispatch_reuses_source_rows_but_assigns_new_repair_to_independent_reviewer(self):
        from mathpaperverifier.core.contracts import POLICY
        from mathpaperverifier.project import code_manifest

        inv = inventory()
        repair = {"id": "new-cert", "node": "T", "kind": "routine_completion", "affected_nodes": ["T"]}
        binding = {"statement": "S", "statement_code": "s", "local_goals": {}, "environment": {"sha256":"environment"},
                   "proof":"proof", "proof_code":"proof-code"}
        pins = {"schema":"compiled-review-inputs/1","build_config":"build","nodes":{
            "T":{"interface":"type","proof":"term","context":"local-certificates","status":"proved","repairs":{}}}}
        step = {"node": "T", "step": "s1", "owner": "S", "source_sha256": "fragment",
                "start_offset": 0, "end_offset": 1,
                "mapping": {"file": "Paper.lean", "declarations": ["S"], "explanation": "Use the original argument."}}
        checked = {"node_bindings":{"T":binding}, "review_inputs":pins, "checked_certificates":[], "proof_step_bindings":[step]}
        latest = deepcopy(checked)
        latest["review_inputs"]["nodes"]["T"]["repairs"] = {"new-cert":"compiled-witness"}
        original = [{"item":"T","aspect":"original_proof","decision":"valid"},
                    {"item":"T/s1","aspect":"original_step","decision":"valid"}]
        previous = {"checks":original + [{"item":"T","aspect":"proof_route","decision":"valid"}],
                    "verdict":"passed","findings":[],"repair_decisions":[],
                    "proof_assessments":[{"node":"T","original_proof":"valid","route":"faithful"}]}
        task = Task("proof-r", "codex.exec", 4, role="proof_review", options={"target_nodes":["T"], "input_aliases":{"proof_checks":"ck"}})
        def record(data, role=None, *, options=None, sid=None):
            return {"result":{"data":data, "session_id":sid, "outcome":"complete"},
                    "spec":{"role":role,"options":options or {}}, "manifest":{"sha256":"sealed"}, "attempt":"old-check"}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "inputs/manuscript").mkdir(parents=True)
            prior = {"policy":POLICY, "binding":{"controller":code_manifest()}, "request":{"pdf":None}, "source":"inputs/manuscript",
                     "inventory":inv,"records":{"proof-r":record(previous,"proof_review", options=task.options,sid="first-reviewer"),
                                               "ck":record(checked, options={"project_job":"author"}), "author":record({"repairs":[]})}}
            current = {"inventory":record(inv), "proofs":record({"repairs":[repair]},sid="author"), "proof_checks":record(latest)}
            ctx = Context(root,root,"now",{"pdf":None},current,lambda:False,lambda *_:None)
            with patch("mathpaperverifier.core.review_reuse.local_review_epoch",return_value=(True,(root,prior))):
                self.assertIsNone(plan(task,ctx), "A provider name cannot grant written-review reuse.")
                ctx.config["supports_written_carry"] = True
                reuse = plan(task,ctx)
                self.assertEqual(reuse["fresh"],["T"])
                self.assertEqual(reuse["written"]["T"]["rows"],original)
                dispatched, worker = dispatch(task,ctx,reuse)
                worker_task, approved = route_task(dispatched,worker)
                remaining = review_requirements("proof_review",worker.inputs,["T"]) - set(map(tuple,worker_task.options["approved_written_checks"]))
                self.assertEqual({aspect for _,aspect in remaining},{"proof_route","repair_kind","repair_coverage","repair_semantics","repair_route"})
                latest["proof_step_bindings"][0]["mapping"]["explanation"] = "New interpretation."
                self.assertIsNone(plan(task,ctx))
                latest["proof_step_bindings"][0]["mapping"]["explanation"] = step["mapping"]["explanation"]
                # An earlier negative on this node cannot donate the written rows.
                previous["findings"] = [{"node":"T"}]
                self.assertIsNone(plan(task,ctx))
                previous["findings"] = []
                current["proofs"]["result"]["session_id"] = "first-reviewer"
                self.assertIsNone(plan(task,ctx))
