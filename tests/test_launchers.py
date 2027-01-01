"""Standalone launch contracts; no model-backed Codex invocation."""
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.request
import tomllib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.store import Store
from mathpaperverifier.project import normalized_request, create, registry_for


class StandaloneLaunchers(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mpv-launchers-")
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.env = {key: value for key, value in os.environ.items()
                    if key not in {"CODEX_THREAD_ID", "CODEX_TURN_ID", "PYTHONPATH"}}

    def test_python_script_wrapper_and_module_share_controller_outside_repo(self):
        commands = [[sys.executable, str(ROOT / "run.py")], [str(ROOT / "mpv")],
                    [sys.executable, "-m", "mathpaperverifier"]]
        observed = []
        for command in commands:
            env = dict(self.env)
            if "-m" in command:
                env["PYTHONPATH"] = str(ROOT / "src")
            completed = subprocess.run([*command, "doctor"], cwd=self.directory, env=env,
                                       text=True, capture_output=True, timeout=20, check=True)
            result = json.loads(completed.stdout)
            self.assertEqual(result["launcher"]["script"], str(ROOT / "run.py"))
            self.assertEqual(Path(result["launcher"]["python"]), Path(sys.executable))
            observed.append(result["controller"])
        self.assertEqual(len(set(observed)), 1)

    def test_configured_cli_command_is_resolved_and_missing_cli_is_rejected(self):
        (self.directory / "paper.tex").write_text("Standalone source.")
        executable = self.directory / "fixture-codex"
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o755)
        raw = {"title": "Standalone", "source_root": str(self.directory), "entrypoint": "paper.tex",
               "codex": {"executable": executable.name}}
        with patch.dict(os.environ, {"PATH": str(self.directory)}):
            resolved = normalized_request(raw)
        self.assertEqual(resolved["codex"]["executable"], str(executable.resolve()))
        self.assertEqual(resolved["agent_component"], "codex.exec")
        with self.assertRaisesRegex(ContractError, "Codex executable is unavailable"):
            normalized_request({**raw, "codex": {"executable": str(self.directory / "missing-cli")}})

    def test_frozen_settings_survive_desktop_edits_without_copying_authentication(self):
        from mathpaperverifier.runtime.engine import Engine
        home, source = self.directory / "codex-home", self.directory / "source"
        home.mkdir(); source.mkdir()
        (source / "paper.tex").write_text("Synthetic manuscript.")
        (home / "config.toml").write_text('model = "old-model"\nmodel_reasoning_effort = "max"\n[features]\nmulti_agent = true\n')
        (home / "auth.json").write_text("private-authentication-must-not-be-copied")
        raw = {"title": "Settings isolation", "source_root": str(source), "entrypoint": "paper.tex",
               "codex": {"executable": sys.executable}}
        with patch.dict(os.environ, {"CODEX_HOME": str(home)}):
            run = create(raw, self.directory / "frozen-run")
            engine = Engine(run, registry_for(json.loads((run / "request.json").read_text())))
            (home / "config.toml").write_text('model = "different-desktop-model"\n')
            engine.verify_bindings()
            component = engine.registry.components["codex.exec"]
            effective = tomllib.loads("\n".join(component.frozen_overrides()))
            self.assertEqual(effective["model"], "old-model")
            self.assertTrue(effective["features"]["multi_agent"])
            self.assertFalse(list(run.rglob("auth.json")))
            (run / "rules/runtime/codex/config.toml").write_text('model = "tampered"\n')
            with self.assertRaisesRegex(ContractError, "component implementation changed"):
                engine.verify_bindings()

    def test_desktop_update_keeps_the_frozen_cli_and_rejects_local_tampering(self):
        from mathpaperverifier.runtime.engine import Engine
        source = self.directory / "source"
        source.mkdir()
        (source / "paper.tex").write_text("Synthetic manuscript.")
        host = self.directory / "CodexCLI.app/Contents"
        exe = host / "MacOS/codex"
        exe.parent.mkdir(parents=True)
        (host / "Info.plist").write_text("one")
        exe.write_text("#!/bin/sh\necho original\n")
        exe.chmod(0o755)
        run = create({"title":"CLI","source_root":str(source),"entrypoint":"paper.tex",
                      "codex":{"executable":str(exe)}},self.directory/"frozen-cli")
        # The app updates between initialization and a new detached process.
        exe.write_text("#!/bin/sh\necho upgraded\n")
        (host / "Info.plist").write_text("two")
        engine = Engine(run,registry_for(json.loads((run/"request.json").read_text())))
        engine.verify_bindings()
        component = engine.registry.components["codex.exec"]
        pinned = Path(component.executable())
        self.assertTrue(pinned.is_relative_to(run.resolve()))
        self.assertFalse(pinned.samefile(exe))
        self.assertEqual(subprocess.check_output([str(pinned),"--version"],text=True).strip(),"original")
        self.assertEqual(component.bindings()["executable"]["path"],pinned.relative_to(run.resolve()).as_posix())
        (pinned.parents[1]/"Info.plist").write_text("another")
        with self.assertRaisesRegex(ContractError,"bundle changed"):
            component.executable()
        (pinned.parents[1]/"Info.plist").write_text("one")
        pinned.chmod(0o700)
        pinned.write_text(exe.read_text())
        with self.assertRaisesRegex(ContractError,"bundle changed"):
            engine.verify_bindings()
        pinned.unlink()
        with self.assertRaises((ContractError,FileNotFoundError)):
            component.executable()

    def test_packaged_desktop_checks_the_sibling_command_host_not_just_cli_help(self):
        from mathpaperverifier.components import codex_runtime as cli
        package = self.directory / cli.PACKAGE
        sandbox = self.directory / "pinned"
        for entry in cli.BINARIES:
            path = package / entry
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("#!/bin/sh\nexit 0\n")
            path.chmod(0o700)
        (package/cli.BUNDLE/"Contents/Info.plist").write_text("test")
        (package/cli.DESCRIPTOR).write_text(json.dumps({"layoutVersion":1,"entrypoint":"bin/codex",
                                                        "pathDir":"codex-path","resourcesDir":"codex-resources"}))
        exe = package / cli.BINARIES[0]
        host = package / cli.HOST
        host.chmod(0o600)
        with self.assertRaisesRegex(ContractError,"Missing executable"):
            cli.pin_desktop_cli(sandbox,exe)
        host.chmod(0o700)
        with self.assertRaisesRegex(ContractError,"startup handshake"):
            cli.pin_desktop_cli(self.directory/"broken",exe)
        host.write_text("#!/bin/sh\nprintf '\\000\\000\\000\\004\\000\\000\\000\\000\\000'\n")
        manifest = cli.pin_desktop_cli(sandbox,exe)
        self.assertEqual(cli.verify_desktop_cli(sandbox,manifest),str(sandbox.resolve()/cli.PACKAGE/cli.BINARIES[0]))
        host.write_text("new version")
        target = sandbox/cli.PACKAGE/cli.HOST
        target.chmod(0o600)
        with self.assertRaisesRegex(ContractError,"Missing executable"):
            cli.verify_desktop_cli(sandbox,manifest)
        cli.restore_modes(sandbox,manifest)
        cli.probe_code_host(sandbox/cli.PACKAGE)
        target.chmod(0o700)
        target.write_text("changed")
        with self.assertRaisesRegex(ContractError,"bundle changed"):
            cli.verify_desktop_cli(sandbox,manifest)

    def test_background_sessions_leave_desktop_and_clipboard_alone(self):
        from mathpaperverifier.components.codex import CodexExec
        cli = CodexExec()
        cli.settings_root = self.directory
        config = self.directory / "config.toml"
        original = ('[plugins."unified-computer-use@openai-bundled"]\nenabled=true\n'
                    '[mcp_servers.cua_repl]\nenabled=true\n[mcp_servers.math_search]\nenabled=true\n')
        config.write_text(original)
        applied = tomllib.loads("\n".join(cli.frozen_overrides()))
        self.assertFalse(applied["plugins"]["unified-computer-use@openai-bundled"]["enabled"])
        self.assertFalse(applied["mcp_servers"]["cua_repl"]["enabled"])
        self.assertTrue(applied["mcp_servers"]["math_search"]["enabled"])
        self.assertEqual(config.read_text(),original)

    def test_common_intake_additions_are_fatal_but_a_single_bad_branch_stays_local(self):
        from mathpaperverifier.core.files import freeze_tree
        from mathpaperverifier.runtime.engine import FrozenBindingError,verify_task_inputs
        base = self.directory/"base"
        base.mkdir()
        (base/"paper.pdf").write_bytes(b"frozen")
        artifact = self.directory/"evidence"
        record = {"artifact":str(artifact),"manifest":freeze_tree(base,artifact)}
        verify_task_inputs({"intake":record})
        (artifact/"unexpected.textClipping").write_text("extra")
        with self.assertRaisesRegex(FrozenBindingError,"unexpected.textClipping"):
            verify_task_inputs({"intake":record})
        with self.assertRaises(ContractError) as local:
            verify_task_inputs({"branch":record})
        self.assertNotIsInstance(local.exception,FrozenBindingError)

    def test_detached_launcher_uses_the_verified_run_snapshot(self):
        from mathpaperverifier.cli import spawn

        source = self.directory / "source"
        source.mkdir()
        (source / "paper.tex").write_text("Synthetic manuscript.")
        run = create({"title": "Detached snapshot", "source_root": str(source), "entrypoint": "paper.tex",
                      "codex": {"executable": sys.executable}}, self.directory / "run")
        frozen = (run / "rules/controller").resolve()
        with patch("mathpaperverifier.cli.subprocess.Popen") as launch:
            launch.return_value.pid = 27
            self.assertEqual(spawn(run, "resume")["pid"], 27)
            self.assertEqual(launch.call_args.args[0], [sys.executable, str(frozen / "run.py"), "resume", str(run)])
            self.assertEqual(launch.call_args.kwargs["cwd"], frozen)
            (frozen / "run.py").write_text("# unexpected script change\n")
            with self.assertRaisesRegex(ContractError, "frozen controller source file changed"):
                spawn(run, "resume")
            self.assertEqual(launch.call_count, 1)

    def test_toml_cli_overrides_roundtrip_nested_settings(self):
        from mathpaperverifier.components.codex import toml_value
        original = {'model': 'model-name', 'features': {'multi_agent': True}, 'mcp_servers': {
            'server.name': {'args': ['a b', '"quoted"'], 'enabled': False}}, 'numbers': [1, 0.5]}
        self.assertEqual(tomllib.loads('value = ' + toml_value(original))['value'], original)

    def test_foreground_observer_is_readable_before_first_stage_completes(self):
        source = self.directory / "source"
        source.mkdir()
        (source / "paper.tex").write_text("Standalone source.")
        run = self.directory / "run"
        gate = self.directory / "observer-observed"
        request = {"title": "Synthetic foreground launcher", "source_root": str(source), "entrypoint": "paper.tex",
                   "agent_component": "fixture.codex", "component_bindings": {"source.frozen": "fixture.gated-source"},
                   "plugins": [{"factory": "fixture_plugins:agent", "options": {}},
                               {"factory": "fixture_plugins:gated_source", "options": {"gate": str(gate)}}]}
        parameters = self.directory / "request.json"
        parameters.write_text(json.dumps(request))
        env = {**self.env, "PYTHONPATH": str(ROOT / "tests") + os.pathsep + str(ROOT / "src")}
        process = subprocess.Popen([sys.executable, str(ROOT / "run.py"), "start", "--request", str(parameters),
                                    "--run", str(run), "--port", "0", "--max-actions", "1"],
                                   cwd=self.directory, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=True)
        observer = None
        try:
            ready, _, _ = select.select([process.stderr], [], [], 15)
            self.assertTrue(ready, "No foreground observer URL was emitted before intake.")
            event = json.loads(process.stderr.readline())
            self.assertEqual(event["event"], "observer_started")
            observer = event["observer"]
            self.assertIsNone(process.poll())
            self.assertNotIn("intake", Store(run).completed())
            with urllib.request.urlopen(observer["url"] + "api/status", timeout=5) as response:
                status = json.load(response)
            self.assertFalse(status["delivery_available"])
            gate.touch()
            stdout, stderr = process.communicate(timeout=30)
            self.assertEqual(process.returncode, 0, stderr)
            result = json.loads(stdout)
            self.assertEqual(result["observer"], observer)
            self.assertIn("intake", Store(run).completed())
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                process.communicate(timeout=5)
            if observer is None and (run / "server.json").is_file():
                observer = json.loads((run / "server.json").read_text())
            if observer:
                try:
                    os.kill(observer["pid"], signal.SIGTERM)
                except ProcessLookupError:
                    pass
