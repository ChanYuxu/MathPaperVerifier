"""Read actual dependency paths for an author's candidate without rendering types."""
import json
from pathlib import Path
import re
from uuid import uuid4

from ..core.contracts import ContractError, Interrupted, ProcessFailure, digest, load_json, require, write_json
from ..core.files import file_binding, inside
from ..runtime.process import execute
from .incremental import legacy_api
from .kernel_details import indexed_origins
from .author_requests import DraftRequest, completed, evidence_files, stamp


class NonPropositionTarget(ProcessFailure):
    """The pinned comparison extractor rejected a goal before it could return a catalogue."""

    def __init__(self, message, names, evidence):
        super().__init__(message)
        self.names = names
        self.evidence = evidence


def rejected_proposition(folder, certificates, error):
    """Interpret only the extractor's exact diagnostic for a submitted comparison goal."""
    phase = folder / "extract"
    try:
        receipt = load_json(phase / "receipt.json")
        if not receipt["exit_code"] or receipt["ended"] is None or receipt["timeout"] or receipt["interrupted"]:
            return None
        comparison_goals = {row["goal"] for row in certificates}
        tool = folder / "Dependencies.lean"
        pattern = re.compile(re.escape(str(tool)) + r":\d+:\d+: error: frozen declaration does not specify a proposition: ([\w'.]+)")
        names, observed = set(), []
        stderr = (phase / "stderr.txt").read_text(errors="replace")
        for stream, lines in (("stdout.jsonl", (phase / "stdout.jsonl").read_text(errors="replace").splitlines()),
                              ("stderr.txt", stderr.splitlines())):
            for line in lines:
                if not re.search(r"(?:^|:\s*)error:", line, re.IGNORECASE):
                    continue
                match = pattern.fullmatch(line)
                if not match or match[1] not in comparison_goals:
                    return None
                names.add(match[1])
                observed.append({"stream": stream, "text": line})
        if not names:
            return None
        local = phase.relative_to(folder.parent.parent)
        return NonPropositionTarget(str(error), sorted(names),
                                    {"receipt": (local / "receipt.json").as_posix(),
                                     "stdout": (local / "stdout.jsonl").as_posix(),
                                     "stderr": (local / "stderr.txt").as_posix(),
                                     "stderr_excerpt": stderr[:2048], "stderr_truncated": len(stderr) > 2048,
                                     "diagnostics": observed, "process_error": str(error)})
    except (OSError, ValueError, KeyError):
        return None


def extraction_key(request, frozen_names, certificates, permitted_proofs):
    # Certificate IDs and locations do not change a Lean type comparison. Current
    # certificates are compared afresh against the retained result on every hit.
    pairs = sorted({(row["goal"], row["proof"], row["outcome"] == "refuted") for row in certificates})
    template = Path(request.api.__file__).with_name("lean_environment_audit.lean.in")
    return digest({"schema": "mpv-draft-dependencies/1", "build": request.key,
                   "template": digest(indexed_origins(template.read_text())), "code": file_binding(__file__),
                   "frozen": sorted(frozen_names),
                   "comparisons": pairs, "permitted": sorted(permitted_proofs)})


def imported_parts(raw, request):
    """Track all actually resolved external files for advisory feedback.

    The file identity guard includes ctime, so restoring an mtime after editing
    a part also invalidates it. Official audits always hash imported bytes.
    """
    paths = dict(raw["external_module_paths"])
    require(len(paths) == len(raw["external_module_paths"])
            and paths.keys() == set(raw["actual_imported_modules"]) - request.modules.keys(),
            "Unbound external imports in author preflight.")
    local = dict(raw["draft_local_paths"])
    require(local.keys() == request.modules.keys(), "Missing project-local compiler paths.")
    for name, filename in local.items():
        expected = request.project / ".lake/build/lib/lean" / (name.replace(".", "/") + ".olean")
        require((request.project / filename).resolve(strict=True) == expected.resolve(strict=True),
                "A local compiler path cannot be rebound to this build.")
    values = []
    for name, filename in sorted(paths.items()):
        path = request.project / filename
        require(path.suffix == ".olean", "Unexpected imported module path.")
        parts = {".olean": stamp(path)}
        for suffix in (".olean.server", ".olean.private", ".ir"):
            try:
                parts[suffix] = stamp(path.with_suffix(suffix))
            except FileNotFoundError:
                pass
        values.append((name, filename, parts))
    return digest(values)


def reuse_extraction(marker, request, key, inspected):
    if not marker.is_file():
        return None
    try:
        saved = load_json(marker)
        root = inside(request.work, saved["directory"])
        tool = inside(root, "Dependencies.lean")
        execution = inside(root, "extract")
        argv = ([] if request.direct else [str(request.lake), "env"]) + [str(request.lean), str(tool)]
        if (saved["key"] != key or not set(inspected) <= set(saved["inspected"])
                or file_binding(tool) != saved["tool"]
                or not completed(execution, saved["log"], argv, request.project)
                or saved["products"] != request.products()):
            return None
        raw = request.api.read_extraction_payload(inside(execution, "stdout.jsonl"))
        typed = {row["lean_name"] for row in raw["declarations"] + raw["inspected_declarations"]
                 if type(row.get("is_proof")) is bool and type(row.get("returns_prop")) is bool}
        if set(inspected) <= typed and saved["imports"] == imported_parts(raw, request):
            # Extra external declarations could introduce paths not present in
            # this request. Only restore those the caller actually requested.
            return {**raw, "inspected_declarations": [row for row in raw["inspected_declarations"]
                                                       if row["lean_name"] in inspected]}, execution / "receipt.json"
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def read_dependencies(project, requested_modules, inspected, work, timeout, *, frozen_names=(), certificates=(),
                      permitted_proofs=(), feedback=None, cancelled=lambda: False):
    """Compile the needed draft modules and extract dependency-only evidence for feedback."""
    work = work.resolve()
    requested_modules = tuple(requested_modules)
    frozen_names = set(frozen_names)
    permitted_proofs = set(permitted_proofs)
    comparisons = {row[field] for row in certificates for field in ("goal", "proof")}
    inspected = sorted(set(inspected) | frozen_names | permitted_proofs | comparisons)
    require(all(re.fullmatch(r"[\w'.]+", name) for name in inspected), "Use exact Lean declaration names in the draft.")
    request = DraftRequest(work, project, timeout, requested=requested_modules, declarations=inspected, cancelled=cancelled)
    key = extraction_key(request, frozen_names, certificates, permitted_proofs)
    root = inside(work, "author-dependencies/" + uuid4().hex, exists=False)
    root.mkdir(parents=True)
    marker = inside(request.cache, key + ".json", exists=False)
    try:
        with request.lease(key):
            try:
                build, _, build_reused = request.build(root / "build")
            except ProcessFailure as error:
                from .author_feedback import diagnostic_packet
                failed = request.failed_directory or root / "build"
                try:
                    packet = diagnostic_packet(failed, limit=4)
                    lines = [*packet["diagnostics"], *packet.get("additional_errors", [])]
                    if extra := packet.get("further_errors_in_log"):
                        lines.append(f"{extra} more errors in {failed / 'stdout.jsonl'}")
                except (OSError, ValueError):
                    raise error
                if not lines:
                    raise
                raise ProcessFailure(f"{error}\n" + "\n".join(lines)) from error
            saved = reuse_extraction(marker, request, key, inspected) if build_reused else None
            if saved:
                raw, receipt = saved
                elapsed = 0.
            else:
                raw, process = extract(request.project, request.modules, inspected, root, request.lean, request.lake,
                                       timeout, frozen_names=frozen_names, certificates=certificates,
                                       permitted_proofs=permitted_proofs, cancelled=request.stop, direct=request.direct)
                receipt, elapsed = root / "extract/receipt.json", process["elapsed_seconds"]
            rows = checked_rows(raw, request, inspected)
            from ..core.lean_bindings import certificate_type_errors
            errors = certificate_type_errors(certificates, raw)
            request.ensure_current(verify_layout=True)
            if not saved and not errors:
                try:
                    record = {"key": key, "directory": root.relative_to(work).as_posix(), "inspected": inspected,
                              "log": evidence_files(root / "extract"), "tool": file_binding(root / "Dependencies.lean"),
                              "products": request.products(), "imports": imported_parts(raw, request)}
                except (OSError, ContractError):
                    # Unknown output layouts cannot supply reusable evidence.
                    record = None
                if record:
                    write_json(marker, record)
            write_json(root / "preview.json", {"key": key, "build_key": request.key, "publication": False,
                       "build": (build / "receipt.json").relative_to(work).as_posix(),
                       "extraction": receipt.relative_to(work).as_posix(), "build_reused": build_reused,
                       "extraction_reused": bool(saved), "requested_modules": list(requested_modules),
                       "controller_built_draft_imports": request.seed_hits,
                       "compiled_modules": list(request.modules), "layout_modules": len(request.layout),
                       "certificate_type_errors": len(errors)})
            request.ensure_current()
            if feedback is not None:
                feedback.update({"build_reused": build_reused, "extraction_reused": bool(saved),
                                 "controller_built_draft_imports": request.seed_hits,
                                 "preview": (root / "preview.json").relative_to(work).as_posix(),
                                 "compiled_modules": list(request.modules), "layout_modules": len(request.layout)})
            return rows, receipt.relative_to(work).as_posix(), elapsed, errors
    except Interrupted as error:
        if request.changed:
            raise ContractError("Lean source changed during draft preflight. Check the latest saved revision.") from error
        raise


def checked_rows(raw, request, inspected):
    modules = request.modules
    require(raw["extractor_schema"] == "pmr-lean-environment-raw/1"
            and raw["requested_modules"] == list(modules)
            and set(raw["actual_imported_modules"]) & request.layout.keys() == modules.keys(),
            "Draft dependency extraction used an unexpected local import closure.")
    local = raw["declarations"]
    imported = raw["inspected_declarations"]
    require(all(row["module"] in modules for row in local)
            and all(row["module"] not in request.layout for row in imported),
            "Draft dependency extraction returned a declaration outside its assigned scope.")
    rows = {row["lean_name"]: {**row, "source_file": modules.get(row["module"])} for row in local + imported}
    require(len(rows) == len(local) + len(imported) and set(inspected) <= rows.keys(),
            "Draft dependency extraction missed or duplicated declarations.")
    require(all(type(rows[name].get("is_proof")) is bool and type(rows[name].get("returns_prop")) is bool
                for name in inspected), "Missing type flags for an inspected declaration.")
    return rows


def extract(project, modules, inspected, folder, lean, lake, timeout, *, frozen_names=(), certificates=(), permitted_proofs=(),
            cancelled=lambda: False, direct=None):
    api = legacy_api()
    template = indexed_origins(Path(api.__file__).with_name("lean_environment_audit.lean.in").read_text())
    def pairs(negated):
        names = sorted({(row["goal"], row["proof"]) for row in certificates
                        if (row["outcome"] == "refuted") == negated})
        require(all(re.fullmatch(r"[\w'.]+", item) for pair in names for item in pair), "Use full certificate names.")
        return "#[" + ", ".join("(" + ", ".join(map(json.dumps, pair)) + ")" for pair in names) + "]"

    replacements = {"@@PROJECT_IMPORTS@@": "\n".join("import " + name for name in modules),
                    "@@SELECTED_MODULES@@": "#[" + ", ".join("`" + name for name in modules) + "]",
                    "@@INSPECTED_DECLARATIONS@@": "#" + json.dumps(inspected, ensure_ascii=False),
                    "@@STATEMENT_COMPARISONS@@": pairs(False), "@@STATEMENT_NEGATIONS@@": pairs(True),
                    "def dependenciesOnly : Bool := false": "def dependenciesOnly : Bool := true",
                    "def permittedProofNames : Array String := #[]":
                        "def permittedProofNames : Array String := #" + json.dumps(sorted(permitted_proofs), ensure_ascii=False),
                    "def interfacePreviewNames : Array String := #[]":
                        "def interfacePreviewNames : Array String := #" + json.dumps(sorted(set(frozen_names)), ensure_ascii=False)}
    for marked, value in replacements.items():
        require(template.count(marked) == 1, "The pinned dependency extractor template changed.")
        template = template.replace(marked, value)
    marker = '    return Json.mkObj [\n      ("extractor_schema",'
    require(template.count(marker) == 1, "The pinned extraction output changed.")
    template = template.replace(marker, (
        "    let draftPaths ← PMREnvironmentAudit.selectedModules.mapM fun mod => do\n"
        "      return (mod.toString, (← findOLean mod).toString)\n"
        '    return Json.mkObj [\n      ("draft_local_paths", toJson draftPaths),\n      ("extractor_schema",'))
    tool = folder / "Dependencies.lean"
    tool.write_text(template)
    try:
        from .author_compiler import env
        argv = ([] if direct else [str(lake), "env"]) + [str(lean), str(tool)]
        result = execute(argv, project, folder / "extract", timeout=timeout, cancelled=cancelled,
                         env=env(direct) if direct else None)
    except ProcessFailure as error:
        if known := rejected_proposition(folder, certificates, error):
            raise known from error
        raise
    path = folder / "extract/stdout.jsonl"
    raw = api.read_extraction_payload(path)
    require(raw["extractor_schema"] == "pmr-lean-environment-raw/1"
            and raw["requested_modules"] == list(modules) and set(modules) <= set(raw["actual_imported_modules"]),
            "Draft dependency extractor ran in the wrong module environment.")
    return raw, result
