"""Mechanical readiness is neither a mathematical judgment nor an author result."""
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from fixture_support import inventory, span
from mathpaperverifier.components.graph_review import OUTCOMES
from mathpaperverifier.components.section_clearance import INPUTS, load_graph_wave, section_clearances, scope_fingerprints
from mathpaperverifier.core.contracts import ContractError, digest, write_json
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.core.policy import census_units, review_requirements


def packet():
    registered = inventory()
    d, t = registered["nodes"]
    late_source = {"file": "paper.tex", "start_line": 6, "end_line": 6, "excerpt": "A different section."}
    late = {**deepcopy(d), "id": "U", "label": "Later claim", "ordinal": 3, "section": "3", "source": late_source,
            "clauses": [{**d["clauses"][0], "id": "U:claim", "source": late_source}]}
    registered["nodes"].append(late)
    registered["sections"].extend(
        [{"id": "2", "ordinal": 2, "level": "section", "title": "Claim", "source": span(3)},
         {"id": "3", "ordinal": 3, "level": "section", "title": "Later claim", "source": late_source}])
    t["section"], t["proof_dependencies"] = "2", ["U"]
    source = deepcopy(registered)
    values = ({}, registered, {"ok": True, "nodes": 3, "cross_references": []}, source)
    inputs = {name: {"attempt": name, "manifest": {"sha256": name}, "result": {
        "data": value, "outcome": "complete", "synthetic": False, "session_id": name if "inventory" in name else None}}
        for name, value in zip(INPUTS, values, strict=True)}
    outcomes = {}
    for name, items in [("independent-first", {"D", "T"}), ("independent-later", {"U"})]:
        all_rows = review_requirements("graph_review", inputs)
        observed = {iid: unit for iid, unit in census_units(source).items() if unit["node"] in items}
        rows = [key for key in sorted(all_rows) if key[0] in items or key[0].removeprefix("census:") in observed
                or key[0] == "task_scope" and name == "independent-first"]
        outcomes[name] = {"outcome": "complete", "session": name, "rows": rows,
                          "candidate": {"verdict": "passed", "findings": [],
                                        "checks": [{"item": item, "aspect": aspect, "decision": "consistent",
                                                    "reason": "Check uses exact frozen source."} for item, aspect in rows],
                                        "matches": [{"observed": iid, "node": unit["node"], "checks": [],
                                                     "reason": "A source correspondence."} for iid, unit in observed.items()]}}
    origin = {"attempt": "wave-one", "artifact_sha256": "wave-digest"}
    return inputs, outcomes, origin


def ready_by_section(inputs, outcomes, origin):
    return {row["section"]: row for row in section_clearances(inputs, outcomes, origin)}


class SectionClearanceTests(unittest.TestCase):
    def test_pure_proof_edges_do_not_gate_statements_but_required_context_does(self):
        inputs, outcomes, origin = packet()
        row = outcomes["independent-later"]
        row["outcome"] = row["candidate"]["verdict"] = "needs_revision"
        later = inputs["inventory"]["result"]["data"]["nodes"][2]
        row["candidate"]["findings"] = [{"id": "source-gap", "node": "U", "source": later["source"]}]
        result = ready_by_section(inputs, outcomes, origin)
        self.assertTrue(result["2"]["ready"])
        self.assertEqual(result["2"]["closure"], ["D", "T"])
        self.assertEqual(result["3"]["blockers"][0]["finding"], "source-gap")
        t = inputs["inventory"]["result"]["data"]["nodes"][1]
        t["required_checks"][0]["allowed_dependencies"].append("U")
        result = ready_by_section(inputs, outcomes, origin)
        self.assertFalse(result["2"]["ready"])
        self.assertEqual(result["2"]["closure"], ["D", "T", "U"])

    def test_wave_provenance_changes_without_restarting_an_unchanged_section(self):
        inputs, outcomes, origin = packet()
        first = ready_by_section(inputs, outcomes, origin)["2"]
        new = {"attempt": "wave-two", "artifact_sha256": "new-digest"}
        outcomes["independent-first"]["session"] = "a-new-independent-session"
        second = ready_by_section(inputs, outcomes, new)["2"]
        self.assertEqual(first["fingerprint"], second["fingerprint"])
        self.assertNotEqual(first["review_sha256"], second["review_sha256"])

    def test_local_fingerprints_ignore_unrelated_proof_and_use_final_census_matches(self):
        inputs, outcomes, origin = packet()
        matches = [match for scope in outcomes.values() for match in scope["candidate"]["matches"]]
        inputs["graph_review"] = {"result": {"data": {"matches": matches}}}
        first = ready_by_section(inputs, outcomes, origin)["2"]
        selected = ["T", "never-registered"]
        self.assertEqual(first["statement_fingerprints"], scope_fingerprints(inputs, selected, statement_only=True))
        self.assertEqual(first["node_fingerprints"], scope_fingerprints(inputs, selected))
        later = inputs["inventory"]["result"]["data"]["nodes"][2]
        later["label"] = "Edited neighboring source node"
        self.assertEqual(first["statement_fingerprints"], scope_fingerprints(inputs, selected, statement_only=True))
        self.assertNotEqual(first["node_fingerprints"], scope_fingerprints(inputs, selected))

    def test_missing_and_nonindependent_receipts_fail_closed(self):
        inputs, outcomes, origin = packet()
        absent = {key: row for key, row in outcomes.items() if key != "independent-later"}
        with self.assertRaisesRegex(ContractError, "complete recorded graph-review wave"):
            section_clearances(inputs, absent, origin)
        outcomes["independent-later"]["session"] = "inventory"
        with self.assertRaisesRegex(ContractError, "nonindependent scope"):
            section_clearances(inputs, outcomes, origin)
        outcomes["independent-later"]["session"] = "independent-later"
        inputs["inventory"]["result"]["synthetic"] = True
        self.assertFalse(any(row["ready"] for row in section_clearances(inputs, outcomes, origin)))

    def test_graph_wave_requires_published_actual_sessions(self):
        inputs, outcomes, _ = packet()
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            result = {"outcome": "complete", "data": {}, "synthetic": False,
                      "session_id": "independent-first", "additional_sessions": ["independent-later"]}
            write_json(root / "component-result.json", result)
            write_json(root / OUTCOMES, outcomes)
            references = {key: {"attempt": record["attempt"], "manifest_sha256": record["manifest"]["sha256"]}
                          for key, record in inputs.items()}
            write_json(root / "controller-context.json", {
                "task": {"id": "graph_review", "role": "graph_review"}, "inputs": references})
            usage = {"completed": True, "synthetic": False, "sessions": ["independent-first", "independent-later"]}
            write_json(root / "usage-observation.json", usage)
            def receipt():
                files = tree_manifest(root)
                return {"attempt": "wave", "artifact": str(root), "manifest": {"files": files, "sha256": digest(files)},
                        "result": result}
            self.assertEqual(set(load_graph_wave(receipt(), inputs)[0]), outcomes.keys())
            write_json(root / "usage-observation.json", {**usage, "sessions": ["independent-first"]})
            with self.assertRaisesRegex(ContractError, "actual observed independent sessions"):
                load_graph_wave(receipt(), inputs)

    def test_pure_proof_locator_cannot_clear_a_coarse_inventory_objection(self):
        inputs, outcomes, origin = packet()
        review = outcomes["independent-first"]
        review["outcome"] = review["candidate"]["verdict"] = "needs_revision"
        review["candidate"]["findings"] = [{"id": "pages", "node": "T", "source": span(4),
            "kind": "inventory", "scope": "source", "pdf_locator_parts": ["proof"],
            "pdf_locator_ranges": [{"part": "proof", "file": "paper.pdf", "start_page": 1, "end_page": 2}]}]
        self.assertTrue(ready_by_section(inputs, outcomes, origin)["2"]["ready"])
        check = next(row for row in review["candidate"]["checks"] if (row["item"], row["aspect"]) == ("T", "inventory"))
        check["decision"] = "gap"
        row = ready_by_section(inputs, outcomes, origin)["2"]
        self.assertEqual(row["blockers"], [{"kind": "open_review", "key": ["T", "inventory"], "decision": "gap"}])
