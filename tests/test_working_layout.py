import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from fixture_support import inventory
from mathpaperverifier.components.early_author import live_working_evidence
from mathpaperverifier.components.working_layout import placement_issues, working_layout_feedback
from mathpaperverifier.core.contracts import write_json


class WorkingLayout(unittest.TestCase):
    def test_marker_placement_does_not_wait_for_a_handoff_or_guess_a_tied_owner(self):
        from mathpaperverifier.core.batches import paper_layout
        with TemporaryDirectory() as tmp:
            work=Path(tmp).resolve()
            project=work/"project"
            (project/"PaperOrder").mkdir(parents=True)
            inv=inventory()
            layout=paper_layout(inv)
            section=layout["1"]
            (project/section).write_text("-- mpv:node T\ndef theoremGoal : Prop := True\n")
            comp=project/"PaperOrder/Section01After.lean"
            comp.write_text("import PaperOrder.Section01\n-- mpv:proof T\ntheorem proofLater : theoremGoal := trivial\n")
            def inspect():
                return working_layout_feedback(work,inv,layout,{}, "provisional")
            feedback=inspect()
            row,=feedback["marker_placement"]["groups"]
            self.assertEqual((row["expected_file"],row["current_file"],row["items"][0]["part"]),
                             (section,"PaperOrder/Section01After.lean","proof"))
            self.assertTrue(row["import_would_cycle"])
            self.assertEqual(feedback["mapping_status"],"awaiting_first_mapping")
            self.assertFalse(feedback["marker_placement"]["publication"])
            inv["nodes"][0]["source"]=inv["nodes"][1]["source"]
            comp.write_text(comp.read_text().replace("proof T","proof @lines:paper.tex:3-3"))
            notice=inspect()["marker_placement"]
            self.assertFalse(notice["groups"])
            self.assertEqual(notice["ambiguous"][0]["candidates"],["D","T"])
            self.assertFalse((work/"working-statements.json").exists())
    def test_compiled_file_change_is_visible_even_for_the_same_name_and_type(self):
        from mathpaperverifier.components.frozen_interfaces import placement_changes
        statement = {"node": "n", "statement": "P", "file": "Intro.lean"}
        proof = {"node": "n", "proof": "p", "proof_file": "Later.lean"}
        inputs = {key: {"result": {"data": {"mappings": [row]}}}
                  for key, row in (("interface_checks", statement), ("proof_checks", proof))}
        rows = {"P": {"source_file": "Intro.lean"}, "p": {"source_file": "Later.lean"}}
        self.assertEqual(placement_changes(inputs, rows), [])
        rows["P"]["source_file"] = "Intro/Setup.lean"
        self.assertEqual([x["part"] for x in placement_changes(inputs, rows)], ["statement"])
        rows.pop("p")
        self.assertEqual([x["part"] for x in placement_changes(inputs, rows)], ["statement", "proof"])
        self.assertEqual([x["part"] for x in placement_changes(inputs, rows, preview=True)], ["statement"])

    def test_proof_destination_is_visible_while_working_on_statements(self):
        from mathpaperverifier.components.preflight import proof_destinations, proof_layout_advice, proof_move_advice
        layout = {"intro": "PaperOrder/Intro.lean", "proof": "PaperOrder/Proof.lean"}
        nodes = [dict(id="consequence", section="intro", proof_section=None, kind="theorem"),
                 dict(id="theorem", section="intro", proof_section="proof", kind="theorem")]
        rows = [dict(node="consequence", status="proved", proof="laterUse"),
                dict(node="theorem", status="proved", proof="laterProof")]
        plan = dict(module_layout=layout, nodes=nodes)
        destinations = proof_destinations(plan, ["theorem", "consequence"], rows)
        self.assertEqual(destinations, {"theorem": layout["proof"], "consequence": layout["intro"]})
        with TemporaryDirectory() as tmp:
            project = Path(tmp)
            (project / "PaperOrder").mkdir()
            (project / layout["intro"]).write_text("def intro := True\n")
            (project / layout["proof"]).write_text(
                "import PaperOrder.Intro\ntheorem laterProof : True := trivial\ntheorem laterUse : True := laterProof\n")
            issues = proof_layout_advice(project, rows, destinations)
            self.assertEqual([x["node"] for x in issues], ["consequence"])
            moves = proof_move_advice(project, plan, layout, rows, issues)
            self.assertTrue(moves["groups"][0]["import_would_cycle"])
            self.assertFalse(moves["publication"])
            self.assertIn("cycle_guidance", moves)

    def setUp(self):
        self.layout = {"s1": "PaperOrder/Section01.lean", "s2": "PaperOrder/Section02.lean"}
        self.node = {"id": "main", "kind": "theorem", "section": "s1", "proof_section": "s2"}
        self.inv = {"nodes": [self.node]}
        self.ref = {"attempt": "i", "manifest_sha256": "abc"}

    def test_earlier_consequence_may_need_a_later_proof_before_any_mapping(self):
        from mathpaperverifier.components.working_layout import section_routes
        item = dict(id="early",section="s1",kind="claim",proof_dependencies=["main"])
        self.inv["nodes"].append(item)
        with TemporaryDirectory() as tmp:
            work=Path(tmp)
            project=work/"project"
            (project/"PaperOrder").mkdir(parents=True)
            paths = section_routes(self.inv,self.layout,project)
            self.assertEqual(len(paths),2)
            (project/self.layout["s1"]).write_text("def s := 1\n")
            (project/"PaperOrder/Helper.lean").write_text("import PaperOrder.Section01\n")
            (project/self.layout["s2"]).write_text("import PaperOrder.Helper\n")
            feedback=working_layout_feedback(work,self.inv,self.layout,self.ref,"provisional")
            pair, = feedback["section_import_risks"]["first"]
            self.assertEqual(pair["uses"],[["early","proof","main"]])
            self.assertEqual(pair["lean_return_path"],[
                self.layout["s2"],"PaperOrder/Helper.lean",self.layout["s1"]])
            self.assertEqual(pair["source_return_path"],[self.layout["s2"],self.layout["s1"]])
            self.assertEqual(feedback["mapping_status"],"awaiting_first_mapping")
            self.assertFalse(feedback["publication"])
            self.assertEqual(item["proof_dependencies"],["main"])

    def test_exact_owners_per_part_before_source_is_written(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            probe = {"node": "main", "file": "PaperOrder/Section02/Implementation.lean",
                     "proof_file": self.layout["s2"]}
            feedback = working_layout_feedback(work, self.inv, self.layout, self.ref, "provisional", probe)
            self.assertEqual(feedback["mapping_status"], "awaiting_first_mapping")
            row = feedback["requested_node"]
            self.assertEqual(row["statement_file"], self.layout["s1"])
            self.assertEqual(row["proof_file"], self.layout["s2"])
            self.assertEqual([i["reason"] for i in row["issues"]], ["other_part_section"])
            self.assertFalse(feedback["publication"])
            self.assertEqual(list(work.iterdir()), [])

    def test_partial_draft_rejects_stale_inventory_and_preserves_source_and_unmapped_helpers(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            helper = work / "project/PaperOrder/Support/Useful.lean"
            helper.parent.mkdir(parents=True)
            helper.write_text("def helper := 0")
            raw = work / "working-statements.json"
            write_json(raw, {"inventory_sha256": "abc", "candidate": {"mappings": [
                {"node": "main", "file": "PaperOrder/Section01/Implementation.lean",
                 "proof_file": "PaperOrder/Support/Useful.lean"}]}})
            before = raw.read_bytes()
            output = working_layout_feedback(work, self.inv, self.layout, self.ref, "provisional")
            self.assertEqual(output["rows_needing_attention"], 1)
            issues = json.loads(Path(output["details"]).read_text())["issues"][0]["issues"]
            self.assertEqual([i["reason"] for i in issues], ["same_section_helper", "support_as_primary_mapping"])
            self.assertEqual([i["expected_file"] for i in issues], list(self.layout.values()))
            self.assertEqual(raw.read_bytes(), before)
            self.assertEqual(helper.read_text(), "def helper := 0")
            stale = working_layout_feedback(work, self.inv, self.layout, {**self.ref, "manifest_sha256":"changed"}, "provisional")
            self.assertEqual(stale["mapping_status"], "different_or_missing_inventory")
            self.assertNotIn("details", stale)
            self.assertEqual(placement_issues(self.node, self.layout, {"file": "../bad.lean"})["issues"][0]["reason"],
                             "invalid_relative_lean_path")

    def test_existing_author_cli_accepts_a_single_node_plan(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch
        from mathpaperverifier.cli import main

        with TemporaryDirectory() as tmp, patch("mathpaperverifier.components.support_draft.author_drafts",
                                              return_value={"publication": False}) as dispatch, redirect_stdout(io.StringIO()):
            main(["author-drafts", tmp, "active", "--layout-node", "main", "--statement-file", self.layout["s1"],
                  "--proof-file", self.layout["s2"]])
            dispatch.assert_called_once_with(Path(tmp).resolve(), "active", layout_probe={
                "node": "main", "file": self.layout["s1"], "proof_file": self.layout["s2"]})

    def test_live_lookup_only_adopts_the_exact_approved_plan(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = inventory()
            nid = source["nodes"][0]["id"]
            intake = {"attempt":"intake", "manifest_sha256":"edition"}
            graph = {"attempt":"graph", "manifest_sha256":"approved"}
            inputs = {"intake":intake, "inventory":self.ref, "graph_review":graph}
            check = root / "check"
            plan = root / "plan"
            write_json(check/"controller-context.json", {"inputs":inputs})
            write_json(plan/"controller-context.json", {"inputs":inputs})
            frozen_layout = {s["id"]: "PaperOrder/Section17.lean" for s in source["sections"]}
            store = Mock()
            store.completed.return_value = {"inventory":{"attempt":"i", "manifest":{"sha256":"abc"}, "result":{"data":source}},
                  "inventory_checks":{"attempt":"checked", "artifact":str(check)},
                  "node_plan":{"artifact":str(plan), "result":{"data":{"module_layout":frozen_layout}}}}
            store.jobs.return_value = [{"state":"done","attempt":"graph","artifact_manifest":{"sha256":"approved"}}]
            def lookup(node):
                return live_working_evidence(root, "a", {"intake":intake}, root, store,
                                             layout_probe={"node":node})["working_layout"]
            self.assertEqual(lookup(nid)["requested_node"]["statement_file"], frozen_layout[source["nodes"][0]["section"]])
            self.assertEqual(lookup(nid)["authority"], "frozen_graph")
            self.assertEqual(lookup("different-id")["requested_node"]["reason"], "unknown_node_in_this_inventory")
            store.jobs.return_value[0]["attempt"] = "revised"
            self.assertEqual(lookup(nid)["authority"], "provisional")
            self.assertNotEqual(lookup(nid)["requested_node"]["statement_file"], "PaperOrder/Section17.lean")
