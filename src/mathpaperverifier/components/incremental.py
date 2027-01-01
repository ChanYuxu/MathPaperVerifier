"""Controller-owned build workspaces and content-bound module evidence reuse."""
from contextlib import contextmanager
from pathlib import Path
import fcntl
from hashlib import sha256
from base64 import b64encode, b64decode
import gzip
from io import BytesIO
import importlib.util
import json
import os
import re
import shutil
import time
import uuid
import zlib

from ..core.traversal import reachable
from ..core.contracts import Interrupted, canonical, digest, load_json, require, write_json
from ..core.files import file_binding, inside, tree_manifest, file_sha256


def write_record(path, value):
    """Compress only private module reuse records. Keep public Lean catalogues unchanged."""
    payload = canonical(value)
    record = {"sha256":sha256(payload).hexdigest()}
    if len(payload) >= 262144:
        packed = gzip.compress(payload, compresslevel=1, mtime=0)
        record.update(encoding="gzip+base64", bytes=len(payload),
                      packed=b64encode(packed).decode("ascii"))
    else:
        record["data"] = value
    write_json(path, record)


def read_record(path):
    record = load_json(path)
    if "data" in record:
        require(set(record)=={"sha256","data"}, "Unexpected module evidence envelope.")
        value = record["data"]
    else:
        require(set(record)=={"sha256","encoding","bytes","packed"} and record["encoding"]=="gzip+base64"
                and type(record["bytes"]) is int and record["bytes"] > 0, "Invalid compressed module evidence.")
        try:
            packed = b64decode(record["packed"], validate=True)
            with gzip.GzipFile(fileobj=BytesIO(packed), mode="rb") as stream:
                payload = stream.read(record["bytes"]+1)
            require(len(payload)==record["bytes"] and sha256(payload).hexdigest()==record["sha256"],
                    "Compressed module evidence differs from its receipt.")
            value = json.loads(payload)
            require(canonical(value)==payload, "Noncanonical module evidence.")
        except (EOFError, OSError, ValueError, OverflowError, TypeError, zlib.error) as exc:
            raise ValueError("Invalid compressed module evidence.") from exc
        return value
    require(record["sha256"] == digest(value), "Module evidence cache changed.")
    return value


def legacy_api():
    path = Path(__file__).resolve().parents[3] / "vendor/pmr_v1/scripts/lean_environment_audit.py"
    spec = importlib.util.spec_from_file_location("mpv_incremental_extractor_api", path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


@contextmanager
def build_workspace(context, project, *, empty_only=False):
    """Preserve only controller-built products; unchanged source keeps its mtime."""
    from .lean import tools_for
    lean, lake = tools_for(project)
    source = tree_manifest(project)
    config = {name: row for name, row in source.items() if name in {"lean-toolchain", "lakefile.toml", "lakefile.lean", "lake-manifest.json"}}
    key = digest({"scope": context.audit_workspace or "integrated", "configuration": config,
                  "packages": context.config.get("packages_dir"), "tools": [file_binding(lean), file_binding(lake)]})
    root = context.run / ".runtime/lean-workspaces" / key
    root.mkdir(parents=True, exist_ok=True)
    with (root / "lease.lock").open("a+") as lease:
        started = time.monotonic()
        limit = context.config.get("command_timeout_seconds", 120)
        waiting = False
        while True:
            try:
                fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB); break
            except BlockingIOError:
                if context.cancelled():
                    raise Interrupted("Incremental workspace wait cancelled.")
                if empty_only:
                    context.emit("controller_cache_deferred", {"workspace":key, "reason":"Formal workspace is busy."})
                    yield None
                    return
                elapsed = time.monotonic() - started
                if not waiting:
                    context.emit("incremental_workspace_wait", {"workspace":key, "limit_seconds":limit})
                    waiting = True
                require(elapsed < limit, f"Timed out waiting for incremental Lean workspace {key} after {limit}s.")
                time.sleep(min(.05, limit - elapsed))
        try:
            if waiting:
                context.emit("incremental_workspace_acquired", {"workspace":key, "wait_seconds":time.monotonic()-started})
            target = root / "project"; target.mkdir(exist_ok=True)
            build = target / ".lake/build"; guard = root / "compiled-products.json"
            if empty_only and (build.exists() or build.is_symlink() or guard.exists() or any(target.iterdir())):
                # Speculative work cannot supersede a formal workspace.
                yield None
                return
            if build.is_dir() and (not guard.is_file() or load_json(guard) != tree_manifest(build)):
                quarantine = root / ("untrusted-build-" + uuid.uuid4().hex)
                build.rename(quarantine)
                context.emit("incremental_build_quarantined", {"workspace": key})
            old = tree_manifest(target)
            for name in set(old) - source.keys():
                inside(target, name).unlink()
            for name, value in source.items():
                if old.get(name) != value:
                    destination = inside(target, name, exists=False)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(inside(project, name), destination)
            if context.config.get("packages_dir"):
                packages = target / ".lake/packages"; packages.parent.mkdir(exist_ok=True)
                if not packages.exists():
                    packages.symlink_to(Path(context.config["packages_dir"]).resolve(strict=True), target_is_directory=True)
                require(packages.is_symlink() and packages.resolve() == Path(context.config["packages_dir"]).resolve(), "Incremental package cache changed.")
            require(tree_manifest(target) == source == tree_manifest(project), "Source changed while preparing the incremental workspace.")
            context.emit("incremental_workspace", {"workspace": key, "changed_files": sorted(name for name in source if old.get(name) != source[name]),
                         "retained_source_files": sum(old.get(name) == row for name, row in source.items())})
            try:
                yield target
            finally:
                if build.is_dir():
                    write_json(guard, tree_manifest(build))
            require(tree_manifest(target) == source == tree_manifest(project), "Incremental build changed its frozen source.")
        finally:
            fcntl.flock(lease.fileno(), fcntl.LOCK_UN)


def module_keys(project, before, modules, tooling):
    """An unchanged module can be reused only with unchanged import sources."""
    from .lean import source_display_tool
    graph, unknown = {}, False
    for name, path in modules.items():
        text = source_display_tool().lean_mask((project / path).read_text())
        imported = set()
        for line in text.splitlines():
            if not re.search(r"\bimport\b", line):
                continue
            match = re.fullmatch(r"\s*(?:(?:public|private|meta)\s+)*import\s+([\w'.\s]+)", line)
            if not match:
                unknown = True; continue
            imported.update(item for item in match[1].split() if item in modules)
        graph[name] = imported
    configuration = {name: value for name, value in before.items() if not name.endswith(".lean")}
    result = {}
    for name in modules:
        closure = reachable([name], graph.__getitem__)
        if unknown:
            closure = set(modules)
        result[name] = digest({"tooling": tooling, "configuration": configuration, "project_context": str(project.resolve()),
                               "source_import_closure": {item: before[modules[item]] for item in sorted(closure)}})
    return result


def extract(project, requested, receipt_root, timeout, inspected, comparisons, negations, cache_root, *, distinct=()):
    """Use the unchanged extractor contracts, reusing only verified module rows."""
    api = legacy_api()
    before, modules = api.source_snapshot(project, layout_timeout=timeout)
    require(set(requested) <= modules.keys(), "Requested audit module is absent from the frozen source layout.")
    env = dict(os.environ)
    lean, lake, pin = api.pinned_tools(project, env)
    template_path = Path(api.__file__).with_name("lean_environment_audit.lean.in")
    from .kernel_details import review_template, review_template_hash
    template = review_template(template_path, shared=True)
    tooling = {"native": file_sha256(__file__), "wrapper": file_sha256(api.__file__),
               "template": review_template_hash(template_path, shared=True), "lean": file_sha256(lean), "lake": file_sha256(lake)}
    keys = module_keys(project, before, modules, tooling)
    cache_root.mkdir(parents=True, exist_ok=True)
    cached = {}
    for name, key in keys.items():
        path = cache_root / (key + ".json")
        if path.is_file():
            value = read_record(path)
            require(value["key"] == key and value["module"] == name, "Module evidence cache has another target.")
            cached[name] = value
    directory = receipt_root / (time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + uuid.uuid4().hex[:10])
    directory.mkdir(parents=True)
    from ..core.lean_bindings import DECLARATION_NAME

    inspected = sorted(set(inspected))
    require(all(DECLARATION_NAME.fullmatch(name) for name in inspected), "Use full Lean declaration names.")
    def generate(exports):
        import json
        text = template.replace("@@PROJECT_IMPORTS@@", "\n".join("import " + name for name in modules))
        text = text.replace("@@SELECTED_MODULES@@", "#[" + ", ".join("`" + name for name in modules) + "]")
        text = text.replace("@@INSPECTED_DECLARATIONS@@", "#" + json.dumps(inspected, ensure_ascii=False))
        for marker, pairs in (("@@STATEMENT_COMPARISONS@@", comparisons), ("@@STATEMENT_NEGATIONS@@", negations),
                              ("def expectDistinct : Array (String × String) := #[]", distinct)):
            require(all(DECLARATION_NAME.fullmatch(item) for pair in pairs for item in pair), "Use full comparison declaration names.")
            body = "#[" + ", ".join("(" + ", ".join(json.dumps(item) for item in pair) + ")" for pair in sorted(set(map(tuple, pairs)))) + "]"
            if marker.startswith("def "):
                body = marker.removesuffix("#[]") + body
            require(text.count(marker) == 1, "The pinned comparison configuration changed.")
            text = text.replace(marker, body)
        text = text.replace("def rejectMismatchedComparisons : Bool := false", "def rejectMismatchedComparisons : Bool := true")
        marker = "def inspectedDeclarations"
        text = text.replace(marker, "def exportedModules : Array Name := #[" + ", ".join("`" + name for name in exports) + "]\n" + marker)
        needle = "if PMREnvironmentAudit.selectedModules.contains module then\n          locals :="
        require(text.count(needle) == 1, "Pinned extractor row loop changed; update the incremental adapter.")
        text = text.replace(needle, "if PMREnvironmentAudit.exportedModules.contains module then\n          locals :=")
        # Empty fresh output is valid when every current module has bound rows.
        text = text.replace('    if rows.isEmpty then\n      throwError "no project-local declarations found"\n', "")
        local_paths = "    let localPaths ← PMREnvironmentAudit.selectedModules.mapM fun mod => do\n      return (mod.toString, (← findOLean mod).toString)\n"
        text = text.replace('    return Json.mkObj [\n      ("extractor_schema",', local_paths + '    return Json.mkObj [\n      ("extractor_schema",')
        text = text.replace('      ("external_module_paths", toJson external),', '      ("external_module_paths", toJson external),\n      ("local_module_paths", toJson localPaths),')
        path = directory / "ExtractEnvironment.lean"; path.write_text(text)
        return path
    lean_version = api.execute([str(lean), "--version"], project, env, directory, "lean-version", timeout)
    lake_version = api.execute([str(lake), "--version"], project, env, directory, "lake-version", timeout)
    build = api.execute([str(lake), "build", *("+" + name for name in modules)], project, env, directory, "build", timeout)
    layout = None
    if any(path != name.replace(".", "/") + ".lean" for name, path in modules.items()):
        layout = api.execute([str(lake), "query", "--json", "--no-build", *("+" + name + ":lean" for name in modules)],
                             project, env, directory, "source-layout", timeout)
        actual = [Path(json.loads(line)) for line in Path(layout["stdout_file"]).read_text().splitlines()]
        require([(project / path).resolve() for path in actual] == [(project / path).resolve() for path in modules.values()], "Lake resolved another source layout.")
    from .audit_cache import module_parts
    for name in list(cached):
        value = cached[name]
        path = Path(value["compiled_path"])
        require(path.resolve().is_relative_to(project.resolve()), "Cached local module escaped its checked workspace.")
        try:
            current_parts = module_parts(path)
        except OSError:
            current_parts = None
        if current_parts != value["compiled_parts"]:
            del cached[name]
    generated = generate([name for name in modules if name not in cached])
    execution = api.execute([str(lake), "env", str(lean), str(generated)], project, env, directory, "extraction", timeout, compress_stdout=True)
    raw = api.read_extraction_payload(Path(execution["stdout_file"]), gzip_encoded=True)
    external = api.imported_module_fingerprints(raw, modules, project)
    if any(value["external_imports"] != external for value in cached.values()):
        cached = {}
        generated = generate(list(modules))
        execution = api.execute([str(lake), "env", str(lean), str(generated)], project, env, directory, "extraction-after-environment-change", timeout, compress_stdout=True)
        raw = api.read_extraction_payload(Path(execution["stdout_file"]), gzip_encoded=True)
        external = api.imported_module_fingerprints(raw, modules, project)
    fresh = list(raw["declarations"])
    require(all(row["module"] not in cached for row in fresh), "Fresh extraction overlapped a reused module.")
    raw["declarations"] = fresh + [row for value in cached.values() for row in value["rows"]]
    rows = api.validate_payload(raw, modules, before)
    for label, pairs in (("statement_comparisons", comparisons), ("statement_negations", negations)):
        require([(row["interface"], row["proof"]) for row in raw[label]] == sorted(set(map(tuple, pairs)))
                and all(type(row["equal"]) is bool for row in raw[label]), "Actual Lean comparison coverage changed.")
    imported_rows = api.inspected_rows(raw, rows, external, inspected)
    after, after_modules = api.source_snapshot(project, layout_timeout=timeout)
    require(before == after and modules == after_modules, "Source changed during incremental extraction.")
    for name, key in keys.items():
        if name in cached:
            continue
        path = Path(dict(raw["local_module_paths"])[name])
        if not path.is_absolute():
            path = project / path
        require(path.resolve().is_relative_to(project.resolve()), "A local source module resolved outside its checked workspace.")
        value = {"key": key, "module": name, "rows": [row for row in fresh if row["module"] == name],
                 "compiled_path": str(path), "compiled_parts": module_parts(path),
                 "external_imports": external, "original_extraction": execution, "source": before[modules[name]]}
        write_record(cache_root / (key + ".json"),value)
    api.archive_large_body_exprs(rows); api.archive_large_body_exprs(imported_rows)
    return {"schema_version": "pmr-lean-declarations/1", "complete": True, "includes_private": True, "includes_unused": True,
            "project": str(project), "lean_toolchain": pin, "scope": "All frozen source modules; unchanged module evidence is rebound after source/import/tool validation.",
            "modules": modules, "requested_modules": list(requested), "scanned_files": before, "source_hashes": sorted(set(before.values())),
            "actual_imported_modules": raw["actual_imported_modules"], "imported_module_fingerprints": external,
            "declarations": rows, "inspected_declarations": imported_rows, "statement_comparisons": raw["statement_comparisons"],
            "statement_negations": raw["statement_negations"], "definition_body_format": api.DEFINITION_BODY_FORMAT,
            "toolchain_executables": {"lean": file_binding(lean), "lake": file_binding(lake)},
            "extractor": {"wrapper_sha256": tooling["native"], "template_sha256": tooling["template"], "generated_tool": str(generated), "generated_tool_sha256": file_sha256(generated)},
            "module_declaration_counts": {name: sum(row["module"] == name for row in rows) for name in modules},
            "module_reuse": {"reused": {name: {"source_sha256": value["source"], "original_extraction": value["original_extraction"]} for name, value in cached.items()},
                             "fresh": [name for name in modules if name not in cached]},
            "execution_evidence": {"directory": str(directory), "lean_version": lean_version, "lake_version": lake_version, "build": build, "extraction": execution,
                                   **({"source_layout": layout} if layout else {})}}
