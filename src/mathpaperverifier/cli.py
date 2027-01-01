from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

from . import __version__
from .core.contracts import load_json, require, write_json
from .core.files import verify_tree
from .core.store import Store
from .pipeline.controller import MILESTONES, MODES, check_target
from .project import (
    DEFAULT_CODEX, REQUEST_SCHEMA, ROOT, checked_controller_snapshot, code_manifest, create, inspect_plan,
    normalized_request, registry_for,
)


def python():
    # Python callers retain their interpreter; mpv selects its local venv before
    # reaching this module. A detached child must not silently switch runtimes.
    return str(Path(sys.executable))


def spawn(run, command, *args):
    runtime = checked_controller_snapshot(run, load_json(run / "bindings.json"))
    log = run / (command + ".log")
    with log.open("ab") as stream:
        process = subprocess.Popen([python(), str(runtime / "run.py"), command, str(run), *map(str, args)], cwd=runtime,
                                   stdin=subprocess.DEVNULL, stdout=stream, stderr=stream, start_new_session=True)
    return {"pid": process.pid, "log": str(log)}


def run_until_wait(run, max_actions, until='delivery'):
    runtime = checked_controller_snapshot(run, load_json(run / "bindings.json"))
    if runtime == ROOT:
        from .runtime.engine import Engine
        return Engine(run, registry_for(load_json(run / "request.json"))).run_until_wait(max_actions=max_actions, until=until)
    extra = ["--max-actions", str(max_actions)] if max_actions else []
    if until!="delivery":
        extra += ["--until",until]
    process = subprocess.run([python(), str(runtime / "run.py"), "resume", str(run), *extra], cwd=runtime,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
    require(process.returncode == 0, "The frozen executor failed. Inspect its diagnostics above.")
    return json.loads(process.stdout)["control"]


def serve(run, host, port, *, observe_only=False, refresh_navigation=False):
    from .web.reader import serve as observe
    observe(run,host,port,observe_only=observe_only,refresh_navigation=refresh_navigation)


def parser():
    root = argparse.ArgumentParser(description="Program-driven MathPaperVerifier")
    sub = root.add_subparsers(dest="command", required=True)
    def add(name, *positional, **options):
        parser = sub.add_parser(name, **options)
        for arg in positional:
            parser.add_argument(arg, type=Path if arg in {"run", "work", "path", "first", "second", "source"} else None)
        return parser

    sub.add_parser("doctor")
    web = sub.add_parser("web", help="Open a loopback workbench for local manuscripts and managed tasks")
    web.add_argument("--formalizations", type=Path, default=ROOT.parent.parent/"Data/Formalizations")
    web.add_argument("--include", type=Path, action="append", default=[], help="Explicitly attach an existing managed run.")
    web.add_argument("--port",type=int,default=0)
    sub.add_parser("spec-audit")
    for name in ("snapshot", "export"):
        out = add(name, "run", help="Copy a marked interim reader or the checked public release to a new directory")
        out.add_argument("--output", type=Path, required=True)
        if name == "snapshot":
            out.add_argument("--refresh-navigation",action="store_true",help="Rebuild exact TeX navigation in a disposable mirror. No new review.")
    plan = sub.add_parser("plan", help="Resolve a new request without creating a run or calling a worker")
    plan.add_argument("--request", type=Path, required=True)
    schema = sub.add_parser("schema")
    schema.add_argument("--role")
    start = sub.add_parser("start")
    start.add_argument("--request", type=Path, required=True)
    start.add_argument("--run", type=Path, required=True)
    start.add_argument("--detach", action="store_true")
    start.add_argument("--port", type=int)
    start.add_argument("--max-actions", type=int)
    resume = add("resume", "run")
    resume.add_argument("--detach", action="store_true")
    resume.add_argument("--max-actions", type=int)
    for command in (start,plan):
        command.add_argument("--execution",choices=MODES)
    for command in (start,plan,resume):
        command.add_argument("--until",choices=MILESTONES,default="delivery")
    publish = add("publish", "run", help="Run Step 7 from the accepted verification checkpoint")
    publish.add_argument("--detach",action="store_true")
    publish.set_defaults(until="delivery",max_actions=None)
    recovery = add("recover-report", "source", help="Create a new report/delivery epoch from unchanged checked mathematics")
    recovery.add_argument("--new-run", type=Path, required=True)
    recovery.add_argument("--detach", action="store_true")
    recovery.add_argument("--port", type=int)
    recovery.add_argument("--max-actions", type=int)
    for name in ("status", "pause", "verify"):
        add(name, "run")
    observe = add("serve", "run")
    observe.add_argument("--host", default="127.0.0.1")
    observe.add_argument("--port", type=int, default=0)
    observe.add_argument("--observe-only",action="store_true",help="Open a read-only live view without replacing server.json or launching workers.")
    observe.add_argument("--refresh-navigation",action="store_true",help="With --observe-only, recompile the same TeX in a temporary directory and require identical PDF and page images.")
    legacy = add("inspect-legacy", "path")
    legacy.add_argument("--subject")
    add("timings", "run", help="Read actual attempt, subprocess and suspension timings")
    add("compare-bindings", "first", "second", help="Explain which frozen inputs, policy and components differ")
    from .pipeline.migration import LEVELS
    migration = add("compare-evidence", "first", "second", help="Compare checked mathematical identities and Lean terms. No evidence is inherited.")
    migration.add_argument("--before",choices=LEVELS)
    migration.add_argument("--after",choices=LEVELS)
    layout = add("reorganize", "run", help="List source locations or build a separate reorganized Lean candidate")
    layout.add_argument("--checkpoint",choices=LEVELS)
    layout.add_argument("--moves",type=Path,help="JSON containing the plan's source and a map of old to new module names")
    layout.add_argument("--output",type=Path)
    layout.add_argument("--trust-project-build",action="store_true",help="Explicitly allow running the selected Lake project")
    preflight = add("preflight-source-candidate", "run", "attempt", "candidate", help="Check an active worker's temporary source census or inventory")
    preflight.add_argument("--region", type=int)
    preview = add("preflight-lean-candidate", "run", "attempt", "candidate", help="Check a temporary Lean submission against its exact assignment")
    preview.add_argument("--compiled-dependencies", action="store_true", help="Compile and trace actual dependency paths for draft certificates")
    author_draft = add("author-drafts", "run", "attempt", help="Find newly available same-run Lean drafts for the active author")
    author_draft.add_argument("--layout-node", help="Look up an exact source node before writing its Lean declaration")
    author_draft.add_argument("--statement-file", help="Proposed source-facing declaration file, relative to the project")
    author_draft.add_argument("--proof-file", help="Proposed source-facing proof file, relative to the project")
    add("preflight-literature", "run", "attempt", "candidate", help="Validate an active literature candidate's dates and archived primary evidence")
    binding_preview = add("preflight-evidence-draft", "work", "candidate", help="Check one append-only author proposal")
    binding_mode = binding_preview.add_mutually_exclusive_group()
    binding_mode.add_argument("--compiled-dependencies", action="store_true")
    binding_mode.add_argument("--module-only", action="store_true", help="Check an editable Lean file before creating a candidate")
    binding_mode.add_argument("--append-only", action="store_true", help="Try an isolated suffix against the unmodified controller build")
    add("preflight-source-repair", "work", "candidate", help="Validate one proposed source repair on its frozen inventory")
    add("preflight-graph-review", "work", "candidate", help="Check a graph review's JSON and assigned rows before submission")
    add("preflight-review-candidate", "work", "candidate", help="Check an independent evidence review's exact rows and verdict")
    add("preflight-translation", "work", "candidate", help="Check alias coverage against the blind Lean packet")
    lean_feedback = add("check-author-file", "run", "attempt", "file", help="Build one edited Lean module and show focused diagnostics")
    lean_feedback.add_argument("--brief",action="store_true",
                               help="Short local diagnostics. Replays exact recent failures unless checking a candidate.")
    lean_feedback.add_argument("--candidate", help="Also diagnose the current assignment's candidate JSON after a successful build")
    lean_search = add("find-author-declarations", "run", "attempt", "query", help="Find candidate declarations in the author's local Lean libraries")
    lean_search.add_argument("--brief",action="store_true",help="Show concise Lean declaration hints for an author.")
    lean_search.add_argument("--library")
    lean_search.add_argument("--imports", action="store_true",
                             help="Locate narrow dependency modules for a batch of Lean names")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = None
        if args.command in {"plan","start"}:
            raw=load_json(args.request)
            if args.execution:
                raw["execution"]=args.execution
            config=normalized_request(raw)
            check_target(config,args.until)
        if args.command == "web":
            from .web.server import serve_workbench
            serve_workbench(args.formalizations.expanduser(),args.include,args.port)
            return 0
        if args.command == "doctor":
            result = {"ok": True, "version": __version__, "controller": code_manifest()["sha256"],
                      "launcher": {"python": python(), "script": str(ROOT / "run.py"), "module": "mathpaperverifier"},
                      "tools": {name: shutil.which(name) for name in ("codex", "lean", "lake", "pdftotext", "pdftoppm")},
                      "defaults": {"total_token_budget": None, "agent_provider": "codex.exec", "codex": DEFAULT_CODEX,
                                   "execution_granularity": "paper", "continuous_authors": True, "incremental_checks": True}}
        elif args.command == "plan":
            request = config
            result = {**inspect_plan(request), "ok": True, "version": __version__, "launched": False, "execution":request["execution"], "until":args.until,
                      "codex": {k: request["codex"][k] for k in ("model", "reasoning_effort", "profile")},
                      **{k: request[k] for k in ("agent_component", "role_bindings", "scope", "execution_profile",
                           "fresh_manuscript", "author_mode", "workers", "process_workers", "review_parallelism",
                           "parallel_statement_review", "local_evidence_workers", "core_proof_workers", "early_citation_sources",
                           "written_proof_audit_seconds", "agent_timeout_seconds", "proof_route", "check_novelty", "source_mode", "novelty_mode")}}
        elif args.command in {"snapshot", "export"}:
            from .pipeline.bundles import export_run
            result = export_run(args.run.expanduser(), args.output.expanduser(), snapshot=args.command == "snapshot",
                                refresh_navigation=getattr(args,"refresh_navigation",False))
        elif args.command == "spec-audit":
            from .spec_audit import audit
            result = audit()
        elif args.command == "schema":
            from .core.schemas import SCHEMAS
            result = SCHEMAS[args.role] if args.role else REQUEST_SCHEMA
        elif args.command in {"start", "resume", "recover-report", "publish"}:
            if args.command == "start":
                run = create(raw, args.run.expanduser().absolute())
            elif args.command == "recover-report":
                from .runtime.report_recovery import recover_report
                run = recover_report(args.source.expanduser(), args.new_run.expanduser())
            else:
                run = args.run.expanduser().resolve(strict=True)
            until=getattr(args,"until","delivery")
            check_target(load_json(run/"request.json"),until)
            if args.command=="publish":
                store=Store(run)
                require(store.control()=="paused" and "acceptance" in store.completed(only={"acceptance"})
                        and all(j["state"]=="done" or j["id"]=="delivery" for j in store.jobs(with_results=False)),
                        "Publishing requires a verified Step 6 checkpoint with no unfinished reviews.")
            require(args.max_actions is None or args.max_actions > 0, "max-actions must be positive.")
            observer = None
            if args.command in {"start", "recover-report"} and args.port is not None:
                server = spawn(run, "serve", "--port", args.port)
                for _ in range(50):
                    if (run / "server.json").exists():
                        break
                    time.sleep(.1)
                require((run / "server.json").exists(), f"Observer did not start; see {server['log']}")
                observer = load_json(run / "server.json")
                if not args.detach:
                    # Preserve the single final JSON document on stdout, while
                    # making the live URL visible before a foreground run ends.
                    print(json.dumps({"event": "observer_started", "run": str(run), "observer": observer}),
                          file=sys.stderr, flush=True)
            if args.detach:
                extra = ["--max-actions", args.max_actions] if args.max_actions else []
                if until!="delivery":
                    extra+=["--until",until]
                result = {"run": str(run), "engine": spawn(run, "resume", *extra)}
            else:
                result = {"run": str(run), "control": run_until_wait(run, args.max_actions, until)}
            if observer:
                result["observer"] = observer
        elif args.command == "status":
            from .presentation import projection
            result = projection(args.run.resolve(strict=True))
        elif args.command == "pause":
            store = Store(args.run.resolve(strict=True))
            current = store.control()
            from .runtime.engine import engine_alive
            store.control("pause_requested" if current in {"running", "reworking"} and engine_alive(args.run.resolve()) else "paused")
            store.event("pause_requested", {})
            result = {"control": store.control()}
        elif args.command == "verify":
            from .runtime.engine import Engine
            run = args.run.resolve(strict=True)
            Engine(run, registry_for(load_json(run / "request.json"))).verify_bindings()
            from .runtime.literature_hold import check_parked
            ledger = Store(run)
            parked = check_parked(ledger, recover=False)
            completed = ledger.completed()
            for value in completed.values():
                verify_tree(Path(value["artifact"]), value["manifest"])
            result = {"ok": True, "scope": "artifact_integrity", "control":ledger.control(),
                      "checked_current_artifacts": len(completed), "human_review": "pending",
                      "literature_pending":parked["unresolved"] if parked else [],
                      "acceptance_recorded":"acceptance" in completed}
        elif args.command == "serve":
            serve(args.run.resolve(strict=True), args.host, args.port, observe_only=args.observe_only,
                  refresh_navigation=args.refresh_navigation)
            return 0
        elif args.command == "inspect-legacy":
            from .components.legacy import inspect_legacy
            result = inspect_legacy(args.path.resolve(strict=True), subject=args.subject)
        elif args.command == "timings":
            from .runtime.timing import timeline
            result = timeline(args.run.resolve(strict=True))
        elif args.command == "compare-bindings":
            from .core.bindings import compare_runs
            result = compare_runs(args.first.resolve(strict=True), args.second.resolve(strict=True))
        elif args.command == "compare-evidence":
            from .pipeline.migration import migration
            result = migration(args.first.resolve(strict=True),args.second.resolve(strict=True),args.before,args.after)
        elif args.command == "reorganize":
            from .pipeline.reorganization import reorganize
            result = reorganize(args.run.resolve(strict=True),args.checkpoint,args.moves,args.output,args.trust_project_build)
        elif args.command == "preflight-source-candidate":
            if args.region is None:
                from .components.source import preflight_candidate

                result = preflight_candidate(args.run.resolve(strict=True), args.attempt, args.candidate)
            else:
                from .components.inventory_assembly import preview_region

                result = preview_region(args.run.resolve(strict=True), args.attempt, args.region, args.candidate)
        elif args.command == "check-author-file":
            from .components.author_feedback import check_author_file
            result = check_author_file(args.run.resolve(strict=True), args.attempt, args.file,
                                       candidate=args.candidate,brief=args.brief)
        elif args.command == "find-author-declarations":
            from .components.author_library import find_declarations
            result = find_declarations(args.run.resolve(strict=True), args.attempt, args.query, args.library,
                                       imports=args.imports,brief=args.brief)
        elif args.command == "author-drafts":
            from .components.support_draft import author_drafts
            require(args.layout_node or not (args.statement_file or args.proof_file), "Supply --layout-node for proposed files.")
            probe = ({"node": args.layout_node, "file": args.statement_file, "proof_file": args.proof_file}
                     if args.layout_node else None)
            result = author_drafts(args.run.resolve(strict=True), args.attempt, layout_probe=probe)
        elif args.command == "preflight-literature":
            from .components.preflight import preview_literature_candidate
            result = preview_literature_candidate(args.run.resolve(strict=True), args.attempt, args.candidate)
        elif args.command == "preflight-evidence-draft":
            from .components.evidence_work import check_append, check_module, preview
            assignment = args.work.resolve(strict=True)
            result = (check_append(assignment, args.candidate) if args.append_only else
                      check_module(assignment, args.candidate) if args.module_only else
                      preview(assignment, args.candidate, compiled=args.compiled_dependencies))
        elif args.command in {"preflight-source-repair", "preflight-graph-review",
                               "preflight-translation", "preflight-review-candidate"}:
            from .components.compact_judgments import preview_translations
            from .components.registry_returns import preview_repair
            from .components.review_transport import preflight_graph_candidate, preflight_review_candidate
            check = {"preflight-source-repair": preview_repair, "preflight-translation": preview_translations,
                     "preflight-graph-review": preflight_graph_candidate,
                     "preflight-review-candidate": preflight_review_candidate}[args.command]
            result = check(args.work.resolve(strict=True), args.candidate)
        elif args.command == "preflight-lean-candidate":
            from .components.preflight import preview_lean_candidate

            result = preview_lean_candidate(args.run.resolve(strict=True), args.attempt, args.candidate, compiled_dependencies=args.compiled_dependencies)
        if (args.command.startswith("preflight-")
                or args.command == "check-author-file" and args.candidate is not None) and not result["ok"]:
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), file=sys.stderr)
            return 2
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (ValueError, OSError, KeyError) as error:
        print(json.dumps({"ok": False, "error": str(error), **getattr(error, "diagnostics", {})}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
