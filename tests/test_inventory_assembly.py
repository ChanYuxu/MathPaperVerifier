from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fixture_support import PAPER, inventory
from mathpaperverifier.components.inventory_assembly import (
    InventoryAssembly, assemble, exact_alias_regions, missing_claim_records, paragraph_boundaries,
    joined_reference_context, regional_census_preview, regional_labels, regional_problems, source_windows, unbound_citation_regions,
)
from mathpaperverifier.core.contracts import Context, ContractError, Result, Task, load_json, write_json
from mathpaperverifier.core.files import file_binding
from mathpaperverifier.core.policy import validate_inventory
from mathpaperverifier.core.source import tex_references


class InventoryAssemblyTest(unittest.TestCase):
    def test_cross_region_fault_has_one_hash_bound_fallback_and_a_full_check(self):
        from mathpaperverifier.components.inventory_delta import assembly_basis, decode, schema
        from mathpaperverifier.components.source import preflight_candidate
        from mathpaperverifier.core.source_transport import SourcePointers, schema as transport
        from mathpaperverifier.core.schemas import SCHEMAS
        from mathpaperverifier.core.store import Store

        original = inventory()
        windows = [{"file": "paper.tex", "start_line": 1, "end_line": 2},
                   {"file": "paper.tex", "start_line": 3, "end_line": 4}]
        with TemporaryDirectory() as directory:
            root = Path(directory)
            view = root / "view"
            view.mkdir()
            (view / "paper.tex").write_text(PAPER)
            work = root / "work/inv"
            work.mkdir(parents=True)
            intake = {"view": "view","source_view":{"paper.tex":{}},"cross_reference_candidates":[],"candidates":[]}
            config = {"entrypoint":"paper.tex","targets":[],"required_nodes":[],"proof_route_nodes":[],"scope":"whole-paper"}
            inputs = {"intake":{"artifact":str(root),"result":{"data":intake}}}
            context = Context(root,work,"inv",config,inputs,lambda:False,lambda *_:None)
            write_json(root / "request.json",config)
            write_json(work / "source-index.json",{"files":[{"source":"paper.tex"}]})
            write_json(work / "controller-context.json",{"task":{"id":"inventory","role":"inventory"},"context":{"rework":[]}})
            def worker(task,ctx):
                if not task.options.get("inventory_assembly_recovery"):
                    region = task.options["source_partition"]["index"]
                    value = {key: [] for key in original} if region==1 else deepcopy(original)
                    value["sections"] = []
                    item = deepcopy(original["nodes"][region-1])
                    item["section"] = "section:1"
                    if region==1:
                        item["context_dependencies"] = ["T"]
                    value["nodes"] = [item]
                    return Result(value,session_id=f"region-{region}")
                key = task.options["assembly_draft_sha256"]
                base = assembly_basis(work,key)
                self.assertFalse(base["approval"])
                with self.assertRaisesRegex(ContractError, "D -> T -> D"):
                    validate_inventory(base["data"],view)
                proposed = dict(base["data"]["nodes"][0],context_dependencies=[])
                delta = {"base_sha256":key,"edits":[{"field":"nodes","row":1,"record":proposed}]}
                contract = schema(transport(SCHEMAS["inventory"],targets=[]),key)
                with patch.object(Store,"completed",return_value=inputs):
                    write_json(work / "edits.json",{"base_sha256":key,"edits":[]})
                    self.assertFalse(preflight_candidate(root,"inv","edits.json")["ok"])
                    write_json(work / "edits.json",delta)
                    preflight = preflight_candidate(root,"inv","edits.json")
                    self.assertTrue(preflight["ok"],preflight)
                    self.assertFalse(preflight["publication"])
                return Result(decode(delta,contract,base,SourcePointers(view,("paper.tex",)),[]),
                              session_id="bridge")
            gate = SimpleNamespace(get=lambda *_: SimpleNamespace(info=SimpleNamespace(synthetic=False), execute=worker))
            task = Task("inventory","source.inventory-assembly",2,role="inventory",
                        options={"registry_author":"test","source_partition_count":2})
            with patch("mathpaperverifier.components.inventory_assembly.source_windows", return_value=windows):
                result = InventoryAssembly(gate).execute(task,context)
            self.assertEqual(result.session_id,"bridge")
            self.assertEqual(set(result.additional_sessions),{"region-1","region-2"})
            self.assertEqual(set(validate_inventory(result.data,view)),{"D","T"})

    def test_displays_complete_local_cycles_before_others_submit(self):
        from fixture_support import PAPER, inventory, span
        from mathpaperverifier.components.inventory_assembly import joined_registry_problems
        with TemporaryDirectory() as directory:
            view = Path(directory)
            (view / "paper.tex").write_text(PAPER)
            proposal = inventory()
            d, t = proposal["nodes"]
            d["context_dependencies"] = ["T","line:128"]
            t["statement_dependencies"] = []
            t["proof_dependencies"] = []
            t["proof_steps"][0]["premises"] = ["given"]
            proposal["premises"] = [{"node":"T","id":"given","kind":"definition","step":None,
                                     "source":span(2),"claim":"Use D.", "dependencies":["D"]}]
            original = deepcopy(proposal)
            issues = regional_problems(proposal,{"1"},view,[])
            self.assertEqual(proposal,original)
            cycle, = issues["dependency_cycles"]
            self.assertEqual(cycle["path"],["D","T","D"])
            self.assertEqual([e["roles"]for e in cycle["edges"]],[["context"],["proof"]])
            self.assertEqual(cycle["edges"][1]["uses"],[{"step":"s1","premise":"given"}])
            d["context_dependencies"].pop()
            together = joined_registry_problems(proposal,[({"index":4},proposal)],view,[])
            self.assertEqual(together[4]["dependency_cycles"],[cycle])
            separate = [({"index":n},{"nodes":[node]})for n,node in enumerate((d,t),1)]
            self.assertFalse(any("dependency_cycles" in v for v in
                            joined_registry_problems(proposal,separate,view,[]).values()))
            t["proof_dependencies"] = ["D"]
            with self.assertRaisesRegex(ContractError,"D -> T -> D"):
                validate_inventory(proposal,view)
            d["context_dependencies"] = []
            self.assertNotIn("dependency_cycles",regional_problems(proposal,{"1"},view,[]))

    def test_all_cycle_witnesses_and_unknown_edges(self):
        from mathpaperverifier.core.policy import dependency_cycles
        nodes = {str(k):dict(statement_dependencies=[],proof_dependencies=[] if k==0 else [str(k-1)],
                             context_dependencies=[])for k in range(1799,-1,-1)}
        self.assertEqual(list(dependency_cycles(nodes)),[])
        nodes["2"]["context_dependencies"]=["3"]
        nodes["0"]["context_dependencies"]=["1"]
        self.assertEqual(sorted(dependency_cycles(nodes)),[["1","0","1"],["3","2","3"]])
        nodes["0"]["context_dependencies"]=["line:2000"]
        self.assertEqual(list(dependency_cycles(nodes,local_only=True)),[["3","2","3"]])
        with self.assertRaisesRegex(ContractError,"unknown source dependency"):
            list(dependency_cycles(nodes))

    def test_priority_compares_real_reading_load_without_reassigning_source_lines(self):
        from mathpaperverifier.components.inventory_assembly import regional_schedule
        with TemporaryDirectory() as directory:
            view = Path(directory)
            (view / "p.tex").write_text("x\n\\ref{a}\\ref{b}\nz\n" + "% " + "omitted " * 200 + "\n")
            windows = [{"index": i, "start_line": i, "end_line": i} for i in range(1, 5)]
            raw = deepcopy(windows)
            schedule = regional_schedule(view, "p.tex", windows, tex_references(view))
            self.assertEqual([row["index"] for row in schedule], [2, 1, 3, 4])
            self.assertEqual(windows, raw)
            self.assertEqual(schedule[-1]["weight"], 0)

    def test_local_citation_editor_sees_peer_roles_only_for_the_exact_occurrence(self):
        with TemporaryDirectory() as directory:
            view = Path(directory)
            (view / "p.tex").write_text("Use \\cite{X}.\nDerive the formula.\nAgain \\cite{X}.\n")
            first, other = tex_references(view)
            step = {"id": "derivation", "source": {"file": "p.tex", "start_line": 2, "end_line": 2,
                                                   "excerpt": "Derive the formula."}}
            nodes, refs, uses = [], [], []
            for nid, occurrence, role in (("parent", first, "background"), ("child", first, "proof"),
                                           ("elsewhere", other, "proof")):
                use = "use-" + nid
                nodes.append({"id": nid, "source": occurrence["source"], "proof_source": None,
                              "sources": [], "scope_role": "target", "proof_steps": [step]})
                refs.append({"node": nid, "source": occurrence["source"], "command": "cite", "target": "X",
                             "role": role, "use": use, "local_step": "derivation"})
                uses.append({"id": use, "node": nid, "role": role, "step": "derivation"})
            candidate = {"nodes": nodes, "references": refs, "citation_uses": uses}
            original = deepcopy(candidate)
            context = joined_reference_context(candidate, view, [first, other], [{"id": first["id"]}])
            self.assertEqual(set(context), {first["id"]})
            self.assertEqual([(row["node"], row["citation_use"]["role"]) for row in context[first["id"]]],
                             [("parent", "background"), ("child", "proof")])
            self.assertTrue(all(row["step_sources"] == [step] for row in context[first["id"]]))
            self.assertEqual(candidate, original)

    def test_whole_paper_scope_covers_preliminary_items_without_changing_their_evidence(self):
        from mathpaperverifier.components.source import apply_scope_assignment

        original = inventory()
        main = original["nodes"][1]
        main["scope_role"] = "prerequisite"
        support = deepcopy(main)
        support.update(id="aux", origin="support")
        original["nodes"].append(support)
        frozen = deepcopy(original)
        self.assertEqual(apply_scope_assignment(original, {"scope": "scoped"}), [])
        self.assertEqual(original, frozen)
        changes = apply_scope_assignment(original, {"scope": "whole-paper"})
        self.assertEqual(changes, [{"node": "T", "source": main["source"],
                                    "previous": "prerequisite", "assigned": "target"}])
        frozen["nodes"][1]["scope_role"] = "target"
        self.assertEqual(original, frozen)

    def test_additional_source_windows_split_paragraphs_and_keep_complete_math_blocks(self):
        lines = [
            r"\begin{document}", r"\section{One}", "First.",
            "", r"\[", "x = y", "", "z = y", r"\]", "",
            r"\begin{theorem}", "Statement.", "", "Continuation.", r"\end{theorem}", "",
            r"\begin{proof}", "First argument.", "", "Second argument.", r"\end{proof}", "",
            r"\section{Two}", "Conclusion.", "", "Another paragraph.", r"\end{document}",
        ]
        safe = paragraph_boundaries(lines, 1, len(lines))
        self.assertEqual(safe, [5, 11, 17, 23, 26])
        with TemporaryDirectory() as directory:
            view = Path(directory)
            (view / "paper.tex").write_text("\n".join(lines))
            standard = source_windows(view, "paper.tex", 2)
            self.assertEqual([w["start_line"] for w in standard], [1, 23])
            expanded = source_windows(view, "paper.tex", 4)
            self.assertEqual(len(expanded), 4)
            self.assertTrue({w["start_line"] for w in expanded[1:]} <= set(safe))
            self.assertTrue(any(w["start_line"] <= 11 and w["end_line"] >= 21 for w in expanded))
            self.assertEqual(
                [line for window in expanded for line in range(window["start_line"], window["end_line"] + 1)],
                list(range(1, len(lines))),
            )

    def test_missing_local_claim_records_are_located_without_inventing_a_claim(self):
        proposal = inventory()
        unset = proposal["nodes"][1]
        unset["clauses"] = []
        self.assertEqual(missing_claim_records(proposal), [{"node": unset["id"], "source": unset["source"]}])
        self.assertEqual(unset["clauses"], [])

    def test_missing_exact_aliases_return_only_to_their_original_region(self):
        windows = [{"file": "paper.tex", "start_line": 1, "end_line": 2, "index": 1},
                   {"file": "paper.tex", "start_line": 3, "end_line": 4, "index": 2}]
        with TemporaryDirectory() as directory:
            source = Path(directory)
            (source / "paper.tex").write_text("heading\n% \\label{second}\n$value$ \\label{second}\nend\n")
            self.assertEqual(exact_alias_regions({"label:second": [], "line:4": []}, windows, source),
                             {2: [{"alias": "label:second", "source": "paper.tex", "line": 3},
                                  {"alias": "line:4", "source": "paper.tex", "line": 4}]})
            self.assertEqual(exact_alias_regions({"label:second": ["one", "two"]}, windows, source), {})
            self.assertEqual(exact_alias_regions({"label:absent": []}, windows, source), {})

    def test_cross_region_reference_supplies_the_target_before_authoring(self):
        windows = [{"file": "paper.tex", "start_line": 1, "end_line": 2, "index": 1},
                   {"file": "paper.tex", "start_line": 3, "end_line": 4, "index": 2}]
        with TemporaryDirectory() as directory:
            source = Path(directory)
            (source / "paper.tex").write_text(
                "Use \\eqref{second} and \\ref{ambiguous}.\n% \\label{second}\n"
                "$value$ \\label{second} \\label{ambiguous}\n\\label{ambiguous}\n")
            hints = regional_labels(windows, source, tex_references(source))
            self.assertEqual(set(hints), {2})
            label = hints[2][0]
            self.assertEqual((label["label"], label["file"], label["line"]), ("second", "paper.tex", 3))
            self.assertEqual([(use["region"], use["source"]["start_line"]) for use in label["uses"]], [(1, 1)])

    def test_regional_census_advice_requires_the_same_intake_and_region(self):
        edition = {"attempt": "original", "manifest_sha256": "paper"}
        window = {"file": "paper.tex", "start_line": 2, "end_line": 2}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            context = root / "controller-context.json"
            write_json(context, {"inputs": {"intake": edition}})
            record = {"attempt": "blind", "artifact": str(root),
                      "manifest": {"files": {context.name: file_binding(context)}, "sha256": "bound-census"},
                      "result": {"data": inventory()}}
            store = SimpleNamespace(completed=lambda **_: {"independent_inventory": record})
            scoped = regional_census_preview(store, edition, window, inventory())
            self.assertEqual((scoped["attempt"], scoped["observed_items"], scoped["exact_location_matches"]), ("blind", 1, 1))
            self.assertIsNone(regional_census_preview(store, {**edition, "attempt": "changed"}, window, inventory()))
            write_json(context, {"inputs": {"intake": edition}, "modified": True})
            self.assertIsNone(regional_census_preview(store, edition, window, inventory()))

    def test_citation_context_repair_goes_to_the_consumer_region(self):
        cite = {"id": "cite", "node": "T", "source": inventory()["nodes"][1]["source"], "context": ["known", "unregistered"]}
        drafts = [({"index": 1}, {"nodes": [{"id": "D"}], "citation_uses": [], "premises": [{"id": "known"}]}),
                  ({"index": 2}, {"nodes": [{"id": "T"}], "citation_uses": [cite], "premises": []})]
        gaps = unbound_citation_regions(drafts)
        self.assertEqual(set(gaps), {2})
        self.assertEqual(gaps[2], [{"use": "cite", "node": "T", "source": cite["source"], "unknown_premises": ["unregistered"]}])
        cite["context"].remove("unregistered")
        self.assertEqual(unbound_citation_regions(drafts), {})

    def test_local_claim_repair_starts_while_another_region_is_still_authoring(self):
        original = inventory()
        windows = [{"file": "paper.tex", "start_line": 1, "end_line": 2},
                   {"file": "paper.tex", "start_line": 3, "end_line": 4}]
        repaired = Event()

        def worker(task, context):
            if "inventory_assembly_recovery" in task.options:
                self.fail(str(load_json(context.work / "inventory-assembly-recovery.json")["failures"]))
            region = task.options["source_partition"]["index"]
            candidate = {key: [] for key in original} if region == 1 else deepcopy(original)
            candidate["sections"] = []
            candidate["nodes"] = [deepcopy(original["nodes"][region - 1])]
            candidate["nodes"][0]["section"] = "section:1"
            repair = task.options.get("source_region_repair")
            if region == 2:
                self.assertTrue(repaired.wait(5), "Waiting for all regions postponed a local repair.")
            elif repair:
                self.assertEqual(len(repair["missing_claims"]), 1)
                self.assertIn("stable supplemental number", repair["invalid_item_fields"][0]["error"])
                self.assertEqual(load_json(Path(repair["previous_candidate"]))["nodes"][0]["clauses"], [])
                repaired.set()
            else:
                candidate["nodes"][0]["clauses"] = []
                candidate["nodes"][0]["origin"] = "prose"
            return Result(candidate, session_id="corrected-first" if repair else f"region-{region}", usage={"output_tokens": 1})

        with TemporaryDirectory() as directory:
            root = Path(directory)
            view = root / "view"
            view.mkdir()
            (view / "paper.tex").write_text(PAPER)
            work = root / "work"
            work.mkdir()
            intake = {"view": "view", "source_view": {"paper.tex": {}}, "cross_reference_candidates": [], "candidates": []}
            config = {"entrypoint": "paper.tex", "targets": [], "required_nodes": [], "proof_route_nodes": [], "scope": "whole-paper"}
            context = Context(root, work, "inv", config, {"intake": {"artifact": str(root), "result": {"data": intake}}},
                              lambda: False, lambda *_: None)
            registry = SimpleNamespace(get=lambda *_: SimpleNamespace(info=SimpleNamespace(synthetic=False), execute=worker))
            task = Task("inventory", "source.inventory-assembly", 2, role="inventory",
                        options={"registry_author": "test", "source_partition_count": 2})
            with patch("mathpaperverifier.components.inventory_assembly.source_windows", return_value=windows), patch(
                "mathpaperverifier.components.inventory_assembly.regional_problems", wraps=regional_problems
            ) as preflight:
                result = InventoryAssembly(registry).execute(task, context)
            self.assertEqual(preflight.call_count, 3)  # Two original submissions and the corrected first region.
            self.assertEqual({result.session_id, *result.additional_sessions}, {"region-1", "region-2", "corrected-first"})
            self.assertEqual(result.usage, {"output_tokens": 3})
            self.assertTrue(result.data["nodes"][0]["clauses"])

    def test_exact_original_regions_join_with_unique_cross_section_targets(self):
        original = inventory()
        first = {"file": "paper.tex", "start_line": 1, "end_line": 2, "index": 1}
        later = {"file": "paper.tex", "start_line": 3, "end_line": 6, "index": 2}
        a = {**{key: [] for key in original}, "nodes": [deepcopy(original["nodes"][0])]}
        b = deepcopy(original)
        b["sections"] = []
        b["nodes"] = [b["nodes"][1]]
        b["nodes"][0]["statement_dependencies"] = ["line:2"]
        with TemporaryDirectory() as directory:
            source = Path(directory)
            (source / "paper.tex").write_text(PAPER)
            joined = assemble([(first, a), (later, b)], original["sections"], source)
            self.assertEqual(joined, original)
            self.assertEqual(set(validate_inventory(joined, source)), {"D", "T"})
            with self.assertRaisesRegex(ContractError, "statement region"):
                assemble([(later, a), (first, b)], original["sections"], source)
            b["nodes"][0]["statement_dependencies"] = ["line:99"]
            with self.assertRaisesRegex(ContractError, "line:99"):
                assemble([(first, a), (later, b)], original["sections"], source)
