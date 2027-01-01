"""Stage self-contained author tools and construct worker-facing preflight commands."""
from pathlib import Path
import sys

_TOOLS = {"source": "source_author", "patch": "repair_author", "review": "graph_author",
          "bind": "evidence_author", "history": "history_author", "resume": "resume_author"}


def stage_tool(work, *names):
    for name in names:
        source = Path(__file__).with_name(_TOOLS[name] + ".py")
        (work / f"mpv_{name}.py").write_bytes(source.read_bytes())


def work_command(directory, command):
    return [sys.executable, str(Path(__file__).resolve().parents[3] / "run.py"), command, str(directory)]


def attempt_command(context, command):
    return [*work_command(context.run, command), context.attempt]
