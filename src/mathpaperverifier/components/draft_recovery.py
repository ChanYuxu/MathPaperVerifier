"""Recover compiling source suggestions from an interrupted exploratory author."""
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

from ..core.contracts import ProcessFailure, digest, load_json, require, write_json, receipt_pointer
from ..core.files import inside, tree_manifest, file_sha256
from ..core.policy import data, payload_path
from ..runtime.process import execute
from .lean import TOOLS, prepare_project, relocate_paths, source_display_tool, tools_for


def build_candidates(project):
    """Existing outputs identify candidates. The recovery build supplies evidence."""
    compiled = inside(project, ".lake/build/lib/lean", exists=False)
    if not compiled.is_dir():
        return {}
    candidates = {}
    for artifact in sorted(compiled.rglob("*.olean")):
        module = artifact.relative_to(compiled).with_suffix("")
        if not all(re.fullmatch(r"[A-Za-z_][\w']*", part) for part in module.parts):
            continue
        name = module.with_suffix(".lean").as_posix()
        path = inside(project, name, exists=False)
        if path.is_file() and path.stat().st_mtime_ns <= artifact.stat().st_mtime_ns:
            candidates[".".join(module.parts)] = name
    return candidates


def local_sources(project, sources):
    reader = source_display_tool()
    included, pending = set(), list(sources)
    while pending:
        name = pending.pop()
        if name in included:
            continue
        included.add(name)
        path = inside(project, name)
        for module in reader.lean_imports(path.read_text(encoding="utf-8")):
            imported = module.replace(".", "/") + ".lean"
            if inside(project, imported, exists=False).is_file():
                pending.append(imported)
    return sorted(included)


def keep_completed_modules(clean, lake, targets, recovery, deadline, cancelled):
    """Ask Lake to confirm the usable part of the interrupted clean build."""
    freshly_built = build_candidates(clean)
    ready = {module: name for module, name in targets.items() if freshly_built.get(module) == name}
    if not ready:
        return []
    sources = local_sources(clean, ready.values())
    require(set(sources) <= set(freshly_built.values()), "A recovered module lacks a rebuilt local import.")
    execute([str(lake), "build", "--no-build", *("+" + module for module in ready)], clean,
            recovery / "ready-modules", timeout=min(30, deadline), cancelled=cancelled)
    write_json(recovery / "partial-build.json", {"verified_targets": sorted(ready),
              "unavailable_targets": sorted(set(targets) - ready.keys()), "checked_source": sources,
              "original_build": "build/receipt.json", "verified_freshness": "ready-modules/receipt.json"})
    return sources


def recovery_scaffold(context, role, clean):
    """Recreate only the deterministic, same-edition layout on the clean intake."""
    from .author_layout import initialize_paper_modules
    from .support_draft import census_outline, primary_outline

    if not context.config.get("fresh_manuscript") or role not in {"primary_draft", "working_draft", "interface_draft"}:
        return None
    name = "author-layout-scaffold.json"
    if role == "working_draft":
        primary = context.inputs["primary_draft"]
        directory = inside(context.run, "artifacts/" + primary["attempt"])
        require(directory == Path(primary["artifact"]).resolve(), "Draft layout belongs to another run or attempt.")
        files = primary["manifest"]["files"]
        require(digest(files) == primary["manifest"]["sha256"], "Primary draft manifest changed.")
        if name not in files:
            return None

        def frozen_json(relative):
            path = inside(directory, relative)
            require(relative in files and file_sha256(path) == files[relative]["sha256"],
                    "Primary draft layout or provenance changed.")
            return load_json(path)

        original = frozen_json("controller-context.json")
        intake = context.inputs["intake"]
        require(isinstance(original, dict) and original.get("task", {}).get("id") == "primary_draft"
                and original.get("inputs", {}).get("intake") == receipt_pointer(intake),
            "Primary draft layout belongs to another manuscript edition.")
        submitted = frozen_json(name)
    else:
        path = inside(context.work, name, exists=False)
        if not path.is_file():
            return None
        submitted = load_json(path)
    if role == "interface_draft":
        if "inventory" in context.inputs:
            from ..core.batches import paper_layout
            layout = paper_layout(data(context.inputs, "inventory"))
        else:
            layout, _ = census_outline(data(context.inputs, "independent_inventory"))
    else:
        outline = primary_outline(context)
        require(outline is not None, "The frozen manuscript has no authorized paper-order layout.")
        layout, _ = outline
    # Generate from the trusted inputs, never load worker-supplied Lake configuration.
    generated = initialize_paper_modules(clean, layout)
    require(generated is not None and generated == submitted,
            "Draft layout differs from the deterministic scaffold for this manuscript.")
    return generated


def copy_recovery_sources(project, clean, sources):
    """The draft may contribute only ordinary Lean modules to the trusted Lake project."""
    for name in sources:
        relative = Path(name)
        require(relative.suffix == ".lean" and relative.name.casefold() != "lakefile.lean" and
                all(re.fullmatch(r"[A-Za-z_][\w']*", part) for part in relative.with_suffix("").parts),
                "Draft recovery accepts Lean module sources only.")
        source = inside(project, name)
        require(source == project.resolve() / relative, "A draft source cannot be a symbolic link.")
        destination = inside(clean, name, exists=False)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)


def recover(context, role):
    """Compile a bounded selected subset from the pristine intake scaffold."""
    intake = data(context.inputs, "intake")
    if not intake["baseline"]:
        return {}, None
    project = inside(context.work, "project")
    baseline = payload_path(context.inputs, "intake", intake["baseline"])
    targets = {module: name for module, name in build_candidates(project).items()
               if not (baseline / name).is_file() or file_sha256(project / name) != file_sha256(baseline / name)}
    if not targets:
        return {}, None
    sources = local_sources(project, targets.values())
    recovery = context.work / "draft-recovery"
    # Rebuilding a real paper draft from the blank scaffold takes longer than
    # rebuilding a few helpers. This optional work never gates the official author.
    deadline = min(context.config["command_timeout_seconds"], 90 + min(150, 8 * len(sources)))
    with TemporaryDirectory(prefix="draft-rebuild-", dir=context.work) as work:
        clean = Path(work) / "project"
        prepare_project(baseline, clean, context.config)
        relocate_paths(clean, Path(context.config["lean_project"]))
        scaffold = recovery_scaffold(context, role, clean)
        if scaffold:
            write_json(recovery / "scaffold.json", {"role": role, "intake": context.inputs["intake"]["manifest"]["sha256"],
                       "primary_attempt": context.inputs["primary_draft"]["attempt"] if role == "working_draft" else None,
                       "layout": scaffold})
        copy_recovery_sources(project, clean, sources)
        execute([sys.executable, str(TOOLS / "lean_source_audit.py"), str(clean)], clean,
                recovery / "scan", timeout=deadline, cancelled=context.cancelled)
        scan = load_json(recovery / "scan/stdout.jsonl")
        require(scan.get("complete") and not scan.get("findings"), "Interrupted draft contains incomplete or unsafe Lean source.")
        _, lake = tools_for(clean)
        source_manifest = tree_manifest(clean)
        try:
            execute([str(lake), "build", *("+" + module for module in targets)], clean, recovery / "build",
                    timeout=deadline, cancelled=context.cancelled)
        except ProcessFailure:
            sources = keep_completed_modules(clean, lake, targets, recovery, deadline, context.cancelled)
            if not sources:
                raise
        require(tree_manifest(clean) == source_manifest, "The isolated draft source changed during the recovery build.")
        saved = {}
        for name in sources:
            copy = recovery / "sources" / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(inside(clean, name), copy)
            saved[name] = copy
        write_json(recovery / "checked-sources.json", {name: file_sha256(path) for name, path in saved.items()})
    return saved, "The exploratory process reached its time allowance. These source files passed a fresh draft build in the original Lean scaffold. They are available for adoption and current source-bound review."
