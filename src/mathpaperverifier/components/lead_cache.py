"""Prepare source-identical Lake products while the primary author writes.

Use only same-attempt manuscript checkpoints as build hints. No .olean
from an author's folder is read. All products come from a private controller
build, and even on a hit Lake must check and build the final project.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Event, Lock

from ..runtime.process import background_monitor
from ..core.contracts import DependencyUnavailable, Interrupted, digest, require
from ..core.files import freeze_files, freeze_tree, inside, tree_manifest, verify_tree
from ..core.store import Store


CONTROLS = ("lakefile.toml", "lake-manifest.json", "lean-toolchain")
UNAVAILABLE = (OSError, ValueError, KeyError, TypeError, DependencyUnavailable)


@dataclass(frozen=True)
class Built:
    folder: Path
    manifest: dict
    products: str
    modules: tuple
    packages: str

    def compatible(self, project, sources):
        from .draft_recovery import local_sources
        if (project / "lakefile.lean").exists() or (project / ".lake").is_symlink():
            return False
        if not all(sources.get(name) == value for name, value in self.manifest["files"].items()):
            return False
        # An existing import might have gained a local namesake.
        expected = set(self.manifest["files"]) - set(CONTROLS)
        if expected != set(local_sources(project, [name.replace(".", "/") + ".lean" for name in self.modules])):
            return False
        return self.packages == package_binding(project)

    def seed(self, project, sources):
        try:
            target = project / ".lake/build"
            if target.exists() or target.is_symlink() or not self.compatible(project, sources):
                return False
            verify_tree(self.folder, self.manifest)
            target.parent.mkdir(exist_ok=True)
            with TemporaryDirectory(dir=target.parent, prefix="mpv-verified-") as tmp:
                stage = Path(tmp) / "build"
                copied = freeze_tree(inside(self.folder, ".lake/build"), stage)
                if copied["sha256"] != self.products:
                    return False
                stage.rename(target)
            return True
        except UNAVAILABLE:
            return False


def package_binding(project):
    path = project / ".lake/packages"
    return str(path.resolve(strict=True)) if path.exists() or path.is_symlink() else ""


class ObservationHistory:
    """A few successful private observer builds, scoped to the current author.

    Keep ancestors when the author edits an early module. Each seed is a
    complete import closure. Copy no binaries from the writer's project.
    """
    def __init__(self, folder, *, count=5, budget=256 * 1024**2):
        self.folder = Path(folder)
        self.count, self.budget = count, budget
        self.entries = []

    def seed(self, shadow, captured):
        for built, _, _ in sorted(reversed(self.entries), key=lambda x:-len(x[0].manifest["files"])):
            if built.seed(shadow, captured["files"]):
                return built.manifest["sha256"]
        return None

    def retain(self, project, captured, names):
        verify_tree(project, captured)
        products = tree_manifest(inside(project, ".lake/build"))
        size = sum(x["bytes"] for x in products.values())
        if not names or size > self.budget or self.count < 1:
            return
        expected = ["lib/lean/" + name.replace(".", "/") + ".olean" for name in names]
        if not set(expected) <= products.keys():
            return
        item = Built(project, captured, digest(products), tuple(names), package_binding(project))
        if not item.compatible(project, captured["files"]):
            return
        # Both directories are exclusively owned by the observer. The
        # primary author's worktree never enters this private history.
        require(project.resolve(strict=True).is_relative_to(self.folder.resolve(strict=True)),
                "A preview must belong to the current observer.")
        target = TemporaryDirectory(dir=self.folder, prefix="checked-")
        try:
            frozen = project.rename(Path(target.name) / "project")
            self.entries.append((Built(frozen, captured, item.products, item.modules, item.packages), size, target))
        except BaseException:
            target.cleanup()
            raise
        while len(self.entries)>self.count or sum(n for _,n,_ in self.entries)>self.budget:
            self.entries.pop(0)[2].cleanup()

    def close(self):
        while self.entries:
            self.entries.pop()[2].cleanup()


def sections(project):
    """Count only paper sections. A helper with the same prefix is an import."""
    return {"PaperOrder."+path.stem for path in (project/"PaperOrder").glob("Section*.lean")
            if re.fullmatch(r"Section[0-9]+", path.stem) and path.is_file() and not path.is_symlink()}


def observed_targets(eligible, captured):
    """An isolated build may cover fewer sections than are now available.

    Keep only entire, byte-identical source closures. from_observer still
    requires their union to be exactly the isolated tree plus the controls.
    """
    files = captured["files"]
    return {name: closure for name,closure in eligible.items()
            if name.replace(".", "/")+".lean" in closure
            and all(files.get(key) == source for key,source in closure.items())}


def targets(project, entries, attempt, intake):
    """Choose only source-confirmed modules of this attempt and edition."""
    from .early_author import primary_sources
    checked = {}
    for event in reversed(entries):
        row = event["payload"]
        name = row.get("module", "")
        if (row.get("attempt") != attempt or row.get("intake_sha256") != intake or name in checked
                or row.get("job", "primary_draft") != "primary_draft"
                or not re.fullmatch(r"PaperOrder\.Section[0-9]+", name)):
            continue
        current = primary_sources(project, name.replace(".", "/") + ".lean")
        if current and current == row["manifest"]["files"] and digest(current) == row["manifest"]["sha256"]:
            checked[name] = current
    return checked


def compile_modules(context, directory, eligible, cancelled, previous=None):
    """Compile a nested set of local imports in a private controller tree."""
    from .lean import link_packages, tools_for
    from ..runtime.process import execute
    project = inside(context.work, "project")
    require(eligible and not (project / "lakefile.lean").exists(), "Unsupported draft layout.")
    closure = {f: binding for row in eligible.values() for f,binding in row.items()}
    modules = tuple(sorted(eligible))
    require(all(re.fullmatch(r"PaperOrder\.Section[0-9]+", name) for name in modules)
            and all(f.endswith(".lean") for f in closure), "Expected section modules.")
    snapshot = freeze_files(project, directory, [*CONTROLS, *sorted(closure)])
    require(all(snapshot["files"].get(f) == binding for row in eligible.values() for f,binding in row.items()),
            "The working source changed before the background check.")
    link_packages(directory, context.config)
    seeded = previous is not None and previous.seed(directory, snapshot["files"])
    _, lake = tools_for(directory)
    key = digest([snapshot["sha256"], modules])
    receipt = execute([str(lake), "build", *("+" + name for name in modules)], directory,
                      context.work / "lead-module-builds" / key,
                      timeout=min(360, context.config["command_timeout_seconds"]), cancelled=cancelled)
    verify_tree(directory, snapshot)
    products = tree_manifest(inside(directory, ".lake/build"))
    require(all("lib/lean/" + name.replace(".", "/") + ".olean" in products for name in modules),
            "Missing controller-built section product.")
    entry = Built(directory, snapshot, digest(products), modules, package_binding(directory))
    context.emit("lead_prefix_built", {"modules": list(modules), "source_sha256": snapshot["sha256"],
                 "products_sha256": entry.products, "seconds": receipt["elapsed_seconds"],
                 "previous_products_copied": seeded, "advisory_only": True})
    return entry


def from_observer(context, directory, eligible, shadow, captured, receipts):
    """Keep a controller's isolated build only for its exact confirmed prefix."""
    from .lean import link_packages, tools_for
    project = inside(context.work, "project")
    shadow = shadow.resolve(strict=True)
    require(not shadow.is_relative_to(context.work.resolve()) and shadow != project,
            "An author folder cannot supply an isolated prefix.")
    _, lake = tools_for(shadow)
    require(receipts and all(Path(r["cwd"]).resolve() == shadow and r["argv"][:2] == [str(lake), "build"]
               and r["exit_code"] == 0 and not r["interrupted"] and not r["timeout"] for r in receipts),
            "The isolated build was not successful.")
    modules = tuple(sorted(eligible))
    files = captured["files"]
    desired = {k for closure in eligible.values() for k in closure}
    if (not modules or set(files) != desired | set(CONTROLS)
            or any(files.get(k) != value for closure in eligible.values() for k,value in closure.items())):
        return None
    verify_tree(shadow, captured)
    products = tree_manifest(inside(shadow, ".lake/build"))
    if not all("lib/lean/" + name.replace(".", "/") + ".olean" in products for name in modules):
        return None
    candidate = Built(shadow, captured, digest(products), modules, package_binding(shadow))
    if not candidate.compatible(project, tree_manifest(project)):
        return None
    require(freeze_tree(shadow, directory) == captured, "Isolated source changed at prefix handoff.")
    link_packages(directory, context.config)
    require(candidate.seed(directory, files), "Isolated build changed at prefix handoff.")
    saved = Built(directory, captured, candidate.products, modules, candidate.packages)
    context.emit("lead_prefix_observed", {"modules": list(modules), "source_sha256": captured["sha256"],
                 "products_sha256": saved.products, "controller_receipts": [digest(r) for r in receipts],
                 "advisory_only": True})
    return saved


class Prefix:
    def __init__(self, context, folder):
        self.context = context
        self.folder = folder
        self.stop = Event()
        self.ready = []
        self.tried = set()
        self.reobserved = 0
        self.preparing = Lock()

    def cancelled(self):
        return self.stop.is_set() or self.context.cancelled()

    def poll(self, *, observed=None):
        # The isolated observer can finish between ticks. Never block it on
        # a concurrent build and never take the writer's binaries.
        if self.cancelled() or not self.preparing.acquire(blocking=False):
            return
        try:
            self._poll(observed)
        finally:
            self.preparing.release()

    def _poll(self, observed):
        ctx = self.context
        project = inside(ctx.work, "project")
        events = Store(ctx.run).events(kind="primary_author_source_checkpoint")
        eligible = targets(project, events, ctx.attempt, ctx.inputs["intake"]["manifest"]["sha256"])
        # Do not start a new build until at least half the actual sections
        # are ready. An existing isolated build can serve a complete writer
        # scope sooner. Independent imports may arrive in separate snapshots.
        names = sections(project)
        total = len(names)
        if total < 2 or not eligible or not eligible.keys() <= names:
            return
        if observed is not None:
            eligible = observed_targets(eligible, observed[1])
        if not eligible or observed is None and len(eligible)*2 < total:
            return
        phase = "all" if len(eligible) == total else "partial"
        if len(eligible)*2 < total:
            phase = "initial"
        if (phase == "partial" and "partial" in self.tried and total >= 4
                and len(eligible)*4 >= total*3 and self.ready
                and set(self.ready[-1].modules) < eligible.keys()):
            phase = "extended"
        refresh = phase in self.tried or "all" in self.tried
        if refresh:
            # Only a completed, already-paid observer build can refresh
            # a stale prefix. Never issue extra builds for these revisions.
            if observed is None or self.reobserved >= 5:
                return
            if self.reobserved >= 3 and not set(eligible).difference(
                    *(entry.modules for entry in self.ready)):
                return
            if any(p.manifest == observed[1] for p in self.ready):
                return
        if observed is not None:
            name = "observed-" + phase + "-" + observed[1]["sha256"]
            entry = from_observer(ctx, self.folder / name, eligible, *observed)
            if entry is not None:
                self.ready.append(entry)
                self.tried.add(phase)
                self.reobserved += int(refresh)
            return
        self.tried.add(phase)
        previous = self.ready[-1] if self.ready else None
        entry = compile_modules(ctx, self.folder / phase, eligible, self.cancelled, previous)
        self.ready.append(entry)

    def monitor(self):
        while not self.stop.wait(9) and not self.cancelled():
            try:
                self.poll()
                if "all" in self.tried:
                    return
            except Interrupted:
                return
            except UNAVAILABLE as error:
                self.context.emit("lead_prefix_deferred", {"reason": str(error)[:180]})

    def finish(self):
        # A still-running build never holds up the primary author or the
        # handoff. A later cold build will proceed in the evidence stage.
        self.stop.set()
        return tuple(reversed(self.ready))


@contextmanager
def preparing(context, enabled):
    if not enabled:
        yield None
        return
    with TemporaryDirectory(prefix="mpv-lead-prefix-") as tmp:
        prefix = Prefix(context, Path(tmp))
        with background_monitor("mpv-lead-build", prefix.monitor, prefix.stop):
            yield prefix
