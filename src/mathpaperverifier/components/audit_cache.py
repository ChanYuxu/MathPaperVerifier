"""Rebind exact machine receipts only after checking source, tools and imports."""
from functools import lru_cache
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import uuid

from ..core.contracts import digest, load_json, require, write_json
from ..core.files import file_binding, freeze_tree, tree_manifest, verify_tree, file_sha256


@lru_cache(maxsize=1)
def extractor_api():
    path = Path(__file__).resolve().parents[3] / "vendor/pmr_v1/scripts/lean_environment_audit.py"
    spec = importlib.util.spec_from_file_location("mpv_cache_extractor", path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def module_parts(path):
    result = {}
    for suffix in (".olean", ".olean.server", ".olean.private", ".ir"):
        part = path.with_suffix(suffix)
        if suffix == ".olean" or part.is_file():
            result[suffix] = file_sha256(part)
    return result


def cache_key(context, project, modules, checks, inspect, replay, tools):
    return digest({"source": tree_manifest(project), "modules": sorted(modules),
                   "checks": sorted(checks, key=lambda row: row["id"]), "inspect": sorted(set(inspect)),
                   "replay": replay, "tools": [file_binding(path) for path in tools],
                   "packages": context.config.get("packages_dir"), "policy": "mpv-paper/2"})


def get(context, key, project, destination):
    root = context.run / "cache/lean" / key
    if not (root / "record.json").is_file():
        return None
    record = load_json(root / "record.json")
    require(record["key"] == key, "Machine-receipt cache key changed.")
    verify_tree(root / "receipts", record["manifest"])
    for item in record["imports"]:
        path = Path(item["path"])
        if item["relative"]:
            path = project / path
        try:
            actual = module_parts(path)
        except OSError:
            return None
        if actual != item["parts"]:
            return None
    if destination.exists():
        destination.rmdir()  # only the caller's newly created empty directory
    freeze_tree(root / "receipts", destination)
    write_json(destination / "rebind.json", {"schema": "mpv-machine-rebind/2", "cache": key,
               "original_receipt_manifest": record["manifest"]["sha256"], "source": digest(tree_manifest(project)),
               "current_attempt": context.attempt, "imports_rechecked": len(record["imports"]), "new_process_execution": False})
    from .catalogue_transport import catalogue_path
    catalogue = load_json(catalogue_path(destination))
    rows = {row["lean_name"]: row for row in catalogue["declarations"] + catalogue.get("inspected_declarations", [])}
    replay = load_json(root / "replay.json")
    context.emit("audit_cache_hit", {"key": key, "imports_rechecked": len(record["imports"])})
    return catalogue, rows, replay


def put(context, key, project, directory, catalogue, replay):
    target = context.run / "cache/lean" / key
    if target.exists():
        return
    source = catalogue["execution_evidence"]["extraction"]
    raw = extractor_api().read_extraction_payload(Path(source["stdout_file"]), gzip_encoded=source.get("stdout_encoding") == "gzip")
    imports = []
    for module, name in raw["external_module_paths"]:
        path = Path(name)
        absolute = (project / path).resolve()
        relative = absolute.is_relative_to(project.resolve())
        location = absolute.relative_to(project.resolve()) if relative else absolute
        imports.append({"module": module, "path": str(location), "relative": relative, "parts": module_parts(absolute)})
    staging = target.with_name(key + ".staging-" + uuid.uuid4().hex)
    staging.mkdir(parents=True)
    try:
        manifest = freeze_tree(directory, staging / "receipts")
        write_json(staging / "replay.json", replay)
        write_json(staging / "record.json", {"key": key, "manifest": manifest, "imports": imports})
        try:
            staging.rename(target)
        except FileExistsError:
            pass
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    context.emit("audit_cache_miss", {"key": key})
