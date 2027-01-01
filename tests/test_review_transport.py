import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from fixture_support import inventory
from mathpaperverifier.components import inventory_delta, review_transport
from mathpaperverifier.components.source import census_preview, derive_proof_edges, proof_context_preview
from mathpaperverifier.components.graph_review import OUTCOMES, assigned_scopes, combine_observations, perform_reviews, retained_checks, retained_scopes, scope_binding
from mathpaperverifier.core import census, source_transport
from mathpaperverifier.core.contracts import Context, ContractError, Result, Task, digest, write_json
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.core.policy import census_units, review_requirements, selected_interface_packet, source_span
from mathpaperverifier.core.schemas import SCHEMAS, SOURCE_CENSUS, SPAN, validate
from mathpaperverifier.core.source import normalize_bibliographic_targets, normalize_nonlocal_reference_links, tex_references, verify_references
from mathpaperverifier.workflow import expand_sections


class CompactEvidence(unittest.TestCase):
    def test_premise_edit_preflight_distinguishes_introduction_and_use(self):
        from mathpaperverifier.components.registry_edits import premise_edit_diagnostics

        registry = {"nodes": [{"id": "T", "proof_steps": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}]}
        def proposal(identifier, kind, origin):
            return {"id": identifier, "node": "T", "registry_edits": [{"operation": "register_premise",
                    "step": "b", "premise": {"id": "p-" + identifier, "kind": kind, "step": origin,
                                            "dependencies": []}}]}
        findings = [proposal("earlier", "earlier_result", "a"), proposal("external-step", "definition", None),
                    proposal("local-assumption", "hypothesis", "b"), proposal("self", "earlier_result", "b"),
                    proposal("future", "definition", "c")]
        original = deepcopy(findings)
        errors = premise_edit_diagnostics(registry, findings)
        self.assertEqual([row["finding"] for row in errors], ["self", "future"])
        self.assertTrue(all(row["earlier_steps"] == ["a"] and row["consuming_step"] == "b" for row in errors))
        self.assertEqual(findings, original)

    def test_redundant_nonlocal_reference_link_requires_an_actual_consuming_step(self):
        from fixture_support import PAPER

        original = inventory()
        original["nodes"][0]["tex_label"] = "def:given"
        theorem = original["nodes"][1]
        theorem["proof_source"] = {"file": "paper.tex", "start_line": 4, "end_line": 4,
                                   "excerpt": r"\begin{proof} Apply \ref{def:given}. \end{proof}"}
        step = theorem["proof_steps"][0]
        step.update(source=theorem["proof_source"], premises=["given"])
        original["premises"] = [{"id": "given", "node": "T", "step": None, "kind": "definition",
                                 "source": original["nodes"][0]["source"], "claim": "Use the definition.", "dependencies": ["D"]}]
        text = PAPER.replace(r"\end{definition}", r"\label{def:given}\end{definition}")
        text = text.replace(r"\begin{proof} Apply reflexivity. \end{proof}", theorem["proof_source"]["excerpt"])
        original["nodes"][0]["source"]["excerpt"] = text.splitlines()[1]
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            (source / "paper.tex").write_text(text)
            refs = tex_references(source)
            original["references"] = [{"node": "T", "role": "proof", "command": "ref", "target": "def:given", "source": refs[0]["source"],
                                       "resolved_node": "D", "use": None, "reason": "Uses the definition.",
                                       "local_premise": "given", "local_step": "s1"}]
            routed = deepcopy(original)
            ref = routed["references"][0]
            ref["use"] = ref.pop("local_premise")
            ref.pop("local_step")
            for change in ("ambiguous","collision","foreign","off_site","wrong_target"):
                bad = deepcopy(routed)
                target = bad["nodes"][1]["proof_steps"]
                if change == "ambiguous":
                    target.append(dict(target[0],id="s2"))
                if change == "collision":
                    bad["citation_uses"] = [{"id":"given"}]
                if change == "foreign":
                    bad["premises"][0]["node"] = "D"
                if change == "off_site":
                    target[0]["source"] = original["nodes"][0]["source"]
                if change == "wrong_target":
                    bad["references"][0]["resolved_node"] = "T"
                self.assertEqual(normalize_nonlocal_reference_links(bad,source,refs),[])
                self.assertEqual(bad["references"][0]["use"],"given")
            changes = normalize_nonlocal_reference_links(routed,source,refs)
            self.assertEqual(changes[0]["redundant_use"],"given")
            self.assertEqual(changes[0]["step"],"s1")
            self.assertIsNone(ref["use"])
            self.assertEqual(routed["premises"],original["premises"])
            self.assertEqual(verify_references(routed,source,refs)[0]["resolution"],ref)
            self.assertEqual(normalize_nonlocal_reference_links(routed,source,refs),[])
            missing = deepcopy(original)
            missing["nodes"][1]["proof_steps"][0]["premises"] = []
            self.assertEqual(normalize_nonlocal_reference_links(missing, source, refs), [])
            with self.assertRaisesRegex(ContractError, "same mathematical item"):
                verify_references(missing, source, refs)
            changes = normalize_nonlocal_reference_links(original, source, refs)
            self.assertEqual([(row["step"], row["premise"]) for row in changes], [("s1", "given")])
            self.assertEqual(step["premises"], ["given"])
            self.assertNotIn("local_step", verify_references(original, source, refs)[0]["resolution"])

    def test_compact_reference_row_uses_the_exact_frozen_occurrence(self):
        from mathpaperverifier.core.manuscript import REFERENCE

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "paper.tex").write_text("See \\cite[p. 2]{First,Second}.\n")
            first, second = tex_references(root)
            pointers = source_transport.SourcePointers(root, ("paper.tex",), (first, second))
            contract = source_transport.schema(REFERENCE, compact_references=True)
            native = {"occurrence": second["id"], "node": "T", "role": "background", "use": "use-second",
                      "resolved_node": None, "reason": "The citation supplies background."}
            validate(native, contract)
            expanded = pointers.expand(native)
            validate(expanded, REFERENCE)
            self.assertEqual((expanded["command"], expanded["target"], expanded["source"]),
                             ("cite", "Second", second["source"]))
            with self.assertRaisesRegex(ContractError, "frozen source index"):
                pointers.expand({**native, "occurrence": "unregistered"})
            with self.assertRaises(ContractError):
                validate({**native, "target": "First"}, contract)

    def test_bibliographic_target_repair_preserves_the_exact_application(self):
        from fixture_support import PAPER

        original = inventory()
        text = PAPER.replace("Apply reflexivity.", r"Apply reflexivity. \cite{Example}.")
        original["nodes"][1]["proof_source"]["excerpt"] = text.splitlines()[3]
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            (source / "paper.tex").write_text(text)
            refs = tex_references(source)
            span = refs[0]["source"]
            original["external_results"] = [{"id": "bib:Example", "bibliographic_key": "Example"}]
            original["citation_uses"] = [{"id": "use", "node": "T", "role": "background", "source": span,
                                          "bibliographic_source": "Example", "external": "bib:Example"}]
            original["references"] = [{"node": "T", "role": "background", "source": span, "use": "use",
                                       "command": "cite", "target": "Example", "resolved_node": "bib:Example"}]
            wrong = deepcopy(original)
            wrong["citation_uses"][0]["bibliographic_source"] = "DifferentKey"
            self.assertEqual(normalize_bibliographic_targets(wrong, source, refs), [])
            self.assertEqual(wrong["references"][0]["resolved_node"], "bib:Example")
            records = normalize_bibliographic_targets(original, source, refs)
            self.assertEqual([(row["use"], row["external"]) for row in records], [("use", "bib:Example")])
            self.assertIsNone(original["references"][0]["resolved_node"])
            self.assertEqual(original["citation_uses"][0]["external"], "bib:Example")

    def test_bibliographic_proof_link_requires_the_registered_application_and_consuming_step(self):
        from fixture_support import PAPER
        from mathpaperverifier.components.graph_review import reference_reading_context

        original = inventory()
        text = PAPER.replace("Apply reflexivity.", r"\cite{Example}. Apply the cited lemma.")
        node = original["nodes"][1]
        node["proof_source"]["excerpt"] = text.splitlines()[3]
        step = node["proof_steps"][0]
        step.update(source={**node["proof_source"], "excerpt": "Apply the cited lemma."}, premises=["prior"])
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            (source / "paper.tex").write_text(text)
            refs = tex_references(source)
            span = refs[0]["source"]
            original["external_results"] = [{"id": "bib:Example", "bibliographic_key": "Example"}]
            use = {"id": "use", "node": "T", "role": "proof", "source": span,
                   "bibliographic_source": "Published theorem, p. 1", "external": "bib:Example", "step": "s1"}
            original["citation_uses"] = [use]
            original["premises"] = [{"id": "prior", "node": "T", "step": "s1", "source": span, "kind": "external"}]
            original["references"] = [{"node": "T", "role": "proof", "source": span, "use": "use",
                                       "command": "cite", "target": "Example", "resolved_node": None,
                                       "local_step": "s1", "local_premise": "prior"}]
            external = deepcopy(original)
            external["citation_uses"][0].update(context=["prior"], bibliographic_source="Example")
            external["references"][0].pop("local_step")
            external["references"][0].pop("local_premise")
            external["premises"][0]["dependencies"] = ["D","bib:Example"]
            self.assertEqual(normalize_bibliographic_targets(external,source,refs),[])
            external["nodes"][1]["proof_steps"][0]["source"] = node["proof_source"]
            from mathpaperverifier.components.inventory_assembly import routing_advice
            self.assertEqual(routing_advice(external)["external_ids_in_node_fields"][0]["premises"],["prior"])
            for key in ("context","external","step"):
                invalid = deepcopy(external)
                invalid["citation_uses"][0][key] = [] if key == "context" else "other"
                self.assertEqual(normalize_bibliographic_targets(invalid,source,refs),[])
            before = deepcopy(external["citation_uses"])
            changed = normalize_bibliographic_targets(external,source,refs)
            self.assertEqual(changed[0]["redundant_fields"]["external_premise_pointers"][0]["premise"],"prior")
            self.assertEqual(external["premises"][0]["dependencies"],["D"])
            self.assertEqual(external["citation_uses"],before)
            self.assertEqual(len(verify_references(external,source,refs)),1)
            missing = deepcopy(original)
            missing["premises"][0]["kind"] = "earlier_result"
            self.assertEqual(normalize_bibliographic_targets(missing, source, refs), [])
            with self.assertRaisesRegex(ContractError, "same mathematical item"):
                verify_references(missing, source, refs)
            prior = deepcopy(original["premises"])
            pointer = deepcopy(original)
            pointer["references"][0].pop("local_premise")
            mismatch = deepcopy(pointer)
            mismatch["citation_uses"][0]["step"] = "other"
            self.assertEqual(normalize_bibliographic_targets(mismatch, source, refs), [])
            self.assertEqual(normalize_bibliographic_targets(pointer, source, refs)[0]["redundant_fields"],
                             {"local_step": "s1"})
            self.assertEqual(pointer["citation_uses"], [use])
            self.assertEqual(len(verify_references(pointer, source, refs)), 1)
            for field, wrong in (("source", step["source"]), ("role", "background"), ("node", "D")):
                bad = deepcopy(pointer)
                bad["citation_uses"][0][field] = wrong
                with self.subTest(field=field), self.assertRaises(ContractError):
                    verify_references(bad, source, refs)
            records = normalize_bibliographic_targets(original, source, refs)
            self.assertEqual(records[0]["redundant_fields"], {"local_step": "s1", "local_premise": "prior"})
            self.assertEqual(original["premises"], prior)
            verified = verify_references(original, source, refs)
            self.assertEqual(reference_reading_context(node, verified, {"use": use})["proof_steps"], [step])

    def test_source_compound_clauses_each_create_an_exact_local_obligation(self):
        from fixture_support import span
        from mathpaperverifier.components.source import derive_clause_checks

        value = inventory()
        owner = value["nodes"][1]
        owner["clauses"] = [
            {"id": "first", "claim": "The first part.", "source": span(3), "check": None},
            {"id": "second", "claim": "The second part.", "source": span(3), "check": "existing"},
        ]
        additions = derive_clause_checks(value)
        self.assertEqual(len(additions), 1)
        check = additions[0]["check"]
        self.assertEqual(check["kind"], "statement_clause")
        self.assertEqual(check["source"], span(3))
        self.assertEqual(check["allowed_dependencies"], owner["statement_dependencies"])
        self.assertEqual([clause["check"] for clause in owner["clauses"]], [check["id"], "existing"])
        self.assertEqual(derive_clause_checks(value), [])

    def test_entire_inventory_is_checked_after_bound_sparse_edits(self):
        original = inventory()
        base = {"sha256": digest(original), "data": original}
        transport = source_transport.schema(SCHEMAS["inventory"], targets=[])
        contract = inventory_delta.schema(transport, base["sha256"])
        index = source_transport.SourcePointers(Path("."), ())
        change = {"field": "nodes", "row": 1, "record": {**original["nodes"][0], "label": "Changed label"}}
        patch = {"base_sha256": base["sha256"], "edits": [change]}
        result = inventory_delta.decode(patch, contract, base, index, [])
        self.assertEqual(result["nodes"][0]["label"], "Changed label")
        self.assertEqual(result["nodes"][1:], original["nodes"][1:])
        self.assertNotEqual(original["nodes"][0]["label"], result["nodes"][0]["label"])
        for wrong in ({**patch, "base_sha256": "stale"}, {**patch, "edits": [change, change]},
                      {**patch, "edits": [{**change, "row": 100}]}):
            with self.assertRaises(ContractError):
                inventory_delta.decode(wrong, contract, base, index, [])

    def test_source_preflight_collects_exact_independent_item_errors(self):
        from fixture_support import PAPER
        from mathpaperverifier.components.source import inventory_problems
        from mathpaperverifier.core.policy import validate_inventory

        original = inventory()
        broken = deepcopy(original)
        broken["nodes"][0].update(origin="prose", printed_number=None)
        broken["nodes"][1]["clauses"] = []
        with tempfile.TemporaryDirectory() as folder:
            view = Path(folder)
            (view / "paper.tex").write_text(PAPER)
            self.assertEqual(inventory_problems(original, view), [])
            reasons = {row["node"]: row["error"] for row in inventory_problems(broken, view)}
            self.assertIn("supplemental number", reasons["D"])
            self.assertIn("claim/component census", reasons["T"])
            with self.assertRaisesRegex(ContractError, "supplemental number"):
                validate_inventory(broken, view)

    def test_graph_preflight_rejects_stale_missing_or_repeated_assignment(self):
        rows = {("census:T", "coverage"), ("T", "inventory")}
        index = review_transport.checklist(rows)
        payload = {"verdict": "passed", "checklist_sha256": index["sha256"],
                   "checks": [[1, "consistent", "Synthetic recorded item."]],
                   "census_matches": [[2, "valid", "Synthetic census correspondence.", "T", [], None]],
                   "findings": [], "proof_assessments": [], "repair_decisions": [], "reason": "Synthetic."}
        with tempfile.TemporaryDirectory() as scratch:
            work = Path(scratch)
            write_json(work / "request.json", {"task": {"role": "graph_review"}})
            write_json(work / "review-index.json", index)
            write_json(work / "review-template.json", {"checks": index["rows"], "matches": [{"observed": "T"}]})
            write_json(work / "census-matching.json", {"observations": {"T": {"node": "T", "kind": "node", "mandatory": False}},
                                                      "whole": False, "checks_by_node": {"T": [], "D": ["check:def"]}})
            write_json(work / "candidate.json", payload)
            self.assertEqual(review_transport.preflight_graph_candidate(work, "candidate.json"),
                             {"ok": True, "checks": 2, "census_matches": 1, "publication": False})
            unresolved = {**payload,"verdict":"needs_revision",
                          "census_matches":[[2,"not_applicable","Needs section review.","T",[],None]]}
            write_json(work/"candidate.json", unresolved)
            preview = review_transport.preflight_graph_candidate(work,"candidate.json")
            self.assertFalse(preview["ok"])
            self.assertEqual(preview["undecided_mandatory_rows"], [["census:T","coverage"]])
            for invalid in ({**payload, "checklist_sha256": "stale"}, {**payload, "census_matches": []},
                            {**payload, "checks": payload["checks"] * 2},
                            {**payload, "census_matches": [[2, "valid", "Wrong owner.", "T", ["check:def"], None]]},
                            {**payload, "checks": [[1, "different", "Adverse judgment."]]}):
                write_json(work / "candidate.json", invalid)
                with self.assertRaises(ContractError):
                    review_transport.preflight_graph_candidate(work, "candidate.json")

    def test_proof_review_routes_a_missing_author_record_to_the_exact_item(self):
        from fixture_support import review
        from mathpaperverifier.core.policy import validate_candidate
        from mathpaperverifier.runtime.branch_reviews import affected_nodes

        original = inventory()
        inputs = {"inventory": {"result": {"data": original}}, "proofs": {"result": {"data": {"repairs": []}}},
                  "proof_checks": {"result": {"data": {}}}}
        role = "proof_review"
        candidate = review(role)
        candidate["proof_assessments"][0].update(original_proof="routine_omission", route="conventional_completion")
        task = Task("proof-review", "test", 4, role=role, options={"target_nodes": ["D", "T"]})
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            index = review_transport.checklist(review_requirements(role, inputs, ["D", "T"]))
            write_json(work / "request.json", {"task": {"role": role}, "proof_repair_inventory": "repairs.json"})
            write_json(work / "repairs.json", {"nodes": original["nodes"], "repairs": []})
            write_json(work / "review-index.json", index)
            write_json(work / "candidate-schema.json", review_transport.schema(SCHEMAS[role]))
            write_json(work / "candidate.json", candidate)
            preview = review_transport.preflight_review_candidate(work, "candidate.json")
            self.assertFalse(preview["ok"])
            self.assertEqual(preview["rework_category"], "proof")
            submitted = Result(candidate, session_id="independent", synthetic=True)
            validate_candidate(task, submitted, Context(work, work, "test", {}, inputs, lambda: False, lambda *_: None))
            self.assertEqual(submitted.outcome, "needs_revision")
            self.assertFalse(submitted.retry_self)
            self.assertEqual(submitted.data["proof_assessments"], candidate["proof_assessments"])
            self.assertEqual(submitted.data["missing_proof_repair_records"], preview["missing_proof_repair_records"])
            self.assertEqual(affected_nodes(task, submitted), {"T"})

    def test_source_pointer_expansion_keeps_exact_frozen_passage(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root)
            (source / "paper.tex").write_text("Let n ∈ ℕ.\nFirst conclusion.\nFirst conclusion.\n")
            index = source_transport.SourcePointers(source, ["paper.tex"])
            compact = {"file": 1, "lines": [1, 2], "quote": "n ∈ ℕ"}
            validate(compact, source_transport.schema(SPAN))
            exact = index.expand(compact)
            self.assertEqual(source_span(exact, source)["offsets"], {"start": 4, "end": 9})
            self.assertEqual(index.expand({"file": 1, "lines": [2, 3]})["excerpt"], "First conclusion.\nFirst conclusion.")
            for wrong in ({"file": 0, "lines": [1, 2]}, {"file": 1, "lines": [1, 5]},
                          {"file": 1, "lines": [2, 3], "quote": "First conclusion."}):
                with self.assertRaises(ContractError):
                    index.expand(wrong)

    def test_census_decides_all_mechanical_candidates(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root)
            (source / "paper.tex").write_text("Proposition.\n")
            span = {"file": "paper.tex", "start_line": 1, "end_line": 1, "excerpt": "Proposition."}
            claim = {"id": "C", "claim": "One conclusion", "source": span}
            record = {"census_kind": "source-first/1", "nodes": [{
                **claim, "kind": "proposition", "section": "1", "dependencies": [], "clauses": [claim],
                "proof_steps": [], "risks": []}], "sections": [{"id": "1", "source": span, "reason": "Mathematics"}],
                "candidates": [{"id": "paper.tex:1", "node": "C", "reason": "This proposition"}],
                "excluded": [], "references": [], "scope_resolution": []}
            intake = {"candidates": [{"id": "paper.tex:1"}]}
            validate(record, SCHEMAS["independent_inventory"])
            census.validate(record, source, intake, {"targets": []})
            with self.assertRaisesRegex(ContractError, "every presented formal candidate"):
                census.validate({**record, "candidates": []}, source, intake, {"targets": []})

    def test_program_owns_empty_scope_resolution_and_constrains_real_targets(self):
        entire = source_transport.schema(SOURCE_CENSUS, targets=[])
        self.assertNotIn("scope_resolution", entire["properties"])
        self.assertNotIn("scope_resolution", entire["required"])
        scoped = source_transport.schema(SOURCE_CENSUS, targets=["Definition 2"])
        field = scoped["properties"]["scope_resolution"]
        self.assertEqual(field["items"]["properties"]["request"], {"enum": ["Definition 2"]})
        self.assertEqual(field["minItems"], 1)
        self.assertIn("scope_resolution", SOURCE_CENSUS["properties"])

    def test_graph_partitions_keep_node_observations_together_and_cover_all_rows(self):
        nodes = [{"id": str(i), "source": {"file": "paper.tex", "start_line": i},
                  "clauses": [{"id": "c1"}, {"id": "c2"}], "risks": [], "proof_steps": []}
                 for i in range(1, 61)]
        inputs = {name: {"result": {"data": value}} for name, value in {
            "inventory": {"nodes": nodes},
            "independent_inventory": {"nodes": nodes, "sections": [], "references": [], "census_kind": "source-first/1"},
            "inventory_checks": {"cross_references": []},
        }.items()}
        scopes = assigned_scopes(inputs, 4)
        expected = review_requirements("graph_review", inputs)
        self.assertEqual(len(scopes), 4)
        self.assertEqual(set().union(*scopes.values()), expected)
        self.assertEqual(sum(map(len, scopes.values())), len(expected))
        for node in nodes:
            nid = node["id"]
            scope = next(items for items in scopes.values() if (nid, "inventory") in items)
            self.assertTrue({("census:" + nid + "/clause:c1", "coverage"),
                             ("census:" + nid + "/clause:c2", "coverage")} <= scope)

    def test_graph_partition_follows_consumer_locations_for_proof_steps_and_references(self):
        nodes = [{"id": "T", "source": {"file": "paper.tex", "start_line": 1},
                  "clauses": [{"id": "c1"}, {"id": "c2"}], "risks": [],
                  "proof_steps": [{"id": str(i), "source": {"file": "paper.tex", "start_line": i}}
                                  for i in range(2, 181)]}]
        reference = {"node": "T", "candidate": {"id": "R", "source": {"file": "paper.tex", "start_line": 180}}}
        inputs = {name: {"result": {"data": value}} for name, value in {
            "inventory": {"nodes": nodes},
            "independent_inventory": {"nodes": nodes, "sections": [], "references": [], "census_kind": "source-first/1"},
            "inventory_checks": {"cross_references": [reference]},
        }.items()}
        scopes = assigned_scopes(inputs, 4)
        self.assertEqual(len(scopes), 4)
        self.assertEqual(set().union(*scopes.values()), review_requirements("graph_review", inputs))
        self.assertLessEqual(max(map(len, scopes.values())), 48)
        first = scopes["source-1"]
        self.assertIn(("census:T/clause:c1", "coverage"), first)
        self.assertIn(("census:T/clause:c2", "coverage"), first)
        self.assertIn(("census:T/step:180", "coverage"), scopes["source-4"])
        self.assertIn(("T/R", "dependency_role"), scopes["source-4"])

    def test_revision_in_separate_sections_can_run_in_parallel_with_a_bounded_scope(self):
        nodes = [{"id": str(i), "source": {"file": "paper.tex", "start_line": i},
                  "section": "intro" if i <= 6 else "proof", "clauses": [], "risks": [], "proof_steps": []}
                 for i in range(1, 13)]
        inputs = {name: {"result": {"data": value}} for name, value in {
            "inventory": {"nodes": nodes},
            "independent_inventory": {"nodes": nodes, "sections": [], "references": [], "census_kind": "source-first/1"},
            "inventory_checks": {"cross_references": []},
        }.items()}
        rows = {(node["id"], aspect) for node in nodes for aspect in ("inventory", "dependencies")}
        scopes = assigned_scopes(inputs, 6, rows)
        self.assertEqual(sorted(len(scope) for scope in scopes.values()), [12, 12])
        self.assertEqual(set().union(*scopes.values()), rows)
        self.assertEqual(len(assigned_scopes(inputs, 1, rows)), 1)

    def test_graph_rework_preserves_negative_observations_from_both_scopes(self):
        first = Result({"findings": [{"id": "gap", "node": "A"}]}, outcome="needs_revision", message="First issue")
        second = Result({"findings": [{"id": "gap", "node": "B"}]}, outcome="needs_revision", message="Second issue")
        joined = combine_observations(["first", "second"], [first, second])
        self.assertEqual(joined.outcome, "needs_revision")
        self.assertEqual({row["node"] for row in joined.data["findings"]}, {"A", "B"})
        self.assertIn("First issue", joined.message)
        self.assertIn("Second issue", joined.message)

    def test_launch_rank_does_not_mix_up_source_review_ownership(self):
        from mathpaperverifier.components.graph_review import prioritize_readings
        from mathpaperverifier.runtime.process_slots import launch_scope
        observed = {}
        def reading(task, ctx, name, rows):
            observed[name] = launch_scope.get()[1]
            return (name, sorted(rows))
        registry = {"nodes":[{"id":"N","proof_steps":[{}]*12}]}
        context = Context(None, None, "fixture", {"execution_profile":"prompt-paced"},
                          {"inventory":{"result":{"data":registry}}}, lambda: False, lambda *_: None)
        groups = {"references":{("X","coverage")}, "owner":{("N","inventory")}}
        ordered = prioritize_readings(context, groups, reading)
        token = launch_scope.set((None, 1, None, None))
        try:
            self.assertEqual([ordered(None, context, name, rows) for name, rows in groups.items()],
                             [(name, sorted(rows)) for name, rows in groups.items()])
            self.assertLess(observed["owner"], observed["references"])
            self.assertEqual(launch_scope.get()[1], 1)
        finally:
            launch_scope.reset(token)

    def test_graph_retries_only_the_mechanically_rejected_scope(self):
        errored = Result({"controller_error": "Two clauses share goal D"}, outcome="needs_revision",
                         retry_self=True, message="Two clauses share goal D", session_id="fixture-first-a")
        passed = Result({"verdict": "passed"}, session_id="fixture-first-b")
        document_finding = Result({"findings": [{"node": "D"}]}, outcome="needs_revision",
                                  rework_category="inventory", session_id="fixture-first-c")
        corrected = Result({"verdict": "passed"}, session_id="fixture-retry-a")
        work = {"a": {("D", "inventory")}, "b": {("T", "inventory")}, "c": {("U", "dependencies")}}
        invocations = []

        def run_worker_wave(task, context, scopes, worker, ledger):
            invocations.append((ledger, tuple(scopes)))
            if ledger == "graph-review":
                wave, counters = [errored, passed, document_finding], {"output_tokens": 30, "input_tokens": 100}
            else:
                worker(task, context, "a-retry", scopes["a-retry"])
                wave, counters = [corrected], {"output_tokens": 10}
            ids = [r.session_id for r in wave]
            write_json(context.work / "usage-observation.json", dict(sessions=ids, usage=counters, completed=True))
            return wave, ids, counters

        def worker(task, context, name, rows):
            self.assertEqual(name, "a-retry")
            self.assertEqual(rows, work["a"])
            self.assertIn("Two clauses share goal D", task.options["instructions"])

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = Context(root, root, "fixture", {}, {}, lambda: False, lambda *_: None)
            task = Task("graph_review", "codex.exec", 2, role="graph_review")
            with patch("mathpaperverifier.components.graph_review.run_workers", side_effect=run_worker_wave):
                outcomes, identities, usage = perform_reviews(task, context, work, worker)
            self.assertEqual(invocations, [("graph-review", ("a", "b", "c")), ("graph-review-retry", ("a-retry",))])
            self.assertIs(outcomes["a"], corrected)
            self.assertIs(outcomes["b"], passed)
            self.assertIs(outcomes["c"], document_finding)
            self.assertEqual(len(set(identities)), 4)
            self.assertEqual(usage, {"input_tokens": 100, "output_tokens": 40})

    def test_graph_scope_rebind_requires_unchanged_dependencies_and_frozen_source(self):
        prior = inventory()
        inputs = {"inventory": {"result": {"data": prior}},
                  "inventory_checks": {"result": {"data": {"cross_references": []}}},
                  "intake": {"manifest": {"sha256": "source"}},
                  "independent_inventory": {"manifest": {"sha256": "census"}}}
        own, dependent = {("D", "inventory")}, {("T", "dependencies")}
        definition = scope_binding(inputs, own, [])
        theorem = scope_binding(inputs, dependent, [])
        prior["nodes"][1]["label"] = "Changed theorem"
        self.assertEqual(scope_binding(inputs, own, []), definition)
        self.assertNotEqual(scope_binding(inputs, dependent, []), theorem)
        theorem = scope_binding(inputs, dependent, [])
        prior["nodes"][0]["label"] = "Changed prerequisite"
        self.assertNotEqual(scope_binding(inputs, dependent, []), theorem)
        theorem = scope_binding(inputs, dependent, [])
        inputs["intake"]["manifest"]["sha256"] = "next edition"
        self.assertNotEqual(scope_binding(inputs, dependent, []), theorem)

    def test_newer_repartition_prevents_resurrecting_an_older_review(self):
        import json

        original = inventory()
        inputs = {"inventory": {"result": {"data": original}},
                  "inventory_checks": {"result": {"data": {"cross_references": []}}},
                  "intake": {"manifest": {"sha256": "source"}, "result": {}},
                  "independent_inventory": {"manifest": {"sha256": "census"}, "result": {}}}
        rows = {("T", "dependencies")}
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            previous = []
            for attempt, assignment, outcome in [
                ("older", [["T", "dependencies"]], "complete"),
                ("newer", [["D", "inventory"], ["T", "dependencies"]], "needs_revision"),
            ]:
                path = run / attempt
                value = {"source-2": {"binding": scope_binding(inputs, rows, []), "session": attempt,
                                      "outcome": outcome, "rows": assignment, "candidate": {"verdict": "passed", "matches": []}}}
                write_json(path / OUTCOMES, value)
                previous.append({"id": attempt, "state": "done" if outcome == "complete" else "needs_revision",
                                 "artifact": attempt, "artifact_manifest": json.dumps({"files": tree_manifest(path), "sha256": attempt})})
            task = Task("graph_review", "codex.exec", 2, role="graph_review")
            context = Context(run, run, "current", {}, inputs, lambda: False, lambda *_: None)
            with patch("mathpaperverifier.components.graph_review.Store") as store:
                store.return_value.attempts.return_value = previous
                self.assertEqual(retained_scopes(task, context, {"source-2": rows}), {})

    def test_graph_item_reuse_keeps_positive_evidence_and_vetoes_affected_closure(self):
        original = inventory()
        inputs = {"inventory": {"result": {"data": original}},
                  "inventory_checks": {"result": {"data": {"cross_references": []}}},
                  "intake": {"manifest": {"sha256": "source"}, "result": {}},
                  "independent_inventory": {"manifest": {"sha256": "census"}, "result": {"data": deepcopy(original)}}}
        rows = review_requirements("graph_review", inputs)
        matches = [{"observed": iid, "node": row["node"], "checks": [], "reason": "Same source item"}
                   for iid, row in census_units(original).items()]
        candidate = {"verdict": "needs_revision", "findings": [{"node": "T"}], "matches": matches,
                     "checks": [{"item": name, "aspect": aspect, "decision": "consistent", "reason": "Bound source"}
                                for name, aspect in sorted(rows)]}
        prior = {"source-1": {"outcome": "needs_revision", "session": "author-independent",
                              "candidate": candidate, "rows": sorted(rows)}}
        origin = {"attempt": "last", "artifact_sha256": "observed"}
        revised = deepcopy(inputs)
        revised["inventory"]["result"]["data"]["nodes"][1]["label"] = "Refined theorem record"
        reusable = retained_checks(inputs, revised, prior, origin)
        self.assertTrue(reusable)
        self.assertEqual({row["node"] for row in reusable.values()}, {"D"})
        self.assertTrue(all(row["reviewer"] == {**origin, "session": "author-independent"} for row in reusable.values()))
        self.assertNotIn(("task_scope", "coverage"), reusable)
        self.assertEqual(set().union(*assigned_scopes(revised, 4, rows - reusable.keys()).values()), rows - reusable.keys())

        candidate["findings"] = [{"node": "D"}]
        self.assertEqual(retained_checks(inputs, revised, prior, origin), {})
        candidate["findings"] = [{"node": "T", "source": original["nodes"][1]["source"]}]
        overall = next(row for row in candidate["checks"] if row["item"] == "task_scope")
        overall["decision"] = "gap"
        self.assertEqual({row["node"] for row in retained_checks(inputs, revised, prior, origin).values()}, {"D"})
        overall["decision"] = "unresolved"
        self.assertEqual(retained_checks(inputs, revised, prior, origin), {})
        overall["decision"] = "consistent"
        candidate["checks"].pop()
        self.assertEqual(retained_checks(inputs, revised, prior, origin), {})

    def test_bibliography_coverage_reopens_without_discarding_mathematical_rows(self):
        original = inventory()
        census_registry = {**deepcopy(original), "census_kind": "source-first/1", "references": []}
        section = {"id": "references", "source": {"file": "paper.tex", "start_line": 30, "end_line": 30,
                    "excerpt": r"\begin{thebibliography}{99}"}}
        census_registry["sections"].append(section)
        inputs = {"inventory": {"result": {"data": original}},
                  "inventory_checks": {"result": {"data": {"cross_references": []}}},
                  "intake": {"manifest": {"sha256": "source"}, "result": {}},
                  "independent_inventory": {"manifest": {"sha256": "census"}, "result": {"data": census_registry}}}
        rows = review_requirements("graph_review", inputs)
        matches = [{"observed": iid, "node": row["node"], "checks": [], "reason": "Same source item"}
                   for iid, row in census_units(census_registry).items()]
        unaccepted = ("census-section:references", "coverage")
        candidate = {"verdict": "needs_revision", "findings": [{"node": "T"}], "matches": matches,
                     "checks": [{"item": item, "aspect": aspect, "decision": "not_applicable"
                                if (item, aspect) == unaccepted else "consistent", "reason": "Reviewed"}
                                for item, aspect in sorted(rows)]}
        prior = {"source-1": {"outcome": "needs_revision", "session": "actual-reviewer",
                              "candidate": candidate, "rows": sorted(rows)}}
        proof = retained_checks(inputs, inputs, prior, {"attempt": "past", "artifact_sha256": "observed"})
        self.assertEqual({row["node"] for row in proof.values()}, {"D"})
        self.assertNotIn(unaccepted, proof)
        section["source"]["excerpt"] = r"\section{An argument}"
        self.assertEqual(retained_checks(inputs, inputs, prior, {"attempt": "past", "artifact_sha256": "observed"}), {})

    def test_existing_certificate_dependencies_can_be_extended_at_the_exact_passage(self):
        from fixture_support import PAPER, span
        from mathpaperverifier.components.registry_edits import compatible_suggestions
        from mathpaperverifier.core.policy import validate_inventory

        original = inventory()
        owner = original["nodes"][1]
        owner["proof_dependencies"] = ["D"]
        goal = {"id": "check-exact", "kind": "proof_step", "step": "s1", "claim": "Use the definition.",
                "source": span(4), "allowed_dependencies": []}
        owner["required_checks"].append(goal)
        edit = {"operation": "extend_check_dependencies", "id": goal["id"], "previous_dependencies": [], "add": ["D"]}
        finding = {"node": "T", "id": "dependency", "kind": "inventory", "step": "s1", "source": span(4),
                   "registry_edits": [edit]}
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            (source / "paper.tex").write_text(PAPER)
            check = lambda value: validate_inventory(value, source)
            result, applied, pending = compatible_suggestions(original, [finding], source, check)
            self.assertEqual([row["finding"] for row in applied], ["dependency"])
            self.assertEqual(pending, [])
            self.assertEqual(result["nodes"][1]["required_checks"][-1], {**goal, "allowed_dependencies": ["D"]})
            repeated = {**finding, "id": "second-review-of-dependency"}
            replay, applied, pending = compatible_suggestions(original, [finding, repeated], source, check)
            self.assertEqual(replay, result)
            self.assertEqual([row["finding"] for row in applied], ["dependency", "second-review-of-dependency"])
            self.assertFalse(pending)
            for changed in ({**edit, "previous_dependencies": ["D"]}, {**edit, "add": ["T"]}):
                result, applied, pending = compatible_suggestions(original, [{**finding, "registry_edits": [changed]}], source, check)
                self.assertEqual(result, original)
                self.assertFalse(applied)
                self.assertEqual(len(pending), 1)

    def test_nested_component_edits_keep_existing_statement_and_proof_assignments(self):
        from fixture_support import PAPER, span
        from mathpaperverifier.components.registry_edits import compatible_suggestions
        from mathpaperverifier.core.policy import validate_inventory

        original = inventory()
        owner = original["nodes"][1]
        clause = owner["clauses"][0]
        clause["source"] = span(4)
        passage = {**clause["source"], "excerpt": "Apply reflexivity."}
        goal = {"id": "clause-check", "kind": "statement_clause", "step": None, "claim": clause["claim"],
                "source": passage, "allowed_dependencies": []}
        owner["required_checks"].append(goal)
        addition = {"operation": "register_check", "id": "subclause", "kind": "statement_clause",
                    "step": None, "claim": "Reflexivity holds.", "allowed_dependencies": ["D"]}
        extension = {"operation": "extend_check_dependencies", "id": goal["id"], "previous_dependencies": [], "add": ["D"]}
        finding = {"node": "T", "id": "component", "kind": "inventory", "scope": "component",
                   "component": clause["id"], "step": "s1", "source": passage, "registry_edits": [addition, extension]}
        with tempfile.TemporaryDirectory() as directory:
            view = Path(directory)
            (view / "paper.tex").write_text(PAPER)
            check = lambda value: validate_inventory(value, view)
            revised, applied, pending = compatible_suggestions(original, [finding], view, check)
            self.assertEqual([row["finding"] for row in applied], ["component"])
            self.assertFalse(pending)
            self.assertEqual(revised["nodes"][1]["proof_steps"], owner["proof_steps"])
            self.assertEqual(revised["nodes"][1]["required_checks"][-2], {**goal, "allowed_dependencies": ["D"]})
            self.assertIsNone(revised["nodes"][1]["required_checks"][-1]["step"])
            nested = {**finding, "step": None, "source": span(4), "registry_edits": [extension]}
            self.assertTrue(compatible_suggestions(original, [nested], view, check)[1])
            for wrong in ({**finding, "source": span(3)}, {**finding, "step": "unknown"},
                          {**finding, "component": "unknown"}):
                unchanged, applied, pending = compatible_suggestions(original, [wrong], view, check)
                self.assertEqual(unchanged, original)
                self.assertFalse(applied)
                self.assertEqual(len(pending), 1)

    def test_detaching_a_premise_changes_only_its_exact_consuming_inference(self):
        from fixture_support import PAPER, span
        from mathpaperverifier.components.registry_edits import compatible_suggestions
        from mathpaperverifier.core.policy import validate_inventory

        original = inventory()
        owner = original["nodes"][1]
        original["premises"] = [{"id": "p", "node": "T", "step": None, "kind": "definition",
                                 "claim": "The original definition.", "source": span(2), "dependencies": ["D"]}]
        first = owner["proof_steps"][0]
        first["premises"] = ["p"]
        owner["proof_steps"].append({**first, "id": "second", "premises": ["p"]})
        edit = {"operation": "detach_premise", "step": first["id"], "premise": "p"}
        finding = {"node": "T", "id": "detach", "kind": "inventory", "step": first["id"],
                   "source": span(4), "registry_edits": [edit]}
        with tempfile.TemporaryDirectory() as directory:
            view = Path(directory)
            (view / "paper.tex").write_text(PAPER)
            check = lambda value: validate_inventory(value, view)
            result, applied, pending = compatible_suggestions(original, [finding], view, check)
            self.assertEqual([row["finding"] for row in applied], ["detach"])
            self.assertFalse(pending)
            self.assertEqual(result["premises"], original["premises"])
            self.assertEqual([row["premises"] for row in result["nodes"][1]["proof_steps"]], [[], ["p"]])
            replay, applied, pending = compatible_suggestions(original, [finding, {**finding, "id": "duplicate"}], view, check)
            self.assertEqual(replay, result)
            self.assertEqual([row["finding"] for row in applied], ["detach", "duplicate"])
            self.assertFalse(pending)
            _, applied, pending = compatible_suggestions(original, [{**finding, "source": span(2)}], view, check)
            self.assertFalse(applied)
            self.assertIn("actual consuming inference", pending[0]["reason"])

    def test_dependency_removal_rejects_an_edge_still_used_by_an_original_inference(self):
        from fixture_support import PAPER, span
        from mathpaperverifier.components.registry_edits import compatible_suggestions
        from mathpaperverifier.core.policy import validate_inventory

        original = inventory()
        node = original["nodes"][1]
        step = node["proof_steps"][0]
        step["premises"] = ["p"]
        original["premises"] = [{"id": "p", "node": "T", "step": None, "kind": "definition",
                                 "claim": "The original definition.", "source": span(2), "dependencies": ["D"]}]
        remove = {"operation": "remove_dependency", "target": "D", "role": "proof"}
        permission = {"operation": "remove_check_dependencies", "id": node["required_checks"][0]["id"],
                      "previous_dependencies": ["D"], "remove": ["D"]}
        detach = {"operation": "detach_premise", "step": "s1", "premise": "p"}
        finding = {"node": "T", "id": "remove", "kind": "inventory", "step": "s1", "source": span(4),
                   "registry_edits": [remove, permission]}
        with tempfile.TemporaryDirectory() as directory:
            view = Path(directory)
            (view / "paper.tex").write_text(PAPER)
            check = lambda value: validate_inventory(value, view)
            unchanged, applied, pending = compatible_suggestions(original, [finding], view, check)
            self.assertEqual(unchanged, original)
            self.assertFalse(applied)
            self.assertIn("still consumes", pending[0]["reason"])
            agreed = {**finding, "registry_edits": [*finding["registry_edits"], detach]}
            contrary = {**finding, "id": "keep-premise", "registry_edits": [{**detach, "operation": "attach_premise"}]}
            revised, applied, pending = compatible_suggestions(original, [agreed, contrary], view, check)
            self.assertEqual(revised, original)
            self.assertFalse(applied)
            self.assertEqual({row["finding"] for row in pending}, {"remove", "keep-premise"})
            self.assertTrue(all(row["conflicts"] for row in pending))
            detach_only = {**finding, "id": "detach", "registry_edits": [detach]}
            revised, applied, pending = compatible_suggestions(original, [finding, detach_only], view, check)
            self.assertEqual({row["finding"] for row in applied}, {"remove", "detach"})
            self.assertFalse(pending)
            self.assertEqual(revised["nodes"][1]["statement_dependencies"], ["D"])
            self.assertFalse(revised["nodes"][1]["proof_dependencies"])
            self.assertFalse(revised["nodes"][1]["required_checks"][0]["allowed_dependencies"])

    def test_scoped_check_permission_uses_a_companion_edge_and_exact_proof_step(self):
        from fixture_support import PARALLEL_PAPER, parallel_inventory, span
        from mathpaperverifier.components.registry_edits import compatible_suggestions
        from mathpaperverifier.core.policy import validate_inventory

        original = parallel_inventory()
        theorem = original["nodes"][1]
        goal = theorem["required_checks"][0]
        goal["source"] = span(3)
        template = {"node": "T", "kind": "inventory", "step": "s1", "source": span(4)}
        permission = {**template, "id": "permission", "registry_edits": [
            {"operation": "extend_check_dependencies", "id": goal["id"], "previous_dependencies": ["D"], "add": ["U"]}]}
        edge = {**template, "id": "edge", "registry_edits": [
            {"operation": "add_dependency", "role": "proof", "target": "U"}]}
        with tempfile.TemporaryDirectory() as directory:
            view = Path(directory)
            (view / "paper.tex").write_text(PARALLEL_PAPER)
            check = lambda value: validate_inventory(value, view)
            unchanged, applied, pending = compatible_suggestions(original, [permission], view, check)
            self.assertEqual(unchanged, original)
            self.assertFalse(applied)
            self.assertIn("lacks a registered mathematical dependency", pending[0]["reason"])
            candidate, applied, pending = compatible_suggestions(original, [permission, edge], view, check)
            self.assertFalse(pending)
            self.assertEqual({row["finding"] for row in applied}, {"permission", "edge"})
            self.assertIn("U", candidate["nodes"][1]["proof_dependencies"])
            self.assertEqual(candidate["nodes"][1]["required_checks"][0]["allowed_dependencies"], ["D", "U"])

    def test_registered_premise_has_a_distinct_owned_record_at_its_actual_use(self):
        from fixture_support import PAPER, span
        from mathpaperverifier.components.registry_edits import compatible_suggestions
        from mathpaperverifier.core.policy import validate_inventory

        original = inventory()
        prior = {"id": "p-old", "node": "D", "step": None, "claim": "The earlier exact formula.",
                 "source": span(2), "kind": "definition", "dependencies": []}
        original["premises"] = [prior]
        admissible = {**prior, "id": "p-use", "node": "T", "dependencies": ["D"]}
        operation = {"operation": "register_premise", "premise": admissible, "step": "s1"}
        finding = {"node": "T", "id": "missing-context", "kind": "inventory", "step": "s1",
                   "source": span(4), "registry_edits": [operation]}
        with tempfile.TemporaryDirectory() as directory:
            view = Path(directory)
            (view / "paper.tex").write_text(PAPER)
            check = lambda value: validate_inventory(value, view)
            revised, applied, pending = compatible_suggestions(original, [finding], view, check)
            self.assertEqual([row["finding"] for row in applied], ["missing-context"])
            self.assertFalse(pending)
            self.assertEqual(revised["premises"], [prior, admissible])
            self.assertEqual(revised["nodes"][1]["proof_steps"][0]["premises"], ["p-use"])
            for invalid in [{**admissible, "id": "p-old"}, {**admissible, "node": "D"},
                            {**admissible, "kind": "external"}, {**admissible, "step": "s1"},
                            {**admissible, "dependencies": ["T"]}]:
                unchanged, applied, pending = compatible_suggestions(original, [{**finding, "registry_edits": [
                    {**operation, "premise": invalid}]}], view, check)
                self.assertEqual(unchanged, original)
                self.assertFalse(applied)
                self.assertTrue(pending)

    def test_exact_census_reconciliation_preserves_unchanged_exclusions_and_section_checks(self):
        original = inventory()
        census = {**deepcopy(original), "census_kind": "source-first/1"}
        inputs = {"inventory": {"manifest": {"sha256": "registry"}, "result": {"data": original}},
                  "inventory_checks": {"manifest": {"sha256": "checks"}, "result": {"data": {"cross_references": []}}},
                  "intake": {"manifest": {"sha256": "source"}, "result": {}},
                  "independent_inventory": {"manifest": {"sha256": "census"}, "result": {"data": census}}}
        expected = review_requirements("graph_review", inputs)
        matches = [{"observed": iid, "node": "D" if unit["node"] == "D" else None, "checks": [], "reason": "Reviewed"}
                   for iid, unit in census_units(census).items()]
        sample = {"verdict": "passed", "findings": [], "matches": matches,
                  "checks": [{"item": name, "aspect": aspect, "decision": "consistent", "reason": "Checked"}
                             for name, aspect in sorted(expected)]}
        prior = {"scope": {"outcome": "complete", "session": "reviewer", "rows": sorted(expected), "candidate": sample}}
        forced = {("T", "inventory"), ("T", "dependencies"), ("task_scope", "coverage")}
        origin = {"attempt": "graph-review", "artifact_sha256": "observed"}
        retained = retained_checks(inputs, inputs, prior, origin, reconciliation=forced)
        self.assertEqual(set(retained), expected - forced)
        self.assertEqual(retained[("census:T", "coverage")]["match"]["node"], None)
        self.assertIn(("census-section:1", "coverage"), retained)

    def test_exact_reference_role_can_rebind_after_an_unrelated_item_is_added(self):
        original = inventory()
        ref = {"node": "T", "candidate": {"id": "ref:original"},
               "resolution": {"resolved_node": "D", "use": None, "role": "statement"}}
        inputs = {"inventory": {"result": {"data": original}},
                  "inventory_checks": {"result": {"data": {"cross_references": [ref]}}},
                  "intake": {"manifest": {"sha256": "source"}, "result": {}},
                  "independent_inventory": {"manifest": {"sha256": "census"}, "result": {"data": deepcopy(original)}}}
        rows = review_requirements("graph_review", inputs)
        matches = [{"observed": iid, "node": row["node"], "checks": [], "reason": "Same source item"}
                   for iid, row in census_units(original).items()]
        candidate = {"verdict": "passed", "findings": [], "matches": matches,
                     "checks": [{"item": name, "aspect": aspect, "decision": "consistent", "reason": "Bound source"}
                                for name, aspect in sorted(rows)]}
        prior = {"source-1": {"outcome": "complete", "session": "author-independent",
                              "candidate": candidate, "rows": sorted(rows)}}
        origin = {"attempt": "last", "artifact_sha256": "observed"}
        revised = deepcopy(inputs)
        extra = {**deepcopy(original["nodes"][0]), "id": "U"}
        revised["inventory"]["result"]["data"]["nodes"].append(extra)
        reference = ("T/ref:original", "dependency_role")
        retained = retained_checks(inputs, revised, prior, origin)
        self.assertIn(reference, retained)
        self.assertIn(("T", "inventory"), retained)
        self.assertNotIn(("census:D", "coverage"), retained)
        revised["inventory_checks"]["result"]["data"]["cross_references"][0]["resolution"]["role"] = "proof"
        retained = retained_checks(inputs, revised, prior, origin)
        self.assertIn(("T", "inventory"), retained)
        self.assertNotIn(reference, retained)
        self.assertNotIn(("T", "dependencies"), retained)

    def test_local_material_update_keeps_other_source_review_evidence(self):
        original = inventory()
        original["materials"] = [{"id": "note", "nodes": ["T"], "reason": "Initial documentary account"}]
        inputs = {"inventory": {"result": {"data": original}},
                  "inventory_checks": {"result": {"data": {"cross_references": []}}},
                  "intake": {"manifest": {"sha256": "source"}},
                  "independent_inventory": {"manifest": {"sha256": "census"}}}
        revised = deepcopy(inputs)
        material = revised["inventory"]["result"]["data"]["materials"][0]
        material["reason"] = "The fixed source supplies the missing special case."
        definition, theorem = {("D", "inventory")}, {("T", "inventory")}
        self.assertEqual(scope_binding(inputs, definition, [], local=True), scope_binding(revised, definition, [], local=True))
        self.assertNotEqual(scope_binding(inputs, theorem, [], local=True), scope_binding(revised, theorem, [], local=True))
        self.assertNotEqual(scope_binding(inputs, definition, []), scope_binding(revised, definition, []))
        material["nodes"] = []
        self.assertNotEqual(scope_binding(inputs, definition, [], local=True), scope_binding(revised, definition, [], local=True))

    def test_graph_findings_keep_exact_editors_when_worker_ids_overlap(self):
        from mathpaperverifier.components.graph_review import finding_records
        from mathpaperverifier.core.contracts import digest

        first = Result({"findings": [{"id": "update", "node": "D"}]}, session_id="first")
        second = Result({"findings": [{"id": "update", "node": "T"}]}, session_id="second")
        clear = Result({"findings": []}, session_id="clear")
        rows, provenance = finding_records([("source-1", first), ("source-2", second), ("source-3", clear)])
        self.assertEqual([row["id"] for row in rows], ["update", "source-2/update"])
        self.assertEqual(provenance["update"], {"scope": "source-1", "session": "first", "sha256": digest(rows[0])})
        self.assertEqual(provenance["source-2/update"]["session"], "second")

    def test_graph_reading_packet_indexes_exact_spans_without_losing_distinctions(self):
        from mathpaperverifier.components.graph_review import compact_reading_packet

        source = {"file": "paper.tex", "start_line": 4, "end_line": 4, "excerpt": "x = 1 and y = 2",
                  "offsets": {"start": 0, "end": 15}}
        clause = {**source, "excerpt": "y = 2", "offsets": {"start": 10, "end": 15}}
        single = {**source, "file": "appendix.tex"}
        packet = {"node": {"source": source}, "premises": [{"source": source, "other": clause}, clause, single]}
        compact, passages = compact_reading_packet(packet)
        self.assertEqual(len(passages), 2)
        self.assertEqual(compact["node"]["source"], compact["premises"][0]["source"])
        left, right = compact["node"]["source"], compact["premises"][0]["other"]
        left_key, left_location = left["span"].split(" ", 1)
        right_key, right_location = right["span"].split(" ", 1)
        self.assertEqual(left_location, right_location)
        self.assertEqual(passages[left_key], source)
        self.assertEqual(passages[right_key], clause)
        self.assertEqual(compact["premises"][-1], single)

    def test_reference_context_includes_only_linked_or_overlapping_proof_steps(self):
        from mathpaperverifier.components.graph_review import reference_reading_context
        from fixture_support import span

        theorem = inventory()["nodes"][1]
        theorem["proof_steps"] += [{"id": "earlier", "source": span(2), "premises": []},
                                   {"id": "outside", "source": span(1), "premises": []}]
        reference = {"candidate": {"source": span(4)}, "resolution": {"local_step": "earlier"}}
        scoped = reference_reading_context(theorem, [reference])
        self.assertEqual(scoped["source"], theorem["source"])
        self.assertEqual([row["id"] for row in scoped["proof_steps"]], ["s1", "earlier"])

    def test_partial_compound_clause_reuse_keeps_its_certificates_reserved(self):
        from mathpaperverifier.components.graph_review import (
            filter_reusable_census_matches, retained_clause_context, validate_retained_clause_context,
        )
        from mathpaperverifier.core.policy import census_units
        original = inventory()
        theorem = original["nodes"][1]
        theorem["required_checks"].append({"id": "local:other-clause"})
        independent = inventory()
        independent["nodes"][1]["clauses"] = [{"id": "one"}, {"id": "two"}]
        cases = {"inventory": {"result": {"data": original}},
                 "independent_inventory": {"result": {"data": independent}}}
        first, second = ("census:T/clause:one", "coverage"), ("census:T/clause:two", "coverage")
        carry = {first: {"match": {"observed": "T/clause:one", "node": "T", "checks": ["local:reflexivity"]}},
                 second: {"match": {"observed": "T/clause:two", "node": "T", "checks": ["local:reflexivity"]}}}
        self.assertEqual(filter_reusable_census_matches(cases, carry), {})
        carry[second]["match"]["checks"] = ["local:other-clause"]
        self.assertEqual(filter_reusable_census_matches(cases, carry), carry)
        partial = filter_reusable_census_matches(cases, {first: carry[first]})
        self.assertEqual(partial, {first: carry[first]})
        locked = retained_clause_context(census_units(independent), partial, {second})
        self.assertEqual(locked, {"T/clause:two": {"T/clause:one": ["local:reflexivity"]}})
        validate_retained_clause_context([carry[second]["match"]], locked)
        with self.assertRaisesRegex(ContractError, "independently retained"):
            validate_retained_clause_context([{**carry[second]["match"], "checks": ["local:reflexivity"]}], locked)
        carry[second]["match"]["checks"] = ["local:other-owner"]
        self.assertEqual(filter_reusable_census_matches(cases, carry), {})

    def test_missing_reverse_census_coverage_rechecks_only_its_overlapping_source_group(self):
        from mathpaperverifier.components.graph_review import coverage_scope
        from fixture_support import inventory, span

        registry = inventory()
        observed = {"id": "original-T", "source": registry["nodes"][1]["source"],
                    "clauses": [{"id": "a"}, {"id": "b"}], "risks": [], "proof_steps": []}
        separate = {"id": "original-D", "source": span(2), "clauses": [], "risks": [], "proof_steps": []}
        inputs = {"inventory": {"result": {"data": registry}},
                  "independent_inventory": {"result": {"data": {"nodes": [observed, separate]}}}}
        self.assertEqual(coverage_scope(inputs, {"T"}), {
            ("task_scope", "coverage"), ("T", "inventory"), ("T", "dependencies"),
            ("census:original-T", "coverage"), ("census:original-T/clause:a", "coverage"),
            ("census:original-T/clause:b", "coverage")})

    def test_conflicting_source_edge_keeps_compatible_independent_edits(self):
        from fixture_support import PAPER, span
        from mathpaperverifier.components.registry_edits import compatible_suggestions
        from mathpaperverifier.core.policy import validate_inventory

        template = {"node": "T", "kind": "inventory", "step": None, "source": span(3)}
        edits = [
            {**template, "id": "cycle", "node": "D", "source": span(2),
             "registry_edits": [{"operation": "add_dependency", "target": "T", "role": "proof"}]},
            {**template, "id": "context", "registry_edits": [{"operation": "add_dependency", "target": "D", "role": "context"}]},
            {**template, "id": "ordinary", "registry_edits": [{"operation": "register_check", "id": "added",
             "claim": "Test local boundary.", "kind": "representative_instance", "step": None, "allowed_dependencies": []}]},
        ]
        with tempfile.TemporaryDirectory() as scratch:
            source = Path(scratch)
            (source / "paper.tex").write_text(PAPER)
            original = inventory()
            revised, applied, pending = compatible_suggestions(original, edits, source, lambda value: validate_inventory(value, source))
            self.assertEqual([row["finding"] for row in applied], ["context", "ordinary"])
            self.assertIn("cycle", pending[0]["reason"])
            self.assertEqual(pending[0]["finding"], "cycle")
            self.assertEqual(revised["nodes"][0], original["nodes"][0])
            self.assertEqual(revised["nodes"][1]["context_dependencies"], ["D"])
            self.assertEqual(revised["nodes"][1]["required_checks"][-1]["id"], "added")

    def test_registry_can_rebind_an_exact_consumed_premise_without_changing_its_identity(self):
        from fixture_support import PAPER, span
        from mathpaperverifier.components.registry_edits import compatible_suggestions
        from mathpaperverifier.core.policy import validate_inventory

        base = inventory()
        base["premises"] = [{"id": "local-p", "node": "T", "step": None, "kind": "definition",
                            "claim": "Mislocated definition.", "source": span(4), "dependencies": ["D"]}]
        base["nodes"][1]["proof_steps"][0]["premises"] = ["local-p"]
        edit = {"operation": "rebind_premise", "premise": "local-p", "previous_source": span(4),
                "claim": "The actual preceding definition.", "source": span(2)}
        claim = {"id": "review-binding", "node": "T", "kind": "inventory", "step": "s1",
                 "source": span(4), "registry_edits": [edit]}
        with tempfile.TemporaryDirectory() as scratch:
            source = Path(scratch)
            (source / "paper.tex").write_text(PAPER)
            revised, applied, pending = compatible_suggestions(base, [claim], source, lambda v: validate_inventory(v, source))
            self.assertEqual([row["finding"] for row in applied], ["review-binding"])
            self.assertEqual(pending, [])
            self.assertEqual(revised["premises"][0], {**base["premises"][0], "claim": edit["claim"], "source": edit["source"]})
            _, applied, pending = compatible_suggestions(revised, [claim], source, lambda v: validate_inventory(v, source))
            self.assertFalse(applied)
            self.assertIn("changed", pending[0]["reason"])
            source_only = {**claim, "step": None}
            from_source, applied, pending = compatible_suggestions(base, [source_only], source, lambda v: validate_inventory(v, source))
            self.assertEqual(from_source, revised)
            self.assertEqual([row["finding"] for row in applied], ["review-binding"])
            self.assertFalse(pending)
            wrong_offset = {**edit, "source": {**edit["source"], "offsets": {"start": 0, "end": 1}}}
            recovered, applied, pending = compatible_suggestions(
                base, [{**source_only, "registry_edits": [wrong_offset]}], source, lambda v: validate_inventory(v, source)
            )
            self.assertEqual(recovered["premises"][0]["source"]["excerpt"], edit["source"]["excerpt"])
            self.assertEqual(applied[0]["edits"], [wrong_offset])
            self.assertEqual(applied[0]["locator_corrections"][0]["field"], "/0/source")
            self.assertFalse(pending)
            original_step = base["nodes"][1]["proof_steps"][0]
            base["nodes"][1]["proof_steps"].append({**original_step, "id": "ambiguous-step"})
            unchanged, applied, pending = compatible_suggestions(base, [source_only], source, lambda v: validate_inventory(v, source))
            self.assertEqual(unchanged, base)
            self.assertFalse(applied)
            self.assertIn("uniquely", pending[0]["reason"])

    def test_proof_premise_keeps_primary_and_supporting_passages_and_reopens_proof_review(self):
        from fixture_support import PAPER, span
        from mathpaperverifier.components.registry_edits import compatible_suggestions
        from mathpaperverifier.core.policy import validate_inventory
        from mathpaperverifier.core.revision import node_fingerprints

        original = inventory()
        theorem = original["nodes"][1]
        theorem["proof_steps"][0]["premises"] = ["p"]
        original["premises"] = [{"id": "p", "node": "T", "step": None, "kind": "definition",
                                 "claim": "Apply the original definition here.", "source": span(4), "dependencies": ["D"]}]
        support = {"source": span(2), "role": "definition", "reason": "This is the defining passage for the formula."}
        edit = {"operation": "add_premise_support", "premise": "p", "previous_source": span(4), "support": support}
        finding = {"id": "attach-definition-origin", "node": "T", "kind": "inventory", "step": "s1",
                   "source": span(4), "registry_edits": [edit]}
        with tempfile.TemporaryDirectory() as directory:
            view = Path(directory)
            (view / "paper.tex").write_text(PAPER)
            check = lambda value: validate_inventory(value, view)
            revised, applied, pending = compatible_suggestions(original, [finding], view, check)
            self.assertFalse(pending)
            self.assertEqual([row["finding"] for row in applied], [finding["id"]])
            self.assertEqual(revised["premises"][0], {**original["premises"][0], "supporting_sources": [support]})
            before, after = (node_fingerprints(theorem, candidate) for candidate in (original, revised))
            self.assertEqual(before["statement"], after["statement"])
            for part in ("proof", "goal_sources", "locator"):
                self.assertNotEqual(before[part], after[part])
            wrong = {**finding, "id": "repeated-primary",
                     "registry_edits": [{**edit, "support": {**support, "source": span(4)}}]}
            _, applied, pending = compatible_suggestions(original, [wrong], view, check)
            self.assertFalse(applied)
            self.assertIn("primary source", pending[0]["reason"])
            primary = {**finding, "id": "different-role",
                       "registry_edits": [{"operation":"rebind_premise", "premise":"p",
                                           "previous_source":span(4), "source":span(2), "claim":"The definition."}]}
            for variants in ([finding, primary], [primary, finding]):
                revised, applied, pending = compatible_suggestions(original, variants, view, check)
                self.assertEqual(revised, original)
                self.assertFalse(applied)
                self.assertEqual(len(pending), 2)
                self.assertEqual(pending[0]["conflicts"][0]["findings"], sorted([primary["id"], finding["id"]]))

    def test_registered_definition_and_earlier_result_contribute_proof_roles(self):
        for kind in ("definition", "earlier_result"):
            with self.subTest(kind=kind):
                original = inventory()
                theorem = original["nodes"][1]
                theorem["proof_dependencies"] = []
                step = theorem["proof_steps"][0]
                step["premises"] = ["source-premise"]
                premise = {"id": "source-premise", "kind": "hypothesis", "dependencies": ["D"], "source": step["source"]}
                original["premises"] = [premise]
                self.assertEqual(derive_proof_edges(original), [])
                premise["kind"] = kind
                edges = derive_proof_edges(original)
                self.assertEqual(theorem["statement_dependencies"], ["D"])
                self.assertEqual(theorem["proof_dependencies"], ["D"])
                self.assertEqual(edges[0]["step"], step["id"])
                self.assertEqual(edges[0]["premise"], premise["id"])
                self.assertEqual(edges[0]["premise_kind"], kind)
                self.assertEqual(derive_proof_edges(original), [])

    def test_proof_context_flags_explicit_self_use_without_deciding_source_validity(self):
        original = inventory()
        theorem = original["nodes"][1]
        step = theorem["proof_steps"][0]
        premise = {"id": "unavailable-result", "node": theorem["id"], "step": step["id"],
                   "kind": "earlier_result", "dependencies": [], "source": step["source"]}
        step["premises"] = [premise["id"]]
        original["premises"] = [premise]
        report = proof_context_preview(original)
        self.assertEqual([iid for row in report["compare"] for iid in row.get("recorded_earlier_results_from_this_step", [])],
                         [premise["id"]])

    def test_source_preview_reports_matching_observation_without_marking_it_accepted(self):
        original = inventory()
        span = original["nodes"][1]["source"]
        observed = {"id": "original-theorem", "source": span, "claim": "The theorem.", "kind": "theorem",
                    "clauses": [{"id": "first"}, {"id": "second"}], "risks": [{"kind": "boundary"}]}
        preview = census_preview(original, {"nodes": [observed]})
        self.assertEqual(preview["exact_location_matches"], 1)
        self.assertEqual(preview["compare"][0]["candidate"], "T")
        self.assertEqual(len(preview["compare"][0]["independent_components"]), 2)
        self.assertEqual(preview["compare"][1]["independent_risks"], [{"kind": "boundary"}])
        duplicate = deepcopy(original["nodes"][1])
        duplicate["id"] = "another-item"
        original["nodes"].append(duplicate)
        ambiguous = census_preview(original, {"nodes": [observed]})
        self.assertEqual(ambiguous["compare"], [])
        self.assertEqual(ambiguous["unmatched_source_locations"][0]["observation"], "original-theorem")
        self.assertEqual({row["node"] for row in ambiguous["unmatched_source_locations"][0]["possible_registrations"]},
                         {"T", "another-item"})

    def test_dependency_differences_are_advisory_and_local(self):
        original = inventory()
        definition, theorem = original["nodes"][:2]
        theorem["proof_dependencies"] = []
        step = theorem["proof_steps"][0]
        theorem["required_checks"].append({"kind": "proof_step", "step": step["id"], "allowed_dependencies": ["D"]})
        original["premises"] = []
        step["premises"] = []
        observed = {"nodes": [
            {"id": "definition", "source": definition["source"], "clauses": [], "risks": []},
            {"id": "theorem", "source": theorem["source"], "clauses": [], "risks": [],
             "dependencies": [{"target": "definition", "role": "proof", "source": step["source"]}]},
        ]}
        self.assertEqual(census_preview(original, observed)["compare"][0]["independent_dependency_differences"][0]["inventory_target"], "D")
        self.assertEqual(proof_context_preview(original)["compare"][0]["allowed_without_explicit_premise"], ["D"])
        self.assertEqual(theorem["proof_dependencies"], [])
        step["premises"] = ["declared"]
        original["premises"] = [{"id": "declared", "dependencies": ["D"]}]
        self.assertEqual(proof_context_preview(original)["compare"], [])

    def test_same_source_can_show_distinct_claims_without_changing_either_inference(self):
        from mathpaperverifier.core.obligations import coincident_proof_passages
        original = inventory()
        source = original["nodes"][1]["proof_steps"][0]
        second = deepcopy(original["nodes"][1])
        second["id"] = "U"
        second["proof_steps"][0].update(id="s2", claim="A different use of the same line.")
        original["nodes"].append(second)
        groups = coincident_proof_passages(original, {"T"})
        self.assertEqual([row["step"] for row in groups[0]["steps"]], ["s1", "s2"])
        self.assertEqual(source["claim"], "Use reflexivity.")
        self.assertEqual(coincident_proof_passages(original, {"D"}), [])

    def test_indexed_reviews_require_exact_identity_and_never_fill_an_omission(self):
        index = review_transport.checklist({("T", "direct"), ("T", "round_trip")})
        candidate = {"checklist_sha256": index["sha256"], "checks": [[2, "valid", "Original quantifier kept"]]}
        expanded = review_transport.expand(candidate, index)
        self.assertEqual(expanded["checks"], [{"item": "T", "aspect": "round_trip", "decision": "valid",
                                              "reason": "Original quantifier kept"}])
        with self.assertRaises(ContractError):
            review_transport.expand({**candidate, "checklist_sha256": "wrong"}, index)
        with self.assertRaises(ContractError):
            review_transport.expand({**candidate, "checks": candidate["checks"] * 2}, index)

    def test_compact_census_keeps_both_the_explicit_verdict_and_the_exact_match(self):
        index = review_transport.checklist({("census:observed", "coverage"), ("T", "inventory")})
        ids = {row["item"]: row["id"] for row in index["rows"]}
        payload = {"checklist_sha256": index["sha256"], "verdict": "passed",
                   "reason": "Check all items.", "findings": [], "proof_assessments": [], "repair_decisions": [],
                   "checks": [[ids["T"], "consistent", "The title and definition match."]],
                   "census_matches": [[ids["census:observed"], "consistent", "Same hypothesis at line 3.", "T", ["goal-1"], None]]}
        contract = review_transport.schema(SCHEMAS["graph_review"], link_census=True)
        validate(payload, contract)
        expanded = review_transport.expand(payload, index)
        validate(expanded, SCHEMAS["graph_review"])
        self.assertEqual(expanded["checks"][1]["item"], "census:observed")
        self.assertEqual(expanded["matches"], [{"observed": "observed", "node": "T", "checks": ["goal-1"], "reason": "Same hypothesis at line 3."}])
        with self.assertRaisesRegex(ContractError, "unknown or repeated"):
            review_transport.expand({**payload, "checks": payload["checks"] + [[ids["census:observed"], "consistent", "Duplicate"]]}, index)
        with self.assertRaisesRegex(ContractError, "assigned census observation"):
            review_transport.expand({**payload, "checks": [], "census_matches": [[ids["T"], "consistent", "Wrong item", "T", [], None]]}, index)

    def test_statements_and_goals_belong_to_one_review_scope(self):
        checked = {"lean_packet": {"nodes": {"A": {}, "B": {}}, "local_goals": {"a": {}, "b": {}}},
                   "node_bindings": {"A": {"local_goals": {"a": {}}}, "B": {"local_goals": {"b": {}}}}}
        subset = selected_interface_packet(checked, ["B"])
        self.assertEqual(subset, {"nodes": {"B": {}}, "local_goals": {"b": {}}})
        self.assertEqual(set(checked["lean_packet"]["local_goals"]), {"a", "b"})
        with self.assertRaises(ContractError):
            selected_interface_packet(checked, ["C"])

    def test_source_reference_preflight_lists_every_exact_missing_or_duplicate_occurrence(self):
        from mathpaperverifier.core.source import reference_coverage

        with tempfile.TemporaryDirectory() as root:
            view = Path(root)
            text = r"Use \eqref{eq:image}; separately cite \cite{prior}."
            (view / "paper.tex").write_text(text + "\n")
            span = {"file": "paper.tex", "start_line": 1, "end_line": 1, "excerpt": text}
            node = {"id": "Map", "source": span, "proof_source": None, "scope_role": "target", "sources": [], "tex_label": "eq:map"}
            refs = tex_references(view)
            row = {"node": "Map", "source": refs[0]["source"], "role": "background",
                   "use": None, "resolved_node": None, "target": refs[0]["target"], "command": refs[0]["command"]}
            inventory = {"nodes": [node], "references": [row, row]}
            gaps = reference_coverage(inventory, view, refs)
            self.assertEqual([(gap["id"], gap["registrations"]) for gap in gaps], [(refs[0]["id"], 2), (refs[1]["id"], 0)])
            self.assertEqual([gap["source"] for gap in gaps], [ref["source"] for ref in refs])

    def test_same_item_proof_reference_requires_a_genuinely_earlier_local_premise(self):
        with tempfile.TemporaryDirectory() as root:
            view = Path(root)
            text = [r"Define its image by x := t. \label{eq:image}", r"Substitute \eqref{eq:image} in the inverse."]
            (view / "paper.tex").write_text("\n".join(text) + "\n")
            def location(first, last):
                return {"file": "paper.tex", "start_line": first, "end_line": last, "excerpt": "\n".join(text[first-1:last])}
            step = {"id": "compose", "source": location(2, 2), "premises": ["image"]}
            node = {"id": "Map", "kind": "construction", "source": location(1, 2), "proof_source": location(2, 2),
                    "scope_role": "target", "sources": [], "tex_label": "eq:image", "proof_steps": [step], "proof_dependencies": []}
            premise = {"id": "image", "node": "Map", "kind": "definition", "source": location(1, 1), "dependencies": []}
            refs = tex_references(view)
            reference = {"node": "Map", "source": refs[0]["source"], "role": "proof", "use": None, "resolved_node": "Map",
                         "target": "eq:image", "command": "eqref", "local_step": "compose", "local_premise": "image"}
            original = {"nodes": [node], "premises": [premise], "references": [reference]}
            self.assertEqual(verify_references(original, view, refs)[0]["scope"], "local_proof")
            for changed in ({**original, "premises": [{**premise, "dependencies": ["Map"]}]},
                            {**original, "nodes": [{**node, "kind": "theorem"}]},
                            {**original, "premises": [{**premise, "source": location(2, 2)}]}):
                with self.assertRaises(ContractError):
                    verify_references(changed, view, refs)

    def test_split_source_label_rebinds_only_an_explicitly_derived_local_fact(self):
        with tempfile.TemporaryDirectory() as root:
            view = Path(root)
            text = [r"Define x := t. \label{eq:image}", r"Substitute \eqref{eq:image}."]
            (view / "paper.tex").write_text("\n".join(text) + "\n")
            earlier = {"file": "paper.tex", "start_line": 1, "end_line": 1, "excerpt": text[0]}
            used = {**earlier, "start_line": 2, "end_line": 2, "excerpt": text[1]}
            steps = [{"id": "define", "source": earlier, "premises": []},
                     {"id": "compose", "source": used, "premises": ["image"]}]
            owner = {"id": "Map", "kind": "construction", "source": earlier, "proof_source": used,
                     "scope_role": "target", "sources": [], "tex_label": None, "proof_steps": steps,
                     "statement_dependencies": [], "proof_dependencies": [], "context_dependencies": []}
            child = {**owner, "id": "Formula", "proof_source": None, "tex_label": "eq:image",
                     "proof_steps": [], "parent_item": "Map"}
            premise = {"id": "image", "node": "Map", "kind": "earlier_result", "source": earlier,
                       "dependencies": [], "step": "define"}
            refs = tex_references(view)
            row = {"node": "Map", "source": refs[0]["source"], "role": "proof", "use": None, "resolved_node": None,
                   "target": "eq:image", "command": "eqref", "local_step": "compose", "local_premise": "image"}
            inventory = {"nodes": [owner, child], "premises": [premise], "references": [row]}
            mistaken = deepcopy(inventory)
            mistaken["premises"][0]["kind"] = "hypothesis"
            self.assertEqual(normalize_nonlocal_reference_links(mistaken, view, refs), [])
            self.assertIsNone(mistaken["references"][0]["resolved_node"])
            self.assertEqual(mistaken["nodes"][0]["proof_dependencies"], [])
            normal = normalize_nonlocal_reference_links(inventory, view, refs)
            self.assertTrue(normal[0]["split_source_item"])
            self.assertEqual(row["resolved_node"], "Formula")
            self.assertEqual(premise["dependencies"], ["Formula"])
            self.assertEqual(steps[1]["premises"], ["image"])
            self.assertEqual(verify_references(inventory, view, refs)[0]["resolution"]["resolved_node"], "Formula")

    def test_parallel_review_joins_the_whole_checked_batch_before_merge(self):
        nodes = [{"id": f"T{i}", "kind": "theorem", "section": "1", "proof_section": None, "required_checks": [],
                  "proof_steps": [], "proof_dependencies": []} for i in range(26)]
        plan = {"binding": "source", "nodes": nodes, "order": [row["id"] for row in nodes],
                "module_layout": {"1": "PaperOrder/Section01.lean"}}
        config = {"execution_granularity": "paper", "agent_component": "codex.exec", "component_bindings": {},
                  "role_bindings": {}, "review_parallelism": 4, "workers": 4}
        tasks, gates = expand_sections(plan, config)
        by_id = {task.id: task for task in tasks}
        for phase in ("statement", "proof"):
            assigned = [by_id[key] for key in gates[phase + "_review"] if key in by_id]
            self.assertEqual(len(assigned), 4)
            self.assertEqual([nid for task in assigned for nid in task.options["target_nodes"]], plan["order"])
            merge = next(task for task in tasks if task.id.split("/")[-1].startswith(phase + "_merge:"))
            self.assertEqual(merge.options["review_jobs"], [task.id for task in assigned])
            self.assertTrue({task.id for task in assigned} <= set(merge.dependencies))
            if phase == "statement":
                for task in assigned:
                    translation = by_id[task.options["input_aliases"]["backtranslation"]]
                    self.assertEqual(translation.options["target_nodes"], task.options["target_nodes"])
