"""Test worker-facing checks without launching a model or resuming a paper."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mathpaperverifier import cli, project
from mathpaperverifier.components import compact_judgments, review_transport as transport
from mathpaperverifier.components.codex import CodexExec
from mathpaperverifier.core import disputes, policy
from mathpaperverifier.core.contracts import ContractError, Result, write_json


class FirstDelivery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()
        (self.work / "paper.tex").write_text("Synthetic input")
        self.request = {"title": "Synthetic", "source_root": str(self.work), "entrypoint": "paper.tex"}

    def command(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(list(args))
        return rc, json.loads((err if rc else out).getvalue())

    def test_default_one_model_one_effort_without_changing_desktop(self):
        raw = {**self.request, "codex": {"model": None, "profile": None}}
        settings = project.normalized_request(raw)
        self.assertEqual(settings, project.normalized_request(settings))
        worker = CodexExec(settings["codex"])
        worker.settings_root = self.work
        config = self.work / "config.toml"
        original = 'model = "other"\nmodel_reasoning_effort = "low"\n[features]\nmulti_agent = true\n'
        config.write_text(original)
        argv = worker.launch_options()
        self.assertEqual(argv.count("--model"), 1)
        self.assertEqual(argv[argv.index("--model")+1], "gpt-6.2-sol")
        self.assertEqual([v for v in argv if v.startswith("model")], ['model_reasoning_effort="high"'])
        self.assertIn("--ignore-user-config", argv)
        self.assertTrue(any("multi_agent" in v for v in argv))
        self.assertEqual(config.read_text(), original)
        self.assertIsNone(raw["codex"]["model"])

    def test_overrides_and_old_snapshot(self):
        for options, expected in [
            ({"reasoning_effort":"max"}, ["--model","gpt-6.2-sol","--config",'model_reasoning_effort="max"']),
            ({"model":"other"}, ["--model","other"]),
            ({"profile":"research"}, ["--profile","research"]),
            ({"model":"other","reasoning_effort":"low"}, ["--model","other","--config",'model_reasoning_effort="low"']),
        ]:
            with self.subTest(options=options):
                self.assertEqual(CodexExec(project.new_codex_options(options)).launch_options(), expected)
        worker = CodexExec(project.new_codex_options({"profile":"p"}))
        worker.settings_root = self.work
        (self.work / "config.toml").write_text('model = "original"')
        (self.work / "p.config.toml").write_text('model = "profile-model"\nmodel_reasoning_effort = "high"')
        self.assertIn('model="profile-model"', worker.launch_options())
        self.assertIn('model_reasoning_effort="high"', worker.launch_options())
        old = CodexExec({"model":None, "reasoning_effort":None})
        old.settings_root = self.work
        self.assertIn('model="original"', old.launch_options())
        (self.work / "config.toml").write_text('model="old"\n[profiles.p]\nmodel="inline"\nmodel_reasoning_effort="low"')
        self.assertIn('model="profile-model"', worker.launch_options())
        (self.work / "p.config.toml").write_text("")
        self.assertIn('model="inline"', worker.launch_options())
        self.assertIn('model_reasoning_effort="low"', worker.launch_options())
        with self.assertRaises(ContractError):
            project.normalized_request({**self.request,"codex":None})

    def test_plan_is_read_only_and_honors_both_caps(self):
        for cpu, expected in [(None,3), (2,3), (6,6), (24,8)]:
            with patch.object(project.os, "process_cpu_count", return_value=cpu, create=True):
                self.assertEqual(project.fresh_capacity(), expected)
        source = self.work / "input.json"
        fresh = {**self.request, "lean_project":str(self.work), "fresh_manuscript":True}
        write_json(source, fresh)
        with patch.object(project, "fresh_capacity", return_value=8), patch.object(cli,"create") as start:
            rc, plan = self.command("plan","--request",str(source))
            self.assertEqual(rc,0)
            self.assertFalse(plan["launched"])
            self.assertEqual(plan["codex"]["reasoning_effort"],"high")
            self.assertEqual((plan["workers"],plan["review_parallelism"]),(8,6))
            self.assertTrue(plan["parallel_statement_review"])
            self.assertGreater(plan["local_evidence_workers"],0)
            self.assertEqual(plan["author_mode"],"continuous")
            limited = project.normalized_request({**fresh, "workers":5, "process_workers":3})
            self.assertEqual((limited["workers"],limited["review_parallelism"],limited["local_evidence_workers"]),(5,1,0))
            start.assert_not_called()

    def test_early_literature_does_not_need_local_lean_authors(self):
        class ObservedPlan(Exception):
            pass
        fresh = {**self.request, "lean_project":str(self.work), "fresh_manuscript":True,
                 "local_evidence_workers":0, "workers":5, "codex":{"executable":"/usr/bin/false"}}
        for options, expected in (({}, "codex.exec"), ({"workers":4},None),
                                  ({"process_workers":4},None), ({"check_novelty":False},None),
                                  ({"early_citation_sources":False},None)):
            with patch.object(project, "paper_tasks", side_effect=ObservedPlan) as plan:
                with self.assertRaises(ObservedPlan):
                    project.create({**fresh, **options}, self.work.parent / (self.work.name + "-unlaunched"))
                self.assertEqual(plan.call_args.kwargs["literature_drafter"],expected)

    def test_graph_mixed_coverage_reports_all_missing_and_duplicate_aliases(self):
        index = transport.checklist({("T","inventory"), ("census:T","coverage"), ("D","inventory")})
        write_json(self.work / "request.json", {"task":{"role":"graph_review"}})
        write_json(self.work / "review-index.json",index)
        write_json(self.work / "review-template.json",{"checks":index["rows"],"matches":[]})
        payload = {"verdict":"passed","checks":[[1,"valid","A"],[1,"valid","B"],[90,"valid","C"]],
                   "checklist_sha256":index["sha256"],"census_matches":[[3,"valid","D","T",[],None]],
                   "findings":[],"proof_assessments":[],"repair_decisions":[],"reason":"Synthetic."}
        write_json(self.work / "candidate.json",payload)
        rc, details = self.command("preflight-graph-review",str(self.work),"candidate.json")
        self.assertEqual(rc,2)
        self.assertEqual((details["missing_ids"], details["repeated_ids"], details["unexpected_ids"]),([2],[1],[90]))
        self.assertFalse(details["publication"])
        with self.assertRaises(transport.ChecklistError):
            transport.preview_rows({**payload,"checklist_sha256":"stale"},index)
        transport.preview_rows({"checks":[],"checklist_sha256":index["sha256"],"confirmed_dependency_groups":[{}]},index)
        with self.assertRaises(transport.ChecklistError):
            transport.preview_expanded([("T","type"),("T","type")],{("T","type"),("U","type")})

    def test_blind_preview_binds_actual_packet_and_warns_without_judging(self):
        packet = {"nodes":{"left":{"statement":"P.left"},"right":{"statement":"P.right"}},
                  "local_goals":{"aux":{"goal":"P.bound"}}, "signature":{"raw":"compiler evidence"}}
        table = compact_judgments.translation_table(packet, named=True)
        write_json(self.work / "lean-only-packet.json",{**packet,"signature":{}})
        write_json(self.work / "lean-signature-full.json",packet["signature"])
        write_json(self.work / "translation-index.json",table)
        candidate = {"packet_sha256":table["sha256"],"readings":[["left","formula"],["right","formula"],["bound","bound"]]}
        def run():
            write_json(self.work / "candidate.json",candidate)
            return self.command("preflight-translation",str(self.work),"candidate.json")
        rc, complete = run()
        self.assertEqual(rc,0)
        self.assertFalse(complete["publication"])
        self.assertEqual(complete["inspect_identical_readings"],[["P.left","P.right"]])
        candidate["readings"][0][0] = "bound"
        rc, missing = run()
        self.assertEqual((rc,missing["missing"],missing["repeated"]),(2,["left"],["bound"]))
        write_json(self.work / "lean-signature-full.json",{"raw":"changed"})
        self.assertIn("disagree",run()[1]["error"])

    def test_prior_and_citation_owners_are_scoped(self):
        owners = policy.finding_owners({"contributions":[{"id":"C","nodes":["T"]}],
            "citation_uses":[{"id":"U","node":"T"},{"id":"V","node":"D"}]},
            {"claims":[{"id":"C","priors":[{"id":"P"},{"id":"Q"}]}]},
            {("C/P","prior_statement"),("U","citation_scope")}, citations=True)
        prior = {"component":"prior:C/P","scope":"contribution","kind":"literature","contribution":"C","node":"T"}
        use = {"scope":"citation","use":"U","node":"T"}
        self.assertEqual(policy.finding_errors([prior,use],owners),[])
        self.assertEqual(len(policy.finding_errors([{**prior,"node":"D"},{**use,"use":"V","node":"D"},
            {**prior,"component":"prior:C/Q"},{**use,"node":"D"}],owners)),4)

    def test_report_does_not_replace_a_node_by_a_same_named_problem_or_revision(self):
        from mathpaperverifier.components import scheduled_review
        def source(data):
            return {"result":{"data":data}}
        item = "P/one"
        raw = {"inventory":source({"nodes":[{"id":item,"proof_steps":[]}], "contributions":[],
                                    "problems":[{"id":"P","parts":[{"id":"one","nodes":[item]}]}]}),
               "citation_checks":source({}), "literature":source({"claims":[]}),
               "proof_review":source({"proof_assessments":[],"findings":[]}),
               "report_draft":source({"interface_revisions":[{"id":item,"node":item}]})}
        rows = {(item,k) for k in ("problem_scope","interface_revision","final")}
        with patch.object(scheduled_review, "rows_for", return_value=rows):
            units = scheduled_review.evidence_units("report",raw)
        self.assertEqual(len(units),3)
        matched = {row["rows"][0][1]:row["evidence"] for row in units.values()}
        self.assertIn("part",matched["problem_scope"])
        self.assertIn("original",matched["final"])
        self.assertIn("node",matched["interface_revision"])

    def test_adjudication_preflight_cannot_issue_clearance(self):
        prior = {"attempt":"original","issues":[{"id":"A","target":["T","type"]}]}
        review = {"checks":[{"item":"T","aspect":"type","decision":"valid"}],"verdict":"passed"}
        decision = {"id":"A","decision":"resolved","evidence":"source","reason":"matches","effect":"none"}
        answer = {"attempt":"original","decisions":[decision]}
        write_json(self.work / "dispute-request.json",prior)
        request = {"adjudication":{"attempt":"original"}}
        def preview():
            return transport.preview_decisions(self.work,request,review,{"ok":True,"publication":False})
        self.assertFalse(preview()["ok"])
        write_json(self.work / "adjudication.json",answer)
        self.assertEqual(preview(),{"ok":True,"publication":False})
        with self.assertRaises(ContractError):
            disputes.validate_answer(answer,prior,Result(review))
        write_json(self.work / "adjudication.json",{**answer,"decisions":[{**decision,"decision":"unresolved"}]})
        self.assertFalse(preview()["ok"])

    def test_disputed_step_must_have_its_own_proof_finding(self):
        prior = {"attempt":"old","issues":[{"id":"q","target":["T/group/step/2","original_step"]}]}
        answer = {"attempt":"old","decisions":[{"id":"q","decision":"confirmed_finding","reason":"why",
                                                "effect":"open","evidence":"p. 2"}]}
        finding = {"node":"T/group","kind":"proof","scope":"proof_step","step":"step/2"}
        review = {"checks":[{"item":"T/group/step/2","aspect":"original_step","decision":"invalid"}],
                  "verdict":"completed_with_findings", "findings":[finding]}
        disputes.validate_decisions(answer, prior, review)
        for wrong in ({"step":"step/1"},{"step":None},{"kind":"literature"},{"scope":"contribution"}):
            with self.assertRaises(ContractError):
                disputes.validate_decisions(answer,prior,{**review,"findings":[{**finding,**wrong}]})

    def test_unresolved_or_incomplete_interface_decision_cannot_pass_preview(self):
        for submitted in ([], [{"id":"X","classification":"unresolved"}]):
            with self.assertRaises(ContractError):
                policy.validate_interface_decisions({"verdict":"passed","interface_revision_decisions":submitted},{"X"})
        owners = policy.finding_owners({"citation_uses":[{"id":"A","node":"M"}]}, {}, {("A","citation")})
        self.assertTrue(policy.finding_errors([{"kind":"citation","scope":"source","use":"A","node":"N"}], owners))
