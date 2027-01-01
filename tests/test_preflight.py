"""Reject mechanical publication failures before spending a mathematical review."""
from copy import deepcopy
from contextlib import chdir
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mathpaperverifier.components.preflight import expected_files, check_layout, integration_checks, preview_lean_candidate
from mathpaperverifier.core.contracts import ContractError, RevisionRequired, Task, load_json, write_json


class MechanicalPreflight(unittest.TestCase):
    def test_distinct_subclaims_share_an_unreached_target_but_are_not_automatically_rebound(self):
        from mathpaperverifier.components.preflight import shared_target_advice
        requirements = {k:{"node":"A","kind":"statement_clause","claim":k} for k in ("first","last")}
        goals = {k:{"goal":"total"} for k in requirements}
        mappings = {"A":{"proof":"root"}}
        rows = {"root":{"dependencies":["detail","value"]}, "total":{},
                "detail":{"is_proof":True,"source_range":[8,0,10,25],"module":"A"},
                "value":{"is_proof":False,"source_range":[6,0,7,5]}}
        def inspect():
            return shared_target_advice(requirements,goals,mappings,rows)
        note, = inspect()
        self.assertTrue(note["advisory_only"])
        self.assertEqual(note["other_direct_proofs"],[{"name":"detail","module":"A","line":8}])
        self.assertEqual(goals["first"],{"goal":"total"})
        rows["detail"]["dependencies"] = ["total"]
        self.assertFalse(inspect())
        rows["detail"]["dependencies"] = []
        requirements["first"]["claim"]="last"
        self.assertFalse(inspect())
        requirements["first"].update(claim="first",node="B")
        self.assertFalse(inspect())

    def test_paper_submission_traces_submitted_proofs_and_preserves_every_issue(self):
        from mathpaperverifier.components.preflight import diagnostics_by_node, submission_checks
        paper = {"paper_batch":True}
        paced = {"execution_profile":"prompt-paced"}
        for role in ("statements","proofs"):
            self.assertTrue(submission_checks(role,paper,paced))
            self.assertFalse(submission_checks(role,paper,{}))
            self.assertFalse(submission_checks(role,{},paced))
        self.assertFalse(submission_checks("inventory",paper,paced))
        errors = [{"field":"unrelated"},{"node":"A","step":"s","outside_proof_closure":["x"]},
                  {"node":"B","witness":"B.x"},{"unavailable_conclusions":[
                    {"node":"A","check":"d","path":["x","y"]},{"node":"A","check":"f","path":["z"]}]}]
        saved = deepcopy(errors)
        result = diagnostics_by_node(errors)
        self.assertEqual(result["A"],{"step_ids":["s"],"local_checks":["d","f"],"witnesses":[]})
        self.assertEqual(result["B"]["witnesses"],["B.x"])
        self.assertEqual(errors,saved)

    def test_lightweight_draft_extractor_distinguishes_claims_from_data(self):
        from mathpaperverifier.components.author_dependencies import read_dependencies
        from mathpaperverifier.components.preflight import compiled_goal_errors

        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            project = work / "project"
            project.mkdir()
            (project / "lean-toolchain").write_text("leanprover/lean4:v4.32.0\n")
            (project / "lakefile.toml").write_text('name = "draft"\n[[lean_lib]]\nname = "Main"\n')
            write_json(project / "lake-manifest.json", {"version": "1.1.0", "packagesDir": ".lake/packages",
                                                        "packages": [], "name": "draft", "lakeDir": ".lake"})
            (project / "Main.lean").write_text("def claim (n : Nat) : Prop := n = n\n"
                                               "theorem witness (n : Nat) : claim n := rfl\n"
                                               "def number : Nat := 7\n")
            names = ("claim", "witness", "number")
            rows, _, _, _ = read_dependencies(project, ["Main"], names, work, 120)
            inventory = {"nodes": [{"id": name, "kind": "theorem", "source": {}} for name in names]}
            mappings = {name: {"statement": name} for name in names}
            errors = compiled_goal_errors(inventory, mappings, {}, {}, rows)
            self.assertEqual([row["declaration"] for row in errors], ["number"])
            self.assertEqual(errors[0]["actual_lean_type"], "Nat")
            self.assertTrue(rows["witness"]["is_proof"])
            self.assertTrue(rows["claim"]["returns_prop"])

    def test_proof_delta_rebinds_exact_moved_fragments_and_does_not_guess(self):
        from mathpaperverifier.components import proof_delta
        from mathpaperverifier.components.preflight import author_candidate_schema, locate_author_declarations
        from mathpaperverifier.core.contracts import digest
        from mathpaperverifier.core.schemas import SCHEMAS

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            frozen = root / "frozen" / "project"
            active = root / "active" / "project"
            frozen.mkdir(parents=True)
            active.mkdir(parents=True)
            text = "theorem witness : True := by\n  exact True.intro\n"
            (frozen / "Example.lean").write_text(text)
            (active / "Example.lean").write_text("-- New helper context.\n" + text)
            step = {"node": "T", "step": "s1", "file": "Example.lean", "start_line": 2, "end_line": 2,
                    "declarations": ["witness"], "explanation": "The explicit constructor."}
            mapping = {"node": "T", "statement": "witness", "proof": "witness", "construction": None, "status": "proved",
                       "conditional_goal": None, "conditional_proof": None, "conditional_parameters": [],
                       "file": "Example.lean", "start_line": 1, "end_line": 2}
            base = {"project": "project", "modules": ["Example"], "mappings": [mapping], "proof_steps": [step],
                    "local_checks": [], "local_goals": [], "local_contexts": [], "repairs": []}
            audit = {"ok": True, "project": "project", "proof_step_bindings": [{**step, "mapping": step,
                     "owner": "witness", "source_sha256": digest("  exact True.intro")}],
                     "checked_certificates": [], "open_contexts": []}
            checked = {"result": {"data": audit}, "artifact": str(frozen.parent), "manifest": {"sha256": "checked"}}
            basis = proof_delta.handoff(base, checked)
            delta = {"schema": proof_delta.FORMAT, "base_sha256": basis["base_sha256"], "updates": {}}
            schema = author_candidate_schema(SCHEMAS["proofs"])
            expanded, receipt = proof_delta.expand(delta, base, basis, active.parent, schema)
            self.assertEqual(receipt["relocated_proof_steps"], 1)
            self.assertEqual(expanded["proof_steps"][0]["start_line"], 3)
            rebound, _ = locate_author_declarations(expanded, active.parent)
            self.assertEqual(rebound["mappings"][0]["start_line"], 2)
            self.assertEqual(base["proof_steps"][0]["start_line"], 2)

            (active / "Example.lean").write_text("-- New helper context.\n" + text.replace("True.intro", "trivial"))
            with self.assertRaisesRegex(ContractError, "carried fragment moved ambiguously or changed"):
                proof_delta.expand(delta, base, basis, active.parent, schema)
            explicit = {**step, "start_line": 3, "end_line": 3}
            expanded, receipt = proof_delta.expand({**delta, "updates": {"proof_steps": [explicit]}}, base, basis, active.parent, schema)
            self.assertEqual(expanded["proof_steps"], [explicit])
            self.assertEqual(receipt["updated_records"], 1)
            with self.assertRaisesRegex(ContractError, "Duplicate proof delta updates"):
                proof_delta.expand({**delta, "updates": {"proof_steps": [explicit, explicit]}}, base, basis, active.parent, schema)
            with self.assertRaisesRegex(ContractError, "template changed"):
                proof_delta.expand(delta, {**base, "modules": ["Wrong"]}, basis, active.parent, schema)

    def test_open_source_premise_uses_are_returned_to_the_author_of_the_completed_phase(self):
        from fixture_support import span
        from mathpaperverifier.components.preflight import blocking_open_premises

        base = {"node": "T", "source": span(4), "step": "s1"}
        inventory = {"premises": [{"id": "ordinary", "kind": "earlier_result", "source": span(2)},
                                  {"id": "external", "kind": "external", "source": span(4)}],
                     "citation_uses": [{"node": "T", "step": "s1", "role": "proof"}]}
        requirements = {"local": {**base, "kind": "proof_step"}, "use": {**base, "kind": "citation_premise"}}
        opens = [{"goal": "local", "premise": "ordinary"}, {"goal": "local", "premise": "external"},
                 {"goal": "use", "premise": "ordinary"}]
        mappings = {"T": {"status": "proved"}}
        self.assertEqual(blocking_open_premises(inventory, requirements, mappings, opens, "statement"), [])
        proof = blocking_open_premises(inventory, requirements, mappings, opens, "proof")
        self.assertEqual([(row["goal"], row["premise"]) for row in proof], [("local", "ordinary")])
        self.assertEqual((proof[0]["premise_source"], proof[0]["goal_source"]), (span(2), span(4)))
        final = blocking_open_premises(inventory, requirements, mappings, opens, "citation")
        self.assertEqual(len(final), 3)
        self.assertEqual(blocking_open_premises(inventory, requirements, {"T": {"status": "conditional"}}, opens, "citation"), [])

    def test_operative_citation_uses_cited_premises_and_frozen_goal_not_context_ids(self):
        from fixture_support import span
        from mathpaperverifier.core.obligations import citation_certificates, citation_checklist

        use = {"id": "cite", "node": "T", "external": "prior", "role": "proof", "source": span(4),
               "context": ["local:assumption", "local:earlier"], "premises": ["f has an inverse"],
               "direction": "Apply the result to f.", "result": "The derivative is invertible."}
        inventory = {"citation_uses": [use]}
        goals = {"use:cite:premise:f has an inverse": {"goal": "Paper.Premise"},
                 "use:cite:conclusion": {"goal": "Paper.Bridge"}}
        premise = {"id": "local:assumption", "goal": "Paper.Assumption", "proof": "Paper.assumption", "outcome": "proved"}
        bridge = {"id": "any-bridge-id", "goal": "Paper.OtherBridge", "proof": "Paper.bridge", "outcome": "proved"}
        submitted = {"id": "cite", "decision": "applicable", "premises": [premise], "conclusion": bridge}
        checks, errors = citation_certificates(inventory, [submitted], goals)
        self.assertEqual(checks, [])
        self.assertEqual(errors[0]["missing_premise_ids"], ["f has an inverse"])
        self.assertEqual(errors[0]["unexpected_premise_ids"], ["local:assumption"])
        self.assertEqual(errors[0]["wrong_goals"], [
            {"id": "use:cite:conclusion", "expected": "Paper.Bridge", "submitted": "Paper.OtherBridge"},
        ])
        plan = citation_checklist(inventory, goals)[0]
        self.assertEqual(plan["context_ids"], use["context"])
        self.assertEqual(plan["premises"], [{"id": "f has an inverse", "goal": "Paper.Premise"}])
        premise.update(id="f has an inverse", goal="Paper.Premise")
        bridge["goal"] = "Paper.Bridge"
        checks, errors = citation_certificates(inventory, [submitted], goals)
        self.assertEqual(errors, [])
        self.assertEqual([row["id"] for row in checks], list(goals))
        submitted["premises"].append(premise.copy())
        checks, errors = citation_certificates(inventory, [submitted], goals)
        self.assertEqual(checks, [])
        self.assertEqual(errors[0]["duplicate_premise_ids"], ["f has an inverse"])

    def test_construction_preflight_flags_plain_existence_at_the_original_obligation(self):
        from fixture_support import span
        from mathpaperverifier.components.preflight import construction_advisories

        expression = json.dumps({"format": "lean-expr-dag/1", "root": 3,
                                 "nodes": [["const", "`Nonempty", []], ["const", "`Nat", []],
                                           ["app", 0, 1], ["forallE", "`x", 1, 2, "default"]]})
        declarations = {"C.bridge": {"returns_prop": True, "is_proof": False, "body_expr_repr": expression}}
        requirements = {
            "local:bridge": {"kind": "model_bridge", "node": "T", "source": span(4), "claim": "Use the specified map."},
            "local:ordinary": {"kind": "proof_step", "node": "T", "source": span(4), "claim": "The model exists."},
        }
        checks = {iid: {"goal": "C.bridge"} for iid in requirements}
        hints = construction_advisories(requirements, checks, declarations)
        self.assertEqual([row["check"] for row in hints], ["local:bridge"])
        self.assertEqual(hints[0]["source"], span(4))
        self.assertEqual(hints[0]["declaration"], "C.bridge")

    def test_author_preview_reports_exact_missing_certificate_before_publication(self):
        from fixture_support import inventory, project

        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            work = run / "work" / "proof-preview"
            work.mkdir(parents=True)
            task = Task("paper-proof", "codex.exec", 4, ("inventory",), role="proofs")
            write_json(work / "controller-context.json", {"task": task.json(),
                       "inputs": {"inventory": {"attempt": "inventory-copy", "manifest_sha256": "frozen-registry"}}})
            write_json(run / "request.json", {})
            with chdir(work):
                candidate = project("proofs")
            write_json(work / "candidate.json", candidate)
            record = {"attempt": "inventory-copy", "manifest": {"sha256": "frozen-registry"}, "result": {"data": inventory()}}
            with patch("mathpaperverifier.core.store.Store") as store:
                store.return_value.attempt_current.return_value = True
                store.return_value.committed_attempt.return_value = record
                preview = preview_lean_candidate(run, "proof-preview", "candidate.json")
                self.assertTrue(preview["ok"])
                self.assertFalse(preview["publication"])
                compact = {**candidate, "mappings": [{k: v for k, v in row.items() if k not in {"start_line", "end_line"}}
                                                     for row in candidate["mappings"]]}
                write_json(work / "candidate.json", compact)
                self.assertTrue(preview_lean_candidate(run, "proof-preview", "candidate.json")["ok"])
                compact["mappings"][0]["statement"] = "UnknownDeclaration"
                write_json(work / "candidate.json", compact)
                with self.assertRaisesRegex(ContractError, "Supply an explicit range"):
                    preview_lean_candidate(run, "proof-preview", "candidate.json")
                malformed = deepcopy(candidate)
                malformed["local_goals"][0]["goal"] = "∀ n : Nat, n = n"
                malformed["local_checks"][0]["goal"] = "∀ n : Nat, n = n"
                write_json(work / "candidate.json", malformed)
                preview = preview_lean_candidate(run, "proof-preview", "candidate.json")
                self.assertFalse(preview["ok"])
                self.assertEqual([row["field"] for row in preview["errors"]], ["local_goal.goal", "local_check.goal"])
                candidate["local_checks"] = []
                write_json(work / "candidate.json", candidate)
                preview = preview_lean_candidate(run, "proof-preview", "candidate.json")
                self.assertFalse(preview["ok"])
                self.assertEqual(preview["errors"], [{"field": "local certificates", "missing": ["local:reflexivity"]}])
                store.return_value.attempt_current.return_value = False
                with self.assertRaisesRegex(ContractError, "no longer active"):
                    preview_lean_candidate(run, "proof-preview", "candidate.json")

    def test_local_certificate_checks_names_first_and_traces_actual_helper_dependencies(self):
        from mathpaperverifier.components.lean import local_dependency_errors
        from fixture_support import inventory

        registry = inventory()
        mappings = {"T": {"node": "T", "proof": "whole_T"}, "D": {"node": "D", "proof": "previous_D"}}
        check = {"id": "local:reflexivity", "goal": "wanted", "proof": "whole_T"}
        direct = local_dependency_errors(registry, [check], mappings, {})
        self.assertEqual(direct[0]["path"], ["whole_T"])
        self.assertEqual(direct[0]["allowed_nodes"], ["D"])
        self.assertEqual(direct[0]["unavailable_nodes"], ["T"])
        check["proof"] = "certificate"
        self.assertEqual(local_dependency_errors(registry, [check], mappings, {}), [])
        rows = {"certificate": {"dependencies": ["helper"]}, "helper": {"dependencies": ["whole_T"]}}
        errors = local_dependency_errors(registry, [check], mappings, rows)
        self.assertEqual(errors[0]["path"], ["certificate", "helper", "whole_T"])
        self.assertEqual(errors[0]["goal"], "wanted")
        rows["helper"]["dependencies"] = ["previous_D"]
        self.assertEqual(local_dependency_errors(registry, [check], mappings, rows), [])

    def test_empty_context_is_binding_for_every_local_check_kind(self):
        from mathpaperverifier.components.lean import local_dependency_errors
        check = dict(id="q", goal="wanted", proof="cert")
        mappings = {"T": dict(proof="whole"), "U": dict(proof=None, conditional_proof="other")}
        rows = {"cert": dict(dependencies=["helper"]), "helper": dict(dependencies=[])}
        for kind in ("statement_clause", "model_bridge", "construction", "representative_instance", "proof_step"):
            req = dict(id="q", kind=kind, allowed_dependencies=[])
            registry = dict(nodes=[dict(id="T", required_checks=[req])])
            for name, owner in (("whole", "T"), ("other", "U")):
                with self.subTest(kind=kind, name=name):
                    rows["helper"]["dependencies"] = [name]
                    violation, = local_dependency_errors(registry, [check], mappings, rows)
                    self.assertEqual(violation["path"], ["cert", "helper", name])
                    self.assertEqual(violation["unavailable_nodes"], [owner])
            rows["helper"]["dependencies"] = ["independent"]
            self.assertFalse(local_dependency_errors(registry, [check], mappings, rows))

    def test_conditional_conclusion_cannot_hide_inside_allowed_theorem(self):
        from mathpaperverifier.components.lean import local_dependency_errors
        from fixture_support import inventory
        check = dict(id="local:reflexivity", goal="wanted", proof="cert")
        mappings = {"T": dict(proof=None, conditional_proof="whole"),
                    "D": dict(proof="permitted", status="proved")}
        rows = {"cert": dict(dependencies=["permitted"]),
                "permitted": dict(kind="theorem", is_proof=True, axioms=[],
                                  type_dependencies=[], dependencies=["whole"])}
        violation, = local_dependency_errors(inventory(), [check], mappings, rows)
        self.assertEqual(violation["path"], ["cert", "permitted", "whole"])
        self.assertEqual(violation["unavailable_nodes"], ["T"])

    def test_allowed_theorem_body_does_not_supply_an_unavailable_premise(self):
        from mathpaperverifier.components.lean import dependency_path, local_dependency_errors
        from fixture_support import inventory

        registry = inventory()
        mappings = {"T": {"proof": "whole"}, "D": {"proof": "allowed", "status": "proved"},
                    "U": {"proof": "other", "status": "proved"}}
        check = {"id": "local:reflexivity", "goal": "wanted", "proof": "certificate"}
        rows = {"certificate": {"dependencies": ["allowed"]},
                "allowed": {"kind": "theorem", "is_proof": True, "axioms": [],
                            "type_dependencies": [], "dependencies": ["other"]}}
        self.assertEqual(local_dependency_errors(registry, [check], mappings, rows), [])
        self.assertEqual(dependency_path(rows, "certificate", {"other"}), ["certificate", "allowed", "other"])

        rows["certificate"]["dependencies"].append("direct_helper")
        rows["direct_helper"] = {"dependencies": ["other"]}
        self.assertEqual(local_dependency_errors(registry, [check], mappings, rows)[0]["unavailable_nodes"], ["U"])
        rows["certificate"]["dependencies"].pop()
        rows["allowed"]["type_dependencies"] = ["other"]
        self.assertEqual(local_dependency_errors(registry, [check], mappings, rows)[0]["unavailable_nodes"], ["U"])
        rows["allowed"]["type_dependencies"] = []
        rows["other"] = {"dependencies": ["whole"]}
        self.assertEqual(local_dependency_errors(registry, [check], mappings, rows)[0]["unavailable_nodes"], ["T"])
        rows.pop("other")
        rows["allowed"]["kind"] = "def"
        self.assertEqual(local_dependency_errors(registry, [check], mappings, rows)[0]["unavailable_nodes"], ["U"])

    def test_initial_context_template_preserves_hypotheses_and_leaves_other_proofs_open(self):
        from fixture_support import inventory, span
        from mathpaperverifier.components.preflight import statement_context_template

        registry = inventory()
        step = registry["nodes"][1]["proof_steps"][0]
        step["premises"] = ["given", "earlier"]
        template = {"node": "T", "step": None, "claim": "Fixture premise", "source": span(4), "dependencies": []}
        registry["premises"] = [{**template, "id": "given", "kind": "hypothesis"},
                                 {**template, "id": "earlier", "kind": "earlier_result"}]
        self.assertEqual(statement_context_template(registry, {"T"}), [{
            "id": "local:reflexivity", "premises": [
                {"id": "given", "mode": "original_hypothesis", "certificate": None},
                {"id": "earlier", "mode": "open", "certificate": None},
            ]}])
        self.assertEqual(statement_context_template(registry, {"D"}), [])

    def test_a_construction_needs_a_named_witness_and_a_checked_dependency(self):
        from mathpaperverifier.components.lean import construction_witness_used
        from mathpaperverifier.components.preflight import missing_construction_witnesses

        registry = {"nodes": [{"id": "n", "kind": "construction"}, {"id": "d", "kind": "definition"}]}
        mapping = {"node": "n", "statement": "Ctor.statement", "proof": "Ctor.proof", "construction": None}
        self.assertEqual(missing_construction_witnesses(registry, {"n": mapping})[0]["node"], "n")
        mapping["construction"] = "Ctor.object"
        self.assertEqual(missing_construction_witnesses(registry, {"n": mapping}), [])
        self.assertFalse(construction_witness_used({"Ctor.proof": {"dependencies": ["Other.object"]}}, mapping))
        self.assertTrue(construction_witness_used({"Ctor.proof": {"dependencies": ["Ctor.object"]}}, mapping))

    def test_proof_step_owner_uses_the_proof_closure_and_its_own_compiler_range(self):
        from mathpaperverifier.components.lean import proof_step_owners

        file = "PaperOrder/Section02.lean"
        rows = {"whole": {"dependencies": ["used"], "source_file": file, "source_range": [20, 0, 32, 1]},
                "used": {"dependencies": [], "source_file": file, "source_range": [10, 0, 19, 0]},
                "separate": {"dependencies": [], "source_file": file, "source_range": [40, 0, 44, 1]}}
        bridge = {"proof": "whole", "conditional_proof": None}
        step = {"file": file, "start_line": 12, "end_line": 18, "declarations": ["used", "whole"]}
        self.assertEqual(proof_step_owners(rows, bridge, step), ([], ["used"]))
        self.assertEqual(proof_step_owners(rows, bridge, {**step, "end_line": 19}), ([], []))
        self.assertEqual(proof_step_owners(rows, bridge, {**step, "declarations": ["used", "separate"]}),
                         (["separate"], ["used"]))

    def test_context_preflight_identifies_unavailable_hypotheses_and_requires_positive_certificates(self):
        from fixture_support import inventory, span
        from mathpaperverifier.components.preflight import local_context_records, statement_context_template
        from mathpaperverifier.core.obligations import mandatory_goals

        registry = inventory()
        registry["nodes"][1]["proof_steps"][0]["premises"] = ["actual-hypothesis", "earlier-calculation"]
        premise = {"node": "T", "step": None, "claim": "Fixture premise", "source": span(4), "dependencies": []}
        registry["premises"] = [{**premise, "id": "actual-hypothesis", "kind": "hypothesis"},
                                {**premise, "id": "earlier-calculation", "kind": "earlier_result"}]
        contexts = {row["id"]: row for row in statement_context_template(registry, {"T"})}
        requirements = mandatory_goals(registry, {"T"})
        earlier = contexts["local:reflexivity"]["premises"][1]
        self.assertEqual(local_context_records(registry, requirements, contexts),
                         ([], [], [{"goal": "local:reflexivity", "premise": "earlier-calculation"}]))
        earlier["mode"] = "original_hypothesis"
        errors, certificates, _ = local_context_records(registry, requirements, contexts)
        self.assertEqual(errors[0]["goal"], "local:reflexivity")
        self.assertEqual(errors[0]["premise"], "earlier-calculation")
        self.assertEqual(errors[0]["source_kind"], "earlier_result")
        self.assertEqual(certificates, [])
        earlier["mode"] = "established"
        earlier["certificate"] = {"goal": "priorCalculation", "proof": "itsCertificate", "outcome": "refuted"}
        errors, certificates, _ = local_context_records(registry, requirements, contexts)
        self.assertIn("actual positive Lean proof", errors[0]["message"])
        self.assertEqual(certificates, [])
        earlier["certificate"]["outcome"] = "proved"
        self.assertEqual(local_context_records(registry, requirements, contexts),
                         ([], [{**earlier["certificate"], "id": "context:local:reflexivity:earlier-calculation"}], []))

    def test_shared_premise_binding_expands_only_the_selected_original_uses(self):
        from fixture_support import inventory, span
        from mathpaperverifier.components.preflight import statement_context_template
        from mathpaperverifier.components.premise_assignments import expand

        registry = inventory()
        node = registry["nodes"][1]
        node["proof_steps"][0]["premises"] = ["earlier-result"]
        node["required_checks"].append({**node["required_checks"][0], "id": "second-use"})
        registry["premises"] = [{"id": "earlier-result", "node": "T", "step": None, "kind": "earlier_result",
                                 "claim": "Fixture premise", "source": span(4), "dependencies": []}]
        candidate = {"local_contexts": statement_context_template(registry, {"T"})}
        binding = {"premise": "earlier-result", "proposition": "prior", "proof": "priorProof",
                   "goals": ["local:reflexivity", "second-use"]}
        result, count = expand(candidate, {"bindings": [binding]}, registry, {"T"})
        self.assertEqual(count, 2)
        self.assertEqual(expand(candidate, {"bindings": [{**binding, "goals": "all_assigned_uses"}]}, registry, {"T"}),
                         (result, count))
        for original, resolved in zip(candidate["local_contexts"], result["local_contexts"], strict=True):
            self.assertEqual(original["premises"][0]["mode"], "open")
            row = resolved["premises"][0]
            self.assertEqual(row["mode"], "established")
            self.assertEqual(row["certificate"]["proof"], "priorProof")
        with self.assertRaisesRegex(ContractError, "same use twice"):
            expand(candidate, {"bindings": [binding, binding]}, registry, {"T"})
        with self.assertRaisesRegex(ContractError, "unassigned source use"):
            expand(candidate, {"bindings": [{**binding, "goals": ["outside"]}]}, registry, {"T"})

    def test_partial_review_retains_clear_items_without_laundering_other_findings(self):
        from mathpaperverifier.core.review_reuse import clear_review_item, combine
        from mathpaperverifier.core.contracts import Result, Task
        review = {"verdict": "completed_with_findings", "findings": [{"node": "U", "kind": "proof"}],
                  "proof_assessments": [{"node": "T", "original_proof": "valid", "route": "faithful"},
                                        {"node": "U", "original_proof": "not_expanded", "route": "unavailable"}]}
        checks = [{"item": "T", "aspect": "proof_route", "decision": "consistent"}]
        self.assertTrue(clear_review_item(review, "T", checks, "proof_review"))
        self.assertFalse(clear_review_item(review, "U", checks, "proof_review"))
        self.assertFalse(clear_review_item(review, "T", [{**checks[0], "decision": "unresolved"}], "proof_review"))
        fresh = Result({**deepcopy(review), "checks": [{"item": "U", "aspect": "original_proof", "decision": "unresolved"}],
                        "proof_assessments": review["proof_assessments"][1:], "matches": [], "repair_decisions": [], "reason": "Synthetic only."}, session_id="fresh-independent")
        reused = {"node": "T", "session_id": "old-independent", "synthetic": True,
                  "payload": {"checks": checks, "proof_assessments": review["proof_assessments"][:1]}}
        result = combine(Task("review", "fixture", 4, role="proof_review"), fresh, {"reused": [reused], "fresh": ["U"]})
        self.assertEqual(result.data["verdict"], "completed_with_findings")
        self.assertEqual(result.data["findings"], review["findings"])
        self.assertEqual({r["node"] for r in result.data["proof_assessments"]}, {"T", "U"})

    def test_diagnostic_distinguishes_statement_and_proof_sections(self):
        plan = {"module_layout": {"one": "PaperOrder/Section01.lean", "two": "PaperOrder/Section02.lean"},
                "nodes": [{"id": "T", "section": "one", "proof_section": "two"}]}
        row = {"node": "T", "statement": "claim", "proof": "proved", "status": "proved",
               "file": "PaperOrder/Section01.lean", "proof_file": "Support/Proof.lean"}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertTrue(check_layout([row], expected_files(plan, ["T"], "statement"), "statement", root)["ok"])
            with self.assertRaises(RevisionRequired) as caught:
                check_layout([row], expected_files(plan, ["T"], "proof"), "proof", root)
            self.assertEqual(caught.exception.category, "proof")
            self.assertIn("T (proved): Support/Proof.lean -> PaperOrder/Section02.lean", str(caught.exception))
            self.assertFalse(load_json(root / "source-layout-check.json")["mathematical_judgment"])

    def test_stronger_preflight_keeps_current_choices_and_checks_other_frozen_goals(self):
        from fixture_support import inventory
        inv = inventory(); inv["nodes"][0]["required_checks"] = [{"id": "definition:goal", "kind": "nonvacuity"}]
        current = {"id": "local:reflexivity", "goal": "newGoal", "proof": "newProof", "outcome": "proved"}
        other = {"id": "definition:goal", "goal": "definitionGoal", "proof": "definitionProof", "outcome": "proved"}
        old = {"interface_checks": {"result": {"data": {"checked_certificates": [other, {**current, "proof": "oldProof"}]}}}}
        before = deepcopy(old)
        self.assertEqual(integration_checks([current], old, inv, ["T"]), [current, other])
        self.assertEqual(old, before)


@unittest.skipUnless((Path.home()/'.elan/toolchains/leanprover--lean4---v4.32.0/bin/lean').is_file(), 'Pinned Lean fixture unavailable')
class ActualLayoutExecution(unittest.TestCase):
    import test_engine as _fixture
    setUp = _fixture.EngineTests.setUp
    make = _fixture.EngineTests.make

    def test_misplaced_proof_is_repaired_before_any_proof_review(self):
        from mathpaperverifier.core.store import Store
        plugins = [{"factory": "fixture_plugins:agent", "options": {"section_files": True, "wrong_proof_file_once": True}}]
        run, engine = self.make(execution_granularity="paper", incremental_checks=True, plugins=plugins)
        self.assertEqual(engine.run_until_wait(max_actions=75), "complete",
                         [(r["id"],r["error"]) for r in Store(run).jobs() if r["state"]!="done"])
        attempts = Store(run).attempts(with_results=False)
        rejected = [r for r in attempts if "/proof_check:" in r["job"] and r["state"]=="needs_revision"]
        self.assertEqual(len(rejected), 1)
        self.assertIn("T (paperProof): Support/WrongProof.lean -> PaperOrder/Section02.lean", rejected[0]["result"]["message"])
        self.assertIn("Build configuration changed", rejected[0]["result"]["message"])
        self.assertIn("reviewed-interface-changes.json", rejected[0]["result"]["message"])
        reviews = [r for r in attempts if "/proof_review:" in r["job"]]
        self.assertEqual(len(reviews), 1)
        self.assertGreater(reviews[0]["started"], rejected[0]["ended"])
        self.assertEqual(Store(run).completed()["acceptance"]["result"]["data"]["status"], "interim")

    def test_frontier_checkpoint_preserves_unmerged_independent_review_as_evidence(self):
        from mathpaperverifier.core.store import Store
        from mathpaperverifier.components.revision import capture_rework_checkpoint, import_baseline
        run, engine = self.make(execution_granularity="paper", incremental_checks=True)
        store = Store(run)
        for _ in range(35):
            engine.run_until_wait(max_actions=1)
            review = next((r for r in store.jobs() if r["spec"]["role"]=="proof_review" and r["state"]=="done" and r["id"].startswith("node/")), None)
            if review:break
        self.assertIsNotNone(review)
        checkpoint = capture_rework_checkpoint(run, store, include_completed=True)
        imported = load_json(run / checkpoint["root"] / "baseline.json")
        self.assertEqual(imported["records"][review["id"]]["attempt"], review["attempt"])
        self.assertFalse(imported["acceptance_inherited"])
        author = next(r for r in store.jobs() if r["spec"]["role"]=="proofs" and r["id"].startswith("node/"))
        original_spec = load_json(run/author["artifact"]/"controller-context.json")["task"]
        store.rebase_branch(author["id"], "future-integration-base")
        later = self.root / "later-export"
        import_baseline({"path":str(run), "kind":"native", "subject":None, "project":None}, later)
        self.assertEqual(load_json(later/"baseline.json")["records"][author["id"]]["spec"], original_spec)
        store.invalidate(author["id"], "Synthetic relocation after independent review")
        self.assertTrue((run / checkpoint["root"] / "baseline.json").is_file())
        self.assertEqual(imported["records"][review["id"]]["result"]["session_id"], review["result"]["session_id"])
