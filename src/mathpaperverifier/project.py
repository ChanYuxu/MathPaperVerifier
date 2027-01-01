"""Create a new run, resolve trusted implementations and freeze all bindings."""
from __future__ import annotations

from pathlib import Path
import hashlib
import importlib.metadata
import os
import re
import shutil
import time
import uuid

from .core.contracts import POLICY, digest, load_json, require, write_json
from .core.files import freeze_files, freeze_tree, inside, file_sha256, read_json_at
from .core.schemas import obj, arr, TEXT, NULL_TEXT, validate
from .core.store import Store
from .workflow import paper_tasks
from .pipeline.controller import MODES, tasks_for_mode, validate_mode
from .pipeline import planning

ROOT = Path(__file__).resolve().parents[2]
REQUEST_SCHEMA = obj({
    "schema": {"const": "mpv-request/1"}, "title": TEXT,
    "source_root": TEXT, "entrypoint": TEXT, "files": arr(TEXT), "pdf": NULL_TEXT,
    "scope": {"enum": ["whole-paper", "scoped", "revision"]}, "targets": arr(TEXT),
    "required_nodes": arr(TEXT), "proof_route_nodes": arr(TEXT),
    "check_novelty": {"type": "boolean"}, "budget_note": NULL_TEXT,
    "review_request": {"anyOf": [obj({"parent_binding":TEXT,"node":TEXT,
                      "intent":{"enum":["challenge","repair","supplement"]},"question":TEXT,
                      "source_return_sha256":TEXT,"pending_comparisons":arr(obj({"item":TEXT,"aspect":TEXT})),
                      "related_citations":arr(obj({"item":TEXT,"node":TEXT,"external":TEXT}))},
                      required=["parent_binding","node","intent","question"]), {"type":"null"}]},
    "proof_route": {"enum": ["required", "assess"]}, "lean_project": NULL_TEXT,
    "packages_dir": NULL_TEXT, "workers": {"type": "integer", "minimum": 1, "maximum": 32},
    "process_workers": {"type": "integer", "minimum": 1, "maximum": 64},
    "execution": {"enum": list(MODES)},
    "source_mode": {"enum": ["tex", "edition"]},
    "novelty_mode": {"enum": ["research", "formal"]},
    "trust_project_build":{"type":"boolean"},
    "execution_profile": {"enum": ["standard", "prompt-paced"]},
    "author_mode": {"enum": ["staged", "continuous"]},
    "execution_granularity": {"enum": ["paper", "section", "node"]},
    "review_parallelism": {"type": "integer", "minimum": 1, "maximum": 16},
    "source_partition_count": {"type": "integer", "minimum": 0, "maximum": 8},
    "source_partition_strategy": {"enum": ["auto", "fixed"]},
    "local_evidence_workers": {"type": "integer", "minimum": 0, "maximum": 8},
    "core_proof_workers": {"type": "integer", "minimum": 0, "maximum": 8},
    "parallel_statement_review": {"type": "boolean"},
    "written_proof_audit_seconds": {"type": "integer", "minimum": 0, "maximum": 1800},
    "fresh_manuscript": {"type": "boolean"},
    "continuous_authors": {"type": "boolean"},
    "incremental_checks": {"type": "boolean"},
    "support_draft_seconds": {"type": "integer", "minimum": 0, "maximum": 1800},
    "primary_draft_seconds": {"type": "integer", "minimum": 0},
    "interface_draft_seconds": {"type": "integer", "minimum": 0, "maximum": 1800},
    "early_citation_sources": {"type": "boolean"},
    "prevent_idle_sleep": {"type": "boolean"},
    "recovery_mode": {"enum": ["auto", "local", "off"]},
    "agent_timeout_seconds": {"type": "integer", "minimum": 1},
    "command_timeout_seconds": {"type": "integer", "minimum": 1},
    "agent_component": TEXT,
    "codex": obj({"executable": NULL_TEXT, "model": NULL_TEXT, "profile": NULL_TEXT, "lean_lsp_mcp": NULL_TEXT,
                  "reasoning_effort": {"enum": [None, "low", "medium", "high", "xhigh", "max"]}}),
    "plugins": arr(obj({"factory": TEXT, "options": {"type": "object"}})),
    "component_bindings": {"type": "object", "additionalProperties": {"type": "string"}},
    "role_bindings": {"type": "object", "additionalProperties": {"type": "string"}},
    "baseline": {"anyOf": [obj({"path": TEXT, "kind": {"enum": ["auto", "native", "legacy"]},
                                   "subject": NULL_TEXT, "project": NULL_TEXT, "inventory_subject": NULL_TEXT, "inventory_path": NULL_TEXT},
                                  required=["path", "kind", "subject", "project"]), {"type": "null"}]},
    "revision_scope": {"enum": ["whole-paper", "scoped"]},
    "handoff": {"anyOf": [obj({"path": TEXT, "manifest_sha256": TEXT, "source": TEXT, "return_to": TEXT}), {"type": "null"}]},
})


DEFAULT_CODEX = {"model": "gpt-6.2-sol", "reasoning_effort": "high"}


def new_codex_options(options):
    """Resolve only at intake. A resumed run always uses its recorded settings."""
    require(isinstance(options, dict), "codex must be an object.")
    resolved = {"executable": None, "model": None, "profile": None, "lean_lsp_mcp": None,
                "reasoning_effort": None, **options}
    if resolved["profile"] is None:
        if resolved["model"] is None:
            resolved["model"] = DEFAULT_CODEX["model"]
        if resolved["model"] == DEFAULT_CODEX["model"] and resolved["reasoning_effort"] is None:
            resolved["reasoning_effort"] = DEFAULT_CODEX["reasoning_effort"]
    return resolved


def fresh_capacity():
    """Bound the inferred profile on small machines. Explicit limits always win."""
    cpu_count = getattr(os, "process_cpu_count", os.cpu_count)
    return min(8, max(3, cpu_count() or 3))


def normalized_request(raw):
    defaults = {"execution":"legacy", "source_mode": "edition" if str(raw.get("entrypoint","")).lower().endswith(".pdf") else "tex",
                "novelty_mode": "research", "review_request":None, "trust_project_build":False, "schema": "mpv-request/1", "pdf": None, "files": [], "scope": "whole-paper", "targets": [],
                "required_nodes": [], "proof_route_nodes": [], "check_novelty": raw.get("scope", "whole-paper") != "scoped" and raw.get("revision_scope") != "scoped", "budget_note": None,
                "proof_route": "required", "lean_project": None, "packages_dir": None, "workers": 3,
                "execution_profile": "standard", "execution_granularity": "paper", "review_parallelism": 1, "parallel_statement_review": False,
                "source_partition_count": 0, "local_evidence_workers": 0, "core_proof_workers": 0,
                "written_proof_audit_seconds": 0, "fresh_manuscript": False,
                "continuous_authors": True, "incremental_checks": True, "support_draft_seconds": 0, "primary_draft_seconds": 0,
                "interface_draft_seconds": 0, "early_citation_sources": False,
                "prevent_idle_sleep": True, "recovery_mode": "auto",
                "agent_timeout_seconds": 3600, "command_timeout_seconds": 900, "agent_component": "codex.exec",
                "plugins": [], "component_bindings": {}, "role_bindings": {},
                "baseline": None, "revision_scope": "whole-paper", "handoff": None}
    if raw.get("execution") in ("sequential","pipelined"):
        raw={"execution_profile":"prompt-paced","author_mode":"continuous",**raw}
    if raw.get("execution")=="sequential":
        raw={"local_evidence_workers":0, **raw}
    # A caller explicitly declaring a blank, fresh whole-paper project gets the
    # rolling author without having to know a scheduler profile name.
    inferred = (raw.get("fresh_manuscript") is True and raw.get("lean_project")
                and raw.get("scope", "whole-paper") == "whole-paper" and not raw.get("targets")
                and not raw.get("baseline") and not raw.get("handoff")
                and raw.get("execution_granularity", "paper") == "paper"
                and raw.get("continuous_authors", True) is True
                and type(raw.get("workers", 3)) is int and raw.get("workers", 3) >= 3
                and not any(key in raw for key in ("support_draft_seconds", "primary_draft_seconds", "interface_draft_seconds")))
    requested = raw.get("author_mode") == "continuous"
    profile = raw.get("execution_profile", "prompt-paced" if inferred or requested else "standard")
    defaults["execution_profile"] = profile
    prompt_paced = profile == "prompt-paced"
    defaults["source_partition_strategy"] = ("auto" if prompt_paced and "source_partition_count" not in raw else "fixed")
    auxiliary = any(raw.get(k) for k in ("support_draft_seconds", "interface_draft_seconds"))
    defaults["author_mode"] = "continuous" if prompt_paced and not auxiliary else "staged"
    continuous = raw.get("author_mode", defaults["author_mode"]) == "continuous"
    require(not continuous or prompt_paced and not auxiliary,
            "Continuous authorship requires prompt-paced execution and a single mathematical worktree.")
    if prompt_paced:
        # A single working Lean project starts with intake. Reserve capacity
        # for this author and machine feedback when the graph review fans out.
        defaults.update(workers=12 if "execution_profile" in raw or requested else fresh_capacity(), fresh_manuscript=True,
                        primary_draft_seconds=raw.get("agent_timeout_seconds", 3600) if continuous else 1500,
                        parallel_statement_review=True, early_citation_sources=True)
    workers = raw.get("workers", defaults["workers"])
    defaults["process_workers"] = raw.get("process_workers", workers)
    if prompt_paced and isinstance(workers, int) and isinstance(defaults["process_workers"], int):
        capacity = min(workers, defaults["process_workers"])
        defaults["review_parallelism"] = max(1, min(8, capacity - 2))
        if capacity >= 5:
            defaults["written_proof_audit_seconds"] = 1200
            defaults["source_partition_count"] = min(6, capacity - 3)
            if continuous and capacity >= 6:
                # Six slots used to leave both mathematical lanes disabled.
                # The shared process semaphore and lead reservation remain authoritative.
                defaults["local_evidence_workers"] = min(5, capacity - 3)
                defaults["core_proof_workers"] = min(3, capacity - 5)
    value = {**defaults, **raw, "codex": new_codex_options(raw.get("codex", {}))}
    if "execution" not in raw:
        if inferred and continuous and prompt_paced:
            value["execution"] = "pipelined"
        elif value["trust_project_build"] and value["lean_project"] and not (value["baseline"] or value["handoff"] or value["fresh_manuscript"]):
            value["execution"] = "external"
    validate(value, REQUEST_SCHEMA)
    require(value["source_mode"] != "edition" or value["pdf"] or value["entrypoint"].lower().endswith(".pdf"),
            "Edition review needs an explicit PDF.")
    require(not value["entrypoint"].lower().endswith(".pdf") or value["source_mode"] == "edition",
            "A PDF-only request needs edition review.")
    validate_mode(value)
    if challenge := value["review_request"]:
        require(value["scope"] == "revision" and value["revision_scope"] == "scoped"
                and challenge["node"] in value["targets"] and value["baseline"]
                and value["baseline"]["kind"] == "native", "Formal challenges need an exact scoped native revision.")
        from .readmodel import selection
        parent = Path(value["baseline"]["path"]).expanduser().resolve(strict=True)
        require(challenge["parent_binding"] == selection(parent)[2],
                "The parent evidence changed. Reselect the target and check your question.")
        from .runtime.pending_evidence import supplement_requirements
        expected, uses, returned = (supplement_requirements(parent,challenge["node"])
                                    if challenge["intent"]=="supplement" else ([],[],None))
        require(challenge.get("pending_comparisons",expected)==expected and challenge.get("related_citations",uses)==uses
                and challenge.get("source_return_sha256",returned)==returned,
                "The selected source or historical questions differ from the frozen parent.")
        if expected:
            require(value["check_novelty"], "A pending historical issue needs a current literature review.")
        if expected or uses:
            value["review_request"] = {**challenge, "pending_comparisons":expected, "related_citations":uses}
            if returned:
                value["review_request"]["source_return_sha256"]=returned
    require(not value["core_proof_workers"] or (continuous and
            value["core_proof_workers"] <= min(value["process_workers"],value["workers"]) - 3),
            "Core proofs require continuous authorship and capacity for the lead, review and compiler.")
    require(not value["local_evidence_workers"] or (continuous and
            value["local_evidence_workers"] <= min(value["process_workers"], value["workers"])),
            "Local evidence work needs continuous authorship and sufficient worker slots.")
    require(not prompt_paced or (value["fresh_manuscript"] and value["scope"] == "whole-paper"
                                 and value["execution_granularity"] == "paper" and value["primary_draft_seconds"]
                                 and value["continuous_authors"] and not value["targets"]),
            "Prompt-paced execution needs a fresh whole-paper scaffold and continuous paper authorship.")
    require(not value["source_partition_count"] or value["fresh_manuscript"] and value["scope"] == "whole-paper"
            and 2 <= value["source_partition_count"] <= value["workers"] and not value["targets"],
            "Parallel registry authors need an untargeted fresh whole-paper run with at least two available slots.")
    require(not value["fresh_manuscript"] or (value["lean_project"] and not value["baseline"] and not value["handoff"]),
            "A fresh-manuscript run uses a blank managed Lean scaffold with no previous run or handoff.")
    drafts = sum(bool(value[key]) for key in ("support_draft_seconds", "primary_draft_seconds", "interface_draft_seconds"))
    require(not drafts or value["fresh_manuscript"] and value["workers"] >= 2 + drafts,
            "Parallel Lean drafting needs a fresh managed scaffold and a worker slot for each draft in addition to source intake and review.")
    require(not value["parallel_statement_review"] or value["workers"] >= 2 and value["execution_granularity"] in {"paper", "section"},
            "Parallel statement review requires paper or section author batches and at least two worker slots.")
    require(not value["written_proof_audit_seconds"] or value["workers"] >= 3 and value["execution_granularity"] in {"paper", "section"},
            "Concurrent written-proof reading requires batched author work and at least three worker slots.")
    require(value["scope"] != "scoped" or value["targets"], "Scoped verification needs explicit target IDs or descriptions.")
    require(value["scope"] != "revision" or value["baseline"], "Revision verification needs an exact baseline run or export.")
    require(not (value["scope"] == "revision" and value["revision_scope"] == "scoped") or value["targets"], "A scoped revision needs explicit targets.")
    if value["baseline"]:
        value["baseline"]["path"] = str(Path(value["baseline"]["path"]).expanduser().resolve(strict=True))
        if value["baseline"].get("inventory_path"):
            require(value["baseline"].get("inventory_subject"), "inventory_path needs an exact inventory_subject.")
            value["baseline"]["inventory_path"] = str(Path(value["baseline"]["inventory_path"]).expanduser().resolve(strict=True))
    root = Path(value["source_root"]).expanduser().resolve(strict=True)
    require(root.is_dir(), "source_root must be an existing directory.")
    value["source_root"] = str(root)
    inside(root, value["entrypoint"])
    for key in ("lean_project", "packages_dir"):
        if value[key] is not None:
            value[key] = str(Path(value[key]).expanduser().resolve(strict=True))
    for key, label in (("executable", "Codex executable"), ("lean_lsp_mcp", "Lean LSP MCP executable")):
        if value["codex"][key]:
            executable = shutil.which(str(Path(value["codex"][key]).expanduser()))
            require(executable, f"{label} is unavailable; use an executable path or a command on PATH.")
            value["codex"][key] = str(Path(executable).resolve(strict=True))
    if value["packages_dir"] is None and value["lean_project"]:
        cache = Path(value["lean_project"]) / ".lake/packages"
        if cache.is_dir():
            value["packages_dir"] = str(cache.resolve(strict=True))
    return value


def source_files(request):
    root = Path(request["source_root"])
    pending, selected = [request["entrypoint"], *request["files"]], set()
    if request["pdf"]:
        pending.append(request["pdf"])
    while pending:
        name = pending.pop()
        if name in selected:
            continue
        path = inside(root, name)
        require(path.is_file(), "Freeze files, not directories; list additional manuscript files explicitly.")
        selected.add(name)
        if path.suffix != ".tex":
            continue
        text = re.sub(r"(?<!\\)%[^\n]*", "", path.read_text(encoding="utf-8"))
        for command, body in re.findall(r"\\(input|include|bibliography|addbibresource|includegraphics|documentclass|usepackage)(?:\s*\[[^\]]*\])?\s*\{([^{}]+)\}", text):
            for token in body.split(","):
                token = token.strip()
                if not token:
                    continue
                require("\\" not in token, f"Resolve computed TeX input explicitly in files: {token}")
                suffixes = {"input": ("", ".tex"), "include": ("", ".tex"), "bibliography": ("", ".bib"),
                            "addbibresource": ("", ".bib"), "includegraphics": ("", ".pdf", ".png", ".jpg", ".jpeg", ".eps"),
                            "documentclass": (".cls",), "usepackage": (".sty",)}[command]
                candidates = [path.parent / (token + suffix) for suffix in suffixes]
                found = next((item for item in candidates if item.is_file()), None)
                if found is None:
                    require(command in {"usepackage", "documentclass"}, f"Missing local TeX dependency: {token}")
                    continue
                require(found.resolve().is_relative_to(root), "A local TeX dependency escapes source_root; choose the complete project root.")
                pending.append(found.relative_to(root).as_posix())
    return sorted(selected)


def code_manifest():
    files = {}
    for name in ("AGENTS.md", "mpv", "run.py", "pyproject.toml", "requirements.lock", "docs/VERIFIER-SPEC.md"):
        files[name] = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
    for folder in (ROOT / "src", ROOT / ".agents/skills/math-paper-verifier"):
        if folder.exists():
            for path in sorted(folder.rglob("*")):
                if path.is_file() and "__pycache__" not in path.parts:
                    files[path.relative_to(ROOT).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    vendor = load_json(ROOT / "vendor/manifest.json")
    for name, row in vendor["files"].items():
        require(hashlib.sha256((ROOT / "vendor/pmr_v1" / name).read_bytes()).hexdigest() == row["sha256"], "Vendored verifier source changed.")
    return {"files": files, "vendor_sha256": digest(vendor), "policy": POLICY,
            "dependencies": {name: importlib.metadata.version(name) for name in
                             ("jsonschema", "attrs", "jsonschema-specifications", "referencing", "rpds-py")}, "sha256": digest(files)}


def checked_controller_snapshot(run, binding):
    """Trust a frozen entrypoint only after comparing it with the active release."""
    require(binding["controller"] == code_manifest(), "The controller or policy changed. Use the matching release.")
    root = inside(run, "rules/controller")
    for name, expected in binding["controller"]["files"].items():
        require(file_sha256(inside(root, name)) == expected, "A frozen controller source file changed.")
    vendor = read_json_at(root, "vendor/manifest.json")
    require(digest(vendor) == binding["controller"]["vendor_sha256"], "The frozen compatibility manifest changed.")
    for name, entry in vendor["files"].items():
        require(file_sha256(inside(root, "vendor/pmr_v1/" + name)) == entry["sha256"],
                "A frozen compatibility source file changed.")
    return root


def registry_for(request):
    from .components.registry import Registry
    from .components.codex import CodexExec
    from .components.source import FrozenSource, InventoryChecks
    from .components.inventory_assembly import InventoryAssembly
    from .components.support_draft import SupportDraft
    from .components.early_author import EarlyStatementReview
    from .components.citation_sources import CitationSources
    from .components.literature_draft import LiteratureDraft
    from .components.lean import LeanAudit
    from .components.history import HistoricalChecks
    from .components.acceptance import Acceptance
    from .components.delivery import ArchiveReproduction, Delivery, ReportDraft
    from .components.scheduled_review import FinalReviewAggregate
    from .components.written_proofs import WrittenProofAudit
    from .components.nodes import NodePlan, NodeMerge, NodeAggregate
    from .components.revision import SourceChangePlan, ImplementationChangePlan
    from .pipeline.candidate import Candidate
    from .components.tex_preview import TexPreview

    registry = Registry()
    for item in (Candidate(), TexPreview(), CodexExec(request["codex"]), FrozenSource(), InventoryChecks(),
                 LeanAudit(), HistoricalChecks(), Acceptance(), Delivery(),
                 NodePlan(), NodeMerge(), NodeAggregate(), SourceChangePlan(), ImplementationChangePlan(), ReportDraft(), FinalReviewAggregate(),
                 SupportDraft(registry), EarlyStatementReview(registry), CitationSources(registry), LiteratureDraft(registry),
                 WrittenProofAudit(registry), InventoryAssembly(registry), ArchiveReproduction()):
        registry.register(item)
    for plugin in request["plugins"]:
        registry.load_plugin(plugin["factory"], plugin["options"])
    return registry


def initial_plan(request):
    """Resolve every static job before applying capability and graph validation."""
    aliases = request["component_bindings"]
    registry = registry_for(request)
    agent = request["agent_component"]
    reviewer = request["role_bindings"].get("final_review", aliases.get(agent, agent))
    drafts = {}
    documentary_agent = None
    for kind in ("support", "primary", "interface"):
        if request[kind + "_draft_seconds"]:
            drafter = request["role_bindings"].get(kind + "_draft", aliases.get(agent, agent))
            registry.get(drafter, "agent")
            drafts[kind + "_author"] = drafter
    if request["early_citation_sources"]:
        fallback = request["role_bindings"].get("citations", aliases.get(agent, agent))
        documentary_agent = request["role_bindings"].get("citation_sources", fallback)
        registry.get(documentary_agent, "agent")
    drafter = registry.get(drafts["primary_author"],"agent") if drafts.get("primary_author") else None
    # The lead can resume unfinished work during graph review even when the
    # caller deliberately disables all optional local coauthors.
    overlap_completion = bool(request.get("author_mode") == "continuous"
                              and request.get("continuous_authors") and request.get("fresh_manuscript")
                              and request.get("execution_granularity") == "paper" and drafter
                              and getattr(drafter,"supports_author_continuation",False)
                              and not drafter.info.synthetic)
    historical_author = request["role_bindings"].get("literature", aliases.get(agent, agent))
    # Documentary work does not write Lean or need a speculative Lean coauthor.
    early_history = (overlap_completion and documentary_agent and request.get("check_novelty")
                     and request.get("scope") == "whole-paper" and request.get("execution_profile") == "prompt-paced"
                     and min(request["workers"], request["process_workers"]) >= 5
                     and getattr(registry.get(historical_author, "agent"), "supports_literature_draft", False))
    tasks = paper_tasks(agent, scheduled_reviews=getattr(registry.get(reviewer, "agent"), "supports_scheduled_review", False),
                        literature_drafter=historical_author if early_history else None,
                        overlap_completion=overlap_completion,
                        continuous=request.get("author_mode") == "continuous",
                        split_correspondence=request["review_parallelism"] > 1 and request["workers"] > 1,
                        early_statement_reviewer=(request["role_bindings"].get("statement_review", aliases.get(agent, agent))
                                                  if request["execution_profile"] == "prompt-paced" and
                                                  min(request["workers"], request["process_workers"]) >= 4 else None),
                        documentary_author=documentary_agent, **drafts)
    if request.get("author_mode") == "continuous":
        from .components.early_author import streaming_review_tasks
        tasks = streaming_review_tasks(tasks)
    tasks = planning.bind(tasks_for_mode(tasks, request), request, registry)
    return registry, tasks


def inspect_plan(request):
    registry, tasks = initial_plan(request)
    names = source_files(request)
    root = Path(request["source_root"])
    from .components.inventory_assembly import plan_inventory_tasks
    files = {n: {"sha256":file_sha256(root/n), "bytes":(root/n).stat().st_size} for n in names}
    tasks = plan_inventory_tasks(tasks, request, root, {"files":files,"sha256":digest(files)})
    planning.validate_tasks(tasks, registry)
    return {**planning.summary(tasks), "source_files":names, "source_mode":request["source_mode"],
            "novelty_mode":request["novelty_mode"]}


def create(raw, destination: Path):
    request = normalized_request(raw)
    if request.get("lean_project"):
        require(not destination.resolve().is_relative_to(Path(request["lean_project"])), "Store runs outside the Lean input.")
    require(not destination.exists(), "Create a new run directory; use resume for existing runs.")
    require(not destination.resolve().is_relative_to(Path(request["source_root"])), "Store runs outside the source project.")
    registry, tasks = initial_plan(request)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.with_name(destination.name + ".staging-" + uuid.uuid4().hex)
    try:
        staging.mkdir()
        active = {task.component for task in tasks} | set(request["role_bindings"].values())
        active.update(task.options[k] for task in tasks for k in ("agent", "registry_author") if k in task.options)
        active.add(request["component_bindings"].get(request["agent_component"], request["agent_component"]))
        registry.configure(staging, freeze=True, active=active)
        source = freeze_files(Path(request["source_root"]), staging / "inputs/manuscript", source_files(request))
        from .components.inventory_assembly import plan_inventory_tasks
        tasks = plan_inventory_tasks(tasks, request, staging / "inputs/manuscript", source)
        planning.validate_tasks(tasks, registry)
        write_json(staging / "plan.json", planning.summary(tasks))
        handoff = None
        if request["handoff"]:
            from .core.handoff import freeze_handoff
            handoff = freeze_handoff(request["handoff"], source, staging / "inputs/handoff")
        prior = None
        if request["baseline"]:
            from .components.revision import import_baseline
            prior = import_baseline(request["baseline"], staging / "inputs/baseline")
        project_source = Path(request["lean_project"]) if request["lean_project"] else staging / "inputs/baseline/project" if prior else None
        baseline = freeze_tree(project_source, staging / "inputs/lean-baseline") if project_source else None
        if request.get("review_request"):
            from .readmodel import selection
            parent=Path(request["baseline"]["path"])
            require(selection(parent)[2]==request["review_request"]["parent_binding"],
                    "The parent changed while freezing this challenge. Reopen the selected edition.")
            if request["review_request"]["intent"]=="supplement":
                from .runtime.pending_evidence import check_supplement, supplement_requirements
                check_supplement(load_json(staging/"inputs/baseline/baseline.json"), source, request)
                ask=request["review_request"]
                require((ask.get("pending_comparisons",[]),ask.get("related_citations",[]),
                         ask.get("source_return_sha256"))==supplement_requirements(parent,ask["node"]),
                        "The outstanding literature questions changed while freezing the supplement.")
        if request["fresh_manuscript"]:
            scaffold = staging / "inputs/lean-baseline"
            metadata = load_json(scaffold / "task.json")
            module = metadata["module"]
            lean_files = {name for name in baseline["files"] if name.endswith(".lean")}
            expected = f"import FormalizationBase\n\nnamespace {module}\n\nend {module}\n"
            require(metadata["formalization_status"] == "not_started" and not metadata["reused_packages"]
                    and not metadata["reused_modules"] and lean_files == {module + ".lean"}
                    and inside(scaffold, module + ".lean").read_text() == expected,
                    "The fresh-manuscript scaffold contains existing mathematics or imported review material.")
        from .pipeline.backbone import extract
        bootstrap=extract(staging/"inputs/manuscript",source,request["entrypoint"])
        write_json(staging/"graphs/initial.json",bootstrap)
        plan_binding=digest(load_json(staging/"plan.json"))
        controller = code_manifest()
        for name in controller["files"]:
            target = staging / "rules/controller" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, target)
        shutil.copytree(ROOT / "vendor", staging / "rules/controller/vendor", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        from .components.browser_runtime import freeze_browser_runtime
        browser_runtime = freeze_browser_runtime(ROOT, staging)
        write_json(staging / "request.json", request)
        write_json(staging / "bindings.json", {"backbone":digest(bootstrap), "plan":plan_binding, "request_sha256": digest(request), "source": source, "baseline": baseline, "revision_baseline": prior, "handoff": handoff,
                                               "controller": controller, "components": registry.manifest(), "browser_runtime": browser_runtime})
        Store(staging).initialize(tasks)
        staging.rename(destination)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    from .presentation import write_live
    write_live(destination)
    return destination
