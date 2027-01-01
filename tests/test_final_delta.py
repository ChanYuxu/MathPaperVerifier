"""The final checklist remains exact when scheduled by independent node groups."""
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mathpaperverifier.components.final_delta import assignments, correspondence_keys, history_rechecks
from mathpaperverifier.components.scheduled_review import (PACKET, blank_review, execute_part, review_shards,
                                                          validate_part)
from mathpaperverifier.core.contracts import Context, ContractError, Result, Task, load_json, write_json
from mathpaperverifier.core.files import freeze_tree
from mathpaperverifier.core.store import Store


CONFIG = {"workers": 12, "review_parallelism": 8, "process_workers": 12}
TASK = Task("final_review/correspondence", "codex.exec", 5, (), role="final_review",
            options={"final_part": "correspondence", "split_correspondence": True})


def inputs_for(root):
    nodes = [{"id": key, "proof_steps": [], "proof_dependencies": deps}
             for key, deps in (("A", []), ("B", ["A"]), ("C", ["B"]), ("D", []))]
    check = {"review_inputs": {"schema": "compiled-review-inputs/1", "build_config": "cfg",
             "nodes": {row["id"]: {"status": "proved", "proof": "p", "context": "c", "interface": "i",
                                    "repairs": {}, "exact_fallback": "whole"} for row in nodes}}}
    values = {"intake": {"files": ["paper"], "view": "source"},
              "inventory": {"nodes": nodes, "citation_uses": []}, "citation_checks": check,
              "proof_review": {"proof_assessments": [], "findings": []}, "citations": {"project": "project"}}
    return {key: {"artifact": str(root), "manifest": {"sha256": "synthetic-" + key},
                  "result": {"data": value}} for key, value in values.items()}


class FinalDeltaTests(unittest.TestCase):
    def test_registered_owner_overrides_shorter_node_prefix(self):
        inputs = inputs_for(Path())
        inv = inputs["inventory"]["result"]["data"]
        inv["nodes"][-1].update(id="A/a",proof_steps=[{"id":"s/1"}])
        compiled = inputs["citation_checks"]["result"]["data"]["review_inputs"]["nodes"]
        compiled["A/a"] = compiled.pop("D")
        row = dict(item="A/a/s/1",aspect="original_step",decision="valid",reason="before")
        inputs["proof_review"]["result"]["data"]["checks"] = [row]
        def keys():
            return correspondence_keys(inputs,dict.fromkeys(compiled,"bound"))
        first = keys()
        row["reason"] = "after"
        second = keys()
        self.assertEqual({k for k in first if first[k]!=second[k]}, {"A/a"})

    def test_changed_locator_follows_all_occurrences_and_consumers(self):
        inputs = inputs_for(Path())
        inv = inputs["inventory"]["result"]["data"]
        inv.update(citation_uses=[dict(id=n,node=n,external="X") for n in "BD"],
                   external_results=[dict(id="X",locator="p.1"),dict(id="other",locator="p.4")])
        def keys():
            return correspondence_keys(inputs,dict.fromkeys("ABCD","bound"))
        first = keys()
        inv["external_results"][0]["locator"]="p.2"
        second = keys()
        self.assertEqual({k for k in first if first[k]!=second[k]}, set("BCD"))
        inv["external_results"][1]["locator"]="p.5"
        third = keys()
        self.assertTrue(all(third[k]!=second[k] for k in second))

    def test_dependency_receipts_loaded_once_per_attempt_and_never_cross_attempts(self):
        from mathpaperverifier.components.final_dependency_review import groups, share_dependency_groups
        from mathpaperverifier.runtime.process import run_independent

        ctx = Context(Path(), Path(), "first", CONFIG, {}, lambda: False, lambda *_: None)
        scopes = {"one": {("A/B", "final_dependency_difference")}, "two": {("C", "final")}}
        with patch("mathpaperverifier.components.final_dependency_review.collect",
                   side_effect=lambda local: [local.attempt]) as read:
            with share_dependency_groups(ctx, scopes):
                results = run_independent(tuple(lambda _, k=key: groups(replace(ctx, work=Path(k))) for key in scopes),
                                          ctx.cancelled)
                self.assertEqual(results, [["first"], ["first"]])
                self.assertEqual(read.call_count, 1)
                self.assertEqual(groups(replace(ctx, attempt="second")), ["second"])
            self.assertEqual(groups(ctx), ["first"])
            self.assertEqual(read.call_count, 3)
            with share_dependency_groups(ctx, {"report": {("C", "contribution")}}):
                self.assertEqual(groups(ctx), [])
            self.assertEqual(read.call_count, 3)

    def test_complete_local_closure_without_whole_build_pollution(self):
        inputs = inputs_for(Path())
        keys = {n: n for n in "ABCD"}
        compiled = inputs["citation_checks"]["result"]["data"]["review_inputs"]
        first = correspondence_keys(inputs, keys)
        for node in compiled["nodes"].values():
            node["exact_fallback"] = "other-build"
        self.assertEqual(correspondence_keys(inputs, keys), first)
        for field in ("context", "interface", "proof", "status", "repairs"):
            node = compiled["nodes"]["A"]
            old, node[field] = node[field], ({"repair": "alternative"} if field == "repairs" else "changed")
            new = correspondence_keys(inputs, keys)
            self.assertEqual({k for k in keys if new[k] != first[k]}, set("ABC"))
            node[field] = old
        compiled["build_config"] = "other"
        self.assertTrue(all(value != first[key] for key, value in correspondence_keys(inputs, keys).items()))

    def test_fallback_incomplete_machine_evidence_binds_all_code(self):
        inputs = inputs_for(Path())
        keys = {n: n for n in "ABCD"}
        checked = inputs["citation_checks"]["result"]["data"]
        checked["review_inputs"]["nodes"]["A"]["repairs"] = {"repair": None}
        before = correspondence_keys(inputs, keys)
        checked["source_manifest"] = {"source": "changed"}
        after = correspondence_keys(inputs, keys)
        self.assertEqual({key for key in keys if before[key] != after[key]}, set("ABC"))

    def test_bounded_groups_are_disjoint_and_whole_report_stays_assigned(self):
        units = {str(k): {"rows": [[str(k), "final"]]} for k in range(400)}
        groups = assignments("correspondence", units, CONFIG)
        self.assertEqual(len(groups), 4)
        self.assertEqual(set().union(*groups.values()), units.keys())
        self.assertEqual(sum(map(len, groups.values())), 400)
        self.assertFalse(assignments("correspondence", units, {**CONFIG, "process_workers": 2}))
        self.assertFalse(assignments("correspondence", {"A": units["1"]}, CONFIG))
        revisions = {str(k): {"rows": [[str(k), "interface_revision"]]} for k in range(8)}
        self.assertEqual(assignments("report", revisions, CONFIG), {"report": set(), "interfaces": revisions.keys()})
        self.assertFalse(assignments("report", {}, CONFIG))

    def test_history_rechecks_expand_by_work_and_keep_uncertain_claims_open(self):
        def unit(claim, node, work):
            return {"nodes": [node], "evidence": {"author_claim": {"id": claim}, "prior": {"url": work},
                    "files": {"proof_source": {"sha256": work}, "date_source": {"sha256": "bibliography"}}}}
        units = {"C/A": unit("C", "N", "A"), "C/B": unit("C", "N", "B"), "D/B": unit("D", "P", "B"),
                 "D/E": unit("D", "P", "E")}
        finding = {"scope": "contribution", "contribution": "C", "component": "prior:C/B", "kind": "literature", "node": "N"}
        review = {"checks": [{"item": "C/B", "aspect": "prior_proof", "decision": "gap"}], "findings": [finding]}
        self.assertEqual(history_rechecks(units, review, set()), {"C/B", "D/B"})
        for component in (None, "prior:D/E", "prior:unknown"):
            unscoped = {**review, "findings": [{**finding, "component": component}]}
            self.assertEqual(history_rechecks(units, unscoped, set()), {"C/A", "C/B", "D/B"})
        dated = {**review, "checks": [{"item": "C/B", "aspect": "prior_publication", "decision": "gap"}]}
        self.assertEqual(history_rechecks(units, dated, set()), set(units))
        units["bridge"] = {"nodes": ["P"], "evidence": {"comparison": {"target_claim": "D"},
                           "files": {"prior_source": {"sha256": "isolation"}}}}
        self.assertEqual(history_rechecks(units, review, set()), {"C/B", "D/B", "D/E", "bridge"})

    def test_parallel_literature_preserves_document_families_and_all_rows(self):
        config = {**CONFIG,"execution_profile":"prompt-paced"}
        units = {str(i):{"evidence":{"prior":{"url":f"work-{i}"},
                  "files":{"statement_source":{"sha256":str(i)}, "date_source":{"sha256":"directory"}}},
                  "rows":[(str(i),field) for field in ("prior_proof","prior_statement","prior_publication")]}
                 for i in range(26)}
        units["1"]["evidence"]["files"]["proof_source"] = {"sha256":"0"}
        units["2"]["evidence"]["prior"]["url"] = "work-1"
        units["3"]["evidence"]["files"]["prior_source"] = {"sha256":"2"}
        groups = assignments("literature",units,config)
        self.assertEqual(len(groups),4)
        self.assertEqual(len(assignments("literature", units, {**config, "process_workers": 5})), 3)
        self.assertEqual(sum(map(len,groups.values())),len(units))
        self.assertEqual(set().union(*groups.values()),set(units))
        self.assertTrue(any({"0","1","2","3"} <= members for members in groups.values()))
        self.assertEqual(groups,assignments("literature",dict(reversed(units.items())),config))
        self.assertFalse(assignments("literature",units,CONFIG))
        self.assertFalse(assignments("literature",units,{**config,"process_workers":3}))
        self.assertFalse(assignments("literature",dict(list(units.items())[:10]),config))
        units["0"]["evidence"] = {}
        self.assertFalse(assignments("literature",units,config))


    def test_localized_objection_reopens_dependents_and_preserves_clean_peer(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for entry in ("source", "project"):
                (root / entry).mkdir()
            store = Store(root)
            store.initialize([TASK])
            inputs = inputs_for(root)
            for round_number in range(3):
                if round_number:
                    store.invalidate(TASK.id, "Synthetic correction")
                if round_number == 2:
                    # A previous reviewer now supplied an upstream artifact.
                    inputs["proof_review"]["result"]["additional_sessions"] = ["synthetic-0"]
                attempt = store.claim(TASK, {})
                work = root / "work" / attempt
                work.mkdir(parents=True)
                context = Context(root, work, attempt, CONFIG, inputs, lambda: False, lambda *_: None)

                def fixture(task, ctx):
                    units = load_json(ctx.work / PACKET)["units"]
                    self.assertEqual(set(units), set(("ABCD", "ABC", "D")[round_number]))
                    checks = [{"item": key, "aspect": "final", "reason": "Synthetic",
                               "decision": "gap" if key == "A" and not round_number else "consistent"}
                              for key in units]
                    return Result({**blank_review(), "checks": checks,
                                   "verdict": "passed" if round_number else "needs_revision"},
                                  outcome="complete" if round_number else "needs_revision",
                                  rework_category=None if round_number else "proof", synthetic=True,
                                  session_id=f"synthetic-{round_number}")

                result = execute_part(TASK, context, fixture, synthetic=True)
                validate_part(TASK, result, context)
                self.assertEqual(len(result.data["checks"]), 4)
                if round_number == 1:
                    self.assertEqual([row["node"] for row in result.reused_items], ["D"])
                write_json(work / "component-result.json", asdict(result))
                target = root / "artifacts" / attempt
                store.commit(TASK, attempt, result, target.relative_to(root).as_posix(), freeze_tree(work, target))

    def test_mixed_or_incomplete_worker_results_cannot_discharge_a_scope(self):
        with TemporaryDirectory() as directory:
            context = Context(Path(directory), Path(directory), "fixture", CONFIG, {}, lambda: False, lambda *_: None)
            units = {key: {"rows": [[key, "final"]]} for key in "AB"}
            groups = {"worker-a": {"A"}, "worker-b": {"B"}}
            packet = {"part": "correspondence"}
            with self.assertRaisesRegex(ContractError, "overlap or omit"):
                review_shards(TASK, context, None, packet, units, {"invalid": {"A"}})
            outcomes = [Result(blank_review(), outcome="blocked", synthetic=True, session_id="synthetic-a"),
                        Result(blank_review(), synthetic=True, session_id="synthetic-b")]
            with patch("mathpaperverifier.components.scheduled_review.run_workers",
                       return_value=(outcomes, [r.session_id for r in outcomes], {})):
                result, owners = review_shards(TASK, context, None, packet, units, groups)
            self.assertEqual(result.outcome, "blocked")
            self.assertEqual(result.additional_sessions, ["synthetic-b"])
            self.assertEqual(owners, {"A": "synthetic-a", "B": "synthetic-b"})
