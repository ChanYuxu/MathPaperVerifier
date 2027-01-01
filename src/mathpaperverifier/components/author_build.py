"""Pass verified controller build products to an editable same-run author."""
from contextlib import contextmanager
import errno
import fcntl
from pathlib import Path
import re
import tempfile

from ..core.contracts import digest, load_json
from ..core.files import freeze_tree, inside, tree_manifest, file_sha256

WORKSPACES = ".runtime/lean-workspaces"


@contextmanager
def checked_workspace(run, key, source):
    project = run / WORKSPACES / key / "project"
    lease = project.parent / "lease.lock"
    marker = project.parent / "compiled-products.json"
    build = project / ".lake/build"
    if not lease.is_file() or not marker.is_file() or not build.is_dir():
        yield None
        return
    with lease.open("r") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            yield None
            return
        try:
            expected = load_json(marker)
            valid = bool(expected) and tree_manifest(project) == source and tree_manifest(build) == expected
        except (OSError, ValueError):
            valid = False
        yield (build, expected) if valid else None


def author_build_binding(run, compiler_project, source):
    if not compiler_project:
        return None
    project = Path(compiler_project)
    root = run / WORKSPACES
    if not re.fullmatch(r"[a-f0-9]{64}", project.parent.name) or project != root / project.parent.name / "project":
        return None
    key = project.parent.name
    with checked_workspace(run, key, source) as workspace:
        if workspace:
            _, manifest = workspace
            return {"workspace": key, "products_sha256": digest(manifest), "source_sha256": digest(source)}
    return None


def checked_retry_build(run, author_job, draft):
    """Find a compiler receipt for this exact earlier submission, within this run."""
    from ..core.store import Store

    store = Store(run)
    jobs = [row["id"] for row in store.jobs(with_results=False, manifest_summary=True)
            if row["spec"]["options"].get("project_job") == author_job
            and row["spec"]["options"].get("capability") == "lean.audit"]
    attempts = (entry for job in jobs for entry in store.attempts(only=job, with_results=False)
                if entry["state"] == "done")
    assignment = {"attempt": draft["attempt"], "manifest_sha256": draft["artifact_sha256"]}
    for entry in sorted(attempts, key=lambda item: item["ended"], reverse=True):
        record = store.committed_attempt(entry["id"])
        if not record or record["result"].get("synthetic") or record["result"].get("outcome") != "complete":
            continue
        checked = record["result"]["data"]
        if not checked.get("ok") or checked.get("author_build", {}).get("source_sha256") != draft["source_sha256"]:
            continue
        member = "controller-context.json"
        expected = record["manifest"]["files"].get(member)
        if not expected:
            continue
        path = inside(Path(record["artifact"]), member)
        if file_sha256(path) == expected["sha256"] and load_json(path)["inputs"].get(author_job) == assignment:
            return record
    return None


def seed_author_project(context, project, prior):
    if not prior or prior["result"].get("synthetic"):
        return None
    actual = prior["result"]["data"]
    if not actual.get("ok") or not (binding := actual.get("author_build")):
        return None
    source = actual["source_manifest"]
    cache = project / ".lake/build"
    key = binding["workspace"]
    if (cache.exists() or not re.fullmatch(r"[a-f0-9]{64}", key)
            or digest(source) != binding["source_sha256"] or tree_manifest(project) != source):
        return None
    with checked_workspace(context.run, key, source) as workspace:
        if not workspace:
            return None
        old_build, manifest = workspace
        if digest(manifest) != binding["products_sha256"]:
            return None
        cache.parent.mkdir(parents=True, exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(prefix=".mpv-seed-", dir=cache.parent) as staging:
                prepared = Path(staging) / "build"
                copied = freeze_tree(old_build, prepared)
                if copied["files"] != manifest:
                    return None
                prepared.rename(cache)
        except OSError as error:
            if error.errno not in {errno.ENOSPC, errno.EDQUOT}:
                raise
            return None
    return {**binding, "attempt": prior["attempt"], "files": len(manifest), "advisory_only": True}
