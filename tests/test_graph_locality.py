from copy import deepcopy
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fixture_support import PAPER, inventory, span
import test_step2_evidence
from mathpaperverifier.components.graph_brief import changed_fields, prerequisite_changes
from mathpaperverifier.components.graph_locality import balanced_scopes, comparison_hints, review_load, source_review_scopes
from mathpaperverifier.components import graph_delta, review_transport
from mathpaperverifier.components.graph_review import reading_packet, retained_checks
from mathpaperverifier.core.contracts import ContractError, digest, write_json
from mathpaperverifier.core.source import tex_references


class LocalGraphRepairTest(unittest.TestCase):
    def test_scheduling_remote_proof_never_changes_a_manuscript_location(self):
        from mathpaperverifier.components.graph_locality import proof_locations
        def location(i):
            return dict(span(1),start_line=i,end_line=i)
        remote={"id":"main", "source":location(1), "proof_source":dict(location(12), end_line=40),
                "proof_steps":[{"source":location(i)} for i in (13,15,32,9)]}
        original=deepcopy(remote)
        self.assertEqual(proof_locations([remote]), {"main":("paper.tex",15)})
        self.assertEqual(remote,original)
        remote["proof_steps"].append({"source":location(7)})
        remote["proof_steps"].append({"source":location(6)})
        self.assertEqual(proof_locations([remote]), {})

    def test_reference_receipt_tracks_only_consumed_proof_check_permissions(self):
        from mathpaperverifier.components.graph_evidence import ReviewEvidence
        self.refs[0]["resolution"]["local_step"]="s1"
        self.node["required_checks"]=[{"id":"goal","step":"s1","allowed_dependencies":[]}]
        def seal():
            return ReviewEvidence(self.before).binding(self.key)
        a=seal()
        self.assertIsNotNone(a)
        self.node["required_checks"].append({"id":"other","step":None,"allowed_dependencies":["D"]})
        self.assertEqual(seal(),a)
        unaffected=ReviewEvidence(self.before).binding(self.sibling)
        self.node["required_checks"][0]["allowed_dependencies"]=["D"]
        self.assertNotEqual(seal(),a)
        self.assertEqual(ReviewEvidence(self.before).binding(self.sibling),unaffected)

    def test_global_coverage_has_capacity_for_a_whole_inventory_pass(self):
        inv = {"nodes":[{"id":str(i)} for i in range(60)]}
        scope = ("task_scope","coverage")
        clusters = {0:{scope}, **{i:{("census:"+str(i),"coverage")} for i in range(1,91)}}
        parts = balanced_scopes(clusters,inv,3)
        self.assertIn(scope, parts[0])
        self.assertLess(len(parts[0]),len(parts[1]))
        self.assertLessEqual(max(review_load(g,inv) for g in parts),41)
        self.assertEqual(sum(map(len,parts)),91)
        self.assertEqual(set().union(*parts),set().union(*clusters.values()))
        self.assertGreater(review_load({scope},inv),review_load({scope},{"nodes":[]}))

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        view = Path(directory.name) / "view"
        view.mkdir()
        (view / "paper.tex").write_text(PAPER + "\nAs in \\ref{def:source}.\nAgain \\ref{def:source}.\n")
        self.first, self.other = tex_references(view)
        self.helper = test_step2_evidence.StepTwoEvidenceTest()
        self.before = self.helper.inputs(inventory())
        self.before["intake"].update(artifact=directory.name, result={"data": {"view": "view"}})
        self.refs = self.before["inventory_checks"]["result"]["data"]["cross_references"]
        self.refs.extend({"node": "T", "candidate": occurrence,
                          "resolution": {"resolved_node": "D", "use": None, "role": "statement"}}
                         for occurrence in (self.first, self.other))
        self.key = ("T/" + self.first["id"], "dependency_role")
        self.sibling = ("T/" + self.other["id"], "dependency_role")
        self.node = self.before["inventory"]["result"]["data"]["nodes"][1]

    def test_inference_hint_preserves_operational_uses_without_selecting_a_verdict(self):
        step=self.node["proof_steps"][0]
        self.node["required_checks"]=[]
        inv={"nodes":[self.node], "citation_uses":[
            {"id":"b", "node":"T", "step":step["id"], "role":"background"},
            {"id":"p", "node":"T", "step":step["id"], "role":"proof"}]}
        before=deepcopy(inv)
        def hints():
            return [h for h in comparison_hints(inv,{"cross_references":[]},{"T"},[])
                    if h["compare"]=="steps_without_explicit_local_check"]
        self.assertEqual(hints()[0]["inspect"][0]["operative_uses"],["p"])
        self.assertEqual(inv,before)
        self.node["required_checks"].append({"id":"local","step":step["id"],"kind":"proof_step",
                                              "allowed_dependencies":[]})
        self.assertNotIn(step["id"],[e["step"] for h in hints() for e in h["inspect"]])

    def test_unverified_page_range_or_mixed_issue_reopens_step(self):
        review = self.helper.observed_review(self.before)
        page = {"file": "paper.pdf", "part": "proof", "start_page": 1, "end_page": 1}
        issue = {"node": "T", "kind": "inventory", "scope": "source", "source": span(4),
                 "pdf_locator_parts": ["proof"], "pdf_locator_ranges": [page]}
        review["source-1"]["candidate"].update(verdict="needs_revision", findings=[issue])
        for field in (None, "step", "component"):
            if field:
                issue[field] = "s1"
            kept = self.helper.retained(self.before, deepcopy(self.before), review)
            self.assertNotIn(("census:T/step:s1", "coverage"), kept)
            self.assertNotIn(("T", "inventory"), kept)

    def test_separate_new_obligation_does_not_reopen_unchanged_node_correspondence(self):
        after = deepcopy(self.before)
        review = self.helper.observed_review(self.before)
        edit = {"id": "extra", "step": None, "claim": "Additional conclusion", "kind": "statement_clause",
                "allowed_dependencies": []}
        after["inventory"]["result"]["data"]["nodes"][1]["required_checks"].append({**edit, "source": span(3)})
        issue = {"node": "T", "kind": "inventory", "scope": "source", "source": span(3),
                 "registry_edits": [{"operation": "register_check", **edit}]}
        review["source-1"]["candidate"].update(verdict="needs_revision", findings=[issue])
        kept = self.helper.retained(self.before, after, review)
        self.assertIn(("census:T", "coverage"), kept)
        self.assertNotIn(("T", "inventory"), kept)
        issue["component"] = "T:claim"
        self.assertNotIn(("census:T", "coverage"), self.helper.retained(self.before, after, review))

    def revised(self, finding, negative):
        self.review = self.helper.observed_review(self.before)
        scope = self.review["source-1"]
        scope["outcome"] = "needs_revision"
        scope["candidate"].update(verdict="needs_revision", findings=[dict(finding, kind="inventory", node="T")])
        for row in scope["candidate"]["checks"]:
            if (row["item"], row["aspect"]) == negative:
                row["decision"] = "gap"
        return deepcopy(self.before)

    def retained(self, after):
        return self.helper.retained(self.before, after, self.review)

    def test_editor_lineage_excludes_old_session_even_when_local_data_did_not_change(self):
        from mathpaperverifier.core.review_reuse import sessions
        from mathpaperverifier.core.contracts import Result
        review = self.helper.observed_review(self.before)
        after = deepcopy(self.before)
        kept = self.helper.retained(self.before, after, review)
        self.assertIn(self.sibling, kept)
        editor = kept[self.sibling]["reviewer"]["session"]
        after["inventory"]["result"]["prior_producers"] = [editor]
        self.assertIn(editor, sessions(after["inventory"]["result"]))
        self.assertNotIn(self.sibling, self.helper.retained(self.before, after, review))
        for invalid in ([""], ["x", "x"], [None], "x"):
            with self.assertRaises(ContractError):
                Result({}, prior_producers=invalid).validate()

    def test_read_only_balanced_passages_keep_occurrences_and_each_separate_judgment(self):
        groups = {i:{(str(i),"inventory"),(str(i),"dependencies"),("ref:"+str(i),"dependency_role"),
                     ("census-ref:"+str(i),"dependency_role")} for i in range(60)}
        whole = set().union(*groups.values())
        for revision in (False, True):
            inv = {"nodes":[]}
            regular = source_review_scopes(groups,inv,4,revision=revision)
            subjects = source_review_scopes(groups,inv,4,revision=revision,reader_only=lambda r:len(r)>=40)
            self.assertEqual(len(subjects),len(regular))
            self.assertEqual(set().union(*subjects),whole)
            self.assertEqual(sum(map(len,subjects)),len(whole))
            self.assertTrue(all(any(rows <= part for part in subjects) for rows in groups.values()))
            self.assertEqual(source_review_scopes(groups,inv,4,revision=revision,
                                                reader_only=lambda rows:False),regular)

    def test_partition_preserves_references_and_reduces_small_returns(self):
        groups = {i: {(str(i), "inventory"), (str(i), "dependencies"),
                      ("ref:" + str(i), "dependency_role"), ("census-ref:" + str(i), "dependency_role")}
                  for i in range(40)}
        whole = set().union(*groups.values())
        for width in (1, 2, 3, 5, 8):
            for revision in (False, True):
                assignments = source_review_scopes(groups, {"nodes": []}, width, revision=revision)
                self.assertEqual(set().union(*assignments), whole)
                self.assertEqual(sum(map(len, assignments)), len(whole))
                self.assertLessEqual(len(assignments), width)
                if revision:
                    self.assertLessEqual(len(assignments), 3)
                if width >= 3:
                    for group in assignments:
                        self.assertEqual(len({k[1] == "dependency_role" for k in group}), 1)
                for i in groups:
                    for roles in (True, False):
                        cluster = {k for k in groups[i] if (k[1] == "dependency_role") == roles}
                        self.assertTrue(any(cluster <= g for g in assignments))

    def objections(self):
        after = self.revised({"id": "source-objection", "claim": "Question the premise.",
                              "scope": "source", "source": self.first["source"]}, self.key)
        analysis = {}
        kept = retained_checks(self.before, after, self.review,
                               {"attempt": "synthetic", "artifact_sha256": digest(self.review)}, analysis=analysis)
        self.assertNotIn(self.sibling, kept)
        self.assertNotIn(self.key, kept)
        self.assertNotIn(self.key, analysis["candidates"])
        self.assertIn(self.sibling, analysis["candidates"])
        index = review_transport.checklist({self.sibling})
        issues = self.review["source-1"]["candidate"]["findings"]
        self.assertIsNone(graph_delta.packet(analysis, index, {}))
        self.assertIsNone(graph_delta.packet(analysis, index, {}, findings=[dict(issues[0], claim="Other")]))
        self.assertIsNone(graph_delta.packet(analysis, index, {}, findings=[*issues, dict(issues[0], id="dup")]))
        renamed = graph_delta.packet(analysis, index, {}, findings=[dict(issues[0], id="canonical")])
        self.assertEqual(renamed["groups"][0]["objections"][0]["id"], "canonical")
        packet = graph_delta.packet(analysis, index, {}, findings=issues)
        self.assertEqual(packet["groups"][0]["objections"][0]["finding_sha256"], digest(issues[0]))
        return after, index, issues, packet

    def test_unchanged_reference_still_needs_explicit_objection_decision(self):
        _, index, issues, packet = self.objections()
        group = packet["groups"][0]
        row = group["items"][0]
        self.assertEqual(row["previous_binding"], row["current_binding"])
        answer = {"context_sha256": packet["sha256"], "checks": [], "matches": [], "context_reviews": []}
        with self.assertRaises(ContractError):
            graph_delta.expand(answer, packet, index)
        decision = {"id": row["id"], "decision": row["previous"]["decision"]}
        answer["context_reviews"].append({"group": group["group"], "reason": "This separate reference fixes the type.",
                                          "rows": [decision]})
        result, _ = graph_delta.expand(answer, packet, index)
        reason = result["checks"][0]["reason"]
        self.assertIn(issues[0]["id"], reason)
        self.assertIn("separate reference", reason)
        self.assertIn(row["previous"]["reason"], reason)
        answer["context_reviews"][0]["rows"].append(decision)
        with self.assertRaises(ContractError):
            graph_delta.expand(answer, packet, index)

    def test_foreign_or_amended_objection_cannot_be_confirmed(self):
        after, _, issues, packet = self.objections()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "prior-graph-findings.json"
            write_json(path, issues)
            graph_delta.validate_objections(root, packet)
            write_json(path, [dict(issues[0], claim="New objection")])
            with self.assertRaises(ContractError):
                graph_delta.validate_objections(root, packet)
            with self.assertRaises(ContractError):
                graph_delta.validate_objections(root, dict(packet, prior_findings_sha256=digest([dict(issues[0], claim="New objection")])))
        for mode in ("changed", "forced", "no_provenance"):
            revised = deepcopy(after)
            if mode == "changed":
                revised["inventory_checks"]["result"]["data"]["cross_references"][1]["resolution"]["role"] = "background"
            analysis = {}
            retained_checks(self.before, revised, self.review,
                            {} if mode == "no_provenance" else {"attempt": "synthetic", "artifact_sha256": digest(self.review)},
                            reconciliation={self.sibling} if mode == "forced" else (), analysis=analysis)
            self.assertNotIn(self.sibling, analysis["candidates"])

    def test_occurrence_repairs_require_actual_role_change_exact_objection_and_same_edition(self):
        after = self.revised({"scope": "source", "source": self.first["source"]}, self.key)
        self.assertNotIn(self.sibling, self.retained(after))
        after["inventory_checks"]["result"]["data"]["cross_references"][0]["resolution"]["role"] = "background"
        keep = self.retained(after)
        self.assertIn(self.sibling, keep)
        self.assertNotIn(self.key, keep)
        self.assertNotIn(("T", "dependencies"), keep)
        self.assertNotIn(("T", "inventory"), keep)
        self.assertEqual(keep[self.sibling]["reviewer"]["session"], "independent-1")
        after["intake"]["manifest"]["sha256"] = "changed"
        self.assertNotIn(self.sibling, self.retained(after))

    def test_local_step_return_preserves_only_an_independent_sibling(self):
        step = self.node["proof_steps"][0]
        finding = {"scope":"proof_step","step":step["id"],"source":step["source"]}
        after = self.revised(finding,("T","dependencies"))
        revised = after["inventory"]["result"]["data"]["nodes"][1]
        revised["proof_steps"][0]["claim"] = "Amended step, same original source."
        kept = self.retained(after)
        self.assertIn(self.sibling,kept)
        self.assertNotIn(("T","dependencies"),kept)
        self.assertNotIn(("T","inventory"),kept)
        revised["label"] = "Another change"
        self.assertNotIn(self.sibling,self.retained(after))

    def test_unlocated_or_positive_occurrence_does_not_narrow_objection(self):
        for source, rejected in [(self.other["source"], self.key), (self.first["source"], ("T", "inventory"))]:
            after = self.revised({"scope": "source", "source": source}, rejected)
            after["inventory_checks"]["result"]["data"]["cross_references"][0]["resolution"]["role"] = "background"
            self.assertNotIn(self.sibling, self.retained(after))

    def test_existing_certificate_reopens_clause_and_rejects_unrelated_rewrite(self):
        self.node["required_checks"].append({"id": "goal", "kind": "statement_clause", "source": span(3),
                                             "allowed_dependencies": [], "step": None, "claim": "Every number."})
        hints = reading_packet(self.before, {("T", "inventory")})["comparison_hints"]
        self.assertEqual(hints[0]["candidate_checks"], ["goal"])
        after = self.revised({"scope": "component", "source": span(3), "component": "T:claim",
                              "certificate": "goal"}, ("T", "inventory"))
        node = after["inventory"]["result"]["data"]["nodes"][1]
        node["clauses"][0]["check"] = "goal"
        keep = self.retained(after)
        self.assertIn(self.sibling, keep)
        self.assertNotIn(("T", "inventory"), keep)
        self.assertNotIn(("census:T/clause:T:claim", "coverage"), keep)
        node["required_checks"][-1]["claim"] = "A different goal."
        self.assertNotIn(self.sibling, self.retained(after))

    def test_added_proof_edge_needs_matching_obligation_and_complete_edit(self):
        self.node["proof_dependencies"] = []
        self.node["required_checks"].append({"id": "goal", "kind": "statement_clause", "source": span(3),
                                             "allowed_dependencies": [], "step": None, "claim": "Every number."})
        edits = [{"operation": "add_dependency", "role": "proof", "target": "D"},
                 {"operation": "extend_check_dependencies", "id": "goal", "add": ["D"], "previous_dependencies": []}]
        after = self.revised({"scope": "source", "source": span(3), "certificate": "goal",
                              "registry_edits": edits}, ("T", "dependencies"))
        node = after["inventory"]["result"]["data"]["nodes"][1]
        node["proof_dependencies"] = ["D"]
        node["required_checks"][-1]["allowed_dependencies"] = ["D"]
        # D is also the reference target; a changed proof edge must reopen that occurrence.
        self.assertNotIn(self.key, self.retained(after))
        self.assertNotIn(("T", "dependencies"), self.retained(after))
        node["required_checks"][-1]["allowed_dependencies"] = []
        self.assertNotIn(self.sibling, self.retained(after))

    def test_comparison_hints_do_not_conflate_same_target_or_select_a_winner(self):
        self.refs[1]["resolution"]["role"] = "proof"
        self.assertEqual(reading_packet(self.before, {self.key})["comparison_hints"], [])
        self.refs.append({**self.refs[1], "node": "D", "candidate": self.first})
        packet = reading_packet(self.before, {self.key})
        hint, = packet["comparison_hints"]
        self.assertEqual({r["role"] for r in hint["readings"]}, {"statement", "proof"})
        self.assertEqual([r["node"] for r in packet["cross_references"]], ["T"])
        self.assertEqual(comparison_hints(inventory(), {"cross_references": self.refs}, set(), [self.refs[1]]), [])

    def test_prerequisite_paths_report_exact_edge_deltas_without_old_decisions(self):
        after = deepcopy(self.before)
        definition = after["inventory"]["result"]["data"]["nodes"][0]
        definition["context_dependencies"].append("T")
        delta = changed_fields(self.before, after)
        self.assertEqual(delta["D"]["context_dependencies"], {"added": ["T"], "removed": []})
        self.assertEqual(prerequisite_changes(after, {"T"}, delta),
                         {"paths_from": {"T": [["D"]]}, "changes": delta})
        self.assertEqual(prerequisite_changes(after, {"T"}, {"D": {"proof_steps": "changed"}}), {})

    def test_partition_keeps_atomic_spans_and_minimizes_maximum_load(self):
        inv = inventory()
        batches = [{("T", "inventory"), ("T", "dependencies")}] + [
            {(str(i), str(j)) for j in range(size)} for i, size in enumerate([1, 2, 5, 4, 2, 1, 5])]
        for width in range(1, len(batches)+1):
            scopes = balanced_scopes(dict(enumerate(batches)), inv, width)
            self.assertEqual(len(scopes), width)
            self.assertEqual(set().union(*scopes), set().union(*batches))
            self.assertTrue(all(any(batch <= scope for scope in scopes) for batch in batches))
            def peak(cuts):
                bounds = (0, *cuts, len(batches))
                return max(review_load(set().union(*batches[a:b]), inv) for a, b in zip(bounds, bounds[1:]))
            best = min(peak(cuts) for cuts in combinations(range(1, len(batches)), width-1))
            self.assertEqual(max(review_load(scope, inv) for scope in scopes), best)
