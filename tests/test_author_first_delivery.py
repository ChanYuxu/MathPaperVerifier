"""Real Lean draft checks and read-only diagnostic replay. No formal verdicts."""
from pathlib import Path
from io import StringIO
from tempfile import TemporaryDirectory
from unittest import TestCase
from types import SimpleNamespace
from unittest.mock import patch

from test_author_requests import fixture
from mathpaperverifier.components import author_compiler, author_feedback
from mathpaperverifier.components.author_requests import DraftRequest
from mathpaperverifier.core.contracts import ContractError, ProcessFailure, load_json, write_json


class FirstDeliveryTest(TestCase):
    def test_uncertain_layout_never_calls_unrelated_modules_prerequisites(self):
        request = SimpleNamespace(direct=True,blocked_import=None,target_imports={"Main.Core"},
                                  modules={"Main":"Main.lean","Main.Core":"Main/Core.lean",
                                           "Extra":"Extra.lean"})
        self.assertEqual(author_feedback.import_failure(request,{"argv":["lean","Extra.lean"]}),{})
        self.assertEqual(author_feedback.import_failure(request,{"argv":["lean","Main/Core.lean"]})
                         ["failed_import"],"Main/Core.lean")

    def test_timing_requires_actual_coauthor_job_count(self):
        with TemporaryDirectory() as d:
            work = Path(d).resolve()
            project = fixture(work)
            write_json(work/"evidence-plan.json",{"basis":{"lean_sha256":"test"}})
            author_compiler.prepare(work,project,30,lambda:False)
            request = DraftRequest(work,project,60,relative="Main.lean")
            request.build(work/"author-feedback"/("a"*32))
            row = {"ok":True,"build_reused":False,"direct_modules":request.direct_reports,
                   "receipt":request.direct_reports[-1]["path"]}
            self.assertGreater(author_feedback.direct_timing(work,project,row,"Main.lean"),0.)
            receipt = work/row["receipt"]
            data = load_json(receipt)
            data["argv"].remove("-j2")
            write_json(receipt,data)
            with self.assertRaisesRegex(ContractError,"Unmatched direct compiler"):
                author_feedback.direct_timing(work,project,row,"Main.lean")

    def test_one_progress_notice_for_slow_import_preserves_stop_and_stdout(self):
        stopped = False
        poll = author_compiler.progress_check(lambda:stopped,author_feedback.slow_feedback,
                                              "Main/Core.lean",threshold=0)
        with patch("sys.stderr",StringIO()) as err, patch("sys.stdout",StringIO()) as out:
            self.assertFalse(poll())
            self.assertFalse(poll())
            stopped = True
            self.assertTrue(poll())
            self.assertEqual(out.getvalue(),"")
            self.assertEqual(err.getvalue().count("--once Main/Core.lean"),1)

    def test_changed_external_products_and_removed_local_source_cannot_reuse_old_layout(self):
        with TemporaryDirectory() as d:
            work = Path(d).resolve()
            project = fixture(work)
            shared = work/"shared"
            shared.mkdir()
            local = project/".lake/build/lib/lean"
            local.mkdir(parents=True)
            request = SimpleNamespace(direct={"paths":[str(local),str(shared)]}, project=project)
            def bind():
                return author_compiler.external_product(request,"External")
            self.assertIsNone(bind())
            (shared/"External.olean").write_bytes(b"old")
            initial = bind()
            (shared/"External.olean").write_bytes(b"new")
            self.assertNotEqual(initial,bind())
            (local/"External.olean").write_bytes(b"orphaned")
            with self.assertRaisesRegex(ContractError,"no current source"):
                bind()

    def test_external_seed_uses_one_exact_product_and_rejects_ambiguity(self):
        from mathpaperverifier.core.files import file_binding
        with TemporaryDirectory() as d:
            root = Path(d).resolve()
            origin = fixture(root)
            path = origin / "Main/Core.lean"
            path.write_text("import External\n")
            source = {"Main/Core.lean":file_binding(path)["sha256"]}
            lean = root / "toolchain/bin/lean"
            def seed():
                return author_compiler.seed_dependencies(origin,source,lean)
            self.assertEqual(seed(),{})
            for key in ("one","two"):
                base = origin / ".lake/packages" / key / ".lake/build/lib/lean"
                base.mkdir(parents=True)
                product = base / "External.olean"
                product.write_bytes(b"old")
                if key == "one":
                    original = seed()
                    self.assertIn("External",original["Main/Core.lean"])
                    product.write_bytes(b"new")
                    self.assertNotEqual(seed(),original)
            self.assertEqual(seed(),{})

    def test_wider_build_reports_the_requested_target_and_identifies_foreign_failures(self):
        from mathpaperverifier.components import author_requests
        with TemporaryDirectory() as d:
            work = Path(d).resolve()
            project = fixture(work)
            other = project / "Main/Unused.lean"
            other.write_text("import Main\nexample : someClaim := localProof\n")
            author_compiler.prepare(work,project,30,lambda:False)
            with patch.object(author_requests,"exact_imports",return_value=None):
                request = DraftRequest(work,project,60,relative="Main/Core.lean")
                folder, record, _ = request.build(work / "result")
                self.assertEqual(record["argv"][-1],"Main/Core.lean")
                self.assertEqual(folder,work/"result")
                other.write_text("import Main\nexample : False := rfl\n")
                request = DraftRequest(work,project,60,relative="Main/Core.lean")
                with self.assertRaises(ProcessFailure):
                    request.build(work/"failed")
                report = author_feedback.failure_location(request,load_json(request.failed_directory/"receipt.json"))
                self.assertEqual(report["failed_scope_file"],"Main/Unused.lean")
                self.assertNotIn("failed_import",report)

    def test_project_copy_cannot_borrow_another_author_compiler(self):
        with TemporaryDirectory() as d:
            work = Path(d).resolve()
            first = fixture(work/"one")
            second = fixture(work/"two")
            plan = author_compiler.prepare(work/"one",first,30,lambda:False)
            write_json(work/"two"/author_compiler.PATH,plan)
            with self.assertRaisesRegex(ContractError,"environment or build controls changed"):
                DraftRequest(work/"two",second,60,relative="Main.lean")

    def test_error_locations_visible_after_many_linter_messages_and_large_proofs(self):
        with TemporaryDirectory() as d:
            folder = Path(d)
            errors = [f"Main.lean:{i}:4: error(lean.unknownIdentifier): unknown identifier lemma{i}"
                      for i in range(23)]
            text = "warning: unused variable\n"*21 + ("\n" + "  proof term\n"*20).join(errors)
            (folder/"stdout.jsonl").write_text(text)
            (folder/"stderr.txt").write_text("")
            result = author_feedback.diagnostic_packet(folder)
            self.assertEqual((result["diagnostic_count"],result["error_count"]), (44,23))
            self.assertEqual([s.splitlines()[0] for s in result["diagnostics"]],errors[:12])
            self.assertEqual(result["additional_errors"],errors[12:])
            self.assertEqual((folder/"stdout.jsonl").read_text(),text)
            (folder/"stderr.txt").write_text("error: build failed\n"*100)
            many = author_feedback.diagnostic_packet(folder)
            self.assertEqual(len(many["additional_errors"]),48)
            self.assertEqual(many["further_errors_in_log"],63)

    def test_mixed_resource_error_always_retries_even_after_ordinary_source_diagnostic(self):
        with TemporaryDirectory() as d:
            folder = Path(d).resolve()
            argv = ["lean","Main.lean"]
            write_json(folder/"receipt.json",dict(argv=argv,cwd=str(folder),exit_code=1,
                       ended=100.,timeout=False,interrupted=False))
            stdout = folder/"stdout.jsonl"
            stderr = folder/"stderr.txt"
            def eligible():
                return author_compiler.source_error(folder,argv,folder,recent=False)
            for error in ("typeclass instance problem is stuck", "failed to elaborate eliminator",
                          "failed to synthesize instance", "Tactic `rfl` failed: The left-hand side"):
                stdout.write_text("Main.lean:22:1: error: "+error+"\n")
                stderr.write_text("")
                self.assertTrue(eligible())
                stderr.write_text("out of memory\n")
                self.assertFalse(eligible())
                stderr.write_text("")
                stdout.write_text(stdout.read_text()+"(deterministic) timeout at typeclass\n")
                self.assertFalse(eligible())

    def test_new_section_reuses_only_unchanged_import_chain_with_intact_products_and_receipts(self):
        with TemporaryDirectory() as d:
            work = Path(d).resolve()
            project = fixture(work)
            author_compiler.prepare(work,project,30,lambda:False)
            def check(relative, name):
                request = DraftRequest(work,project,60,relative=relative)
                request.build(work/name)
                return request
            initial = check("Main.lean","first")
            self.assertEqual(initial.direct_hits,0)
            (project/"Main/Next.lean").write_text("import Main\nexample : someClaim := localProof\n")
            second = check("Main/Next.lean","second")
            self.assertEqual(second.direct_hits,2)
            self.assertEqual([r["reused"] for r in second.direct_reports],[True,True,False])
            self.assertEqual(load_json(work/second.direct_reports[-1]["path"])["argv"][-1],"Main/Next.lean")
            (work/"first/stderr.txt").write_text("invalidated audit trail")
            self.assertEqual(check("Main/Next.lean","third").direct_hits,2)
            (project/"Main/Core.lean").write_text("def someClaim : Prop := False\n")
            with self.assertRaises(ProcessFailure):
                check("Main/Next.lean","fourth")

    def test_fresh_import_failure_and_cached_diagnostic_distinguish_requested_file(self):
        with TemporaryDirectory() as d:
            run = Path(d).resolve()
            work = run/"work"/"test"
            project = fixture(work)
            write_json(run/"request.json",{"command_timeout_seconds":60})
            write_json(work/"controller-context.json",{"task":{"role":"proofs","id":"proof"}})
            write_json(work/"author-checklist.json",{"nodes":[{"file":"Main.lean","id":"theorem"},
                                                              {"file":"Main/Core.lean","id":"definition"}]})
            author_compiler.prepare(work,project,30,lambda:False)
            (project/"Main/Core.lean").write_text("def someClaim : Prop := unknownFact\n")
            with patch.object(author_feedback,"Store") as store:
                store.return_value.attempt_current.return_value = True
                first = author_feedback.check_author_file(run,"test","Main.lean")
                second = author_feedback.check_author_file(run,"test","Main.lean")
                self.assertEqual((first["status"], second["status"]), ("failed","blocked_import"))
                self.assertFalse(first["previous_diagnostic"])
                self.assertTrue(second["previous_diagnostic"])
                for result in (first,second):
                    self.assertFalse(result["ok"] or result["target_compiled"])
                    self.assertEqual(result["failed_import"],"Main/Core.lean")
                    self.assertEqual(result["assigned_items"][0]["node"],"theorem")
                    self.assertEqual(result["import_items"][0]["node"],"definition")
                self.assertEqual(first["receipt"],second["receipt"])
