"""Coalesce author CLI requests inside *one* editable assignment.

These caches are for fast diagnostics only. Never supply a receipt from here
to lean.audit, semantic review, proof admission or the delivery checks.
"""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import time
from uuid import uuid4

from ..core.contracts import ContractError, Interrupted, digest, load_json, require, write_json
from ..core.files import file_binding, inside, file_sha256
from ..runtime.process import execute
from .audit_cache import module_parts
from .incremental import legacy_api
from .lean import source_display_tool


def exact_imports(reader, text):
    """Only narrow a draft request when both header readers agree."""
    imports = set()
    for line in reader.lean_mask(text).splitlines():
        if not re.search(r"\bimport\b", line):
            continue
        match = re.fullmatch(r"\s*(?:(?:public|private|meta)\s+)*import\s+(?:all\s+)?([\w'.]+)\s*", line)
        if not match:
            return None
        imports.add(match[1])
    return imports if imports == set(reader.lean_imports(text)) else None


def scope(project, modules, requested, declarations=()):
    """Find every local import and every explicitly inspected local declaration.

    An empty request, nonstandard header, unresolved declaration or ambiguous
    origin falls back to the full module set. The extractor independently
    checks the actual set of imported project modules against this prediction.
    """
    roots = set(requested)
    require(roots <= modules.keys(), "A draft module is absent from the actual Lean source layout.")
    if not roots or roots == modules.keys():
        return dict(modules)
    reader = source_display_tool()
    sources = {}
    def read(module):
        if module not in sources:
            sources[module] = inside(project, modules[module]).read_text(encoding="utf-8")
        return sources[module]

    if declarations:
        owners = {name: [] for name in declarations}
        for name in modules:
            index = reader.lean_declarations(read(name))
            for decl in index.keys() & owners.keys():
                owners[decl].extend([name] * len(index[decl]))
        if any(len(values) != 1 for values in owners.values()):
            return dict(modules)
        roots.update(values[0] for values in owners.values())
    pending = list(roots)
    while pending:
        module = pending.pop()
        imports = exact_imports(reader, read(module))
        if imports is None:
            return dict(modules)
        added = (imports & modules.keys()) - roots
        pending.extend(added)
        roots.update(added)
    return {key: path for key, path in modules.items() if key in roots}


def stamp(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def evidence_files(directory):
    return {name: file_sha256(inside(directory, name))
            for name in ("receipt.json", "stdout.jsonl", "stderr.txt")}


def completed(directory, files, argv, project):
    if files != evidence_files(directory):
        return False
    result = load_json(directory / "receipt.json")
    return (result["exit_code"] == 0 and not result["timeout"] and not result["interrupted"] and
            result["ended"] is not None and result["argv"] == argv and result["cwd"] == str(project))


class DraftRequest:
    """An exact tool, source, task and module scope, shared by separate CLI processes."""

    def __init__(self, work, project, timeout, *, requested=(), relative=None, declarations=(),
                 cancelled=lambda: False, slow_feedback=None):
        self.work, self.project, self.timeout = work.resolve(), project.resolve(), timeout
        require(self.project.is_relative_to(self.work), "A draft build must use this author's project.")
        self.cancelled = cancelled
        self.slow_feedback = slow_feedback
        self.api = legacy_api()
        self.lean, self.lake, _ = self.api.pinned_tools(self.project, dict(os.environ))
        from . import author_compiler
        self.direct = author_compiler.load(self.work, self.project, self.lean)
        self.direct_hits = 0
        self.seed_hits = []
        self.direct_reports = []
        self.collect_import_errors = False
        self.branch_failures = []
        self.blocked_files = {}
        self.failed_directory = None
        self.blocked_import = None
        # Only a compact, interactive request can ask for an unchanged error.
        self.allow_previous_diagnostic = False
        self.previous_diagnostic = False
        self.target_imports = set()
        source, modules = self.api.source_snapshot(self.project, layout_timeout=timeout)
        if relative is not None:
            requested = [k for k, v in modules.items() if v == relative]
            require(len(requested) == 1, "Select a Lean module in the actual source layout.")
            self.module = requested[0]
        self.modules = scope(self.project, modules, requested, declarations)
        self.layout = modules
        self.sources = {k: v for k, v in source.items() if k in self.modules.values() or k in self.api.PIN_FILES}
        self.watch = [self.project / name for name in self.sources] + [self.lean, self.lake]
        if self.direct:
            self.watch.append(self.work / author_compiler.PATH)
        provenance = self.work / "controller-context.json"
        if provenance.is_file():
            self.watch.append(provenance)
        self.key = digest({"schema": "mpv-draft-build/1", "work": str(self.work), "project": str(self.project),
                           "context": file_binding(provenance) if provenance.is_file() else None,
                           "tools": [file_binding(x) for x in (self.lean, self.lake, __file__, self.api.__file__)],
                           "sources": self.sources, "modules": self.modules, "layout": self.layout, "compiler": self.direct,
                           "packages": str((self.project / ".lake/packages").resolve()),
                           "environment": {k: v for k, v in os.environ.items()
                                           if k.startswith(("LEAN_", "LAKE_", "ELAN_")) or k == "PATH"}})
        self.cache = inside(self.work, ".runtime/author-requests", exists=False)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.original = [stamp(path) for path in self.watch]
        self.changed = False
        self.next_poll = 0.
        self.ensure_current()

    def stale(self):
        try:
            return self.original != [stamp(path) for path in self.watch]
        except OSError:
            return True

    def stop(self):
        if self.cancelled():
            return True
        now = time.monotonic()
        if now >= self.next_poll:
            self.next_poll = now + .35
            self.changed |= self.stale()
        return self.changed

    @contextmanager
    def compiling(self, module, *, prerequisite=False):
        """Finish an unchanged import while a later file is being edited.

        The *request* remains bound to every original file. The compiler
        may record this one import in its private cache, then the next
        request-level guard rejects the stale batch. Any ambiguous import
        syntax causes scope() to select the full project.
        """
        protected = scope(self.project, self.layout, (module,)) if prerequisite else self.layout
        ignored = {self.project / file for name, file in self.modules.items() if name not in protected}
        if not ignored or not protected.keys() <= self.modules.keys():
            yield self.stop
            self.ensure_current()
            return
        watched = [(p,s) for p,s in zip(self.watch,self.original,strict=True) if p not in ignored]
        def stop():
            if self.cancelled() or self.changed:
                return True
            try:
                self.changed |= any(stamp(p) != expected for p,expected in watched)
            except OSError:
                self.changed = True
            return self.changed

        yield stop
        if self.cancelled():
            raise Interrupted("The import's author assignment is no longer active.")
        require(not stop() and all(file_sha256(self.project / k) == v
                for k,v in self.sources.items() if self.project / k not in ignored),
                "An import, tool or build setting changed during compilation.")
        if self.stale():
            sources, layout = self.api.source_snapshot(self.project, layout_timeout=self.timeout)
            require(layout == self.layout and not stop() and all(sources.get(k) == v
                    for k,v in self.sources.items() if self.project / k not in ignored),
                    "Import layout changed while a later file was being edited.")
            self.changed = True

    def ensure_current(self, *, verify_layout=False):
        if self.cancelled():
            raise Interrupted("Author request is no longer active.")
        if verify_layout:
            sources, layout = self.api.source_snapshot(self.project, layout_timeout=self.timeout)
            require(layout == self.layout and all(sources.get(name) == value for name, value in self.sources.items()),
                    "Lean source layout or imported inputs changed during the draft check.")
        require(not self.changed and not self.stale() and all(
            file_sha256(self.project / name) == value for name, value in self.sources.items()),
            "Lean source or tools changed during the draft check.")

    @contextmanager
    def lease(self, target):
        lock = inside(self.cache, target + ".lock", exists=False)
        deadline = time.monotonic() + self.timeout
        with lock.open("a+") as stream:
            while True:
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    self.ensure_current()
                    require(time.monotonic() < deadline, "Timed out waiting for a matching author request.")
                    time.sleep(.1)
            try:
                self.ensure_current()
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def products(self):
        root = inside(self.project, ".lake/build/lib/lean")
        return {k: module_parts(inside(root, k.replace(".", "/") + ".olean")) for k in self.modules}

    def build(self, destination):
        """A second caller joins the exact successful build after Lake confirms freshness."""
        if self.direct:
            from . import author_compiler
            return author_compiler.build(self, destination)
        argv = [str(self.lake), "build", *("+" + k for k in self.modules)]
        marker = inside(self.cache, self.key + ".json", exists=False)
        # Serialize overlapping generations for the same target, even after an edit.
        with self.lease(digest(["build", str(self.project), sorted(self.modules)])):
            if marker.is_file():
                try:
                    saved = load_json(marker)
                    prior = inside(self.work, saved["directory"])
                    if (saved["key"] == self.key and saved["products"] == self.products()
                            and completed(prior, saved["log"], argv, self.project)):
                        # Confirm tracked package/trace dependencies, not only local bytes.
                        verify = self.work / "author-freshness" / uuid4().hex
                        execute([*argv[:2], "--no-build", *argv[2:]], self.project, verify,
                                timeout=self.timeout, cancelled=self.stop)
                        self.ensure_current(verify_layout=True)
                        if saved["products"] == self.products():
                            return prior, load_json(prior / "receipt.json"), True
                except (OSError, ValueError, KeyError, TypeError):
                    # Changed products, invalid log or stale Lake trace. Rebuild.
                    self.ensure_current()
            result = execute(argv, self.project, destination, timeout=self.timeout, cancelled=self.stop)
            self.ensure_current(verify_layout=True)
            try:
                products = self.products()
            except (OSError, ContractError):
                # A nonstandard Lake output layout can build but cannot be reused.
                return destination, result, False
            write_json(marker, {"key": self.key, "directory": destination.relative_to(self.work).as_posix(),
                                "log": evidence_files(destination), "products": products})
            return destination, result, False
