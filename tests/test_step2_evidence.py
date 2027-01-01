from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fixture_support import PAPER, inventory, span
from mathpaperverifier.components.graph_review import assigned_scopes, compact_reading_packet, coverage_scope, reading_packet, retained_checks
from mathpaperverifier.core.contracts import ContractError, digest
from mathpaperverifier.core.obligations import PASSAGE_REVIEW, passage_review_rows, proof_passages
from mathpaperverifier.core.policy import census_units, review_requirements, validate_review_disposition
from mathpaperverifier.core.source import span_binding, tex_references


class StepTwoEvidenceTest(unittest.TestCase):
    def inputs(self, registry):
        return {
            "intake": {"manifest": {"sha256": "frozen-source"}, "result": {}},
            "inventory": {"manifest": {"sha256": "inventory"}, "result": {"data": registry}},
            "inventory_checks": {"manifest": {"sha256": "checked"}, "result": {"data": {"cross_references": []}}},
            "independent_inventory": {"manifest": {"sha256": "frozen-census"}, "result": {"data": deepcopy(registry)}},
        }

    def observed_review(self, inputs):
        rows = review_requirements("graph_review", inputs)
        census = inputs["independent_inventory"]["result"]["data"]
        return {"source-1": {"session": "independent-1", "rows": sorted(rows), "outcome": "complete", "candidate": {
            "verdict": "passed", "findings": [],
            "matches": [{"observed": iid, "node": unit["node"], "checks": [], "reason": "Exact independent match"}
                        for iid, unit in census_units(census).items()],
            "checks": [{"item": iid, "aspect": aspect, "decision": "consistent", "reason": "Confirmed"}
                       for iid, aspect in sorted(rows)],
        }}}

    def retained(self, inputs, revised, review=None):
        return retained_checks(inputs, revised, review or self.observed_review(inputs),
                               {"attempt": "first-review", "artifact_sha256": "original-artifact"})

    def test_one_exact_passage_with_independent_uses_and_readings(self):
        registry = inventory()
        original = registry["nodes"][1]
        other = deepcopy(original)
        other.update(id="U", ordinal=3)
        other["proof_steps"][0].update(id="u1", source={
            "file": "paper.tex", "start_line": 3, "end_line": 4, "excerpt": span(4)["excerpt"],
        })
        registry["nodes"].append(other)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "paper.tex").write_text(PAPER)
            index = proof_passages(registry, root)
            self.assertEqual(len(index), 1)
            self.assertEqual(len(index[0]["readings"]), 1)
            self.assertEqual({row["node"] for row in index[0]["uses"]}, {"T", "U"})
            self.assertEqual(passage_review_rows({"proof_passages": index}), {})

            other["proof_steps"][0]["claim"] = "A different claim in the same passage."
            updated = proof_passages(registry, root)
            self.assertEqual(updated[0]["id"], index[0]["id"])
            self.assertEqual(len(updated[0]["readings"]), 2)
            self.assertEqual(len(updated[0]["uses"]), 2)

        inputs = self.inputs(registry)
        inputs["inventory_checks"]["result"]["data"]["proof_passages"] = updated
        obligation = (updated[0]["id"], PASSAGE_REVIEW)
        self.assertIn(obligation, review_requirements("graph_review", inputs))
        self.assertEqual(len(assigned_scopes(inputs, 1, {obligation})), 1)
        packet = reading_packet(inputs, {obligation, ("T", "inventory")})
        self.assertEqual(len(packet["shared_proof_passages"]), 1)
        self.assertEqual(packet["assigned_nodes"][0]["proof_steps"][0]["passage"], obligation[0])
        self.assertNotIn("source", packet["assigned_nodes"][0]["proof_steps"][0])
        self.assertEqual({row["node"] for row in packet["shared_proof_passages"][0]["uses"]}, {"T", "U"})
        for verdict in ("passed", "completed_with_findings"):
            with self.subTest(verdict=verdict), self.assertRaisesRegex(ContractError, "shared proof passage"):
                validate_review_disposition("graph_review", {"verdict": verdict, "findings": [],
                    "checks": [{"aspect": PASSAGE_REVIEW, "decision": "minor_completion"}]})

    def test_pdf_location_keeps_unaffected_dependency_and_coverage_reviews(self):
        original = self.inputs(inventory())
        revised = deepcopy(original)
        revised["inventory"]["result"]["data"]["nodes"][1]["pdf_location"] = {"file": "paper.pdf", "page": 3, "box": None}
        carry = self.retained(original, revised)
        self.assertNotIn(("T", "inventory"), carry)
        self.assertIn(("T", "dependencies"), carry)
        self.assertIn(("census:T", "coverage"), carry)
        self.assertNotIn(("task_scope", "coverage"), carry)
        self.assertTrue(all(row["reviewer"]["session"] == "independent-1" for row in carry.values()))

    def test_parent_proof_enclosure_does_not_reopen_an_exact_child_statement(self):
        original = self.inputs(inventory())
        revised = deepcopy(original)
        theorem = revised["inventory"]["result"]["data"]["nodes"][1]
        theorem["proof_source"] = {**span(4), "start_line": 2, "excerpt": "\n".join(PAPER.splitlines()[1:4])}
        carry = self.retained(original, revised)
        self.assertIn(("D", "inventory"), carry)
        self.assertIn(("census:D", "coverage"), carry)
        self.assertNotIn(("T", "inventory"), carry)
        self.assertNotIn(("T", "dependencies"), carry)
        self.assertNotIn(("task_scope", "coverage"), carry)

    def test_full_assignment_audit_distinguishes_new_rows_and_conflicts_without_approving(self):
        from mathpaperverifier.components.graph_delta import assignment_diagnostics
        prior = {"previous":{"session":"unrelated", "candidate":{"checks":[
            {"item":"census-section:abstract", "aspect":"coverage", "decision":"not_applicable"},
            {"item":"N","aspect":"inventory","decision":"valid"}]},
            "retained_checks":[{"key":["N","inventory"],"reviewer":{"session":"editor"}}]}}
        assignments = {"new":{("N","inventory"), ("census-section:abstract","coverage"), ("W","coverage")}}
        before = deepcopy(assignments)
        inputs = {"inventory":{"result":{"prior_producers":["editor"]}}}
        d = assignment_diagnostics(inputs,prior,assignments,{})
        self.assertEqual(d["counts"], {"full":3})
        self.assertEqual(d["fresh_guards"], {"coverage_open":3,"independence":1,"prior_not_positive":1})
        self.assertEqual([r["key"] for r in d["rows"] if r["reason"]=="new"], [["W","coverage"]])
        self.assertEqual(assignments,before)

    def test_scope_reader_gets_both_complete_indexes_and_exact_exclusions(self):
        inv = inventory()
        inv["excluded"] = [{"source":span(1),"reason":"Preamble."}]
        inputs = self.inputs(inv)
        local = reading_packet(inputs, {("D", "inventory")})
        self.assertNotIn("global_scope",local)
        global_read = reading_packet(inputs, {("task_scope","coverage")})["global_scope"]
        self.assertEqual([x[0] for x in global_read["registered"]], ["D","T"])
        self.assertEqual(len(global_read["observed"]),len(inputs["independent_inventory"]["result"]["data"]["nodes"]))
        self.assertEqual(global_read["exclusions"], inv["excluded"])
        self.assertEqual(global_read["main_results"], ["T"])

    def test_source_packet_coalesces_distinct_valid_encodings_of_one_physical_passage(self):
        with TemporaryDirectory() as directory:
            view = Path(directory)
            (view / "paper.tex").write_text(PAPER)
            first = span(4)
            second = {**first, "start_line": 3}
            compact, passages = compact_reading_packet([first, second, span(3)], view)
            self.assertEqual(compact[0], compact[1])
            self.assertNotEqual(compact[0], compact[2])
            self.assertEqual(list(passages.values()), [first])

    def test_locator_preflight_distinguishes_subphrases_on_one_printed_line(self):
        from mathpaperverifier.components.graph_author import Review
        from mathpaperverifier.components.review_transport import check_locator_passages
        with TemporaryDirectory() as directory:
            view = Path(directory)
            (view/"paper.tex").write_text(PAPER)
            inv = inventory()
            inv["nodes"][1]["source"] = {**span(4), "excerpt": "reflexivity"}
            builder = Review.__new__(Review)
            builder.data = {"findings":[]}
            proof = builder.locator("a","T","proof page",span(4),"proof","paper.pdf",2,2)
            statement = builder.locator("b","T","claim page",inv["nodes"][1]["source"],"statement","paper.pdf",2,2)
            self.assertEqual(check_locator_passages(inv,view,[proof,statement]),[])
            combined = {**proof, "pdf_locator_parts":["statement","proof"],
                        "pdf_locator_ranges": proof["pdf_locator_ranges"] + statement["pdf_locator_ranges"]}
            issue = check_locator_passages(inv,view,[combined])[0]
            self.assertEqual(issue["mismatch"], [{"part":"statement","registered_source":inv["nodes"][1]["source"]}])
            with self.assertRaises(ValueError):
                builder.locator("c","T","bad",span(4),"proof","paper.pdf",3,2)

    def test_verified_locator_cannot_turn_an_adverse_review_row_into_a_pass(self):
        original = self.inputs(inventory())
        prior = self.observed_review(original)
        scope = prior["source-1"]
        scope["outcome"] = scope["candidate"]["verdict"] = "needs_revision"
        with TemporaryDirectory() as directory:
            view = Path(directory) / "view"
            view.mkdir()
            (view / "paper.tex").write_text(PAPER)
            original["intake"].update(artifact=directory, result={"data": {"view": "view"}})
            request = {"part": "proof", "file": "paper.pdf", "start_page": 2, "end_page": 3}
            original["inventory_checks"]["result"]["data"]["pdf_anchors"] = {"T": {"proof": {
                **request, "status": "verified", "source": span_binding(span(4), view)}}}
            scope["candidate"]["findings"] = [{"node": "T", "kind": "inventory", "scope": "source",
                                               "source": span(4), "pdf_locator_parts": ["proof"],
                                               "pdf_locator_ranges": [request]}]
            key = ("T", "inventory")
            self.assertIn(key, self.retained(original, original, prior))
            row = next(row for row in scope["candidate"]["checks"] if (row["item"], row["aspect"]) == key)
            row["decision"] = "gap"
            self.assertNotIn(key, self.retained(original, original, prior))
            row["decision"] = "consistent"
            request["end_page"] = 4
            self.assertNotIn(key, self.retained(original, original, prior))

    def test_bound_added_census_reopens_only_missing_node_and_whole_coverage(self):
        registry = inventory()
        original = self.inputs(registry)
        census = original["independent_inventory"]["result"]["data"]
        census["census_kind"] = "source-first/1"
        census["nodes"] = census["nodes"][:1]
        updated = deepcopy(original)
        revised = updated["independent_inventory"]
        revised["manifest"]["sha256"] = "supplemented-census"
        revised["result"]["data"]["nodes"].append(deepcopy(registry["nodes"][1]))
        revised["result"]["session_id"] = "new-source-census"
        revised["result"]["reused_items"] = [{"node": "D", "role": "independent_inventory",
                                              "current_binding": digest(census["nodes"][0])}]
        forced = coverage_scope(updated, ["T"])
        prior = self.observed_review(original)

        def carry(evidence):
            return retained_checks(original, evidence, prior, {"attempt": "prior", "artifact_sha256": "review"},
                                   reconciliation=forced)

        reused = carry(updated)
        self.assertIn(("D", "inventory"), reused)
        self.assertIn(("census:D", "coverage"), reused)
        self.assertFalse(forced & reused.keys())
        self.assertTrue(all(value["reviewer"]["session"] == "independent-1" for value in reused.values()))
        revised["result"]["data"]["nodes"][0]["label"] = "different old observation"
        self.assertFalse(carry(updated))

    def test_census_append_preserves_unrelated_passes_but_never_the_objection(self):
        registry = inventory()
        original = self.inputs(registry)
        original["independent_inventory"]["result"]["data"].update(census_kind="source-first/1")
        updated = deepcopy(original)
        census = updated["independent_inventory"]
        census["manifest"]["sha256"] = "supplement"
        nodes = census["result"]["data"]["nodes"]
        census["result"].update(session_id="new-reader", reused_items=[
            {"node": n["id"], "role": "independent_inventory", "current_binding": digest(n)} for n in nodes])
        extra = {**deepcopy(nodes[1]), "id": "additional", "source": span(3)}
        nodes.append(extra)
        prior = self.observed_review(original)
        scope = prior["source-1"]
        scope["outcome"] = scope["candidate"]["verdict"] = "needs_revision"
        scope["candidate"]["findings"] = [{"node": "T", "source": span(3), "scope": "statement"}]
        check = next(row for row in scope["candidate"]["checks"] if row["item"] == "T" and row["aspect"] == "inventory")
        check["decision"] = "gap"
        carry = self.retained(original, updated, prior)
        self.assertIn(("D", "inventory"), carry)
        for key in (("T", "inventory"), ("T", "dependencies"), ("task_scope", "coverage"), ("census:additional", "coverage")):
            self.assertNotIn(key, carry)
        self.assertEqual(carry[("D", "inventory")]["reviewer"]["session"], "independent-1")
        from mathpaperverifier.components.graph_review import newly_assigned_owners
        self.assertEqual(newly_assigned_owners(original, updated, [{"observed": "additional", "node": "D"}], carry), ["D"])
        self.assertFalse(newly_assigned_owners(original, updated, [{"observed": "additional", "node": "T"}], carry))
        nodes[-1]["source"] = span(1)
        scope["candidate"]["findings"] = [{"node": "D", "source": span(2), "scope": "statement"}]
        check["decision"] = "consistent"
        self.assertNotIn(("T", "dependencies"), self.retained(original, updated, prior))
        nodes[0]["label"] = "earlier observation changed"
        self.assertFalse(self.retained(original, updated, prior))

    def test_early_missing_passages_do_not_repeat_or_infer_identity_from_overlap(self):
        from mathpaperverifier.components.census_recheck import early_supplement, source_location_gaps, unmatched_review_scope
        evidence = self.inputs(inventory())
        record = evidence["independent_inventory"]
        record["attempt"] = "source-reading"
        census = record["result"]["data"]
        census.update(census_kind="source-first/1", nodes=census["nodes"][:1])
        gaps = source_location_gaps(evidence)
        self.assertEqual(gaps["registered_without_source_overlap"], ["T"])
        early = early_supplement(evidence, ["T"], [])
        self.assertEqual([row["node"] for row in early["passages"]], ["T"])
        self.assertIsNone(early_supplement(evidence, ["T"], [{"review": {"source_census_recheck": early}}]))
        census["nodes"][0]["source"] = {**span(2), "end_line": 4}
        self.assertFalse(source_location_gaps(evidence)["registered_without_source_overlap"])
        mappings = self.observed_review(evidence)["source-1"]["candidate"]["matches"]
        self.assertEqual(unmatched_review_scope(evidence, mappings, [])["passages"], early["passages"])
        self.assertIsNone(unmatched_review_scope(evidence, mappings[:-1], []))

    def test_registry_and_blind_census_reopen_together(self):
        from mathpaperverifier.core.contracts import Task
        from mathpaperverifier.core.store import Store
        with TemporaryDirectory() as directory:
            store = Store(Path(directory))
            store.initialize([Task("inventory", "author", 2), Task("census", "blind", 2),
                              Task("graph", "review", 2, ("inventory", "census"))])
            with self.assertRaises(ContractError):
                store.invalidate_many({"inventory": "fix", "unknown": "check"})
            self.assertFalse(store.events(kind="rework"))
            affected = store.invalidate_many({"inventory": "fix", "census": "check"})
            self.assertEqual(affected, ["census", "graph", "inventory"])
            self.assertTrue(all(job["generation"] == 1 for job in store.jobs()))
            self.assertEqual([e["payload"]["target"] for e in store.events(kind="rework")], ["inventory", "census"])

    def test_uncovered_original_passage_routes_without_review_or_fake_session(self):
        from types import SimpleNamespace
        from mathpaperverifier.components.graph_review import SOURCE_PREFLIGHT, execute
        from mathpaperverifier.core.contracts import Task, load_json
        from mathpaperverifier.core.store import Store
        evidence = self.inputs(inventory())
        record = evidence["independent_inventory"]
        record["attempt"] = "blind-source-reading"
        census = record["result"]["data"]
        census.update(census_kind="source-first/1", nodes=census["nodes"][:1])
        task = Task("graph_review", "codex.exec", 2, role="graph_review")
        with TemporaryDirectory() as directory:
            root = Path(directory)
            Store(root).initialize([task])
            context = SimpleNamespace(run=root, work=root/"work", inputs=evidence, config={}, emit=lambda *args: None)
            result = execute(task, context, lambda *args: self.fail("Preflight contacted an independent reviewer."))
            result.validate()
            self.assertEqual(result.outcome, "needs_revision")
            self.assertIsNone(result.session_id)
            self.assertEqual(load_json(context.work / SOURCE_PREFLIGHT)["supplement"], result.data["source_census_recheck"])

    def test_component_goal_and_binding_are_one_checked_edit(self):
        from mathpaperverifier.components.registry_edits import compatible_suggestions
        reg = inventory()
        owner = reg["nodes"][1]
        clause = owner["clauses"][0]
        previous = clause["check"] = owner["required_checks"][0]["id"]
        edit = {"operation": "register_check", "id": "independent-clause", "kind": "statement_clause",
                "claim": "Check the identified original clause.", "step": None, "allowed_dependencies": []}
        finding = {"id": "missing", "scope": "component", "kind": "inventory", "node": "T", "source": clause["source"],
                   "step": None, "component": clause["id"], "registry_edits": [edit]}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "paper.tex").write_text(PAPER)
            updated, applied, pending = compatible_suggestions(reg, [finding], root, lambda item: None)
            self.assertFalse(pending)
            self.assertEqual(updated["nodes"][1]["clauses"][0]["check"], edit["id"])
            self.assertIn(previous, [row["id"] for row in updated["nodes"][1]["required_checks"]])
            self.assertEqual(applied[0]["clause_binding"]["previous_check"], previous)
            conflict = {**finding, "id": "competing", "registry_edits": [{**edit, "id": "different"}]}
            revised, accepted, pending = compatible_suggestions(reg, [finding, conflict], root, lambda item: None)
            self.assertFalse(accepted)
            self.assertEqual(len(pending), 2)
            self.assertEqual(reg, revised)

    def test_changed_inference_reopens_that_use_and_leaves_another_inference(self):
        registry = inventory()
        owner = registry["nodes"][1]
        owner["proof_steps"].append({"id": "s2", "source": span(3), "claim": "A distinct inference.", "premises": []})
        first = self.inputs(registry)
        revised = deepcopy(first)
        candidate = revised["inventory"]["result"]["data"]
        candidate["premises"].append({"id": "ctx", "node": "T", "claim": "An assumption for this use.",
                                      "source": span(4), "dependencies": ["D"]})
        candidate["nodes"][1]["proof_steps"][0]["premises"] = ["ctx"]
        carry = self.retained(first, revised)
        self.assertNotIn(("T", "dependencies"), carry)
        self.assertNotIn(("census:T/step:s1", "coverage"), carry)
        self.assertIn(("census:T/step:s2", "coverage"), carry)
        self.assertIn(("T", "inventory"), carry)

        candidate["nodes"][0]["clauses"][0]["claim"] = "Changed meaning of the prerequisite."
        changed_statement = self.retained(first, revised)
        self.assertNotIn(("census:T/step:s2", "coverage"), changed_statement)
        self.assertNotIn(("T", "inventory"), changed_statement)

    def test_located_proof_finding_reopens_its_use_while_uncertainty_stays_local(self):
        registry = inventory()
        registry["nodes"][1]["proof_steps"].append({"id": "s2", "source": span(3), "claim": "Unrelated proof step.",
                                                  "premises": []})
        first = self.inputs(registry)
        prior = self.observed_review(first)
        scope = prior["source-1"]
        scope["outcome"] = scope["candidate"]["verdict"] = "needs_revision"
        scope["candidate"]["findings"] = [{"node": "T", "source": span(4),
            "registry_edits": [{"operation": "attach_premise", "step": "s1", "premise": "earlier"}]}]
        carry = self.retained(first, first, prior)
        self.assertNotIn(("T", "dependencies"), carry)
        self.assertNotIn(("census:T/step:s1", "coverage"), carry)
        self.assertIn(("census:T/step:s2", "coverage"), carry)
        self.assertIn(("T", "inventory"), carry)
        scope["candidate"]["findings"][0]["registry_edits"] = []
        carry = self.retained(first, first, prior)
        self.assertNotIn(("T", "inventory"), carry)
        self.assertIn(("D", "inventory"), carry)
        changed_edition = deepcopy(first)
        changed_edition["intake"]["manifest"]["sha256"] = "new-edition"
        self.assertEqual(self.retained(first, changed_edition, prior), {})
        changed_census = deepcopy(first)
        changed_census["independent_inventory"]["manifest"]["sha256"] = "next-census"
        self.assertEqual(self.retained(first, changed_census, prior), {})
        same_author = deepcopy(first)
        same_author["inventory"]["result"]["session_id"] = "independent-1"
        self.assertEqual(self.retained(first, same_author, prior), {})

    def test_independent_reference_is_reused_only_on_an_exact_occurrence_and_context(self):
        original = self.inputs(inventory())
        with TemporaryDirectory() as directory:
            view = Path(directory) / "view"
            view.mkdir()
            (view / "paper.tex").write_text(PAPER + "\nAs in \\ref{def:source}.\n")
            occurrence, = tex_references(view)
            original["intake"].update(artifact=directory, result={"data": {"view": "view"}})
            census = original["independent_inventory"]["result"]["data"]
            census.update(census_kind="source-first/1", references=[{"role": "statement", "target": "def:source",
                                                                    "source": occurrence["source"]}])
            original["inventory_checks"]["result"]["data"]["cross_references"] = [
                {"node": "T", "candidate": occurrence,
                 "resolution": {"resolved_node": "D", "use": None, "role": "statement"}},
            ]
            revised = deepcopy(original)
            revised["inventory"]["result"]["data"]["nodes"][0]["pdf_location"] = {"file": "paper.pdf", "page": 2, "box": None}
            row = ("census-reference:1", "dependency_role")
            self.assertIn(row, self.retained(original, revised))
            packet = reading_packet(original, {row})
            self.assertEqual([entry["candidate"]["id"] for entry in packet["cross_references"]], [occurrence["id"]])
            changed = revised["inventory_checks"]["result"]["data"]["cross_references"][0]
            changed["resolution"]["role"] = "proof"
            self.assertNotIn(row, self.retained(original, revised))
