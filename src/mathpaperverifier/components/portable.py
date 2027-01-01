"""Package local source dependencies without copying a private Mathlib checkout."""
import json
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import zipfile

from ..core.contracts import digest, load_json, require, write_json
from ..core.files import file_binding, freeze_files, freeze_tree, inside, tree_manifest, file_sha256


def make_archive(project, directory, *, under_review=False):
    from ..pipeline.bundles import safe_names
    delivered = directory / "lean-project"
    freeze_tree(project, delivered)
    for name in ("REPRODUCE.md", "REPRODUCE.py", "portable-dependencies.json"):
        if (delivered / name).is_file():
            saved = delivered / "workspace/original-delivery-files" / name
            saved.parent.mkdir(parents=True, exist_ok=True)
            saved.write_bytes((delivered / name).read_bytes())
    plan, paths = package_dependencies(project, delivered)
    guide = ("# Reproducing this exact source edition\n\n"
             "Use the toolchain pinned in `lean-toolchain`. From this directory run:\n\n"
             "```sh\npython3 REPRODUCE.py\n```\n\n"
             "The archive excludes build caches and credentials. Local source dependencies are bundled and "
             "relocated by `REPRODUCE.py`. Lake resolves Git dependencies at their pins. "
             "The delivery includes `reproduction.json` and the actual build and kernel-replay receipts.\n")
    if under_review:
        guide = ("# Working review copy\n\n"
                 "This is an interim source archive. It gives no manuscript, route, citation, "
                 "novelty or human review verdict.\n\n"
                 "Use the toolchain in `lean-toolchain`. In this directory run "
                 "`python3 REPRODUCE.py` to relocate local dependencies and build. "
                 "Lake may need network access for pinned Git packages. The accompanying "
                 "diagnostic.json describes the tested environment and coverage.\n")
    (delivered / "REPRODUCE.md").write_text(guide)
    (directory / "REPRODUCE.md").write_text(guide)
    safe_names(tree_manifest(delivered))
    with zipfile.ZipFile(directory / "lean-project.zip", "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(tree_manifest(delivered)):
            path = inside(delivered, name)
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (0o100755 if path.stat().st_mode & 0o111 else 0o100644) << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.file_size = path.stat().st_size
            with path.open("rb") as source, archive.open(entry, "w") as output:
                shutil.copyfileobj(source, output)
    return plan, {row["id"]: paths[row["id"]] for row in plan if row["kind"] == "git"}


def extract_archive(directory, extracted, overrides):
    archive_file = directory / "lean-project.zip"
    archive_sha = file_sha256(archive_file)
    expected = tree_manifest(directory / "lean-project")
    extracted.mkdir(parents=True)
    with zipfile.ZipFile(archive_file) as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)) and set(names) == set(expected), "ZIP coverage differs from the packaged project.")
        for name in names:
            path = inside(extracted, name, exists=False)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(archive.read(name))
    require(tree_manifest(extracted) == expected and file_sha256(archive_file) == archive_sha,
            "The delivered Lean ZIP differs from the extracted project sources.")
    prepare_archive(extracted, overrides)
    return {"archive_sha256": archive_sha, "extracted_sha256": digest(expected),
            "source_sha256": digest(tree_manifest(extracted)), "clean_extraction": True,
            "local_dependency_paths_relocated": True}


def checked_archive(context, project, *, for_rebuild=False):
    """Open the exact current Step 5 archive and its observed receipts."""
    from ..core.policy import data, payload_path
    key = "archive_reproduction" if "archive_reproduction" in context.inputs and not for_rebuild else "citation_checks"
    checked = data(context.inputs, key)
    binding = checked.get("portable_archive")
    if key == "archive_reproduction":
        require(binding and checked.get("checked_attempt") == context.inputs["citation_checks"]["attempt"],
                "The recovery rebuild does not cover the final checked project.")
    if not binding or key == "citation_checks" and not for_rebuild and (context.run / "report-recovery.json").is_file():
        return None
    receipt_path = payload_path(context.inputs, key, binding["receipt"])
    root = receipt_path.parent
    checked_files = payload_path(context.inputs, key, binding["checks_root"])
    return root, verify_archive_audit(root, checked_files, binding, digest(tree_manifest(project)))


def verify_archive_audit(root, checked_files, binding, source_sha256):
    receipt_path = root / "reproduction.json"
    receipt = load_json(receipt_path)
    require(file_sha256(receipt_path) == binding["receipt_sha256"] and receipt["ok"] is True
            and receipt["clean_extraction"] is True and receipt["cache_reuse"] is False
            and receipt["candidate_source_sha256"] == source_sha256
            and receipt["archive_sha256"] == binding["archive_sha256"] == file_sha256(root / "lean-project.zip")
            and receipt["extracted_sha256"] == digest(tree_manifest(root / "lean-project")),
            "The previously checked archive or its candidate source changed.")
    mandatory = {"archive-extraction.json", "full-build/receipt.json", "isolated-build/receipt.json",
                 "audit/stdout.jsonl", "replay.json", "replay/receipt.json"}
    require(mandatory <= receipt["checks"].keys(), "The archive reproduction receipt omits a required check.")
    for name, expected in receipt["checks"].items():
        require(file_sha256(inside(checked_files, name)) == expected,
                "The archive verification evidence changed: " + name)
    return receipt


def archive_environment(config):
    """Do not silently switch package roots or resolution paths during a run."""
    import os
    root = config.get("packages_dir")
    packages = {}
    if root:
        base = Path(root).resolve(strict=True)
        packages = {"root": str(base), "entries": {p.name: str(p.resolve()) for p in base.iterdir()}}
    env = {key: value for key, value in os.environ.items()
           if key.startswith(("ELAN_", "LAKE_", "LEAN_")) or key in ("HOME", "PATH")}
    return digest([packages, env])


def archive_audit_binding(project, modules, checks, inspect, tools):
    return {"source": digest(tree_manifest(project)), "modules": sorted(modules),
            "checks": digest(sorted(checks, key=lambda row: row["id"])), "inspect": sorted(set(inspect)),
            "tools": [file_binding(path) for path in tools]}


def rebind_archive_audit(context, source, binding, destination, checks):
    """Publish the same observed rebuild and replay when the final Lean inputs are unchanged."""
    from ..core.policy import data, payload_path
    from .audit_cache import extractor_api, module_parts

    if "archive_precheck" not in context.inputs:
        return None
    ready = data(context.inputs, "archive_precheck")
    if not ready.get("replay_ready") or ready.get("binding") != binding:
        return None
    receipt_binding = ready["portable_archive"]
    root = payload_path(context.inputs, "archive_precheck", receipt_binding["receipt"]).parent
    logs = payload_path(context.inputs, "archive_precheck", receipt_binding["checks_root"])
    receipt = verify_archive_audit(root, logs, receipt_binding, binding["source"])
    # Recreate the *delivery bytes* including permissions, guide and dependency
    # relocation. Reuse only the expensive isolated build and replay, never
    # assume that an equal Lean tree also means an equal ZIP.
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(dir=destination.parent) as tmp:
        plan, _ = make_archive(source, Path(tmp))
        if plan != receipt["dependency_plan"] or file_sha256(Path(tmp) / "lean-project.zip") != receipt["archive_sha256"]:
            return None
    catalogue = load_json(logs / "audit/stdout.jsonl")
    saved = catalogue["execution_evidence"]["extraction"]
    project = Path(catalogue["project"])
    original_logs = project.parent
    raw_path = inside(logs, Path(saved["stdout_file"]).relative_to(original_logs).as_posix())
    require(file_sha256(raw_path) == saved["stdout_sha256"], "The original archive extraction evidence changed.")
    raw = extractor_api().read_extraction_payload(raw_path, gzip_encoded=saved.get("stdout_encoding") == "gzip")
    try:
        current = {module: hashlib.sha256(json.dumps(module_parts(project / path), sort_keys=True).encode()).hexdigest()
                   for module, path in raw["external_module_paths"]}
    except OSError:
        return None  # The current dependency workspace can be rebuilt in the usual way.
    if current != catalogue["imported_module_fingerprints"]:
        return None
    freeze_tree(root, destination)
    freeze_tree(logs, checks)
    provenance = {"attempt": context.inputs["archive_precheck"]["attempt"],
                  "manifest_sha256": context.inputs["archive_precheck"]["manifest"]["sha256"],
                  "archive_sha256": receipt["archive_sha256"], "imports_rechecked": len(current)}
    write_json(checks / "archive-rebind.json", provenance)
    context.emit("archive_replay_precheck_reused", provenance)
    rows = {row["lean_name"]: row for row in catalogue["declarations"] + catalogue.get("inspected_declarations", [])}
    return catalogue, rows, receipt["kernel_replay"], receipt


def lean_package_files(source):
    """Select declared Lean targets, not every research folder below a package."""
    import tomllib
    config = source / "lakefile.toml"
    require(config.is_file(), "Local source packaging needs a TOML target inventory or an explicit dependency adapter.")
    settings = tomllib.loads(config.read_text())
    require(not settings.get("extern_lib"), "Native/resource dependencies need an explicit dependency adapter.")
    targets = settings.get("lean_lib", []) + settings.get("lean_exe", [])
    require(targets, "A local dependency needs declared Lean targets or an explicit dependency adapter.")
    selected = {name for name in ("lakefile.toml", "lake-manifest.json", "lean-toolchain", "LICENSE", "LICENSE.md", "LICENSE.txt")
                if (source / name).is_file()}
    directories = set()
    for target in targets:
        require(not target.get("globs"), "Custom Lean target globs need an explicit dependency adapter.")
        relative = target.get("srcDir", settings.get("srcDir", "."))
        directory = inside(source, relative) if relative != "." else source
        directories.add(directory)
        roots = target.get("roots", [target.get("root", target["name"])])
        for root in roots:
            require(re.fullmatch(r"[^/\\\s]+(?:\.[^/\\\s]+)*", root) and ".." not in root, "Unsupported Lean target root.")
            prefix = directory.joinpath(*root.split("."))
            files = ([prefix.with_suffix(".lean")] if prefix.with_suffix(".lean").is_file() else [])
            if prefix.is_dir():
                files += list(prefix.rglob("*.lean"))
            selected.update(path.relative_to(source).as_posix() for path in files)
    pending, inspected = [name for name in selected if name.endswith(".lean")], set()
    from .lean import source_display_tool
    while pending:
        name = pending.pop()
        if name in inspected:
            continue
        inspected.add(name)
        text = source_display_tool().lean_mask(inside(source, name).read_text(), mask_strings=False)
        for imports in re.findall(r"(?m)^\s*(?:(?:public|private)\s+)?import\s+([^\n]+)", text):
            for module in imports.split():
                if not re.fullmatch(r"[\w']+(?:\.[\w']+)*", module):
                    continue
                for directory in directories:
                    path = directory.joinpath(*module.split(".")).with_suffix(".lean")
                    if path.is_file():
                        relative = path.relative_to(source).as_posix()
                        if relative not in selected:
                            selected.add(relative); pending.append(relative)
    require(any(name.endswith(".lean") for name in selected), "The declared dependency targets have no Lean source.")
    return sorted(selected)

# This small script is shipped verbatim. It only relocates declared literal
# dependency paths; it does not execute Agent-authored shell hooks.
REPRODUCE = r'''"""Prepare exact bundled dependencies, then build. Python 3.11+."""
import argparse, json, pathlib, subprocess
def prepare(root, overrides=None):
    overrides = overrides or {}
    plan = json.loads((root / 'portable-dependencies.json').read_text())
    paths = {}
    for row in plan:
        target = pathlib.Path(overrides[row['id']]) if row['id'] in overrides else root / row['bundle']
        if row['kind'] == 'git' and not target.exists():
            subprocess.run(['git','clone','--no-checkout',row['url'],str(target)],check=True)
            subprocess.run(['git','-C',str(target),'checkout','--detach',row['revision']],check=True)
        if row['kind'] == 'git':
            actual = subprocess.check_output(['git','-C',str(target),'rev-parse','HEAD'],text=True).strip()
            if actual != row['revision']: raise ValueError('Dependency revision differs: '+row['id'])
        paths[row['id']] = target.resolve()
    for row in plan:
        owner = root if row['owner'] is None else paths[row['owner']]
        target = paths[row['id']]
        for filename in ['lakefile.toml','lakefile.lean']:
            config = owner / filename
            if config.exists():
                text = config.read_text()
                for old in row['literals']:
                    for quoted in [json.dumps(old,ensure_ascii=False), "'"+old+"'"]:
                        text = text.replace(quoted,json.dumps(str(target),ensure_ascii=False))
                config.write_text(text)
        manifest = owner / 'lake-manifest.json'
        if manifest.exists():
            value = json.loads(manifest.read_text())
            for package in value.get('packages',[]):
                if package.get('type')=='path' and package['name']==row['name']: package['dir']=str(target)
            manifest.write_text(json.dumps(value,indent=2)+'\n')
    return paths
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--prepare-only',action='store_true');args=parser.parse_args()
    root=pathlib.Path(__file__).resolve().parent;prepare(root)
    if not args.prepare_only: subprocess.run(['lake','build'],cwd=root,check=True)
'''


def package_dependencies(project, delivered=None):
    plan, originals, visiting = [], {}, set()
    def visit(owner_root, owner=None):
        manifest = owner_root / "lake-manifest.json"
        if not manifest.is_file():
            return
        for package in load_json(manifest).get("packages", []):
            if package.get("type") != "path":
                continue
            name, literal = package["name"], package["dir"]
            require(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", name), "Unsupported local package name; use a dependency adapter.")
            source = (owner_root / literal).resolve(strict=True)
            require(source not in visiting, "A local dependency cycle needs an explicit adapter.")
            identifier = (owner + "-" if owner else "") + name
            bundle = "workspace/dependencies/" + identifier
            row = {"id": identifier, "owner": owner, "name": name, "literals": [literal, str(source)], "bundle": bundle, "kind": "source"}
            matched_literal = False
            config = owner_root / "lakefile.toml"
            if config.is_file():
                import tomllib
                literals = [item["path"] for item in tomllib.loads(config.read_text()).get("require", [])
                            if item.get("name") == name and isinstance(item.get("path"), str)]
            else:
                from .lean import source_display_tool
                config = owner_root / "lakefile.lean"
                text = source_display_tool().lean_mask(config.read_text(), mask_strings=False) if config.is_file() else ""
                literals = [json.loads(token) for token in re.findall(r'(?m)^\s*require\s+' + re.escape(name) + r'\s+from\s+("(?:[^"\\]|\\.)*")\s*$', text)]
            for token in literals:
                if (owner_root / token).resolve() == source:
                    row["literals"].append(token)
                    matched_literal = True
            require(matched_literal, "A computed/nonliteral local Lake dependency requires an explicit dependency adapter.")
            row["literals"] = sorted(set(row["literals"]))
            if name.lower() == "mathlib":
                top = subprocess.check_output(["git", "-C", str(source), "rev-parse", "--show-toplevel"], text=True).strip()
                require(Path(top).resolve() == source and not subprocess.check_output(["git", "-C", str(source), "status", "--porcelain"], text=True).strip(), "A modified local Mathlib needs an explicit pinned dependency adapter; do not copy it privately.")
                url = subprocess.check_output(["git", "-C", str(source), "remote", "get-url", "origin"], text=True).strip()
                require(re.fullmatch(r"https://[A-Za-z0-9./_-]+|git@[A-Za-z0-9.-]+:[A-Za-z0-9./_-]+", url), "Use a credential-free Git dependency URL.")
                row.update(kind="git", url=url, revision=subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip())
            else:
                selected = lean_package_files(source)
                if delivered is None:
                    files = {}
                    for relative in selected:
                        path = inside(source, relative)
                        require(path.is_file() and not (source / relative).is_symlink(),
                                "Package dependency plans require regular source files.")
                        files[relative] = {"sha256": file_sha256(path), "bytes": path.stat().st_size}
                    row["files"] = files
                else:
                    row["files"] = freeze_files(source, inside(delivered, bundle, exists=False), selected)["files"]
                row["source_selection"] = "declared Lean targets and local import closure"
            plan.append(row); originals[identifier] = str(source)
            visiting.add(source)
            if row["kind"] == "source":
                visit(source, identifier)
            visiting.remove(source)
    visit(project)
    if delivered is not None:
        write_json(delivered / "portable-dependencies.json", plan)
        (delivered / "REPRODUCE.py").write_text(REPRODUCE)
    return plan, originals


def prepare_archive(extracted, overrides):
    # The program's fixed script, not a script taken from worker output.
    namespace = {"__name__": "mpv_reproduction"}
    exec(compile(REPRODUCE, "MPV_REPRODUCE.py", "exec"), namespace)
    namespace["prepare"](extracted, overrides)
