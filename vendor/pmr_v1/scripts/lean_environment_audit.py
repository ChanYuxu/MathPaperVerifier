#!/usr/bin/env python3
"""Catalogue actual local Lean constants, including private and unused constants.

No mathematical verdict is produced. The pinned Lake/Lean process builds every
discovered project module, then executes Lean reflection in a generated tool.
Raw argv/stdout/stderr/exit codes and generated source remain in a sidecar folder.
Only the final catalogue is printed to stdout. Any incomplete extraction fails.
This is environment evidence, not a mathematical verdict or kernel replay.
Supports pinned installed Elan toolchains and root-relative TOML Lean projects.
"""

from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid
import zlib


HERE = Path(__file__).resolve().parent
# Match lean_source_audit.py and the record tool's source-snapshot exclusions.
# In particular, ordinary directories named build/dist can contain Lean source.
IGNORED = frozenset({".git", ".lake", ".venv", "node_modules", "__pycache__",
                     ".DS_Store", ".runtime", "workspace", ".env", "auth.json"})
PIN_FILES = {"lean-toolchain", "lakefile.toml", "lakefile.lean", "lake-manifest.json"}
MARKER = "PMR_LEAN_AUDIT_JSON:"
BODY_EXPR_ARCHIVE_THRESHOLD = 64 * 1024
BODY_EXPR_ARCHIVE_ENCODING = "gzip+base64"
DEFINITION_BODY_FORMAT = (
    "actual ConstantInfo.value? (allowOpaque=true) in lean-expr-dag/1 JSON; shared expression nodes; UTF-8 bodies of at most "
    f"{BODY_EXPR_ARCHIVE_THRESHOLD} bytes remain in body_expr_repr; larger bodies have "
    "body_expr_repr=null and body_expr_archive={encoding:gzip+base64, "
    "original_utf8_bytes, sha256, data}, using gzip level 9 with mtime=0; restore by "
    "strict base64 decoding, gzip decompression, verifying the original UTF-8 byte "
    "length and SHA256, then UTF-8 decoding (restore_body_expr_repr); "
    "body_expr_repr=null without body_expr_archive means no body exists; no proof "
    "text is truncated or omitted; raw extraction stdout remains in its receipt"
)


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def archive_large_body_exprs(declarations: list[dict]) -> None:
    """Losslessly compact validated rows, leaving their other evidence unchanged."""
    for row in declarations:
        body = row["body_expr_repr"]
        if body is None:
            continue
        raw = body.encode("utf-8")
        if len(raw) <= BODY_EXPR_ARCHIVE_THRESHOLD:
            continue
        row["body_expr_archive"] = {
            "encoding": BODY_EXPR_ARCHIVE_ENCODING,
            "original_utf8_bytes": len(raw),
            "sha256": sha(raw),
            "data": base64.b64encode(gzip.compress(raw, compresslevel=9, mtime=0)).decode("ascii"),
        }
        row["body_expr_repr"] = None


def restore_body_expr_repr(row: dict) -> str | None:
    """Return the exact body only after verifying an archive's bytes and SHA256."""
    if not isinstance(row, dict) or "body_expr_repr" not in row:
        raise ValueError("Missing body_expr_repr representation.")
    body = row["body_expr_repr"]
    if "body_expr_archive" not in row:
        if body is None or isinstance(body, str):
            return body
        raise ValueError("Invalid plain body_expr_repr representation.")
    archive = row["body_expr_archive"]
    required = {"encoding", "original_utf8_bytes", "sha256", "data"}
    if (body is not None or not isinstance(archive, dict) or set(archive) != required
            or archive["encoding"] != BODY_EXPR_ARCHIVE_ENCODING
            or type(archive["original_utf8_bytes"]) is not int
            or archive["original_utf8_bytes"] < 0
            or not isinstance(archive["sha256"], str)
            or re.fullmatch(r"[0-9a-f]{64}", archive["sha256"]) is None
            or not isinstance(archive["data"], str)):
        raise ValueError("Invalid body_expr_archive representation.")
    try:
        compressed = base64.b64decode(archive["data"], validate=True)
        raw = gzip.decompress(compressed)
    except (ValueError, OSError, EOFError, zlib.error) as error:
        raise ValueError("Invalid body_expr_archive encoded data.") from error
    if len(raw) != archive["original_utf8_bytes"]:
        raise ValueError("body_expr_archive original UTF-8 byte length mismatch.")
    if sha(raw) != archive["sha256"]:
        raise ValueError("body_expr_archive SHA256 mismatch.")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("body_expr_archive is not valid UTF-8.") from error


def lake_source_roots(config):
    def relative(value):
        path = Path(value)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("Lake source roots must be inside the frozen project.")
        return path

    package = relative(config.get("srcDir", "."))
    roots = {package}
    for field in ("lean_lib", "lean_exe"):
        roots.update(package / relative(target.get("srcDir", ".")) for target in config.get(field, []))
    return sorted(roots, key=lambda path: (-len(path.parts), path.as_posix()))


def source_configuration(project, scanned, timeout, worker_root):
    if "lakefile.toml" in scanned:
        return tomllib.loads((project / "lakefile.toml").read_text())
    if timeout is None:
        return {}
    env = {key: value for key, value in os.environ.items()
           if key not in {"LEAN_PATH", "LEAN_SRC_PATH", "LEAN_SYSROOT", "LAKE_CONFIG"}}
    env["GIT_ALLOW_PROTOCOL"] = ""
    lean, lake, _ = pinned_tools(project, env)
    env["PATH"] = str(lean.parent) + os.pathsep + env.get("PATH", "")
    with tempfile.TemporaryDirectory(prefix="pmr-lake-layout-", dir=worker_root) as directory:
        stage = Path(directory).resolve()
        for relative in scanned:
            destination = stage / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(project / relative, destination)
        translated = stage / "translated.toml"
        argv = [str(lake), "translate-config", "toml", str(translated)]
        if worker_root is not None:
            from verifier_custody import worker_argv, worker_environment
            argv = worker_argv(stage, argv)
            env = worker_environment(stage, env)
        execute(argv, stage, env, stage, "translate-config", timeout)
        return tomllib.loads(translated.read_text())


def source_snapshot(project: Path, *, layout_timeout=None, worker_root=None) -> tuple[dict[str, str], dict[str, str]]:
    if project.is_symlink() or not project.is_dir():
        raise ValueError("Project root must be a real directory, not a symlink.")
    scanned, modules = {}, {}
    for base, directories, files in os.walk(project, followlinks=False):
        for directory in directories:
            candidate = Path(base) / directory
            if directory not in IGNORED and candidate.is_symlink():
                raise ValueError(f"Project source directory symlink is unsupported: {candidate}")
        directories[:] = sorted(d for d in directories if d not in IGNORED)
        for filename in sorted(files):
            path = Path(base) / filename
            relative = path.relative_to(project).as_posix()
            if path.is_symlink():
                if filename.endswith(".lean") or relative in PIN_FILES:
                    raise ValueError(f"Project source/config symlink is unsupported: {relative}")
                continue
            if not (filename.endswith(".lean") or relative in PIN_FILES):
                continue
            scanned[relative] = sha(path.read_bytes())
    if "lean-toolchain" not in scanned or "lake-manifest.json" not in scanned:
        raise ValueError("A pinned lean-toolchain and lake-manifest.json are required.")
    if len({"lakefile.toml", "lakefile.lean"} & scanned.keys()) != 1:
        raise ValueError("Exactly one root Lake configuration is required.")
    roots = lake_source_roots(source_configuration(project, scanned, layout_timeout, worker_root))
    for relative in sorted(scanned.keys() - PIN_FILES):
        path = Path(relative)
        root = next((root for root in roots if path.is_relative_to(root)), None)
        if root is None:
            raise ValueError(f"Lean source is outside configured Lake source roots: {relative}")
        parts = path.relative_to(root).with_suffix("").parts
        if not all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_']*", part) for part in parts):
            raise ValueError(f"Unsupported Lean module path (fail closed): {relative}")
        module = ".".join(parts)
        if module in modules:
            raise ValueError(f"Duplicate project module: {module}")
        modules[module] = relative
    if not modules:
        raise ValueError("No project Lean modules found.")
    return dict(sorted(scanned.items())), dict(sorted(modules.items()))


def pinned_tools(project: Path, env: dict[str, str]) -> tuple[Path, Path, str]:
    """Use the installed requested toolchain, never an unrelated PATH fallback."""
    pin = (project / "lean-toolchain").read_text(encoding="utf-8").strip()
    if not pin or len(pin.splitlines()) != 1 or "\\" in pin or ".." in pin:
        raise ValueError("Invalid or empty lean-toolchain pin.")
    elan_home = Path(env.get("ELAN_HOME", str(Path.home() / ".elan"))).expanduser()
    installed = elan_home / "toolchains" / pin.replace("/", "--").replace(":", "---") / "bin"
    lean, lake = installed / "lean", installed / "lake"
    if not all(path.is_file() and os.access(path, os.X_OK) for path in (lean, lake)):
        raise ValueError(f"Pinned Lean/Lake toolchain is not installed: {installed}")
    env["PATH"] = str(installed) + os.pathsep + env.get("PATH", "")
    return lean, lake, pin


def validate_payload(raw: dict, module_files: dict[str, str], before: dict[str, str]) -> list[dict]:
    """Validate the runtime result and bind each actual declaration to source bytes."""
    if not isinstance(raw, dict) or raw.get("extractor_schema") != "pmr-lean-environment-raw/1":
        raise ValueError("Unexpected actual Lean payload schema.")
    for field in ("requested_modules", "actual_imported_modules"):
        if not isinstance(raw.get(field), list) or not all(isinstance(v, str) for v in raw[field]):
            raise ValueError(f"Missing actual module list: {field}.")
    if set(raw["requested_modules"]) != set(module_files):
        raise ValueError("Actual Lean selected-module list differs from complete source snapshot.")
    if not set(module_files) <= set(raw["actual_imported_modules"]):
        raise ValueError("Some current project modules were not imported.")
    declarations = raw.get("declarations")
    if not isinstance(declarations, list) or not declarations:
        raise ValueError("Empty actual declaration catalogue.")
    names, result = set(), []
    for original in declarations:
        if not isinstance(original, dict):
            raise ValueError("Invalid actual declaration row.")
        row = dict(original)
        name, module = row.get("lean_name"), row.get("module")
        if (not isinstance(name, str) or not name or name in names
                or not isinstance(module, str) or module not in module_files):
            raise ValueError("Missing, duplicate, or foreign declaration in actual output.")
        names.add(name)
        if not isinstance(row.get("type"), str) or not row["type"]:
            raise ValueError(f"Missing actual type for {name}.")
        for field in ("axioms", "dependencies"):
            values = row.get(field)
            if (not isinstance(values, list) or not all(isinstance(v, str) and v for v in values)
                    or len(values) != len(set(values))):
                raise ValueError(f"Missing or invalid actual {field} for {name}.")
        if "type_dependencies" in row:
            validate_dependency_roles(row)
        for field in ("private", "unsafe", "partial"):
            if not isinstance(row.get(field), bool):
                raise ValueError(f"Missing actual {field} flag for {name}.")
        for field in ("type_expr_repr", "expanded_type_expr_repr"):
            if not isinstance(row.get(field), str) or not row[field]:
                raise ValueError(f"Missing actual structural {field} for {name}.")
        if ("body_expr_repr" not in row
                or not (row["body_expr_repr"] is None or isinstance(row["body_expr_repr"], str))
                or "body_expr_archive" in row):
            raise ValueError(f"Missing or invalid actual body_expr_repr for {name}.")
        row["source_file"] = module_files[module]
        row["source_sha256"] = before[row["source_file"]]
        row["expanded_type_fingerprint"] = sha(row["type"].encode("utf-8"))
        result.append(row)
    return sorted(result, key=lambda row: row["lean_name"])


def validate_dependency_roles(row):
    for field in ("type_dependencies", "body_dependencies", "body_type_dependencies"):
        values = row.get(field)
        if (not isinstance(values, list) or not all(isinstance(v, str) and v for v in values)
                or len(set(values)) != len(values)):
            raise ValueError(f"Invalid {field} for {row.get('lean_name')}.")
    if not all(type(row.get(field)) is bool for field in ("is_proof", "returns_prop")):
        raise ValueError(f"Invalid declaration roles for {row.get('lean_name')}.")
    premises = row.get("explicit_premises")
    if not isinstance(premises, list) or any(
        not isinstance(p, dict) or set(p) != {"head", "parameter"}
        or not all(isinstance(v, str) and v for v in p.values()) for p in premises
    ):
        raise ValueError(f"Invalid explicit premises for {row.get('lean_name')}.")


def inspected_rows(raw, local_rows, modules, requested):
    local_names = {row["lean_name"] for row in local_rows}
    rows = raw.get("inspected_declarations", [])
    indexed = {}
    for row in rows:
        name, module = row["lean_name"], row["module"]
        if (name not in requested or name in indexed or name in local_names or module not in modules
                or any(type(row.get(flag)) is not bool for flag in ("unsafe", "partial", "private"))
                or not isinstance(row.get("type"), str) or not row["type"]
                or not isinstance(row.get("axioms"), list)):
            raise ValueError(f"Invalid inspected imported declaration: {name}.")
        validate_dependency_roles(row)
        indexed[name] = row | {"module_sha256": modules[module],
                               "expanded_type_fingerprint": sha(row["type"].encode("utf-8"))}
    if set(requested) - local_names != indexed.keys():
        raise ValueError("Imported declaration inspection did not cover every requested declaration.")
    return [indexed[name] for name in sorted(indexed)]


def imported_module_fingerprints(raw: dict, local_modules: dict[str, str], project: Path) -> dict:
    """Bind imported module parts to content, independently of checkout paths."""
    entries = raw.get("external_module_paths")
    expected = set(raw["actual_imported_modules"]) - local_modules.keys()
    if not isinstance(entries, list) or not all(
        isinstance(row, list) and len(row) == 2 and all(isinstance(v, str) and v for v in row)
        for row in entries
    ):
        raise ValueError("Missing actual imported module paths.")
    paths = dict(entries)
    if len(paths) != len(entries) or set(paths) != expected:
        raise ValueError("Actual imported module paths do not cover the external environment.")
    fingerprints = {}
    for module, filename in sorted(paths.items()):
        path = project / filename
        if path.suffix != ".olean":
            raise ValueError(f"Unexpected compiled module extension: {module}")
        hashes = {}
        for suffix in (".olean", ".olean.server", ".olean.private", ".ir"):
            part = path.with_suffix(suffix)
            if suffix == ".olean" or part.is_file():
                with part.open("rb") as stream:
                    before = os.fstat(stream.fileno())
                    hashes[suffix] = hashlib.file_digest(stream, "sha256").hexdigest()
                    after = part.stat()
                if (before.st_ino, before.st_size, before.st_mtime_ns) != (
                    after.st_ino, after.st_size, after.st_mtime_ns
                ):
                    raise ValueError(f"Imported module part changed during fingerprinting: {module}")
        fingerprints[module] = sha(json.dumps(hashes, sort_keys=True).encode("utf-8"))
    return fingerprints


def write_compressed_stdout(pipe, destination) -> str:
    """Archive the actual process bytes and return their uncompressed digest."""
    digest = hashlib.sha256()
    with pipe, gzip.GzipFile(filename="", mode="wb", compresslevel=3,
                             fileobj=destination, mtime=0) as archive:
        while chunk := pipe.read(1024 * 1024):
            archive.write(chunk)
            digest.update(chunk)
    return digest.hexdigest()


def execute(argv: list[str], project: Path, env: dict[str, str], directory: Path,
            stage: str, timeout: int, *, compress_stdout: bool = False) -> dict:
    start = time.time()
    record = {"argv": argv, "cwd": str(project), "started_unix": start,
              "pinned_bin_path": env.get("PATH", "").split(os.pathsep)[0]}
    stdout_name = f"{stage}.stdout.txt"
    if compress_stdout:
        stdout_name += ".gz"
    stdout_path = directory / stdout_name
    stderr_path = directory / f"{stage}.stderr.txt"
    try:
        with stdout_path.open("wb") as out, stderr_path.open("wb") as err, ExitStack() as stack:
            process = subprocess.Popen(argv, cwd=project, env=env,
                                       stdout=subprocess.PIPE if compress_stdout else out, stderr=err,
                                       start_new_session=(os.name == "posix"))
            writer = None
            if compress_stdout:
                worker = stack.enter_context(ThreadPoolExecutor(max_workers=1))
                writer = worker.submit(write_compressed_stdout, process.stdout, out)
            try:
                record["exit_code"] = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGTERM)
                else:
                    process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                    process.wait()
                record.update(exit_code=None, error="timeout", timeout_seconds=timeout,
                              terminated_process_exit_code=process.returncode)
            if writer is not None:
                record.update(stdout_encoding="gzip", stdout_raw_sha256=writer.result())
    except OSError as error:
        record.update(exit_code=None, error=str(error))
    record.update(elapsed_seconds=time.time() - start,
                  stdout_file=str(stdout_path), stderr_file=str(stderr_path))
    for key, path in (("stdout_sha256", stdout_path), ("stderr_sha256", stderr_path)):
        if path.is_file():
            with path.open("rb") as stream:
                record[key] = hashlib.file_digest(stream, "sha256").hexdigest()
    (directory / f"{stage}.process.json").write_text(json.dumps(record, indent=2) + "\n")
    if record["exit_code"] != 0:
        raise ValueError(f"Actual {stage} process failed; raw evidence: {directory}")
    return record


def read_extraction_payload(path: Path, *, gzip_encoded: bool = False) -> dict:
    """Keep long output lines in bytes until the one audit record is decoded."""
    marker = MARKER.encode("ascii")
    payload = None
    with (gzip.open(path, "rb") if gzip_encoded else path.open("rb")) as stream:
        for line in stream:
            if line.startswith(marker):
                if payload is not None:
                    raise ValueError("Expected exactly one actual Lean audit payload.")
                payload = json.loads(line[len(marker):])
                if not isinstance(payload, dict):
                    raise ValueError("Actual Lean audit payload is not a JSON object.")
    if payload is None:
        raise ValueError("Expected exactly one actual Lean audit payload.")
    return payload


def positive_seconds(value: str) -> int:
    seconds = int(value)
    if seconds <= 0:
        raise argparse.ArgumentTypeError("Timeout must be a positive number of seconds.")
    return seconds


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("modules", nargs="+", help="Required project modules; all local modules are also imported.")
    parser.add_argument("--inspect", metavar="LEAN_NAME", action="append", default=[],
                        help="Also audit a named declaration in the fixed imported environment (repeatable).")
    parser.add_argument("--compare", nargs=2, metavar=("INTERFACE", "PROOF"), action="append", default=[],
                        help="Ask Lean to compare a frozen proposition and a proof's actual target.")
    parser.add_argument("--compare-not", nargs=2, metavar=("INTERFACE", "REFUTATION"), action="append", default=[],
                        help="Ask Lean whether a proof targets the negation of the complete frozen proposition.")
    parser.add_argument("--receipt-dir", type=Path,
                        default=Path(tempfile.gettempdir()) / "pmr-lean-environment-audit",
                        help="Raw process/source/catalogue evidence, outside the audited project.")
    parser.add_argument("--stdout-only", action="store_true",
                        help="Write the catalogue once to stdout. Keep all raw process evidence in the receipt directory.")
    parser.add_argument("--timeout", type=positive_seconds, default=900,
                        help="Positive timeout in seconds for each actual process (default: 900).")
    args = parser.parse_args()
    supplied_project = args.project.expanduser().absolute()
    if supplied_project.is_symlink():
        raise ValueError("Project root cannot be a symlink.")
    project = supplied_project.resolve(strict=True)
    receipts = args.receipt_dir.expanduser().resolve()
    if receipts.is_relative_to(project):
        raise ValueError("Receipt directory must be outside the audited project source tree.")
    directory = receipts / (time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + uuid.uuid4().hex[:10])
    directory.mkdir(parents=True, exist_ok=False)
    print(f"Actual Lean extraction evidence: {directory}", file=sys.stderr, flush=True)
    before, module_files = source_snapshot(project, layout_timeout=args.timeout)
    missing = set(args.modules) - module_files.keys()
    if missing:
        raise ValueError(f"Requested module(s) have no local source: {sorted(missing)}")
    template = HERE / "lean_environment_audit.lean.in"
    text = template.read_text().replace("@@PROJECT_IMPORTS@@", "\n".join(f"import {m}" for m in module_files))
    text = text.replace("@@SELECTED_MODULES@@", "#[" + ", ".join(f"`{m}" for m in module_files) + "]")
    requested = sorted(set(args.inspect))
    if any(not re.fullmatch(r"[\w'.]+", name) for name in requested):
        raise ValueError("Inspection requires a full Lean declaration name.")
    text = text.replace("@@INSPECTED_DECLARATIONS@@",
                        "#" + json.dumps(requested, ensure_ascii=False))
    requests = {}
    for label, supplied in (("statement_comparisons", args.compare), ("statement_negations", args.compare_not)):
        pairs = sorted(set(map(tuple, supplied)))
        if any(not re.fullmatch(r"[\w'.]+", name) for pair in pairs for name in pair):
            raise ValueError("Statement comparisons require full Lean declaration names.")
        lean_pairs = ["(" + ", ".join(json.dumps(name, ensure_ascii=False) for name in pair) + ")"
                      for pair in pairs]
        text = text.replace(f"@@{label.upper()}@@", "#[" + ", ".join(lean_pairs) + "]")
        requests[label] = pairs
    generated = directory / "ExtractEnvironment.lean"
    generated.write_text(text)
    env = dict(os.environ)
    lean, lake, pin = pinned_tools(project, env)
    lean_version = execute([str(lean), "--version"], project, env, directory,
                           "lean-version", args.timeout)
    lake_version = execute([str(lake), "--version"], project, env, directory,
                           "lake-version", args.timeout)
    build = execute([str(lake), "build", *("+" + m for m in module_files)], project, env,
                    directory, "build", args.timeout)
    layout = None
    if any(path != module.replace(".", "/") + ".lean" for module, path in module_files.items()):
        layout = execute([str(lake), "query", "--json", "--no-build",
                          *("+" + module + ":lean" for module in module_files)],
                         project, env, directory, "source-layout", args.timeout)
        actual = [Path(json.loads(line)) for line in Path(layout["stdout_file"]).read_text().splitlines()]
        if [(project / path).resolve() for path in actual] != [(project / path).resolve() for path in module_files.values()]:
            raise ValueError("Lake resolved a different source file than the frozen module layout.")
    extraction = execute([str(lake), "env", str(lean), str(generated)], project, env,
                         directory, "extraction", args.timeout, compress_stdout=True)
    raw = read_extraction_payload(Path(extraction["stdout_file"]), gzip_encoded=True)
    declarations = validate_payload(raw, module_files, before)
    for label, pairs in requests.items():
        comparisons = raw.get(label)
        if (not isinstance(comparisons, list)
                or any(not isinstance(row, dict) or type(row.get("equal")) is not bool for row in comparisons)
                or [(row.get("interface"), row.get("proof")) for row in comparisons] != pairs):
            raise ValueError(f"Lean {label} output does not match the requested pairs.")
    external_fingerprints = imported_module_fingerprints(raw, module_files, project)
    inspected = inspected_rows(raw, declarations, external_fingerprints, requested)
    after, after_modules = source_snapshot(project, layout_timeout=args.timeout)
    if after != before or after_modules != module_files:
        raise ValueError("Project source/config changed during extraction; audit discarded.")
    archive_large_body_exprs(declarations)
    archive_large_body_exprs(inspected)
    catalogue = {
        "schema_version": "pmr-lean-declarations/1",
        "complete": True, "includes_private": True, "includes_unused": True,
        "project": str(project), "lean_toolchain": pin,
        "scope": "Every non-excluded Lean module in the frozen Lake source layout, from the actual imported environment.",
        "excluded_path_names": sorted(IGNORED),
        "coverage_boundary": "Runtime ConstantInfo entries with selected-module origins, including the private environment view; verified on the pinned Lean version, not a universal claim about every Lean version or unimportable source layout.",
        "source_hashes": sorted(set(before.values())), "scanned_files": before,
        "modules": module_files, "requested_modules": args.modules,
        "actual_imported_modules": raw["actual_imported_modules"],
        "imported_module_fingerprints": external_fingerprints,
        "module_origin_method": "Environment.getModuleIdxFor? + allImportedModuleNames; private constant map",
        "type_expansion": ("Structural type fields use lean-expr-dag/1; pp.all=true; "
                           "all project-local abbrev constants structurally unfolded; other definitions retained"),
        "definition_body_format": DEFINITION_BODY_FORMAT,
        "extractor": {"wrapper_sha256": sha(Path(__file__).read_bytes()),
                      "template_sha256": sha(template.read_bytes()),
                      "generated_tool": str(generated), "generated_tool_sha256": sha(generated.read_bytes())},
        "toolchain_executables": {
            "lean": {"path": str(lean), "sha256": sha(lean.read_bytes())},
            "lake": {"path": str(lake), "sha256": sha(lake.read_bytes())}},
        "execution_evidence": {"directory": str(directory), "lean_version": lean_version,
                               "lake_version": lake_version, "build": build, "extraction": extraction},
        "module_declaration_counts": {m: sum(row["module"] == m for row in declarations)
                                      for m in module_files},
        "declarations": declarations,
        "inspected_declarations": inspected,
        "statement_comparisons": raw["statement_comparisons"],
    }
    if args.compare_not:
        catalogue["statement_negations"] = raw["statement_negations"]
    if layout:
        catalogue["execution_evidence"]["source_layout"] = layout
    if args.stdout_only:
        json.dump(catalogue, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        sys.stdout.flush()
        return
    catalogue_path = directory / "catalogue.json"
    with catalogue_path.open("w", encoding="utf-8") as stream:
        json.dump(catalogue, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    with catalogue_path.open(encoding="utf-8") as stream:
        shutil.copyfileobj(stream, sys.stdout)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"Lean environment extraction failed closed: {error}", file=sys.stderr)
        sys.exit(1)
