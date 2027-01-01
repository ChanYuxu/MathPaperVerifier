"""Lean feedback for authors whose shared Lake package metadata is read-only.

Lake determines the dependency search path in the controller. The writer runs
the pinned Lean compiler on its own files and in its own worktree. No product
or receipt in this module is admissible as review or acceptance evidence.
"""
from graphlib import TopologicalSorter
import os
from pathlib import Path
import re
import time
import tomllib
from uuid import uuid4

from ..core.contracts import ContractError, ProcessFailure, digest, load_json, require, write_json
from ..core.files import file_binding, inside, tree_manifest, file_sha256, read_json_at
from ..runtime.process import execute
from .audit_cache import module_parts
from .lean import source_display_tool, tools_for


PATH = ".runtime/author-compiler.json"
BASE_IMPORTS = ".runtime/author-base-imports.json"
CONTROLS = ("lean-toolchain", "lakefile.toml", "lake-manifest.json")
IMPORT_DIAGNOSTIC_SECONDS = 180


def feedback_policy(request):
    """Choose one diagnostic path per edit, keeping search and goal tools available."""
    if request.get("author_compiler") and request.get("lean_feedback"):
        request["lean_feedback"]["purpose"] = (
            "Use the provided compiler check as the only file diagnostic. Use mpv_lean for targeted "
            "goal inspection or interactive search only when needed. Do not run two Lean sessions on "
            "the same edit. The controller independently verifies the current project.")
        return "lean_build,lean_diagnostic_messages"
    return "lean_build"


def settings(project):
    """Use Lake for anything whose options cannot be represented exactly."""
    require(not (project / "lakefile.lean").exists(), "Unsupported dynamic Lake configuration.")
    config = tomllib.loads(inside(project, "lakefile.toml").read_text(encoding="utf-8"))
    require(config.keys() <= {"name", "version", "defaultTargets", "leanOptions", "require", "lean_lib"}
            and config.get("lean_lib") and all(row.keys() == {"name"} for row in config["lean_lib"]),
            "Use Lake for custom libraries or build options.")
    args = []
    for name, value in sorted(config.get("leanOptions", {}).items()):
        require(re.fullmatch(r"[a-zA-Z_][\w.]*", name) and type(value) in (bool, int),
                "Use Lake for custom Lean settings.")
        args.append("-D" + name + "=" + str(value).lower())
    return {"root": str(project.resolve()), "packages": str((project / ".lake/packages").resolve()),
            "controls": {k: file_sha256(inside(project, k)) for k in CONTROLS},
            "args": args, "advisory_only": True}


def clean_env():
    return {k:v for k,v in os.environ.items() if k not in ("LEAN_PATH", "LEAN_SRC_PATH", "LEAN_SYSROOT")}


def prepare(work, project, timeout, cancelled):
    """Capture the path only, never the rest of the controller environment."""
    info = settings(project)
    lean, lake = tools_for(project)
    receipt = inside(work, ".runtime/author-search-path", exists=False)
    execute([str(lake), "env", "printenv", "LEAN_PATH"], project, receipt, timeout=min(30, timeout),
            cancelled=cancelled, env=clean_env())
    value = inside(receipt, "stdout.jsonl").read_text(encoding="utf-8").strip()
    require(value and "\n" not in value and "\r" not in value, "Ambiguous Lean search path.")
    roots = [str((project / name).resolve()) for name in value.split(os.pathsep) if name]
    require(str((project / ".lake/build/lib/lean").resolve()) in roots and
            str((lean.parent.parent / "lib/lean").resolve()) in roots and settings(project) == info,
            "Missing pinned Lean search roots.")
    record = {**info, "lean": str(lean.resolve()), "paths": roots}
    preview = {}
    for key, filename, emitted in (("frontend","author_frontend.lean.in","AuthorFrontend.lean"),
                                   ("client","author_watch.py","author_watch.py")):
        destination = inside(work, ".runtime/" + emitted, exists=False)
        with destination.open("xb") as stream:
            stream.write(Path(__file__).with_name(filename).read_bytes())
        preview[key] = file_sha256(destination)
    record["preview"] = preview
    write_json(inside(work, PATH, exists=False), record)
    probe = inside(work, "mpv_probe.py", exists=False)
    with probe.open("xb") as stream:
        stream.write(Path(__file__).with_name("author_probe.py").read_bytes())
    return record


def prepare_native(context, request):
    project = inside(context.work, "project")
    if not (project / ".lake/packages").is_symlink():
        return
    try:
        plan = prepare(context.work, project, context.config["command_timeout_seconds"], context.cancelled)
    except (KeyError, TypeError, ValueError, OSError) as error:
        context.emit("author_compiler_deferred", {"reason": str(error)[:240]})
        return
    context.emit("author_compiler_ready", {"environment_sha256": digest(plan), "advisory_only": True})
    request["author_compiler"] = (
        "Shared package files are read-only. The supplied incremental_lean_check or evidence_preflight "
        "already uses the pinned Lean compiler and Lake's resolved import path. Run it in this directory. "
        "It compiles local imports in order, caches unchanged module products, and returns focused errors. "
        "Fix failed_import before its consumer. For each repair_frontier file inspect repair_groups and "
        "test one failing case first. Files in blocked_files have not compiled in this check. "
        "Resolve all diagnostics and additional_errors in one edit "
        "where possible. Check the import directly to retry now. "
        "For quick #check, #print or tactic experiments run python3 mpv_probe.py --quick with Lean text on stdin "
        "(30s diagnostic, 90s without options, --full for an unrestricted scratch attempt). "
        "For a slow edit with built imports run python3 mpv_probe.py --once PaperOrder/File.lean. "
        "Use --watch only while actively editing the same file between diagnostics. Never wait for "
        "an idle watcher to expire. Use --trace with stdin for one tracked experiment. "
        "These diagnostic modes never publish a module. Run the real incremental check on corrected files. "
        "After a slow kernel reduction, try a small explicit rewrite or projection with this probe first. "
        "Avoid overlapping full checks or repeatedly raising maxHeartbeats. "
        "Include imports in stdin experiments. They use the last local .oleans. Rebuild modified imports first. "
        "Scratchpad results never count as file checks, declarations or manuscript evidence. "
        "Do not recreate the search path, run raw Lake builds or edit the shared cache. The controller "
        "performs separate Lake builds for review and acceptance.")


def load(work, project, lean):
    marker = inside(work, PATH, exists=False)
    if not marker.is_file():
        return None
    record = load_json(marker)
    expected = settings(project)
    roots = record.get("paths")
    require(all(record.get(k) == v for k,v in expected.items()) and record.get("lean") == str(lean.resolve())
            and isinstance(roots, list) and roots and all(isinstance(p,str) and Path(p).is_absolute()
            and os.pathsep not in p for p in roots) and str((project / ".lake/build/lib/lean").resolve()) in roots,
            "The author environment or build controls changed. Request a fresh author assignment.")
    return record


def env(record):
    return {**clean_env(), "LEAN_PATH": os.pathsep.join(record["paths"])}


def seed_dependencies(origin, inputs, lean):
    """Bind only uniquely resolved external products of the controller's private build."""
    from .author_requests import exact_imports
    reader = source_display_tool()
    local = {rel[:-5].replace("/", ".") for rel in inputs}
    paths = [lean.resolve().parent.parent / "lib/lean"]
    packages = origin / ".lake/packages"
    if packages.is_dir():
        paths += [d / ".lake/build/lib/lean" for d in packages.iterdir() if d.is_dir()]
    products, result = {}, {}
    for rel, expected in inputs.items():
        path = inside(origin, rel)
        if file_sha256(path) != expected:
            continue
        names = exact_imports(reader, path.read_text(encoding="utf-8"))
        if names is None:
            continue
        for name in names - local:
            if name in products:
                continue
            products[name] = None
            if re.fullmatch(r"[\w']+(?:\.[\w']+)*", name):
                suffix = name.replace(".", "/") + ".olean"
                hits = {(d / suffix).resolve() for d in paths if (d / suffix).is_file()}
                if len(hits) == 1:
                    product = hits.pop()
                    products[name] = {"path": str(product), "parts": module_parts(product)}
        if all(products[name] for name in names - local):
            result[rel] = {name:products[name] for name in names - local}
    return result


def pin_base_imports(project, origin, source_sha, product_sha):
    """Index a verified *private copy* of the controller build for a draft.

    A branch may already have appended its own code. Only the original
    source fingerprints are admissible for these imported modules.
    """
    work = project.parent
    try:
        plan = read_json_at(work, "evidence-plan.json")
        files = tree_manifest(origin)
        products = tree_manifest(inside(project, ".lake/build"))
        if (plan["basis"]["lean_sha256"] != source_sha or digest(files) != source_sha
                or digest(products) != product_sha):
            return False
        config = settings(project)
        if config["packages"] != settings(origin)["packages"] or any(
                config["controls"][c] != files[c]["sha256"] for c in CONTROLS):
            return False
        lean, _ = tools_for(project)
        inputs = {file: f["sha256"] for file, f in files.items() if file.endswith(".lean")}
        built = {}
        for rel in inputs:
            path = "lib/lean/" + rel[:-5] + ".olean"
            if path in products:
                built[rel] = module_parts(inside(project, ".lake/build/" + path))
        write_json(inside(work, BASE_IMPORTS, exists=False), {
            "seed": source_sha, "products": product_sha, "settings": config, "lean": file_binding(lean),
            "sources": inputs, "built": built, "external": seed_dependencies(origin, inputs, lean),
            "advisory_only": True})
        return True
    except (OSError, KeyError, TypeError, ValueError):
        return False


def available_imports(request):
    """Never borrow from another assignment or bypass a changed import."""
    try:
        project = request.project
        saved = read_json_at(request.work, BASE_IMPORTS)
        plan = read_json_at(request.work, "evidence-plan.json")
        if (saved["advisory_only"] is True and plan["basis"]["lean_sha256"] == saved["seed"]
                and saved["settings"] == settings(project) and saved["lean"] == file_binding(request.lean)
                and set(request.layout.values()) == saved["sources"].keys()
                and isinstance(saved["built"], dict)):
            return saved
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return None


def source_error(folder, argv, project, *, recent):
    """Advisory diagnostics only. Never memoize timeouts, IO failures or resource exhaustion."""
    result = read_json_at(folder, "receipt.json")
    if (result["exit_code"] != 1 or result["timeout"] or result["interrupted"]
            or result["argv"] != argv or result["cwd"] != str(project)
            or not result["ended"] or recent and not 0 <= time.time() - result["ended"] < IMPORT_DIAGNOSTIC_SECONDS):
        return False
    pattern = re.compile(r"^" + re.escape(argv[-1]) + r":\d+:\d+: error(?:\(lean\.[\w.]+\))?:")
    matched = False
    # Resource failures can occur after the first ordinary type error. Do
    # not suppress a real retry of that import in another section.
    for name in ("stdout.jsonl", "stderr.txt"):
        path = inside(folder, name, exists=name == "stdout.jsonl")
        if not path.exists():
            continue
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if re.search(r"timeout|timed out|heartbeats?|out of memory|stack overflow|"
                             r"maximum recursion depth|internal exception|object file|"
                             r"no such file|permission denied|resource exhausted|I/O error", line, re.I):
                    return False
                if not (match := pattern.match(line)):
                    continue
                matched |= line[match.end():].strip().lower().startswith((
                    "unexpected ", "unknown identifier ", "unknown constant ", "unsolved goals",
                    "type mismatch", "application type mismatch", "invalid field ", "invalid argument ",
                    "typeclass instance problem is stuck", "failed to synthesize instance",
                    "failed to elaborate eliminator", "tactic `rfl` failed:",
                    "tactic `rewrite` failed: did not find an occurrence", "ring failed, ring expressions not equal"))
    return matched


def external_product(request, module):
    """Pin a resolved external import, rejecting orphaned local build output."""
    if not re.fullmatch(r"[\w']+(?:\.[\w']+)*", module):
        return None  # Nonstandard headers already bind the full layout.
    root = (request.project / ".lake/build/lib/lean").resolve()
    for path in request.direct["paths"]:
        candidate = Path(path) / (module.replace(".", "/") + ".olean")
        if not candidate.is_file():
            continue
        require(not candidate.resolve().is_relative_to(root),
                f"Import {module} has a local build product but no current source. "
                "Restore the source or correct the import before checking this file.")
        return {"path": str(candidate.resolve()), "parts": module_parts(candidate)}
    return None  # Let Lean report any missing package with the original source location.


def draft_imports(request, reader):
    """Bind module products to their own source and recursive import keys.

    A later, unrelated section may appear between two requests. Resolve
    every import again against the current layout, including names that
    previously denoted external modules. Keep the entire source fingerprint
    on ambiguous syntax. Request-level checks still bind the full layout.
    """
    from .author_requests import exact_imports
    imports = {}
    bindings, external = {}, {}
    for name, file in request.modules.items():
        text = inside(request.project, file).read_text(encoding="utf-8")
        names = exact_imports(reader, text)
        binding = {}
        if names is None:
            names = set(reader.lean_imports(text))
            binding["fallback"] = digest([request.layout, request.sources])
        imports[name] = sorted(names & request.modules.keys())
        dependencies = sorted(names - request.modules.keys())
        for dep in dependencies:
            if dep not in external:
                external[dep] = external_product(request, dep)
        binding["external"] = {dep:external[dep] for dep in dependencies}
        bindings[name] = binding
    return imports, bindings, external


def progress_check(stop, notify, relative, *, threshold=15):
    """Report one long wait without interrupting Lean or starting a second process."""
    if not notify:
        return stop
    start = time.monotonic()
    def poll():
        nonlocal notify
        if stop():
            return True
        if notify and time.monotonic() - start >= threshold:
            try:
                notify(relative, threshold)
            except OSError:
                pass  # A closed diagnostic pipe cannot change the compiler result.
            notify = None
        return False
    return poll


def build(request, destination):
    """One genuine lean invocation and receipt per edited module and affected importer."""
    from .author_requests import completed, evidence_files
    from . import kernel_feedback
    project = request.project
    modules = request.modules
    reader = source_display_tool()
    require(modules, "No local modules for Lean feedback.")
    context = request.work / "controller-context.json"
    base = digest({"compiler": file_binding(request.lean), "settings": request.direct,
                   "context": file_binding(context) if context.is_file() else None,
                   "environment": {k:v for k,v in os.environ.items()
                                   if k.startswith(("LEAN_", "LAKE_", "ELAN_")) or k == "PATH"},
                   "adapter": file_binding(__file__)})
    built = {}
    receipts = {}
    hits = 0
    def observe(folder, reused):
        request.direct_reports.append({"path": (folder/"receipt.json").relative_to(request.work).as_posix(),
                                       "reused": reused})
    started = time.monotonic()
    from .author_probe import project_key
    with request.lease(project_key(project)):
        request.ensure_current()
        imports, bindings, external = draft_imports(request, reader)
        def check_inputs():
            request.ensure_current(verify_layout=True)
            require(all(external_product(request, module) == product for module, product in external.items()),
                    "External products changed during this draft check. Check the latest sources.")
        order = tuple(TopologicalSorter(imports).static_order())
        target = getattr(request, "module", None) or order[-1]
        # An ambiguous header can put unrelated modules in the same
        # conservative build. Never call them prerequisites of the target.
        pending = list(imports.get(getattr(request, "module", None), ()))
        while pending:
            dep = pending.pop()
            if dep not in request.target_imports:
                request.target_imports.add(dep)
                pending.extend(imports[dep])
        saved = getattr(request,"controller_imports",None) or available_imports(request)
        imported = {dep for deps in imports.values() for dep in deps}
        seeded = set()
        # Only collect independent errors in a known target closure.
        # An uncertain header, a cancellation or a system failure remains
        # fail-fast. A failed module never contributes an olean key.
        sweep = (request.collect_import_errors and getattr(request, "module", None) == target
                 and set(order) == request.target_imports | {target}
                 and not any("fallback" in item for item in bindings.values()))
        failed = {}

        def defer(module, path, cached):
            failed[module] = {modules[module]}
            request.branch_failures.append((modules[module], path, cached))

        for name in order:
            request.ensure_current()
            relative = modules[name]
            barriers = set().union(*(failed[dep] for dep in imports[name] if dep in failed))
            if barriers:
                failed[name] = barriers
                request.blocked_files[relative] = sorted(barriers)
                continue
            require(re.fullmatch(r"[\w']+(?:\.[\w']+)*", name)
                    and relative == name.replace(".", "/") + ".lean", "Expected a standard local Lean module.")
            product = inside(project, ".lake/build/lib/lean/" + relative[:-5] + ".olean", exists=False)
            product.parent.mkdir(parents=True, exist_ok=True)
            # Concurrent coauthors otherwise each use the entire host for
            # every exploratory check, including very small corrections.
            jobs = ["-j2"] if (request.work / "evidence-plan.json").is_file() else []
            argv = [str(request.lean), *request.direct["args"], *jobs, "-o", str(product), relative]
            key = digest([base, jobs, name, relative, request.sources[relative], bindings[name],
                          {k: built[k] for k in imports[name]}])
            if (saved and relative in saved["sources"] and name != target and name in imported and set(imports[name]) <= seeded
                    and "fallback" not in bindings[name]
                    and saved.get("external", {}).get(relative) == bindings[name]["external"]
                    and saved["sources"][relative] == request.sources[relative] and relative in saved["built"]):
                try:
                    parts = module_parts(product)
                except (OSError, ValueError):
                    parts = None
                if parts and saved["built"][relative] == parts:
                    # Do not invent a Lean invocation or a timing receipt.
                    # Each terminal module still needs a real local check.
                    built[name] = digest([key, parts])
                    seeded.add(name)
                    request.seed_hits.append(name)
                    hits += 1
                    request.direct_hits = hits
                    continue
            marker = inside(request.cache, "lean-" + key + ".json", exists=False)
            previous_error = None
            # A duplicate interactive check may redisplay an exact recent error.
            # Keep success, prerequisite failure and existing audit paths separate.
            if (name==target and getattr(request,"allow_previous_diagnostic",False) and sweep
                    and all(r["reused"] for r in request.direct_reports)):
                prior = kernel_feedback.recent_failure(request, relative, key, argv,
                                                       max_age=IMPORT_DIAGNOSTIC_SECONDS)
                if prior is not None:
                    check_inputs()
                    request.previous_diagnostic = True
                    request.failed_directory = prior
                    raise ProcessFailure("Replaying an unchanged draft diagnostic.")
            if marker.is_file():
                try:
                    previous = load_json(marker)
                    prior = inside(request.work, previous["directory"])
                    if (previous.get("import_error") is True and previous["key"] == key
                            and name in request.target_imports and previous["log"] == evidence_files(prior)
                            and source_error(prior, argv, project, recent=True)):
                        previous_error = prior
                    elif (previous["key"] == key and previous["parts"] == module_parts(product)
                            and completed(prior, previous["log"], argv, project)):
                        receipts[name] = prior, load_json(prior / "receipt.json")
                        observe(prior, True)
                        built[name] = digest([key, previous["parts"]])
                        hits += 1
                        request.direct_hits = hits
                        continue
                except (OSError, KeyError, ValueError, TypeError):
                    request.ensure_current()
            if previous_error is not None:
                check_inputs()
                observe(previous_error, False)
                request.direct_reports[-1]["previous_error"] = True
                if sweep:
                    defer(name, previous_error, True)
                    continue
                request.failed_directory = previous_error
                request.blocked_import = relative
                raise ProcessFailure("Unchanged imported file failed earlier: " + relative)
            folder = destination if name == target else request.work / "author-imports" / uuid4().hex
            budget = request.timeout - (time.monotonic() - started)
            require(budget > 0, "Time exhausted during local import compilation.")
            try:
                observe(folder, False)
                with request.compiling(name, prerequisite=name in imported) as stop:
                    result = execute(argv, project, folder, timeout=budget, env=env(request.direct),
                                     cancelled=progress_check(stop, request.slow_feedback, relative))
            except ProcessFailure:
                request.failed_directory = folder
                kernel_feedback.observe(request, relative, folder, True, build_key=key)
                if getattr(request, "module", None) in modules and not request.stale() and not request.changed:
                    try:
                        ordinary = source_error(folder, argv, project, recent=True)
                        if ordinary:
                            write_json(marker, {"key": key, "directory": folder.relative_to(request.work).as_posix(),
                                                "import_error": True, "log": evidence_files(folder)})
                        if sweep and name != target:
                            report = load_json(folder / "receipt.json")
                            if (report["exit_code"] == 1 and not report["timeout"] and not report["interrupted"]
                                    and (ordinary or located_failure(folder, relative))):
                                defer(name, folder, False)
                                continue
                    except (OSError, KeyError, ValueError, TypeError):
                        pass  # A missing diagnostic must not hide the compiler's actual failure.
                raise
            kernel_feedback.observe(request, relative, folder, False)
            parts = module_parts(product)
            write_json(marker, {"key": key, "directory": folder.relative_to(request.work).as_posix(),
                                "parts": parts, "log": evidence_files(folder)})
            request.ensure_current()
            receipts[name] = folder, result
            built[name] = digest([key, parts])
        check_inputs()
        request.direct_hits = hits
        if request.branch_failures:
            relative, request.failed_directory, cached = request.branch_failures[0]
            request.blocked_import = relative if cached else None
            raise ProcessFailure("Failed prerequisites: " + ", ".join(f for f, _, _ in request.branch_failures))
        # In a conservative all-module check, an unrelated module (or
        # even an importer) can finish after the file the author selected.
        return *receipts[target], hits == len(order)


def located_failure(folder, relative):
    from .author_diagnostics import HEADER
    for log in ("stdout.jsonl", "stderr.txt"):
        with inside(folder, log).open(encoding="utf-8", errors="replace") as stream:
            if any((m := HEADER.match(line)) and m[1] == relative for line in stream):
                return True
    return False
