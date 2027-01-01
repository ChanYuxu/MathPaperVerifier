"""Synthetic draft feedback. No manuscript or paid agent is used."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_author_requests import fixture
from mathpaperverifier.components import author_compiler, author_feedback, author_plan, author_diagnostics
from mathpaperverifier.components.advance_evidence import choices
from mathpaperverifier.components.evidence_work import partition
from mathpaperverifier.core.batches import paper_layout, heading_layout
from mathpaperverifier.core.contracts import ContractError, load_json, write_json
from mathpaperverifier.core.files import tree_manifest


def entry(key, file, *, definition=False, proof=(), context=(), statement=()):
    return dict(id=key, file=file, proof_file=file, kind="definition" if definition else "theorem",
                dependencies=dict(statement=statement, proof=proof, context=context), goals=[], steps=[])


class AuthorFrontier(unittest.TestCase):
    def test_monitor_considers_a_disjoint_earlier_success(self):
        from mathpaperverifier.components import advance_evidence as advance
        old = SimpleNamespace(manifest={"sha256":"old"})
        new = SimpleNamespace(manifest={"sha256":"new"})
        ctx = SimpleNamespace(cancelled=lambda:False,work=Path("."))
        helper = advance.Advance(ctx,SimpleNamespace(ready=[old,new]),None)
        self.addCleanup(helper.close)
        with (patch.object(helper.stop,"wait",side_effect=[False,False,False,True]),
              patch.object(helper,"prepare",return_value=True) as prepare,
              patch.object(advance,"launch_scope") as scope):
            scope.get.return_value = (SimpleNamespace(spare_native=lambda:1),)
            helper.monitor()
        self.assertEqual([call.args[0] for call in prepare.call_args_list],[new,old])

    def test_extra_prefix_opportunities_require_a_new_file_and_no_new_build(self):
        from mathpaperverifier.components import lead_cache
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work/"project").mkdir()
            ctx = SimpleNamespace(work=work,run=work,attempt="test",cancelled=lambda:False,
                                  inputs={"intake":{"manifest":{"sha256":"test"}}})
            runner = lead_cache.Prefix(ctx,work/"history")
            runner.tried.add("all")
            runner.reobserved = 3
            names = [f"PaperOrder.Section0{i}" for i in range(1,6)]
            runner.ready.append(SimpleNamespace(manifest={"sha256":"old"},modules=names[:2]))
            def consume(ctx,path,eligible,shadow,captured,receipts):
                return SimpleNamespace(manifest=captured,modules=list(eligible))
            with (patch.object(lead_cache,"Store"), patch.object(lead_cache,"sections",return_value=set(names)),
                  patch.object(lead_cache,"targets",return_value={k:{} for k in names}),
                  patch.object(lead_cache,"observed_targets") as targets,
                  patch.object(lead_cache,"compile_modules",side_effect=AssertionError("extra build")),
                  patch.object(lead_cache,"from_observer",side_effect=consume) as use):
                for n in (2,3,3,4,5):
                    targets.return_value={k:{} for k in names[:n]}
                    runner.poll(observed=(None,{"sha256":str(n)},[]))
                self.assertEqual([c.args[4]["sha256"] for c in use.call_args_list],["3","4"])
                self.assertEqual(runner.reobserved,5)

    def test_gaps_and_cross_section_proof_keep_the_original_heading_slots(self):
        rows = [dict(ordinal=i, id=f"section:{i}", level="document" if i == 1 else "section",
                     source=dict(start_line=i, file="x.tex")) for i in range(1, 6)]
        layout = heading_layout(rows[1:])
        inventory = dict(sections=rows, nodes=[dict(section="section:3", proof_section="section:5")])
        self.assertEqual(paper_layout(inventory), {key: layout[key] for key in ("section:3","section:5")})
        inventory["nodes"].append(dict(section="section:1", proof_section=None))
        self.assertTrue(paper_layout(inventory)["section:1"].endswith("00.lean"))
        self.assertTrue(paper_layout(inventory)["section:5"].endswith("04.lean"))

    def test_plan_does_not_grant_a_cycle_or_overwrite_a_shared_api(self):
        rows = [entry("d", "D", definition=True), entry("a", "A", statement=["d"]),
                entry("b", "B", context=["d"]), entry("z", "C", proof=["a", "b"]),
                entry("x","X",proof=["y"]), entry("y","Y",proof=["x"]),
                entry("u","U",context=["unknown"])]
        rows[1]["proof_file"] = "A2"
        plan = author_plan.schedule(rows)
        self.assertEqual(plan["tasks"]["proof/a"]["file"], "A2")
        self.assertEqual(plan["shared"][0]["consumers"], ["a", "b"])
        self.assertEqual(set(plan["blocked"]), {"proof/x","proof/y","stem/u","proof/u"})
        self.assertTrue(plan["cycle_example"])
        self.assertEqual(plan["missing"], ["unknown"])
        self.assertEqual(set(plan["waves"][2]), {"A2", "B"})
        self.assertEqual(plan["waves"][-1], {"C":["proof/z"]})
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p/"PaperOrder").mkdir()
            support = p/"PaperOrder/Support.lean"
            support.write_text("namespace Helpers\ndef pair (x : Nat) := (x,x)\nend Helpers\n")
            def read():
                return author_plan.projection(p, tree_manifest(p), dict(attempt="a",manifest_sha256="h"), rows)
            original = read()
            self.assertEqual(original["support"][0]["entries"][0]["name"], "Helpers.pair")
            support.write_text(support.read_text().replace("(x,x)", "(x,x,x)"))
            self.assertNotEqual(original["project_sha256"], read()["project_sha256"])

    def test_foundations_can_dispatch_before_unrelated_appendices(self):
        nodes = [dict(section=str(i), id=str(i), proof_section=None, proof_steps=[{}]*w, required_checks=[],
                      statement_dependencies=["0"] if i>0 else []) for i,w in enumerate([28,27,26,9,8,7])]
        inv = dict(sections=[dict(id=n["id"],ordinal=i) for i,n in enumerate(nodes)], nodes=nodes)
        groups = partition(inv, 3)
        self.assertEqual(sorted(n for _, owners in groups for n in owners), list("012345"))
        self.assertIn((["PaperOrder/Section01.lean"],["0"]), groups)
        plans = [dict(editable=files, nodes=[dict(statement_file=f,proof_file=f) for f in files],
                      steps=[{}]*15,goals=[]) for files,_ in groups]
        self.assertEqual(choices(plans, ["PaperOrder.Section01"], 2), [1])
        plans[0]["nodes"][0]["proof_file"] = "PaperOrder/Section06.lean"
        self.assertEqual(choices(plans, ["PaperOrder.Section01"], 2), [])

    def test_nested_heartbeat_and_repeated_cases_are_separate(self):
        lines = ["X.lean:17:2: error: simp failed with a nested error",
                 "(deterministic) timeout at whnf, maximum number of heartbeats"]
        lines.extend(f"X.lean:{i}:1: error: Expected type must not contain free variables" for i in range(18, 70))
        groups = author_diagnostics.groups(lines)
        self.assertEqual([(g["family"],g["count"]) for g in groups], [("limit",1),("cases",52)])
        self.assertEqual(len(groups[-1]["sample_lines"]),6)

    def test_two_independent_failures_skip_only_consumers_and_never_count_as_success(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp).resolve()
            work = run/"work"/"test"
            project = fixture(work)
            write_json(run/"request.json", {"command_timeout_seconds": 60})
            write_json(work/"controller-context.json", {"task":{"role":"proofs","id":"proof"}})
            author_compiler.prepare(work, project, 30, lambda:False)
            (project/"Main.lean").write_text("import Main.Next\nimport Main.Side\nimport Main.Good\n")
            (project/"Main/Next.lean").write_text("import Main.Core\ndef child := true\n")
            (project/"Main/Good.lean").write_text("def fine := true\n")
            left, right = project/"Main/Core.lean", project/"Main/Side.lean"
            left.write_text("def a := unresolvedA\n")
            right.write_text("def b := unresolvedB\n")
            def check():
                row = author_feedback.check_author_file(run,"test","Main.lean")
                obs = [load_json(p) for p in (work/"author-feedback/observations").glob("*.json")]
                return row, next(v for v in obs if v["elapsed_seconds"] == row["elapsed_seconds"])
            with patch("mathpaperverifier.components.author_feedback.Store") as store:
                store.return_value.attempt_current.return_value = True
                first, trace = check()
                self.assertFalse(first["ok"] or first["target_compiled"])
                self.assertEqual({f["file"] for f in first["repair_frontier"]},{"Main/Core.lean","Main/Side.lean"})
                self.assertEqual(first["blocked_files"]["Main/Next.lean"],["Main/Core.lean"])
                self.assertEqual(len(first["blocked_files"]["Main.lean"]),2)
                self.assertGreater(author_feedback.direct_timing(work,project,trace,"Main.lean"), 0.)
                with self.assertRaises(ContractError):
                    author_feedback.direct_timing(work,project,{**trace,"failed_receipts":trace["failed_receipts"][:1]},"Main.lean")
                with patch.object(author_compiler, "execute", side_effect=AssertionError("duplicate call")):
                    again, trace = check()
                self.assertEqual(again["status"],"blocked_import")
                self.assertEqual(author_feedback.direct_timing(work,project,trace,"Main.lean"), 0.)
                left.write_text("def a := true\n")
                second, trace = check()
                self.assertEqual(list(second["blocked_files"]),["Main.lean"])
                self.assertGreater(author_feedback.direct_timing(work,project,trace,"Main.lean"),0.)
                right.write_text("def b := true\n")
                last, trace = check()
                self.assertTrue(last["ok"])
                self.assertEqual(last["cached_modules"],3)
                self.assertGreater(author_feedback.direct_timing(work,project,trace,"Main.lean"),0.)
