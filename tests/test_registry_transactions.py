"""Synthetic scoped proposals. No worker or approval is created."""
from copy import deepcopy
import unittest

import test_registry_returns as fixtures
from fixture_support import PAPER, review, span
from mathpaperverifier.components import graph_delta, inventory_delta, registry_edits, registry_returns as edits, review_transport
from mathpaperverifier.core.contracts import ContractError, digest
from mathpaperverifier.core.policy import validate_inventory
from mathpaperverifier.core.schemas import SCHEMAS, validate, validate_research_notes
from mathpaperverifier.core.source import tex_references, verify_references
from mathpaperverifier.core.source_transport import SourcePointers


class Transactions(unittest.TestCase):
    answer = fixtures.ReturnsTest.answer

    def test_pending_bundles_do_not_let_a_proposer_return_as_an_independent_reviewer(self):
        findings = [{"id":"new","registry_edits":[{"operation":"register_check"}]},
                    {"id":"candidate","registry_edits":[{"operation":"register_premise"}]},
                    {"id":"locator"},{"id":"question"}]
        sources = {"new":{"editor"}, "candidate":{"coauthor","editor","other"},
                   "question":{"reader"}, "locator":{"page-reader"}}
        applied = [{"finding":"new"}, {"finding":"locator","disposition":"already_verified"}]
        pending = [{"finding":key} for key in ("candidate","question")]
        self.assertEqual(registry_edits.edit_lineage(findings,applied,pending,sources),
                         (["editor"], ["coauthor","other"]))

    def setUp(self):
        fixtures.ReturnsTest.setUp(self)
        self.owner = self.base["nodes"][1]
        self.owner["clauses"][0]["source"] = span(4)
        goal = {"operation": "register_check", "id": "residue", "kind": "statement_clause",
                "step": "s1", "claim": "Exact witness.", "allowed_dependencies": ["D"]}
        self.binding = {"id": "pointer", "node": "T", "scope": "component", "component": "T:claim",
                        "source": span(4), "step": "s1", "kind": "inventory", "registry_edits": [goal]}

    def check(self, value):
        validate_inventory(value, self.work)

    def propose(self, rows):
        return registry_edits.compatible_suggestions(self.base, rows, self.work, self.check)

    def test_step_and_clause_links_are_registered_atomically(self):
        revised, applied, pending = self.propose([self.binding])
        self.assertFalse(pending)
        self.assertEqual(applied[0]["clause_binding"]["check"], "residue")
        self.assertEqual(revised["nodes"][1]["clauses"][0]["check"], "residue")
        self.assertEqual(revised["nodes"][1]["required_checks"][-1]["step"], "s1")
        self.assertIsNone(self.owner["clauses"][0]["check"])
        for patch in ({"source": span(3)}, {"component": "unknown"}, {"source": {**span(4), "excerpt": "Apply"}}):
            unchanged, applied, pending = self.propose([{**self.binding, **patch}])
            self.assertEqual(unchanged, self.base)
            self.assertTrue(pending)
            self.assertFalse(applied)

    def test_prior_pointer_and_conflicts_are_never_overwritten(self):
        competing = deepcopy(self.binding)
        competing["id"] = "other"
        competing["registry_edits"][0]["id"] = "another"
        unchanged, applied, pending = self.propose([self.binding, competing])
        self.assertEqual(unchanged, self.base)
        self.assertEqual(len(pending), 2)
        before = deepcopy(self.base)
        isolated = review_transport.preview_source_edits(self.base, self.work, [self.binding])
        conflicting = review_transport.preview_source_edits(self.base, self.work, [self.binding, competing])
        self.assertFalse(conflicting["publication"])
        self.assertEqual(isolated["locally_applicable"], [self.binding["id"]])
        self.assertEqual(conflicting["requires_attention"], pending)
        self.assertEqual(self.base, before)
        self.assertFalse(applied)
        self.owner["clauses"][0]["check"] = "local:reflexivity"
        self.assertFalse(self.propose([self.binding])[1])
        proposed = deepcopy(self.base)
        proposed["nodes"][1]["clauses"][0]["check"] = None
        with self.assertRaisesRegex(ContractError, "component link"):
            edits.validate_repaired_bindings(self.base, proposed)

    def test_shared_check_can_gain_dedicated_links_without_removing_it(self):
        self.owner["clauses"][0]["check"] = "local:reflexivity"
        self.owner["clauses"].append({**self.owner["clauses"][0], "id": "second"})
        revised, applied, pending = self.propose([self.binding])
        self.assertFalse(pending)
        self.assertEqual(applied[0]["clause_binding"]["previous_check"], "local:reflexivity")
        owner = revised["nodes"][1]
        self.assertEqual([row["check"] for row in owner["clauses"]], ["residue", "local:reflexivity"])
        self.assertIn("local:reflexivity", [row["id"] for row in owner["required_checks"]])

    def test_no_unrequested_component_inference_from_a_step_alone(self):
        revised, applied, pending = self.propose([{**self.binding, "component": None}])
        self.assertFalse(pending)
        self.assertNotIn("clause_binding", applied[0])
        self.assertIsNone(revised["nodes"][1]["clauses"][0]["check"])
        self.assertEqual(revised["nodes"][1]["required_checks"][-1]["step"], "s1")

    def test_existing_clause_certificate_requires_explicit_exact_and_unique_binding(self):
        goal = {**self.binding["registry_edits"][0], "source": span(4)}
        goal.pop("operation")
        self.owner["required_checks"].append(goal)
        edit = {"operation": "bind_clause_check", "clause": "T:claim", "id": "residue"}
        pointer = {**self.binding, "certificate": "residue", "registry_edits": [edit]}
        revised, applied, pending = self.propose([pointer])
        self.assertFalse(pending)
        self.assertIsNone(self.owner["clauses"][0]["check"])
        self.assertEqual(revised["nodes"][1]["clauses"][0]["check"], "residue")
        self.assertEqual(applied[0]["clause_binding"]["previous_check"], None)
        self.assertEqual(revised["nodes"][1]["required_checks"], self.owner["required_checks"])
        for patch in ({"scope": "source"}, {"component": "D:claim"}, {"step": None}, {"certificate": None},
                      {"source": span(3)}, {"registry_edits": []}, {"registry_edits": [edit, edit]},
                      {"certificate": "local:reflexivity", "registry_edits": [{**edit, "id": "local:reflexivity"}]}):
            unchanged, applied, pending = self.propose([{**pointer, **patch}])
            self.assertEqual(unchanged, self.base)
            self.assertFalse(applied)
            self.assertTrue(pending)
        self.owner["clauses"][0]["check"] = "local:reflexivity"
        self.assertFalse(self.propose([pointer])[1])

    def test_evidence_bound_reference_role_preserves_other_occurrences_and_both_explanations(self):
        lines = PAPER.splitlines()
        lines[1] += r"\label{def:adm}"
        lines[3] += r" Compare \ref{def:adm}. Apply \ref{def:adm}."
        (self.work / "paper.tex").write_text("\n".join(lines))
        self.base["nodes"][0].update(source={**span(2), "excerpt": lines[1]}, tex_label="def:adm")
        self.owner["proof_source"] = {**span(4), "excerpt": lines[3]}
        occurrences = tex_references(self.work)
        self.base["references"] = [{"node": "T", "command": "ref", "target": "def:adm", "role": "proof",
                                    "source": r["source"], "resolved_node": "D", "use": None, "reason": "Apply."}
                                   for r in occurrences]
        edit = {"operation": "reclassify_cross_reference", "command": "ref", "target": "def:adm",
                "resolved_node": "D", "previous_role": "proof", "role": "background", "reason": "Comparison."}
        finding = {"id": "first", "node": "T", "source": occurrences[0]["source"], "step": None,
                   "kind": "inventory", "registry_edits": [edit]}
        peer = {**finding, "id": "second", "registry_edits": [{**edit, "reason": "Only a name."}]}
        revised, applied, pending = self.propose([finding, peer])
        self.assertFalse(pending)
        self.assertEqual(len(applied), 2)
        self.assertEqual([row["role"] for row in revised["references"]], ["background", "proof"])
        self.assertEqual(revised["nodes"], self.base["nodes"])
        self.assertEqual(len(verify_references(revised, self.work, occurrences)), 2)
        conflict = {**peer, "registry_edits": [{**edit, "role": "statement"}]}
        unchanged, applied, pending = self.propose([finding, conflict])
        self.assertEqual(unchanged, self.base)
        self.assertEqual(len(pending), 2)
        self.assertFalse(applied)
        for patch in ({"resolved_node": "T"}, {"command": "cite"}, {"previous_role": "background"},
                      {"reason": " "}, {"target": "typo"}):
            self.assertFalse(self.propose([{**finding, "registry_edits": [{**edit, **patch}]}])[1])
        self.base["references"][0].update(role="background", resolved_node=None)
        assignment = {**finding, "registry_edits": [{**edit, "previous_role": "background"}]}
        revised, _, pending = self.propose([assignment])
        self.assertFalse(pending)
        self.assertEqual(revised["references"][0]["resolved_node"], "D")
        self.assertEqual(revised["nodes"], self.base["nodes"])
        self.base["nodes"][0]["source"] = span(2)  # No physical label in this binding.
        self.assertFalse(self.propose([assignment])[1])

    def test_research_notes_are_optional_and_do_not_replace_or_resolve_checks(self):
        value = review("graph_review")
        note = {"item": "T", "aspect": "dependencies", "suggestion": "Try a weaker hypothesis.",
                "outside_scope": "The manuscript only asserts the stated case."}
        value["research_notes"] = [note]
        validate(value, SCHEMAS["graph_review"])
        validate_research_notes(value)
        contract = graph_delta.extend_schema(review_transport.schema(SCHEMAS["graph_review"], link_census=True))
        for payload in ({**value, "checks": [[1, "valid", "Synthetic."]], "checklist_sha256": "hash"},
                        {**value, "checks": [], "checklist_sha256": "hash", "context_sha256": "snapshot",
                         "context_reviews": []}):
            validate(payload, contract)
            payload.pop("research_notes")
            validate(payload, contract)
        for notes in ([{**note, "aspect": "unassigned"}], [note, note], [{**note, "outside_scope": " "}]):
            with self.assertRaises(ContractError):
                validate_research_notes({**value, "research_notes": notes})
        for decision in ("gap", "unresolved", "not_applicable"):
            with self.assertRaisesRegex(ContractError, "positively reviewed"):
                validate_research_notes({**value, "checks": [{**note, "decision": decision}]})

    def test_exact_bundle_requires_explicit_origin_and_preserves_companion_edits(self):
        self.findings[0]["registry_edits"].append({**self.binding["registry_edits"][0], "kind": "proof_step"})
        self.packet["base_sha256"] = digest(self.base)
        job = edits.assignment(self.packet, self.base, ["T"])
        self.assertEqual(job["resolutions"]["origins_to_decide"][0]["earlier_steps"], [])
        before = deepcopy(job)
        value = self.answer(job)
        value.data.update(apply_findings=["context"], introductions=[])
        with self.assertRaisesRegex(ContractError, "origin"):
            edits.combine(self.base, [(job, value)], self.work)
        value.data["introductions"] = [{"finding": "context", "premise": "p", "step": None}]
        repaired = edits.combine(self.base, [(job, value)], self.work)
        self.check(repaired)
        self.assertEqual(repaired["nodes"][1]["proof_steps"][0]["premises"], ["p"])
        self.assertEqual(repaired["nodes"][1]["required_checks"][-1]["id"], "residue")
        self.assertIsNone(repaired["premises"][0]["step"])
        self.assertEqual(before, job)
        value.data["apply_findings"] = ["missing"]
        with self.assertRaises(ContractError):
            edits.combine(self.base, [(job, value)], self.work)

    def test_raw_update_cannot_bypass_origin_check(self):
        proposed = deepcopy(self.base)
        proposed["premises"].append(self.findings[0]["registry_edits"][0]["premise"])
        proposed["nodes"][1]["proof_steps"][0]["premises"] = ["p"]
        with self.assertRaisesRegex(ContractError, "origin"):
            edits.validate_repaired_bindings(self.base, proposed)

    def test_one_conflicting_bundle_can_be_selected_but_every_objection_must_be_answered(self):
        competing = deepcopy(self.binding)
        competing["id"] = "other"
        competing["registry_edits"][0]["id"] = "other-goal"
        findings = [self.binding, competing]
        candidate, applied, pending = self.propose(findings)
        packet = registry_edits.pending_packet({
            "review_attempt": "synthetic", "review_manifest": digest(findings),
            "candidate": candidate, "pending": pending, "applied": applied},
            {"data": {"findings": findings}}, False)
        job = edits.assignment(packet, self.base, ["T"])
        self.assertEqual(len(job["resolutions"]["alternatives"]), 1)
        value = self.answer(job)
        value.data.update(apply_findings=["pointer", "other"], introductions=[])
        with self.assertRaisesRegex(ContractError, "conflicting"):
            edits.combine(self.base, [(job, value)], self.work)
        value.data["apply_findings"] = ["pointer"]
        candidate = edits.combine(self.base, [(job, value)], self.work)
        self.assertEqual(candidate["nodes"][1]["clauses"][0]["check"], "residue")
        value.data["decisions"].pop()
        with self.assertRaisesRegex(ContractError, "Incomplete"):
            edits.combine(self.base, [(job, value)], self.work)

    def test_unresolved_proposal_requires_new_author_and_cannot_be_merged_as_complete(self):
        self.base = self.before
        pairs = [(p,self.answer(p)) for p in self.plans]
        for _,result in pairs:
            result.synthetic = False
        def checked(candidate):
            self.check(candidate)
            return candidate
        pending = pairs[0][1]
        pending.outcome = "needs_revision"
        pending.message = "Unresolved dependency on another entry."
        receipt,delta = edits.question_template(self.base,pairs,self.work,checked)
        self.assertFalse(receipt["approval"])
        self.assertEqual(receipt["open_questions"][0]["objection"],pending.message)
        self.assertEqual(receipt["delta_sha256"],digest(delta))
        with self.assertRaises(ContractError):
            edits.combine(self.base,pairs,self.work)
        for key,value in (("retry_self",True),("synthetic",True),("session_id",pairs[1][1].session_id),
                          ("outcome","blocked"),("message","")):
            previous = getattr(pending,key)
            setattr(pending,key,value)
            self.assertIsNone(edits.question_template(self.base,pairs,self.work,checked))
            setattr(pending,key,previous)
        pending.data["decisions"].pop()
        self.assertIsNone(edits.question_template(self.base,pairs,self.work,checked))

    def test_primary_proof_cut_before_a_retained_inference_is_rejected(self):
        content = r"\begin{proof}" + "\nFirst.\nConclusion.\n" + r"\end{proof}"
        (self.work/"paper.tex").write_text(content+"\n")
        def part(a,b):
            return {"file":"paper.tex","start_line":a,"end_line":b,
                    "excerpt":"\n".join(content.splitlines()[a-1:b])}
        before = {"nodes":[dict(id="T",proof_source=part(1,4),
                                proof_steps=[dict(id="last",source=part(3,3))])]}
        proposed = deepcopy(before)
        proposed["nodes"][0]["proof_source"] = part(1,2)
        with self.assertRaisesRegex(ContractError,"paper.tex:1-4 now ends at 2 before the end of last"):
            inventory_delta.check_proof_tail(proposed,before,self.work)
        self.assertEqual(inventory_delta.check_proof_tail(before,before,self.work),before)
        proposed["nodes"][0]["proof_source"] = part(2,3)
        self.assertEqual(inventory_delta.check_proof_tail(proposed,before,self.work),proposed)

    def test_narrower_proof_requires_explicit_coverage_of_earlier_steps(self):
        raw = [r"\begin{proof}[Main theorem]", "First.", "Conclusion.", r"\end{proof}"]
        (self.work/"paper.tex").write_text("\n".join(raw)+"\n")
        def part(a,b):
            return dict(file="paper.tex",start_line=a,end_line=b,excerpt="\n".join(raw[a-1:b]))
        before = {"nodes":[dict(id="T", proof_source=part(1,4), proof_steps=[
            dict(id="introduce",source=part(2,2)),dict(id="use",source=part(3,3))])]}
        proposal = deepcopy(before)
        node = proposal["nodes"][0]
        node["proof_source"] = part(3,3)
        for extra in ([], [dict(role="context",span=part(2,2))],
                      [dict(role="proof",span=part(3,3))]):
            node["sources"] = extra
            with self.assertRaisesRegex(ContractError,"narrowed to 3-3 without covering introduce"):
                inventory_delta.check_proof_tail(proposal,before,self.work)
        node["sources"] = [dict(role="proof",span=part(2,2))]
        self.assertEqual(inventory_delta.check_proof_tail(proposal,before,self.work),proposal)

    def test_first_join_sparse_edit_is_bound_to_actual_uncleared_candidate(self):
        from fixture_support import inventory
        from mathpaperverifier.core.contracts import write_json
        from mathpaperverifier.core.source_transport import schema
        proposed = inventory()
        proposed["nodes"][0]["context_dependencies"] = ["T"]
        key = inventory_delta.assembly_binding(proposed)
        self.assertEqual(key,digest(proposed))
        self.assertIsNone(inventory_delta.assembly_binding({"nodes":[{}]}))
        metadata = {"combined_candidate":proposed,"draft_sha256":key,"approval":False}
        path = self.work / "inventory-assembly-recovery.json"
        write_json(path,metadata)
        basis = inventory_delta.assembly_basis(self.work,key)
        self.assertFalse(basis["approval"])
        self.assertTrue(basis["assembly_draft"])
        transport = inventory_delta.schema(schema(SCHEMAS["inventory"],targets=[]),key)
        pointers = SourcePointers(self.work,("paper.tex",))
        out = {"base_sha256":key,"edits":[{"field":"nodes","row":1,"record":inventory()["nodes"][0]}]}
        corrected = inventory_delta.decode(out,transport,basis,pointers,[])
        self.assertEqual(corrected,inventory())
        self.assertEqual(basis["data"],proposed)
        bad = {**out,"edits":out["edits"]*2}
        with self.assertRaises(ContractError):
            inventory_delta.decode(bad,transport,basis,pointers,[])
        with self.assertRaises(ContractError):
            inventory_delta.assembly_basis(self.work,"old")
        write_json(path,{**metadata,"combined_candidate":corrected})
        with self.assertRaises(ContractError):
            inventory_delta.assembly_basis(self.work,key)

    def test_fallback_retains_only_revalidated_sibling_deltas(self):
        self.base = self.before
        own, peer = self.plans
        good, bad = self.answer(own), self.answer(peer)
        bad.data["introductions"][0]["step"] = "s1"
        pairs = [(own, good), (peer, bad)]
        def checked(subset):
            result = edits.combine(self.base, subset, self.work)
            self.check(result)
            return result
        outcome, delta = edits.salvage(self.base, pairs, self.work, checked)
        self.assertEqual(outcome["unresolved_groups"][0]["findings"], ["context", "context2"])
        self.assertTrue(outcome["proposal_only"])
        basis = {"sha256": digest(self.base), "data": self.base}
        canonical = inventory_delta.decode(delta, inventory_delta.schema(SCHEMAS["inventory"], basis["sha256"]),
                                            basis, SourcePointers(self.work, ()), [])
        self.assertEqual(digest(canonical), outcome["candidate_sha256"])
        self.assertEqual(canonical["nodes"][1], self.base["nodes"][1])
        def denied(subset):
            raise ContractError("Invalid full inventory.")
        self.assertIsNone(edits.salvage(self.base, pairs, self.work, denied))
