"""End the provisional writer's turn when the frozen assignment is ready."""
import time
from pathlib import Path

from ..core.files import inside, tree_manifest, file_sha256
from ..core.policy import data, payload_path
from ..core.store import Store


class DraftHandoff:
    """A latched, attempt-local cancellation signal for an optional author."""

    def __init__(self, task, context):
        self.enabled = (task.id in {"primary_draft", "working_draft"}
                        and context.config.get("author_mode") != "continuous"
                        and context.config.get("execution_profile") == "prompt-paced"
                        and context.config.get("execution_granularity", "paper") == "paper")
        self.context = context
        self.store = Store(context.run)
        self.graph = None
        self.next_poll = 0.

    def ready(self):
        if not self.enabled or self.graph:
            return bool(self.graph)
        now = time.monotonic()
        if now >= self.next_poll:
            self.next_poll = now + .5
            with self.store.transaction(write=False) as db:
                row = db.execute("SELECT attempt FROM jobs WHERE id='graph_review' AND state='done' AND active=1").fetchone()
            if row:
                self.graph = row["attempt"]
        return bool(self.graph)

    def cancelled(self):
        return self.context.cancelled() or self.ready()


def current_lean_sources(context):
    """Collect saved edits once the process has stopped. Final builds check them."""
    project = inside(context.work, "project", exists=False)
    if not project.is_dir():
        return {}
    baseline = data(context.inputs, "intake")["baseline"]
    original = payload_path(context.inputs, "intake", baseline) if baseline else None
    files = {}
    for name, binding in tree_manifest(project).items():
        if not name.endswith(".lean") or Path(name).name == "lakefile.lean":
            continue
        source = inside(project, name)
        if original and (original / name).is_file() and file_sha256(original / name) == binding["sha256"]:
            continue
        files[name] = source
    return files
