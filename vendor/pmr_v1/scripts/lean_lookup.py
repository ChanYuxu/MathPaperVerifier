"""Read-only Lean declaration discovery from a project's actual library sources."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tomllib

from source_display import LEAN_DECLARATION_KINDS, LEAN_DECLARATION_MODIFIERS, lean_declarations


SCOPES = ("project", "mathlib", "dependency", "history", "library")
SKIP = {"audit", "exports", "reviews", "node_modules", "_archive", "__pycache__"}
PACKAGE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\Z")
MODULE = re.compile(r"(?:[^\W\d][\w']*\.)*[^\W\d][\w']*\Z")
DECLARATION = re.compile(r"(?:[^\W\d][\w'!?]*\.)*[^\W\d][\w'!?]*\Z")
ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Source:
    scope: str
    name: str
    root: Path
    toolchain: str | None
    compatibility: str
    availability: str
    git_root: Path | None = None
    revision: str | None = None


def read_toolchain(root):
    path = root / "lean-toolchain"
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8").strip() or None


def read_manifest(root, raw=None):
    path = root / "lake-manifest.json"
    if raw is None:
        if not path.is_file():
            return None
        raw = path.read_bytes()
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("packages"), list):
        raise ValueError(f"Invalid Lake manifest: {path}")
    return manifest


def git_pins(manifest):
    return {row["name"]: row["rev"] for row in manifest["packages"] if row["type"] == "git"}


def pin_compatibility(toolchain, manifest, current_toolchain, current_pins):
    if toolchain and toolchain != current_toolchain:
        return "toolchain_differs"
    if not toolchain or manifest is None:
        return "pins_unknown"
    pins = git_pins(manifest)
    if any(name in current_pins and current_pins[name] != rev for name, rev in pins.items()):
        return "git_revision_differs"
    if pins.keys() - current_pins.keys():
        return "additional_dependencies"
    return "matching_toolchain_and_git_pins"


def git(root, *args):
    env = {key: value for key, value in os.environ.items() if key not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}}
    try:
        result = subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args],
                                capture_output=True, timeout=15, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def resolve_dir(base, name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("A Lake package directory must be a nonempty string.")
    return (base / name).resolve()


def source_dirs(root):
    """Find conventional source roots without evaluating a lakefile.lean."""
    path = root / "lakefile.toml"
    directories = {root}
    if path.is_file():
        config = tomllib.loads(path.read_text(encoding="utf-8"))
        default = config.get("srcDir", ".")
        for name in [default, *(entry.get("srcDir", default)
                                 for key in ("lean_lib", "lean_exe") for entry in config.get(key, []))]:
            directory = resolve_dir(root, name)
            if directory.is_relative_to(root):
                directories.add(directory)
    return sorted(directories, key=lambda path: (-len(path.parts), str(path)))


def package_sources(project, manifest, toolchain, formalizations, packages, scopes, skipped):
    cache = ((project / manifest.get("packagesDir", ".lake/packages")).resolve()
             if packages is None else Path(packages).expanduser().resolve())
    if packages is None and not cache.is_dir() and formalizations and read_toolchain(formalizations) == toolchain:
        base_manifest = read_manifest(formalizations)
        if base_manifest:
            cache = resolve_dir(formalizations, base_manifest.get("packagesDir", ".lake/packages"))
    pins = git_pins(manifest)
    for entry in manifest["packages"]:
        name, kind = entry["name"], entry["type"]
        scope = "mathlib" if name == "mathlib" else "dependency"
        if scope not in scopes:
            continue
        if not isinstance(name, str) or not PACKAGE.fullmatch(name):
            raise ValueError(f"Invalid Lake package name: {name!r}")
        if kind == "path":
            root = resolve_dir(project, entry["dir"])
            if root.is_dir():
                linked_toolchain = read_toolchain(root)
                pinned = pin_compatibility(linked_toolchain, read_manifest(root), toolchain, pins)
                yield Source(scope, name, root, linked_toolchain, pinned, "lake_path_dependency")
            else:
                skipped.append({"source": name, "reason": "path_dependency_missing", "path": str(root)})
            continue
        if kind != "git":
            skipped.append({"source": name, "reason": "unsupported_lake_package"})
            continue
        git_root = (cache / name).resolve()
        rev = entry["rev"]
        identity = git(git_root, "rev-parse", "--show-toplevel", "HEAD") if git_root.is_dir() else None
        if not identity or identity.decode().splitlines() != [str(git_root), rev]:
            skipped.append({"source": name, "reason": "pinned_checkout_missing_or_revision_differs",
                            "expected_revision": rev, "path": str(git_root)})
            continue
        root = resolve_dir(git_root, entry.get("subDir") or ".")
        if not root.is_relative_to(git_root) or not root.is_dir():
            skipped.append({"source": name, "reason": "pinned_package_source_directory_missing"})
            continue
        yield Source(scope, name, root, read_toolchain(root) or toolchain,
                     "lake_git_pin_matches", "lake_git_dependency", git_root, rev)


def optional_sources(formalizations, history_ids, libraries, toolchain, pins, scopes, skipped):
    candidates = []
    if "history" in scopes:
        catalog = formalizations / "projects.json" if formalizations else None
        if catalog and catalog.is_file():
            registry = json.loads(catalog.read_text(encoding="utf-8"))["projects"]
            unknown = set(history_ids) - registry.keys()
            if unknown:
                raise ValueError("Unknown formalization identifiers: " + ", ".join(sorted(unknown)))
            for key in sorted(history_ids or registry):
                relative = Path(registry[key])
                if relative.is_absolute() or ".." in relative.parts:
                    skipped.append({"source": key, "reason": "invalid_registry_path"})
                    continue
                candidates.append(("history", key, (formalizations / relative).resolve()))
        elif history_ids:
            raise ValueError("History IDs require an existing Formalizations projects.json.")
        else:
            skipped.append({"source": "history", "reason": "formalization_registry_unavailable"})
    if "library" in scopes:
        candidates.extend(("library", Path(value).name, Path(value).expanduser().resolve()) for value in libraries)
    for scope, name, root in candidates:
        if not root.is_dir():
            skipped.append({"source": name, "reason": "project_directory_unavailable", "path": str(root)})
            continue
        library_toolchain = read_toolchain(root)
        compatibility = pin_compatibility(library_toolchain, read_manifest(root), toolchain, pins)
        yield Source(scope, name, root, library_toolchain, compatibility, "candidate_for_reuse")


def matching_files(root, terms, exact):
    if exact:
        terms = (rf"^[ \t]*(?:@\[[^\n]*?\][ \t]*)?{LEAN_DECLARATION_MODIFIERS}"
                 rf"(?:{LEAN_DECLARATION_KINDS})[ \t]+(?:[\w'!?]+\.)*{re.escape(terms[0])}(?:[ \t:({{\[]|$)",)
    rg = shutil.which("rg")
    if rg:
        filters = [option for directory in sorted(SKIP) for option in ("-g", "!" + directory)]
        options = [] if exact else ["-iF"]
        files = None
        for term in terms:
            try:
                result = subprocess.run([rg, "--no-config", "--no-ignore", "-l0", "-g", "*.lean",
                                         "-g", "!lakefile.lean", *filters, *options, "-e", term, "."],
                                        cwd=root, capture_output=True, timeout=30)
            except subprocess.TimeoutExpired as error:
                raise ValueError(f"Lean source search timed out: {root}") from error
            if result.returncode not in (0, 1):
                raise ValueError(f"Cannot search Lean files in {root}: {result.stderr.decode(errors='replace').strip()}")
            matches = {os.fsdecode(name) for name in result.stdout.split(b"\0") if name}
            files = matches if files is None else {name for name in files if name in matches or term in name.casefold()}
            if not files:
                break
        return [root / name for name in sorted(files)]
    files = []
    pattern = re.compile(terms[0], re.MULTILINE) if exact else None
    for directory, subdirs, names in os.walk(root):
        subdirs[:] = [name for name in subdirs if name not in SKIP and not name.startswith(".")]
        for name in names:
            path = Path(directory) / name
            if name.endswith(".lean") and name != "lakefile.lean" and not path.is_symlink():
                text = path.read_text(encoding="utf-8", errors="replace")
                if pattern:
                    matched = pattern.search(text) is not None
                else:
                    content = text.casefold()
                    relative = str(path.relative_to(root)).casefold()
                    matched = terms[0] in content and all(term in content or term in relative for term in terms[1:])
                if matched:
                    files.append(path)
    return files


def module_name(path, roots):
    root = next(root for root in roots if path.is_relative_to(root))
    return ".".join(path.relative_to(root).with_suffix("").parts)


def inside_package(directory, root, memo):
    if directory not in memo:
        memo[directory] = (directory == root or
                           not any((directory / filename).is_file() for filename in ("lakefile.toml", "lakefile.lean"))
                           and inside_package(directory.parent, root, memo))
    return memo[directory]


def declaration_hits(path, module, query, terms, exact):
    raw = path.read_bytes()
    contents = lean_declarations(raw.decode("utf-8"))
    digest = hashlib.sha256(raw).hexdigest()
    for source_name, declarations in contents.items():
        name = source_name.split("_root_.", 1)[-1]
        for declaration in declarations:
            preview = declaration["statement"][:640]
            title = name.casefold()
            if exact:
                if name != query:
                    continue
            elif not all(term in (title + " " + module.casefold() + " " + preview.casefold()) for term in terms):
                continue
            score = (name == query, sum(term in title for term in terms),
                     sum(term in module.casefold() for term in terms))
            prefix = declaration["code"].splitlines()[0][:declaration["identifier"]["column"]]
            yield score, {"declaration": name, "kind": declaration["kind"], "module_candidate": module,
                          "file": str(path), "line": declaration["start_line"], "file_sha256": digest,
                          "source_preview": preview, "source_mentions_placeholder": declaration["placeholders"],
                          "private": bool(re.search(r"\bprivate\b", prefix))}


def collect_scope(sources, query, terms, exact, limit, file_limit, skipped):
    files, seen = [], set()
    for source in sorted(sources, key=lambda s: (str(s.root), s.name)):
        try:
            layout = source_dirs(source.root)
        except (ValueError, OSError, TypeError) as error:
            if source.scope == "project":
                raise
            skipped.append({"source": source.name, "reason": "source_layout_unavailable", "details": str(error)})
            continue
        ownership = {}
        for path in matching_files(source.root, terms, exact):
            if (path.is_symlink() or not path.resolve().is_relative_to(source.root) or path in seen
                    or not inside_package(path.parent, source.root, ownership)):
                continue
            seen.add(path)
            module = module_name(path, layout)
            rank = sum(term in module.casefold() for term in terms)
            files.append((-rank, module, path, source))
    scored = []
    for _, module, path, source in sorted(files, key=lambda item: item[:3])[:file_limit]:
        try:
            for rank, hit in declaration_hits(path, module, query, terms, exact):
                scored.append((rank, hit, source))
        except (OSError, UnicodeError) as error:
            skipped.append({"source": source.name, "path": str(path), "reason": "unreadable_source",
                            "details": str(error)})
    results, verified = [], {}
    order = lambda item: (*(-score for score in item[0]), item[1]["declaration"], item[1]["file"], item[1]["line"])
    for _, hit, source in sorted(scored, key=order):
        if source.git_root:
            path = Path(hit["file"])
            if path not in verified:
                blob = git(source.git_root, "show", f"{source.revision}:{path.relative_to(source.git_root).as_posix()}")
                verified[path] = blob is not None and hashlib.sha256(blob).hexdigest() == hit["file_sha256"]
                if not verified[path]:
                    skipped.append({"source": source.name, "path": str(path), "reason": "source_differs_from_git_pin"})
            if not verified[path]:
                continue
        hit.update(scope=source.scope, origin=source.name, project_root=str(source.root),
                   toolchain=source.toolchain, pin_compatibility=source.compatibility,
                   availability=source.availability, git_revision=source.revision, type_checked=False)
        module, name = hit["module_candidate"], hit["declaration"]
        if not hit["private"] and MODULE.fullmatch(module) and DECLARATION.fullmatch(name):
            hit["lean_probe"] = f"import {module}\n\n#check @{name}\n#print axioms {name}\n"
        results.append(hit)
        if len(results) == limit:
            break
    return results, {"roots": len(sources), "matching_files": len(files),
                     "parsed_files": min(len(files), file_limit), "file_limit_reached": len(files) > file_limit}


def lookup(project, query, *, formalizations=None, packages=None, libraries=(), history_ids=(),
           scopes=SCOPES, exact=False, limit=5, file_limit=80):
    query = query.strip()
    terms = tuple(dict.fromkeys(word.casefold() for word in re.findall(r"\w+[!?']*", query)))
    if not terms or len(query) > 240 or not 1 <= limit <= 30 or not 1 <= file_limit <= 2000:
        raise ValueError("Give a nonempty query up to 240 characters, a limit of 1–30 and a file limit of 1–2000.")
    if exact and not DECLARATION.fullmatch(query):
        raise ValueError("Exact lookup requires one fully qualified Lean declaration name.")
    project = Path(project).expanduser().resolve()
    manifest_path, toolchain = project / "lake-manifest.json", read_toolchain(project)
    if not manifest_path.is_file() or not toolchain:
        raise ValueError("Select a Lean project with an explicit lean-toolchain and lake-manifest.json.")
    raw_manifest = manifest_path.read_bytes()
    manifest = read_manifest(project, raw_manifest)
    if formalizations is not None:
        formalizations = Path(formalizations).expanduser().resolve()
    else:
        default = ROOT.parent.parent / "Data" / "Formalizations"
        formalizations = default if (default / "projects.json").is_file() else None
    scopes = tuple(dict.fromkeys(scopes))
    skipped = []
    sources = [Source("project", project.name, project, toolchain, "current_project", "project_source")]
    sources.extend(package_sources(project, manifest, toolchain, formalizations, packages, scopes, skipped))
    sources.extend(optional_sources(formalizations, history_ids, libraries, toolchain, git_pins(manifest), scopes, skipped))
    results, coverage = [], {}
    terms = (query.rsplit(".", 1)[-1],) if exact else tuple(sorted(terms, key=len, reverse=True))
    for scope in scopes:
        selected = [source for source in sources if source.scope == scope]
        hits, counts = collect_scope(selected, query, terms, exact, limit, file_limit, skipped)
        results.extend(hits)
        coverage[scope] = counts
    return {"schema_version": "pmr-lean-lookup/1", "retrieval_only": True, "acceptance": False,
            "project": str(project), "toolchain": toolchain,
            "manifest_sha256": hashlib.sha256(raw_manifest).hexdigest(),
            "query": query, "exact": exact, "coverage": coverage, "results": results, "skipped": skipped}


def add_cli(commands):
    parser = commands.add_parser("lean-lookup", help="Find Lean declaration candidates in local, pinned and historical sources")
    parser.add_argument("query", help="Keywords or a fully qualified name with --exact")
    parser.add_argument("--project", required=True, help="Current Lean project with its frozen toolchain and manifest")
    parser.add_argument("--formalizations", help="Shared Formalizations directory containing projects.json")
    parser.add_argument("--packages", help="An existing package cache to check against the manifest's Git pins")
    parser.add_argument("--library", action="append", default=[], help="Additional local Lean source directory")
    parser.add_argument("--history-id", action="append", default=[], help="Limit history to these projects.json identifiers")
    parser.add_argument("--scope", choices=SCOPES, action="append", help="Only search these source groups")
    parser.add_argument("--exact", action="store_true", help="Match the exact qualified declaration name")
    parser.add_argument("--limit", type=int, default=5, help="Maximum results per source group")
    parser.add_argument("--file-limit", type=int, default=80, help="Maximum candidate files parsed per source group")


def dispatch(args):
    return lookup(args.project, args.query, formalizations=args.formalizations, packages=args.packages,
                  libraries=args.library, history_ids=args.history_id, scopes=args.scope or SCOPES,
                  exact=args.exact, limit=args.limit, file_limit=args.file_limit)
