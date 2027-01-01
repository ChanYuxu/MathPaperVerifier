from pathlib import Path
from mathpaperverifier.components.codex import CodexExec
from mathpaperverifier.components.source import FrozenSource
from mathpaperverifier.core.contracts import ComponentInfo
from mathpaperverifier.runtime.process import execute
import sys
import time


class SyntheticCodex(CodexExec):
    info = ComponentInfo("fixture.codex", "1", ("agent",), synthetic=True)

    def execute(self, task, context):
        result = super().execute(task, context)
        result.synthetic = True
        return result


class AlternativeSource(FrozenSource):
    info = ComponentInfo("fixture.source", "2", ("source.frozen",))

    def execute(self, task, context):
        result = super().execute(task, context)
        result.data["implementation_note"] = "A compatible alternative implementation."
        return result


class SecondSyntheticCodex(SyntheticCodex):
    info = ComponentInfo("fixture.second-codex", "1", ("agent",), synthetic=True)


class SlowSource(FrozenSource):
    info = ComponentInfo("fixture.slow-source", "1", ("source.frozen",), synthetic=True)

    def execute(self, task, context):
        execute([sys.executable, "-c", "import time; time.sleep(30)"], context.work, context.work / "slow-execution",
                timeout=60, cancelled=context.cancelled)
        return super().execute(task, context)


class MutatingSource(FrozenSource):
    info = ComponentInfo("fixture.mutating-source", "1", ("source.frozen",), synthetic=True)

    def execute(self, task, context):
        context.config["title"] = "A component must not rewrite its frozen request."
        return super().execute(task, context)


class GatedSource(FrozenSource):
    """Wait for the test to observe HTTP startup before finishing intake."""
    info = ComponentInfo("fixture.gated-source", "1", ("source.frozen",), synthetic=True)

    def __init__(self, options):
        self.gate = Path(options["gate"])

    def execute(self, task, context):
        from mathpaperverifier.core.contracts import Interrupted, require
        deadline = time.monotonic() + 20
        while not self.gate.is_file() and time.monotonic() < deadline:
            if context.cancelled():
                raise Interrupted("Foreground startup test cancelled.")
            time.sleep(.05)
        require(self.gate.is_file(), "The test did not observe the foreground server.")
        return super().execute(task, context)


def agent(options):
    return SyntheticCodex({"executable": options.get("executable") or str(Path(__file__).with_name("fixture_codex.py")), "worker_options": options})


def source(options):
    return AlternativeSource()


def slow_source(options):
    return SlowSource()


def mutating_source(options):
    return MutatingSource()


def second_agent(options):
    return SecondSyntheticCodex({"executable": str(Path(__file__).with_name("fixture_codex.py"))})


def gated_source(options):
    return GatedSource(options)
