"""Development checks may coalesce, never authorize a formal project verdict."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from mathpaperverifier.components.author_dependencies import (
    checked_rows, extraction_key, imported_parts, read_dependencies,
)
from mathpaperverifier.components.author_requests import DraftRequest, scope
from mathpaperverifier.components.author_feedback import check_author_file
from mathpaperverifier.core.contracts import ContractError, Interrupted, ProcessFailure, load_json, write_json


def fixture(work):
    project = work / "project"
    (project / "Main").mkdir(parents=True)
    (project / "lean-toolchain").write_text("leanprover/lean4:v4.32.0\n")
    (project / "lakefile.toml").write_text('name = "draft"\n[[lean_lib]]\nname = "Main"\n')
    write_json(project / "lake-manifest.json", {"version": "1.1.0", "packagesDir": ".lake/packages",
                                                "packages": [], "name": "draft", "lakeDir": ".lake"})
    (project / "Main/Core.lean").write_text("def someClaim : Prop := 1 = 1\n")
    (project / "Main/Unused.lean").write_text("!! never compiles on purpose !!\n")
    (project / "Main.lean").write_text("import Main.Core\ntheorem localProof : someClaim := rfl\ndef number := 4\n")
    return project


class ScopeTest(unittest.TestCase):
    def test_scratch_busy_timeout_and_path_are_not_build_receipts(self):
        import io
        from mathpaperverifier.components.author_probe import experiment, quick, project_key
        from mathpaperverifier.core.contracts import digest
        with TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            project = work/"project"
            project.mkdir()
            self.assertEqual(project_key(project), digest(["direct-build", str(project)]))
            with experiment(work, project):
                with self.assertRaises(BlockingIOError), experiment(work, project):
                    self.fail("A concurrent probe raced local compilation")
            with experiment(work, project):
                self.assertFalse(list(work.rglob("receipt.json")))
            with self.assertRaises(ValueError), experiment(work, work):
                self.fail("Wrong project")
            with (patch("subprocess.run",side_effect=subprocess.TimeoutExpired(["lean"],30)) as run,
                  patch("sys.stderr",new_callable=io.StringIO) as stream):
                self.assertEqual(quick(["lean"],{}),124)
                self.assertEqual(run.call_args.args[0],["lean","-j2","--stdin"])
                self.assertIn("No verdict",stream.getvalue())

    def test_edit_diagnostics_prefer_one_available_tool(self):
        from mathpaperverifier.components.author_compiler import feedback_policy
        request = {"lean_feedback":{"purpose":"editor tools"}}
        self.assertEqual(feedback_policy(request),"lean_build")
        self.assertEqual(request["lean_feedback"]["purpose"],"editor tools")
        request["author_compiler"] = "compiler ready"
        self.assertEqual(feedback_policy(request),"lean_build,lean_diagnostic_messages")
        self.assertIn("goal inspection",request["lean_feedback"]["purpose"])

    def test_tagged_errors_precede_linter_warnings_and_keep_full_log(self):
        from mathpaperverifier.components.author_feedback import focused_messages
        with TemporaryDirectory() as d:
            p = Path(d)
            text = "warning: unused variable\n"*22 + "Main.lean:4:9: error(lean.unknownIdentifier): unknown name\n  example\n"
            (p/"stdout.jsonl").write_text(text)
            (p/"stderr.txt").write_text("error: build failed\n")
            count, messages = focused_messages(p, limit=3)
            self.assertEqual(count, 24)
            self.assertIn("unknown name\n  example", messages[0])
            self.assertEqual(len(messages), 3)
            self.assertEqual((p/"stdout.jsonl").read_text(), text)

    def test_imports_declaration_roots_and_ambiguous_header(self):
        with TemporaryDirectory() as d:
            project = fixture(Path(d))
            modules = {"Main": "Main.lean", "Main.Core": "Main/Core.lean", "Main.Unused": "Main/Unused.lean"}
            self.assertEqual(set(scope(project, modules, ["Main"])), {"Main", "Main.Core"})
            self.assertEqual(set(scope(project, modules, ["Main.Core"], ["localProof"])), {"Main", "Main.Core"})
            self.assertEqual(scope(project, modules, ["Main.Core"], ["implicitField"]), modules)
            with self.assertRaisesRegex(ContractError, "absent"):
                scope(project, modules, ["Missing"])
            (project / "Main.lean").write_text("public import all Main.Core\n-- import Main.Unused\n")
            self.assertEqual(set(scope(project, modules, ["Main"])), {"Main", "Main.Core"})
            (project / "Main.lean").write_text("import Main.Core Main.Unused\n")
            self.assertEqual(scope(project, modules, ["Main"]), modules)

    def test_compiler_imported_extra_local_module(self):
        request = SimpleNamespace(modules={"Current": "Current.lean"},
                                  layout={"Current": "Current.lean", "Other": "Other.lean"})
        with self.assertRaisesRegex(ContractError, "unexpected local"):
            checked_rows({"extractor_schema": "pmr-lean-environment-raw/1",
                          "requested_modules": ["Current"], "actual_imported_modules": ["Other", "Current"]},
                         request, [])

    def test_changed_external_parts_even_after_restoring_modification_time(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "External.olean"
            path.write_bytes(b"module")
            request = SimpleNamespace(project=Path(d), modules={})
            raw = {"actual_imported_modules": ["External"], "draft_local_paths": [],
                   "external_module_paths": [["External", str(path)]]}
            before = imported_parts(raw, request)
            mtime = path.stat().st_mtime_ns
            new = Path(d) / "replacement"
            new.write_bytes(b"XXXXXX")
            os.utime(new, ns=(mtime, mtime))
            new.replace(path)
            changed = imported_parts(raw, request)
            self.assertNotEqual(before, changed)
            path.with_suffix(".ir").write_bytes(b"extra")
            self.assertNotEqual(changed, imported_parts(raw, request))
            with self.assertRaisesRegex(ContractError, "Unbound external"):
                imported_parts({**raw, "external_module_paths": []}, request)


@unittest.skipUnless((Path.home() / ".elan/toolchains/leanprover--lean4---v4.32.0/bin/lean").is_file(),
                     "Pinned Lean fixture unavailable")
class DraftRequestTest(unittest.TestCase):
    def test_draft_snapshots_bind_other_sources_products_and_project_controls(self):
        from mathpaperverifier.components import author_compiler, author_watch
        with TemporaryDirectory() as d:
            root = fixture(Path(d).resolve())
            plan = author_compiler.settings(root)
            edited = root/"Main/Core.lean"
            def state():
                return author_watch.fingerprint(root,plan,edited)
            first = state()
            edited.write_text("example : True := trivial\n")
            self.assertEqual(first,state())
            (root/"Main/Unused.lean").write_text("example : True := trivial\n")
            second = state()
            self.assertNotEqual(first,second)
            built = root/".lake/build/lib/lean/Main.olean.private"
            built.parent.mkdir(parents=True)
            built.write_bytes(b"data")
            self.assertNotEqual(second,state())
            before = state()
            stamp = built.stat().st_mtime_ns
            built.write_bytes(b"edit")
            os.utime(built, ns=(stamp,stamp))
            self.assertNotEqual(before,state())
            (root/"lakefile.toml").write_text("")
            with self.assertRaisesRegex(ValueError,"configuration changed"):
                state()

    def test_slow_edit_trace_ends_on_timeout_changes_or_invalid_reply(self):
        import io
        from queue import Queue
        from mathpaperverifier.components.author_watch import dispatch
        def run(interrupted=False, timeout=1, value=None):
            stream = Queue()
            process = SimpleNamespace(stdin=io.StringIO())
            stream.put('MPV-DRAFT '+json.dumps(value)+'\n')
            return dispatch((process,stream),"#check Nat","X.lean",lambda:interrupted,timeout=timeout)
        self.assertIsNone(run(True))
        self.assertIsNone(run(timeout=-1))
        for bad in ([],{"kind":"finished","imported":True,"errors":False}):
            with self.assertRaisesRegex(ValueError,"Malformed draft"):
                run(value=bad)
        finished = {"kind":"finished","imported":True,"errors":3}
        self.assertEqual(run(value=finished),finished)

    def test_foreground_lean_snapshots_recheck_edits_without_writing_products(self):
        from mathpaperverifier.components import author_compiler
        import time
        with TemporaryDirectory() as d:
            work = Path(d).resolve()
            project = fixture(work)
            target = project/"Main/Core.lean"
            target.write_text("def n : Nat := 0\ntheorem mainResult : n = 1 := rfl\n")
            author_compiler.prepare(work,project,30,lambda:False)
            command = [sys.executable,str(work/"mpv_probe.py")]
            once = subprocess.run(command+["--once","Main/Core.lean"],cwd=work,input="",text=True,
                                  capture_output=True,timeout=25)
            self.assertEqual(once.returncode,1,once.stdout+once.stderr)
            self.assertIn("Main/Core.lean:2:",once.stdout)
            self.assertRegex(once.stdout,r"[1-9]\d* errors")
            self.assertNotIn("Waiting up to",once.stdout)
            def changed(path):
                return path.read_text().replace("n = 1","n = 0")
            output = work/"watch.log"
            with output.open("w") as log, subprocess.Popen(
                    command+["--watch","Main/Core.lean"],cwd=work,stdin=subprocess.DEVNULL,
                    stdout=log,stderr=subprocess.STDOUT) as child:
                try:
                    until = time.monotonic()+28
                    while time.monotonic()<until and child.poll() is None and "Waiting up to" not in output.read_text():
                        time.sleep(.1)
                    self.assertIn("Waiting up to",output.read_text(),output.read_text())
                    target.write_text(changed(target))
                    self.assertEqual(child.wait(timeout=25),0,output.read_text())
                finally:
                    if child.poll() is None:
                        child.terminate()
            recorded = output.read_text()
            self.assertIn("Draft input 2",recorded)
            self.assertIn("0 errors",recorded)
            self.assertNotIn("1 errors",recorded.split("Draft input 2")[-1])
            self.assertFalse(list(project.rglob("*.olean")))
            self.assertFalse((work/"author-feedback").exists())
            for path in ("../outside.lean","/tmp/Bad.lean",".lake/Test.lean","Main/../Main.lean"):
                result = subprocess.run(command+["--watch",path],cwd=work,input="",text=True,
                                        capture_output=True,timeout=10)
                self.assertNotEqual(result.returncode,0)
            marker = work/".runtime/AuthorFrontend.lean"
            marker.write_text(marker.read_text()+"\n")
            edited = subprocess.run(command+["--trace"],cwd=work,input="#check Nat\n",text=True,
                                    capture_output=True,timeout=10)
            self.assertNotEqual(edited.returncode,0)
            self.assertIn("frontend changed",edited.stderr)

    def test_changed_importer_keeps_exact_prerequisite_but_invalidates_batch(self):
        from mathpaperverifier.components import author_compiler
        from mathpaperverifier.runtime.process import execute
        with TemporaryDirectory() as d:
            work = Path(d).resolve()
            project = fixture(work)
            author_compiler.prepare(work,project,30,lambda:False)
            calls = []
            def compile_while_editing(argv, *args, **kw):
                calls.append(argv[-1])
                if argv[-1]=="Main/Core.lean":
                    with (project/"Main.lean").open("a") as stream:
                        stream.write("-- next edit\n")
                    self.assertFalse(kw["cancelled"]())
                return execute(argv,*args,**kw)
            with patch("mathpaperverifier.components.author_compiler.execute",side_effect=compile_while_editing):
                first = DraftRequest(work,project,40,relative="Main.lean")
                with self.assertRaises(ContractError):
                    first.build(work/"initial")
                self.assertTrue(first.changed)
                self.assertEqual(calls,["Main/Core.lean"])
                second = DraftRequest(work,project,40,relative="Main.lean")
                second.build(work/"retry")
                self.assertEqual(calls,["Main/Core.lean","Main.lean"])
                self.assertEqual(second.direct_hits,1)
                with self.assertRaises(ContractError):
                    with second.compiling("Main.Core",prerequisite=True) as stopped:
                        (project/"Main/Core.lean").write_text("-- changed import itself\n")
                        self.assertTrue(stopped())

    def test_blocked_import_reports_prior_error_without_fake_compilation_or_credit(self):
        from mathpaperverifier.components import author_compiler, author_feedback
        with TemporaryDirectory() as d:
            run = Path(d).resolve()
            work = run/"work"/"test"
            project = fixture(work)
            write_json(run/"request.json", {"command_timeout_seconds": 60})
            write_json(work/"controller-context.json", {"task":{"role":"proofs","id":"proof"}})
            author_compiler.prepare(work, project, 30, lambda:False)
            source = project / "Main/Core.lean"
            correct = source.read_text()
            source.write_text("def someClaim : Prop := missingClaim\n")
            checks = []
            monitor = SimpleNamespace(work=work, emit=lambda kind,row: checks.append((kind,row)))
            seen = set()
            def check(file="Main.lean"):
                row = check_author_file(run, "test", file)
                author_feedback.observe_file_checks(monitor, seen)
                return row
            with patch("mathpaperverifier.components.author_feedback.Store") as store:
                store.return_value.attempt_current.return_value = True
                original = check("Main/Core.lean")
                self.assertEqual(original["status"], "failed")
                with (project/"Main.lean").open("a") as stream:
                    stream.write("def harmlessEdit := 7\n")
                with patch.object(author_compiler, "execute", side_effect=AssertionError("duplicate process")):
                    blocked = check()
                self.assertEqual(blocked["status"], "blocked_import")
                self.assertFalse(blocked["ok"] or blocked["target_compiled"] or blocked["build_reused"])
                self.assertEqual(blocked["receipt"], original["receipt"])
                self.assertEqual(blocked["diagnostics"], original["diagnostics"])
                self.assertEqual(checks[-1][0], "author_import_blocked")
                self.assertEqual(checks[-1][1]["build_seconds"], 0.)
                forced = check("Main/Core.lean")
                self.assertNotEqual(forced["receipt"], original["receipt"])
                self.assertEqual(forced["status"], "failed")
                with patch.object(author_compiler,"IMPORT_DIAGNOSTIC_SECONDS",0):
                    expired = check()
                self.assertEqual(expired["status"],"failed")
                self.assertNotEqual(expired["receipt"],forced["receipt"])
                (work/forced["full_log"]).write_text("edited failure log")
                damaged = check()
                self.assertEqual(damaged["status"],"failed")
                self.assertNotEqual(damaged["receipt"], forced["receipt"])
                revised_receipt = work/damaged["receipt"]
                write_json(revised_receipt, {**load_json(revised_receipt), "timeout": True})
                self.assertEqual(check()["status"],"failed")
                source.write_text(correct)
                self.assertTrue(check()["ok"])
                self.assertTrue(check()["build_reused"])
                self.assertEqual(checks[-1][0], "author_file_check")

    def test_unrelated_io_and_resource_errors_are_not_source_diagnostics(self):
        from mathpaperverifier.components.author_compiler import source_error
        with TemporaryDirectory() as d:
            folder = Path(d).resolve()
            argv = ["lean", "Main.lean"]
            record = dict(argv=argv, cwd=str(folder), exit_code=1, ended=10., timeout=False, interrupted=False)
            write_json(folder/"receipt.json", record)
            for line in ("object file missing", "deterministic timeout", "out of memory", "internal exception"):
                (folder/"stdout.jsonl").write_text("Main.lean:1:1: error: "+line)
                self.assertFalse(source_error(folder, argv, folder, recent=False))
            (folder/"stdout.jsonl").write_text("Main.lean:2:0: error: Unexpected name")
            self.assertTrue(source_error(folder, argv, folder, recent=False))
            for edits in ({"exit_code":0}, {"timeout":True}, {"interrupted":True}, {"ended":None},
                          {"cwd":"another"}, {"argv":["different"]}):
                write_json(folder/"receipt.json", {**record, **edits})
                self.assertFalse(source_error(folder, argv, folder, recent=False))

    def test_prepared_products_only_skip_exact_imports_inside_the_draft(self):
        from mathpaperverifier.components import author_compiler
        from mathpaperverifier.core.files import freeze_tree,tree_manifest
        from mathpaperverifier.core.contracts import digest
        from mathpaperverifier.components.lean import tools_for
        with TemporaryDirectory() as d:
            root = Path(d).resolve()
            shared = root/"dependencies"
            shared.mkdir()
            origin = fixture(root/"source")
            work = root/"branch"
            project = work/"project"
            (origin/".lake").mkdir()
            (origin/".lake/packages").symlink_to(shared)
            _,lake = tools_for(origin)
            subprocess.run([str(lake),"build","+Main"],cwd=origin,check=True,capture_output=True,timeout=60)
            source = freeze_tree(origin,project)["sha256"]
            (project/".lake/packages").parent.mkdir()
            (project/".lake/packages").symlink_to(shared)
            write_json(work/"evidence-plan.json",{"basis":{"lean_sha256":source}})
            author_compiler.prepare(work,project,30,lambda:False)
            built = freeze_tree(origin/".lake/build",project/".lake/build")["sha256"]
            self.assertFalse(author_compiler.pin_base_imports(project,origin,source,"wrong"))
            (project/"Main.lean").write_text((project/"Main.lean").read_text()+"\ndef another := 8\n")
            self.assertTrue(author_compiler.pin_base_imports(project,origin,source,built))
            def compile(name):
                r = DraftRequest(work,project,60,relative="Main.lean")
                r.build(work/name)
                return r
            first = compile("one")
            self.assertEqual(first.seed_hits, ["Main.Core"])
            self.assertEqual(len(first.direct_reports),1)
            self.assertFalse(first.direct_reports[0]["reused"])
            self.assertTrue(compile("two").direct_reports[-1]["reused"])
            product=project/".lake/build/lib/lean/Main/Core.olean"
            original=product.read_bytes()
            product.write_bytes(original+b"stale")
            self.assertEqual(compile("third").seed_hits,[])
            (project/"Main/Core.lean").write_text("def someClaim : Prop := missingFact\n")
            with self.assertRaises(ProcessFailure):
                compile("invalid")
            self.assertEqual(digest(tree_manifest(origin)),source)
            self.assertEqual(digest(tree_manifest(origin/".lake/build")),built)

    def test_direct_timing_includes_imports_once_and_follows_real_errors(self):
        from mathpaperverifier.components import author_compiler,author_feedback
        with TemporaryDirectory() as d:
            run = Path(d).resolve()
            work = run/"work"/"test"
            project = fixture(work)
            write_json(run/"request.json", {"command_timeout_seconds":120})
            write_json(work/"controller-context.json", {"task":{"role":"proofs","id":"proof"}})
            (project/"lakefile.toml").write_text('name="draft"\n[[lean_lib]]\nname="Main"\n')
            author_compiler.prepare(work,project,30,lambda:False)
            out, seen = [], set()
            monitor = SimpleNamespace(work=work,emit=lambda kind,payload:out.append(payload))
            with patch("mathpaperverifier.components.author_feedback.Store") as store:
                store.return_value.attempt_current.return_value = True
                for _ in range(2):
                    self.assertTrue(check_author_file(run,"test","Main.lean")["ok"])
                    author_feedback.observe_file_checks(monitor,seen)
                self.assertEqual([r["compiler"] for r in out], ["lean-direct"]*2)
                self.assertEqual([r["cached_modules"] for r in out], [0,2])
                self.assertEqual(out[1]["build_seconds"],0.)
                self.assertGreater(out[0]["build_seconds"],load_json(work/out[0]["receipt"])["elapsed_seconds"])
                (project/"Main/Core.lean").write_text("def someClaim : Nat := doesNotExist\n")
                failure = check_author_file(run,"test","Main.lean")
                self.assertFalse(failure["ok"])
                self.assertIn("doesNotExist",failure["diagnostics"][0])
                author_feedback.observe_file_checks(monitor,seen)
                self.assertEqual(len(out),3)
                self.assertFalse(out[-1]["ok"])
                self.assertIn("author-imports/", out[-1]["receipt"])
                with self.assertRaisesRegex(ProcessFailure, "doesNotExist"):
                    read_dependencies(project,["Main"],["localProof"],work,60)
                path = next((work/"author-feedback/observations").glob("*.json"))
                obs = load_json(path)
                obs["direct_modules"][0]["path"] = "../../receipt.json"
                write_json(path.with_name("1"*32+".json"),obs)
                author_feedback.observe_file_checks(monitor,seen)
                self.assertEqual(len(out),3)

    def test_direct_feedback_needs_no_lake_lock_after_environment_capture(self):
        from mathpaperverifier.components import author_compiler
        from mathpaperverifier.runtime.process import execute
        with TemporaryDirectory() as d:
            work = Path(d).resolve()
            project = fixture(work)
            (project / "lakefile.toml").write_text('name="draft"\n[leanOptions]\nautoImplicit=false\n'
                                                    '[[lean_lib]]\nname="Main"\n')
            setup = author_compiler.prepare(work, project, 30, lambda:False)
            self.assertTrue(setup["advisory_only"])
            self.assertEqual(setup["args"], ["-DautoImplicit=false"])
            commands = []
            def direct(argv, *args, **kwargs):
                self.assertEqual(Path(argv[0]).name, "lean")
                self.assertEqual(kwargs["env"]["LEAN_PATH"], os.pathsep.join(setup["paths"]))
                commands.append(argv[-1])
                return execute(argv, *args, **kwargs)
            with (patch("mathpaperverifier.components.author_compiler.execute", side_effect=direct),
                  patch("mathpaperverifier.components.author_dependencies.execute", side_effect=direct),
                  patch("mathpaperverifier.components.author_requests.execute",
                        side_effect=AssertionError("A writer tried to lock the shared package metadata"))):
                def build(name):
                    req = DraftRequest(work, project, 40, relative="Main.lean")
                    req.build(work / name)
                    return req.direct_hits
                self.assertEqual(build("initial"), 0)
                self.assertEqual(commands, ["Main/Core.lean", "Main.lean"])
                def scratch(script,*options):
                    return subprocess.run([sys.executable, str(work/"mpv_probe.py"),*options], cwd=work, input=script,
                                          text=True, capture_output=True, timeout=30)
                success = scratch("import Main\n#check localProof\nexample : someClaim := localProof\n")
                self.assertEqual(success.returncode, 0, success.stdout + success.stderr)
                self.assertIn("localProof", success.stdout)
                short = scratch("import Main\n#check localProof\n","--quick")
                self.assertEqual(short.returncode, 0, short.stdout + short.stderr)
                self.assertIn("localProof", short.stdout)
                with DraftRequest(work,project,40,relative="Main.lean").lease(
                        author_compiler.digest(["direct-build",str(project)])):
                    self.assertEqual(scratch("#check Nat\n","--quick").returncode,75)
                self.assertEqual(scratch("import Main\n#check localProof\n","--full").returncode,0)
                trace = scratch("import Main\n#check localProof\n","--trace")
                self.assertEqual(trace.returncode,0,trace.stdout+trace.stderr)
                self.assertIn("localProof",trace.stdout)
                self.assertIn("0 errors",trace.stdout)
                self.assertNotEqual(scratch("import Main\n","--quick","-o").returncode,0)
                failure = scratch("import Main\nexample : False := localProof\n")
                self.assertNotEqual(failure.returncode, 0)
                self.assertNotIn("example", (project/"Main.lean").read_text())
                self.assertEqual(build("unchanged"), 2)
                with (project/"Main.lean").open("a") as f:
                    f.write("theorem more : True := True.intro\n")
                self.assertEqual(build("edited"), 1)
                self.assertEqual(commands[-1], "Main.lean")
                a, b = {}, {}
                read_dependencies(project, ["Main"], ["localProof"], work, 60, feedback=a)
                read_dependencies(project, ["Main"], ["localProof"], work, 60, feedback=b)
                self.assertTrue(a["build_reused"] and b["extraction_reused"])
                self.assertTrue(commands[-1].endswith("Dependencies.lean"))
                with (project/"Main/Core.lean").open("a") as f:
                    f.write("def extra := 1\n")
                self.assertEqual(build("imports"), 0)
                self.assertEqual(commands[-2:], ["Main/Core.lean", "Main.lean"])
                (project/"Main/Core.lean").write_text("def broken : Nat := False\n")
                bad = DraftRequest(work, project, 40, relative="Main.lean")
                with self.assertRaises(ProcessFailure):
                    bad.build(work / "invalid")
                self.assertNotEqual(load_json(bad.failed_directory/"receipt.json")["exit_code"], 0)
            with (project / "lakefile.toml").open("a") as f:
                f.write("# changed controls\n")
            with self.assertRaisesRegex(ContractError, "controls changed"):
                DraftRequest(work, project, 40, relative="Main.lean")
            self.assertNotEqual(scratch("#check True\n").returncode, 0)

    def test_direct_feedback_does_not_guess_custom_build_settings(self):
        from mathpaperverifier.components import author_compiler
        with TemporaryDirectory() as d:
            work = Path(d).resolve()
            project = fixture(work)
            with (project / "lakefile.toml").open("a") as f:
                f.write('moreLeanArgs = ["-DautoImplicit=false"]\n')
            with self.assertRaisesRegex(ContractError, "custom libraries"):
                author_compiler.prepare(work, project, 30, lambda:False)
            self.assertFalse((work / author_compiler.PATH).exists())

    def test_two_cli_processes_one_extraction_and_narrower_followup(self):
        with TemporaryDirectory() as d:
            work = Path(d).resolve()
            project = fixture(work)
            body = """
from pathlib import Path
import sys,json
from mathpaperverifier.components.author_dependencies import read_dependencies
work=Path(sys.argv[1])
feedback={}
result=read_dependencies(work/'project',['Main'],['localProof','number','someClaim'],work,120,feedback=feedback)
print(json.dumps(dict(feedback,receipt=result[1],errors=result[3])))
"""
            env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
            args = [sys.executable, "-c", body, str(work)]
            with subprocess.Popen(args, stdout=subprocess.PIPE, text=True, env=env) as a, \
                 subprocess.Popen(args, stdout=subprocess.PIPE, text=True, env=env) as b:
                outputs = [proc.communicate(timeout=150)[0] for proc in (a, b)]
            self.assertEqual((a.returncode, b.returncode), (0, 0))
            rows = [json.loads(value) for value in outputs]
            self.assertEqual(sum(row["extraction_reused"] for row in rows), 1)
            self.assertEqual(sum(row["build_reused"] for row in rows), 1)
            self.assertEqual(rows[0]["receipt"], rows[1]["receipt"])
            self.assertEqual(rows[0]["compiled_modules"], ["Main", "Main.Core"])
            self.assertFalse((project / ".lake/build/lib/lean/Main/Unused.olean").exists())
            (project / "Main/Unused.lean").write_text("other invalid content")
            feedback = {}
            result = read_dependencies(project, ["Main"], ["localProof"], work, 120, feedback=feedback)
            self.assertTrue(feedback["extraction_reused"])
            self.assertEqual(result[1], rows[0]["receipt"])
            self.assertEqual(result[2], 0.)
            self.assertFalse(load_json(work / feedback["preview"])["publication"])
            # The earlier receipt did not compare the new proof pair.
            cert = {"goal": "someClaim", "proof": "localProof", "outcome": "proved"}
            with patch("mathpaperverifier.components.author_dependencies.extract",
                       side_effect=ProcessFailure("fresh extraction required")) as execute:
                for _ in range(2):
                    with self.assertRaisesRegex(ProcessFailure, "fresh extraction"):
                        read_dependencies(project, ["Main"], ["localProof"], work, 120, certificates=[cert])
                self.assertEqual(execute.call_count, 2)
                # A changed extraction log cannot supply another item.
                (work / result[1]).with_name("stdout.jsonl").write_text("corrupted")
                with self.assertRaisesRegex(ProcessFailure, "fresh extraction"):
                    read_dependencies(project, ["Main"], ["localProof"], work, 120)

    def test_local_build_reuse_change_failure_and_assignment(self):
        with TemporaryDirectory() as d:
            run = Path(d).resolve()
            work = run / "work" / "test"
            project = fixture(work)
            write_json(run / "request.json", {"command_timeout_seconds": 120})
            write_json(work / "controller-context.json", {"task": {"role": "proofs", "id": "proof"}})
            with patch("mathpaperverifier.components.author_feedback.Store") as store:
                store.return_value.attempt_current.return_value = True
                store.return_value.event.side_effect = AssertionError("Workers have read-only ledger access.")
                first = check_author_file(run, "test", "Main.lean")
                self.assertTrue(first["ok"])
                self.assertFalse(first["build_reused"])
                second = check_author_file(run, "test", "Main.lean")
                self.assertTrue(second["ok"] and second["build_reused"])
                self.assertEqual(first["receipt"], second["receipt"])
                from mathpaperverifier.components.author_feedback import observe_file_checks
                from types import SimpleNamespace
                events, seen = [], set()
                monitor = SimpleNamespace(work=work, emit=lambda name, data: events.append((name, data)))
                for _ in range(2):
                    observe_file_checks(monitor, seen)
                self.assertEqual([k for k, _ in events], ["author_file_check"] * 2)
                self.assertTrue(all(row["advisory_only"] for _, row in events))
                self.assertEqual(sum(row["build_reused"] for _, row in events), 1)
                write_json(work / "controller-context.json", {"task": {"role": "statements", "id": "another"}})
                self.assertFalse(check_author_file(run, "test", "Main.lean")["build_reused"])
                (project / "Main/Core.lean").write_text("not valid Lean\n")
                for _ in range(2):
                    failure = check_author_file(run, "test", "Main.lean")
                    self.assertFalse(failure["ok"] or failure["build_reused"])
                    self.assertEqual(failure["status"], "failed")

    def test_tool_binding_frozen_roles_and_superseded_inputs(self):
        with TemporaryDirectory() as d:
            work = Path(d).resolve()
            project = fixture(work)
            req = DraftRequest(work, project, 45, requested=["Main"])
            self.assertNotEqual(extraction_key(req, {"number"}, [], set()), extraction_key(req, set(), [], {"number"}))
            with patch.dict(os.environ, {"LEAN_PATH": "/other"}):
                self.assertNotEqual(req.key, DraftRequest(work, project, 45, requested=["Main"]).key)
            (project / "Main/Core.lean").write_text("-- changed prerequisite\n")
            self.assertTrue(req.stop() and req.changed)
            with self.assertRaisesRegex(ContractError, "changed"):
                req.ensure_current()
            with self.assertRaises(Interrupted):
                DraftRequest(work, project, 45, requested=["Main"], cancelled=lambda: True)
