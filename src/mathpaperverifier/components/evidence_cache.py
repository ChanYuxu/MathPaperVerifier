"""One fresh source build, shared only by same-run provisional authors.

The controller builds a separate copy of the lead sources. No writer-supplied
binary enters this cache. Workers borrow independent files and let Lake check
freshness again. The integrated author, independent audits and final replay
keep their own verification boundaries.
"""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from ..runtime.process import background_monitor
from ..core.contracts import Interrupted, digest, load_json, require, write_json
from ..core.files import freeze_tree, inside, tree_manifest, verify_tree


def scratch_prefix(context, root, prefix):
    """Private immutable import for stdin experiments before the full book exists.

    Never expose a prefix as a completed root in .runtime/initial. Calling
    this twice is harmless when another assignment becomes ready later.
    """
    from .lean import prepare_project
    directory = root / ".runtime/scratch"
    if directory.exists() or directory.is_symlink():
        return False
    project = directory / "project"
    manifest = prepare_project(inside(root, "base"), project, context.config)
    require(manifest == prefix.manifest, "Changed prefix sources for append diagnostics.")
    if not prefix.seed(project, manifest["files"]):
        return False
    products = tree_manifest(inside(project,".lake/build"))
    verify_tree(project, manifest)
    require(digest(products) == prefix.products, "Changed prefix product in append diagnostics.")
    write_json(directory / "ready.json", {"source_sha256":manifest["sha256"],
               "products_sha256":prefix.products, "files":len(products), "advisory_only":True,
               "prefix_modules":list(prefix.modules)})
    return True


def build(context, root, original, cancelled, *, prefixes=()):
    from ..runtime.process import execute
    from .lean import prepare_project, tools_for
    project = root / ".runtime" / "initial" / "project"
    manifest = prepare_project(root / "base", project, context.config)
    require(manifest == original, "Changed section evidence source.")
    # Never import writer binaries. A private early build can supply a
    # verified subset of local products. Lake still rebuilds the whole root.
    copied = next((list(x.modules) for x in prefixes if x.seed(project, manifest["files"])), [])
    _, lake = tools_for(project)
    receipt = execute([str(lake), "build", "+PaperOrder"], project, root / "baseline-build",
                      timeout=min(420, context.config["command_timeout_seconds"]), cancelled=cancelled)
    verify_tree(project, original)
    outputs = tree_manifest(inside(project, ".lake/build"))
    require(outputs and "lib/lean/PaperOrder.olean" in outputs, "Incomplete provisional build.")
    record = {"source_sha256": original["sha256"], "products_sha256": digest(outputs),
              "files": len(outputs), "advisory_only": True, "early_modules": copied}
    write_json(root / ".runtime" / "initial" / "ready.json", record)
    context.emit("local_evidence_build_ready", {**record, "seconds": receipt["elapsed_seconds"]})
    return record


@contextmanager
def preparing(context, root, original, *, advise=None, prefixes=()):
    """Never wait for an optional cache after the authors have finished."""
    stop = Event()
    ready = []
    def warm():
        try:
            def cancelled():
                return stop.is_set() or context.cancelled()
            ready.append(build(context, root, original, cancelled, prefixes=prefixes))
            if advise is not None and not cancelled():
                advise(cancelled)
        except Interrupted:
            pass
        except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
            context.emit("local_evidence_build_deferred", {"reason": str(error)[:240]})

    with background_monitor("mpv-section-build", warm, stop):
        yield ready


def seed(root, project, original_sha, *, observed=None, author=False):
    """Publish a private copy only after reproducing the source and product keys."""
    try:
        marker = inside(root, ".runtime/initial/ready.json", exists=False)
        if not marker.is_file():
            return False
        ready = load_json(marker)
        if observed is not None and ready != observed:
            return False
        if (not isinstance(ready, dict) or ready.get("source_sha256") != original_sha or
                ready.get("advisory_only") is not True):
            return False
        initial = inside(root, ".runtime/initial/project")
        if digest(tree_manifest(initial)) != original_sha:
            return False
        target = project / ".lake/build"
        if target.exists() or target.is_symlink() or (project / ".lake").is_symlink():
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="mpv-seed-", dir=target.parent) as tmp:
            stage = Path(tmp) / "build"
            manifest = freeze_tree(inside(initial, ".lake/build"), stage)
            if manifest["sha256"] != ready["products_sha256"] or len(manifest["files"]) != ready["files"]:
                return False
            stage.rename(target)
        if author:
            from .author_compiler import pin_base_imports
            pin_base_imports(project, initial, original_sha, ready["products_sha256"])
        return True
    except (KeyError, OSError, ValueError, TypeError):
        # An absent, changing or incompatible advisory cache is a cold miss.
        return False
