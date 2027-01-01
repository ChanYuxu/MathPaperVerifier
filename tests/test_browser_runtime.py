"""The independent worker must see the same browser runtime as its launcher."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from mathpaperverifier.components.browser_runtime import browser_command, copy_browser_runtime, freeze_browser_runtime
from mathpaperverifier.core.contracts import ContractError, write_json
from mathpaperverifier.core.files import freeze_tree


class FrozenBrowserRuntime(unittest.TestCase):
    def test_report_browser_resolves_from_the_run_and_refuses_changed_files(self):
        with tempfile.TemporaryDirectory() as room:
            base = Path(room)
            launcher, run = base / "launcher", base / "run"
            run.mkdir()
            packages = launcher / "tests/browser/node_modules"
            for name in ("playwright", "playwright-core"):
                package = packages / name
                package.mkdir(parents=True)
                (package / "package.json").write_text('{"name": "' + name + '"}')
            with patch("mathpaperverifier.components.browser_runtime.shutil.which", return_value=sys.executable):
                runtime = freeze_browser_runtime(launcher, run)
            write_json(run / "bindings.json", {"browser_runtime": runtime})
            node, playwright = browser_command(run)
            self.assertEqual(Path(node), Path(sys.executable).resolve())
            self.assertEqual(playwright, (run / "rules/runtime/browser/node_modules/playwright").resolve())
            (packages / "playwright/package.json").write_text("changed in the launcher")
            self.assertEqual(browser_command(run)[1], playwright)
            controller = run / "rules/controller"
            controller.mkdir()
            (controller / "run.py").write_text("# frozen controller fixture\n")
            recovered = base / "recovered"
            recovered.mkdir()
            freeze_tree(run / "rules", recovered / "rules")
            self.assertFalse((recovered / "rules/runtime/browser/node_modules").exists())
            copy_browser_runtime(run, recovered)
            write_json(recovered / "bindings.json", {"browser_runtime": runtime})
            self.assertEqual(browser_command(recovered)[1].name, "playwright")
            (playwright / "package.json").write_text("changed after freezing")
            with self.assertRaisesRegex(ContractError, "manifest changed"):
                browser_command(run)
            self.assertEqual(browser_command(recovered)[1].name, "playwright")

    def test_older_runs_can_have_no_optional_browser(self):
        with tempfile.TemporaryDirectory() as room:
            run = Path(room)
            write_json(run / "bindings.json", {})
            self.assertIsNone(browser_command(run))
