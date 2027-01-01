"""Start native paper authors with the actual planned Lake modules."""
import re
import tomllib
from pathlib import Path

from ..core.contracts import require
from ..core.files import inside, snapshot_copy, tree_manifest, file_sha256


EMPTY_SECTION = "/- Source-facing mathematics for the assigned paper section. -/\n"


def section_bindings(source, layout):
    return {layout[row["id"]]: {"file": row["source"]["file"], "line": row["source"]["start_line"]}
            for row in source["sections"] if row["id"] in layout}


def write_main_results(project, inventory, mappings):
    """Generate the import-only index from checked main-result locations."""
    mains = {node["id"] for node in inventory["nodes"] if node["main_result"]}
    if not mains:
        return None
    files = {mapping[key] for mapping in mappings if mapping["node"] in mains
             for key in ("file", "proof_file") if mapping.get(key)}
    name = "PaperOrder/MainResults.lean"
    entry = inside(project, name, exists=False)
    require(mains <= {mapping["node"] for mapping in mappings} and files and name not in files,
            "The main-result import index needs checked source and proof files.")
    contents = "".join("import " + name.removesuffix(".lean").replace("/", ".") + "\n" for name in sorted(files))
    if not entry.is_file() or entry.read_text() != contents:
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text(contents)
    return "PaperOrder.MainResults"


def initialize_paper_modules(project, layout):
    """Populate an untouched managed scaffold with empty paper-order modules."""
    config = project / "lakefile.toml"
    if not config.is_file():
        return None
    original = config.read_text()
    parsed = tomllib.loads(original)
    targets = parsed.get("defaultTargets", [])
    libraries = parsed.get("lean_lib", [])
    if len(targets) != 1 or len(libraries) != 1 or libraries[0].get("name") != targets[0]:
        return None
    owner = targets[0]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", owner) or owner == "PaperOrder":
        return None
    root = inside(project, owner + ".lean", exists=False)
    blank = f"import FormalizationBase\n\nnamespace {owner}\n\nend {owner}"
    if not root.is_file() or root.read_text().strip() != blank:
        return None
    if {file for file in tree_manifest(project) if file.endswith(".lean")} != {owner + ".lean"}:
        return None
    sections = list(dict.fromkeys(layout.values()))
    if not sections or any(not re.fullmatch(r"PaperOrder/Section[0-9]+\.lean", file) for file in sections):
        return None
    if (project / "PaperOrder").exists() or (project / "PaperOrder.lean").exists():
        return None

    aggregate = project / "PaperOrder.lean"
    aggregate.write_text("".join(f"import {path[:-5].replace('/', '.')}\n" for path in sections))
    (project / "PaperOrder").mkdir()
    for path in sections:
        (project / path).write_text(EMPTY_SECTION)
    # A file can elaborate directly even though Lake cannot build its module.
    # Register both permitted source trees before the author and recovery split.
    libraries = ("PaperOrder",) if owner == "Support" else ("PaperOrder", "Support")
    config.write_text(original.rstrip() + "".join(f'\n\n[[lean_lib]]\nname = "{name}"\n' for name in libraries))
    root.write_text("import PaperOrder\n")
    return {"entrypoint": root.name, "module": "PaperOrder", "section_files": sections,
            "mathematics_included": False}


def stage_primary_sources(project, scaffold, draft, continuation):
    """Stage the same author's exact module files without replacing the paper layout."""
    expected = (continuation or {}).get("primary_draft_sha256")
    if not scaffold or not expected or not draft:
        return None
    artifact, manifest = Path(draft["artifact"]), draft["manifest"]
    require(manifest["sha256"] == expected, "The continued author's committed draft changed.")
    owner = Path(scaffold["entrypoint"]).stem
    prepared = {}
    for row in draft["result"]["data"]["files"]:
        source = row["file"]
        target = source.removeprefix("draft-sources/")
        if target == scaffold["entrypoint"]:
            continue  # Retain the managed entrypoint and the original draft index in its evidence.
        if not source.startswith("draft-sources/") or not target.startswith(owner + "/") or not target.endswith(".lean"):
            return None  # Alternate library layouts still use the original advisory file links.
        file = inside(artifact, source)
        destination = inside(project, target, exists=False)
        if destination.exists():
            return None
        require(target not in prepared and manifest["files"][source]["sha256"] == row["sha256"] == file_sha256(file),
                "A staged primary source is repeated or differs from its commit.")
        prepared[target] = (file, destination, row["sha256"])
    if not prepared:
        return None
    for source, destination, sha256 in prepared.values():
        destination.parent.mkdir(parents=True, exist_ok=True)
        snapshot_copy(source, destination)
        require(file_sha256(destination) == sha256, "A staged primary module changed during copying.")
    return {"draft_sha256": expected, "files": {name: value[2] for name, value in prepared.items()},
            "managed_entrypoint": scaffold["entrypoint"], "advisory_only": True}


def relocate_draft_imports(text, section_modules, available, owner):
    """Move only known local import tokens, leaving mathematical source as authored."""
    from .lean import source_display_tool

    masked = source_display_tool().lean_mask(text)
    allowed = re.compile(r"\s*(?:(?:public|private|meta)\s+)*import\s+([\w'.\s]+)")
    moved = (re.compile(r"(?<![\w.])(?:" + "|".join(map(re.escape, section_modules)) + r")(?![\w])")
             if section_modules else None)
    output = []
    for line, plain in zip(text.split("\n"), masked.split("\n"), strict=True):
        if not re.search(r"\bimport\b", plain):
            if moved and moved.search(plain):
                return None
            output.append(line)
            continue
        imports = allowed.fullmatch(plain)
        if not imports:
            return None
        tokens = list(re.finditer(r"[\w'.]+", imports[1]))
        for token in reversed(tokens):
            module = token[0]
            if (module in {"PaperOrder", owner} or module.startswith(("PaperOrder.", owner + "."))) and module not in available:
                return None
            if module in section_modules:
                start, end = (imports.start(1) + offset for offset in token.span())
                line = line[:start] + section_modules[module] + line[end:]
        output.append(line)
    return "\n".join(output)


def stage_interface_sources(project, scaffold, draft, inventory, layout):
    """Fill only matching empty sections from an earlier same-run Lean draft."""
    if not scaffold or not draft:
        return None
    authored = draft["result"]
    record = authored["data"]
    if (not authored["session_id"] or authored["synthetic"] or authored["origin"] or not record["available"]
            or not record["source_only"] or record["acceptance_inherited"]):
        return None
    current = section_bindings(inventory, layout)
    previous = record.get("section_bindings")
    continuous = record.get("continuous") is True
    if continuous and not previous:
        # Only editable source. This supplies no proof of section correspondence.
        previous = current
    anchors = {(value["file"], value["line"]): path for path, value in current.items()}
    if not previous or not current or len(anchors) != len(current):
        return None
    sections = {path: match for path, value in previous.items() if
                (match := anchors.get((value["file"], value["line"]))) is not None}
    if not sections or len(set(sections.values())) != len(sections):
        return None
    archive = Path(draft["artifact"])
    listing = draft["manifest"]["files"]
    owner = Path(scaffold["entrypoint"]).stem
    prepared = {}
    deferred = {}
    for row in record["files"]:
        source = row["file"]
        original = source.removeprefix("draft-sources/")
        if original == scaffold["entrypoint"] or original == "PaperOrder.lean":
            continue  # Keep the program's root imports.
        if (continuous and source.startswith("draft-sources/") and original.endswith(".lean")
                and not original.startswith(("PaperOrder/", owner + "/", "Support/"))):
            deferred[original] = "outside_managed_modules"
            continue
        if (not source.startswith("draft-sources/") or not original.endswith(".lean")
                or not (original.startswith(("PaperOrder/", owner + "/")) or
                        continuous and original.startswith("Support/"))):
            return None
        if source not in listing:
            return None
        file = inside(archive, source)
        require(listing[source]["sha256"] == row["sha256"] == file_sha256(file),
                "A draft module differs from its committed source.")
        if re.fullmatch(r"PaperOrder/Section[0-9]+\.lean", original) and original not in sections:
            deferred[original] = "missing_source_anchor"
            continue
        name = sections.get(original, original)
        destination = inside(project, name, exists=False)
        if destination.exists() and (name not in current or destination.read_text() != EMPTY_SECTION):
            return None
        require(name not in prepared, "A staged interface draft module is repeated.")
        prepared[name] = (file, destination, original, row["sha256"])
    if not current.keys() & prepared.keys():
        return None
    moves = {old: new for old, new in sections.items() if old != new}
    moved_modules = {old[:-5].replace("/", "."): new[:-5].replace("/", ".") for old, new in moves.items()}
    changed = {}
    texts = {name: row[0].read_bytes().decode("utf-8") for name, row in prepared.items()}
    if continuous and deferred:
        from .draft_recovery import local_sources
        source_root = inside(archive, "draft-sources")
        for name, (_, _, original, _) in list(prepared.items()):
            if set(local_sources(source_root, [original])) & deferred.keys():
                deferred[original] = "depends_on_deferred_module"
                del prepared[name]
    while prepared:
        available = {original[:-5].replace("/", ".") for _, _, original, _ in prepared.values()}
        changed = {}
        unsafe = []
        for name in prepared:
            updated = relocate_draft_imports(texts[name], moved_modules, available, owner)
            if updated is None:
                unsafe.append(name)
            elif updated != texts[name]:
                changed[name] = updated.encode("utf-8")
        if not unsafe:
            break
        for name in unsafe:
            deferred[prepared.pop(name)[2]] = "unavailable_or_ambiguous_import"
    if not current.keys() & prepared.keys():
        return None
    paths, origins = {}, {}
    for name, (file, destination, original, sha256) in prepared.items():
        destination.parent.mkdir(parents=True, exist_ok=True)
        if name in changed:
            destination.write_bytes(changed[name])
        else:
            snapshot_copy(file, destination)
        paths[name] = file_sha256(destination)
        require(name in changed or paths[name] == sha256, "An interface draft module changed during staging.")
        origins[name] = {"file": original, "sha256": sha256}
    return {"draft_sha256": draft["manifest"]["sha256"], "source_sections": current,
            "files": paths, "draft_origins": origins, "relocated_sections": moves, "deferred": deferred,
            "preserved_bytes": sorted(name for name in prepared if name not in changed), "advisory_only": True}
