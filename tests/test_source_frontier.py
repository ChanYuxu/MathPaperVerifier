"""Software fixtures only. No process here authenticates or approves mathematics."""
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fixture_support import PAPER, span
from test_section_clearance import packet
from mathpaperverifier.components.graph_brief import changed_fields, write_review_brief
from mathpaperverifier.components.graph_evidence import ReviewEvidence
from mathpaperverifier.components.graph_review import compact_reading_packet, reading_packet
from mathpaperverifier.components.review_transport import checklist
from mathpaperverifier.components.section_clearance import section_clearances
from mathpaperverifier.components.section_statements import continuing_groups
from mathpaperverifier.components.source_dimensions import dimension_changes
from mathpaperverifier.components.source_frontier import (
    GraphStream, SourceProjection, check_shard_receipt, latest_author_brief,
)
from mathpaperverifier.core.contracts import Context, ContractError, Result, Task, load_json, write_json

FIRST, LATER = "independent-first", "independent-later"
MODULE = "mathpaperverifier.components.source_frontier."


def objection(scopes, owner="U", source=None):
    late = scopes[LATER]
    late["outcome"] = late["candidate"]["verdict"] = "needs_revision"
    late["candidate"]["findings"] = [{"id": "fixture-gap", "node": owner, "source": source}]


class FrontierTests(unittest.TestCase):
    def test_partial_receipt_may_suggest_but_not_formally_admit_a_scope(self):
        inputs, scopes, origin = packet()
        first = {FIRST: scopes[FIRST]}
        brief = SourceProjection(inputs).evaluate(first, origin)
        self.assertTrue(brief["advisory_only"])
        self.assertEqual(brief["local_candidates"], ["D", "T"])
        self.assertLess(brief["checked_rows"], brief["expected_rows"])
        with self.assertRaisesRegex(ContractError, "complete recorded"):
            section_clearances(inputs, first, origin, rolling=True)
        with self.assertRaisesRegex(ContractError, "disjoint"):
            SourceProjection(inputs).evaluate({**first, "duplicate": {**scopes[FIRST], "session": "other"}}, origin)
        with self.assertRaisesRegex(ContractError, "nonindependent"):
            SourceProjection(inputs).evaluate({FIRST: {**scopes[FIRST], "session": "inventory"}}, origin)

    def test_goal_prerequisites_and_whole_section_gate_are_distinct(self):
        inputs, scopes, origin = packet()
        registry = inputs["inventory"]["result"]["data"]
        d, t, u = registry["nodes"]
        u["section"] = t["section"]
        objection(scopes, source=u["source"])
        old = {item["section"]: item for item in section_clearances(inputs, scopes, origin)}
        self.assertFalse(old[t["section"]]["ready"])
        rolling = {item["section"]: item for item in section_clearances(inputs, scopes, origin, rolling=True)}
        self.assertEqual(rolling[t["section"]]["targets"], ["T"])
        self.assertEqual(rolling[t["section"]]["closure"], ["D", "T"])
        t["required_checks"][0]["allowed_dependencies"].append("U")
        brief = SourceProjection(inputs).evaluate(scopes, origin)
        self.assertEqual(brief["core_candidates"], ["D", "T"])
        self.assertEqual(brief["local_candidates"], ["D"])
        self.assertEqual([row["targets"] for row in section_clearances(inputs, scopes, origin, rolling=True)], [["D"]])
        registry["materials"].append({"id": "absent", "status": "missing", "nodes": ["D"],
                                      "dimensions": ["statement"], "reason": "Source not available."})
        self.assertFalse(SourceProjection(inputs).evaluate(scopes, origin)["core_candidates"])
        self.assertEqual(section_clearances(inputs, scopes, origin, rolling=True), [])

    def test_precise_overlapping_objection_with_distinct_named_owner(self):
        inputs, scopes, origin = packet()
        objection(scopes, source=span(3))
        self.assertEqual(SourceProjection(inputs).evaluate(scopes, origin)["local_candidates"], ["D"])
        self.assertEqual([row["targets"] for row in section_clearances(inputs, scopes, origin, rolling=True)], [["D"]])
        scopes[LATER]["candidate"]["findings"][0]["source"] = span(2)
        self.assertEqual(section_clearances(inputs, scopes, origin, rolling=True), [])

    def test_unlocated_whole_scope_and_synthetic_sources_cannot_admit(self):
        inputs, scopes, origin = packet()
        first = scopes[FIRST]["candidate"]["checks"]
        next(row for row in first if row["item"] == "task_scope")["decision"] = "gap"
        self.assertFalse(SourceProjection(inputs).evaluate(scopes, origin)["core_candidates"])
        next(row for row in first if row["item"] == "task_scope")["decision"] = "consistent"
        inputs["inventory"]["result"]["synthetic"] = True
        self.assertFalse(SourceProjection(inputs).evaluate(scopes, origin)["core_candidates"])
        self.assertEqual(section_clearances(inputs, scopes, origin, rolling=True), [])

    def test_published_snapshot_withdrawal_and_observation_binding(self):
        inputs, scopes, _ = packet()
        with TemporaryDirectory() as temp, patch(MODULE + "check_shard_receipt", return_value={}), \
                patch(MODULE + "candidate_edits", return_value={}), patch(MODULE + "Store") as mock_store:
            root = Path(temp)
            (root / "state.sqlite3").touch()
            events = []
            ctx = Context(root, root / "work", "fixture-graph", {}, inputs, lambda: False,
                          lambda kind, value: events.append({"kind": kind, "payload": {**value, "attempt": "fixture-graph"}}))
            assigned = {name: set(map(tuple, row["rows"])) for name, row in scopes.items()}
            stream = GraphStream(ctx, assigned, {})
            stream.submit(FIRST, root, Result(scopes[FIRST]["candidate"], session_id=FIRST))
            self.assertEqual([event["kind"] for event in events], ["graph_review_shard_ready", "graph_source_frontier"])
            self.assertTrue((ctx.work / "checks/graph-shards" / (FIRST + ".json")).exists())
            path = root / "source-frontier/latest.json"
            self.assertEqual(load_json(path)["local_candidates"], ["D", "T"])
            mock_store.return_value.events.return_value = events
            jobs = [{"id": name, "state": "done", "artifact_manifest": rec["manifest"]} for name, rec in inputs.items()]
            jobs.append({"id": "graph_review", "attempt": ctx.attempt, "state": "running"})
            mock_store.return_value.jobs.return_value = jobs
            self.assertIsNone(latest_author_brief(root, "different-edition"))
            self.assertEqual(latest_author_brief(root, "intake")["core_candidates"], ["D", "T"])
            objection(scopes, source=span(3))
            stream.submit(LATER, root, Result(scopes[LATER]["candidate"], outcome="needs_revision", session_id=LATER))
            self.assertEqual(events[-1]["payload"]["withdrawn_local_candidates"], ["T"])
            self.assertEqual(latest_author_brief(root, "intake")["core_candidates"], ["D"])
            jobs[-1]["attempt"] = "superseded"
            self.assertIsNone(latest_author_brief(root, "intake"))
            jobs[-1]["attempt"] = ctx.attempt
            write_json(path, {**load_json(path), "core_candidates": ["U"]})
            self.assertIsNone(latest_author_brief(root, "intake"))
            stream.submit(FIRST, root, Result(scopes[FIRST]["candidate"], session_id=FIRST))
            self.assertTrue(load_json(path)["unavailable"])
            self.assertIsNone(latest_author_brief(root, "intake"))

    def test_missing_execution_or_simulated_observation_has_no_advisory_identity(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            usage = {"session_id": FIRST, "sessions": [FIRST], "synthetic": True, "completed": True}
            write_json(root / "usage-observation.json", usage)
            write_json(root / "execution/receipt.json", {"exit_code": 0, "ended": 5})
            with self.assertRaisesRegex(ContractError, "single completed"):
                check_shard_receipt(root, FIRST)
            write_json(root / "usage-observation.json", {**usage, "synthetic": False})
            write_json(root / "execution/receipt.json", {"exit_code": 0, "ended": 5, "interrupted": True})
            with self.assertRaisesRegex(ContractError, "finish normally"):
                check_shard_receipt(root, FIRST)

    def test_stable_group_survives_growth_and_only_confirmed_survivors_are_reused(self):
        prefix = "early-statement/example/"
        plan = {"statement_fingerprints": {"T": "t"}, "review_rows": [{"key": ["T", "inventory"], "decision": "valid"}]}
        active = {prefix+"plan": {"spec": {"options": {"clearance": plan}}},
                  prefix+"author": {"state": "pending"}, prefix+"check": {"state": "pending"}}
        unseen = {**plan, "ready": True, "statement_fingerprints": {"T": "t", "U": "u"}}
        self.assertEqual(continuing_groups(active, [unseen], final=False), ({"T"}, [prefix]))
        self.assertEqual(continuing_groups(active, [unseen], final=True), (set(), []))
        plan["statement_fingerprints"]["U"] = "stale"
        self.assertEqual(continuing_groups(active, [unseen], final=False), (set(), []))
        active[prefix+"check"]["state"] = "done"
        self.assertEqual(continuing_groups(active, [unseen], final=True), ({"T"}, [prefix]))
        self.assertEqual(continuing_groups(active, [], final=True), (set(), []))

    def test_unchanged_early_clearance_is_exactly_recomputable_as_siblings_join(self):
        inputs, scopes, origin = packet()
        inputs["inventory"]["result"]["data"]["nodes"][2]["section"] = "2"
        before = deepcopy(scopes)
        objection(before)
        early = section_clearances(inputs, before, origin, rolling=True, targets=["T"])
        later = section_clearances(inputs, scopes, origin, rolling=True, targets=["T"])
        self.assertEqual(early, later)
        self.assertEqual(early[0]["targets"], ["T"])
        self.assertEqual(section_clearances(inputs, scopes, origin, rolling=True, sections=["2"])[0]["targets"], ["T", "U"])

    def test_typed_fingerprints_separate_proof_goal_display_and_parent_statement(self):
        inputs, _, _ = packet()
        base = SourceProjection(inputs).dimensions
        def change(edit):
            after = deepcopy(inputs)
            edit(*after["inventory"]["result"]["data"]["nodes"])
            return dimension_changes(base, SourceProjection(after).dimensions)
        self.assertEqual(change(lambda d,t,u: t.update(ordinal=4, pdf_location={"page": 5})), {"T": {"display": True}})
        self.assertEqual(change(lambda d,t,u: t["required_checks"][0].update(claim="A changed obligation.")),
                         {"T": {"goals": ["local:reflexivity"]}})
        self.assertEqual(change(lambda d,t,u: t["proof_steps"][0].update(claim="A changed inference.")),
                         {"T": {"goals": ["local:reflexivity"], "proof": True}})
        affected = change(lambda d,t,u: d["clauses"][0].update(claim="A different definition."))
        self.assertEqual(set(affected), {"D", "T"})
        self.assertTrue(affected["D"]["statement"] and affected["T"]["statement"])

    def test_cited_statement_and_use_context_invalidate_only_its_consequences(self):
        inputs, _, _ = packet()
        reg = inputs["inventory"]["result"]["data"]
        reg["citation_uses"] = [{"id": "u", "role": "proof", "step": "s1", "node": "T", "source": span(4),
                                 "external": "L", "premises": ["p"], "context": [], "result": "consequence"}]
        reg["external_results"] = [{"id": "L", "statement": "Old lemma."}]
        before = SourceProjection(inputs).dimensions
        reg["external_results"][0]["statement"] = "Updated lemma."
        changes = dimension_changes(before, SourceProjection(inputs).dimensions)
        self.assertEqual(changes, {"T": {"proof": True, "citations": ["u"],
                                        "goals": ["use:u:conclusion", "use:u:premise:p"]}})
        reg["citation_uses"][0]["direction"] = "reverse"
        self.assertIn("u", dimension_changes(before, SourceProjection(inputs).dimensions)["T"]["citations"])

    def test_direct_packet_preserves_controller_ids_text_and_field_deltas(self):
        inputs, scopes, _ = packet()
        revised = deepcopy(inputs)
        revised["inventory"]["result"]["data"]["nodes"][1]["proof_steps"][0]["claim"] = "New reading"
        delta = changed_fields(inputs, revised)
        self.assertEqual(delta["T"]["proof_steps"]["edited"], ["s1"])
        rows = set(scopes[FIRST]["rows"])
        index = checklist(rows)
        selected, passages = compact_reading_packet(reading_packet(revised, rows))
        with TemporaryDirectory() as temp:
            work = Path(temp)
            task = Task("graph_review", "fixture", 2, options={"assigned_graph_rows": sorted(rows), "graph_changes": delta})
            ctx = Context(work, work, "fixture", {}, revised, lambda: False, lambda *_: None)
            brief = work / write_review_brief(task, ctx, selected, passages)
            lines = [json.loads(line) for line in brief.read_text().splitlines()]
            self.assertEqual(lines[0]["checklist_sha256"], index["sha256"])
            self.assertEqual(lines[1:1+len(rows)], [[row["id"], row["item"], row["aspect"]] for row in index["rows"]])
            self.assertIn({"graph_changes": delta}, lines)
            self.assertIn(span(4)["excerpt"], brief.read_text().replace("\\\\", "\\"))
            self.assertNotIn('"verdict"', brief.read_text())

    def test_cached_positions_do_not_confuse_repeated_equal_text(self):
        inputs, _, _ = packet()
        with TemporaryDirectory() as temp:
            view = Path(temp) / "view"
            view.mkdir()
            (view / "paper.tex").write_text(PAPER + "A A\n")
            inputs["intake"].update(artifact=temp)
            inputs["intake"]["result"]["data"]["view"] = "view"
            review = ReviewEvidence(inputs)
            first = {"file": "paper.tex", "start_line": 5, "end_line": 5, "excerpt": "A", "offsets": {"start": 0, "end": 1}}
            second = {**first, "offsets": {"start": 2, "end": 3}}
            self.assertFalse(review.intersects(first, second))
            self.assertTrue(review.intersects(second, second))
            with self.assertRaisesRegex(ContractError, "do not match"):
                review.exact_passage({**first, "offsets": {"start": 1, "end": 2}})
