"""Targeted Lean build feedback on an author's editable project."""
import re
import shlex
import sys
import time
import uuid

from ..core.contracts import ContractError, Interrupted, ProcessFailure, load_json, require, write_json
from ..core.files import inside, file_sha256, read_json_at
from ..core.store import Store
from .author_requests import DraftRequest


def active_author(run, attempt):
    work = inside(run / "work", attempt)
    author = load_json(work / "controller-context.json")["task"]
    require(author["role"] in {"statements", "proofs", "citations"} or author["options"].get("capability") == "lean.support-draft",
            "This is not an editable Lean author worktree.")
    require(Store(run).attempt_current(author["id"], attempt, respect_control=True), "This author assignment is no longer active.")
    return work, inside(work, "project")


def file_assignment(work, relative):
    checklist = work / "author-checklist.json"
    if not checklist.is_file():
        return []
    return [{"node": row["id"], "printed_number": row.get("printed_number"),
             "statement": row.get("mapped_statement"), "source": row.get("source"),
             "prerequisites": row.get("statement_dependencies", []),
             "proof_prerequisites": row.get("proof_dependencies", []),
             "local_goal_ids": [goal["id"] for goal in row.get("local_obligations", [])]}
            for row in load_json(checklist).get("nodes", []) if row.get("file") == relative]


def diagnostic_packet(folder, *, limit=12):
    """Keep detailed Lean messages bounded and expose the other repair sites."""
    messages = []
    for name in ("stdout.jsonl", "stderr.txt"):
        messages.extend(inside(folder, name).read_text(errors="replace").splitlines())
    pattern = re.compile(r"\b(error|warning)(?:\([^()\r\n]+\))?:")
    labels = [(i, m[1]) for i, line in enumerate(messages) if (m := pattern.search(line))]
    ends = [n for n, _ in labels[1:]] + [len(messages)]
    ordered = sorted(zip(labels, ends), key=lambda x:x[0][1] != "error")
    diagnoses = ["\n".join(messages[a:min(b,a+12)]).strip()[:2200] for (a,_),b in ordered[:limit]]
    errors = sum(kind == "error" for _, kind in labels)
    packet = {"diagnostic_count": len(labels), "error_count": errors,
              "diagnostics": diagnoses or [line[:1000] for line in messages[-min(6,limit):]]}
    if errors > limit:
        # Keep full file:line:column headers even when long contexts or
        # linter output precede a different failing lemma.
        packet["additional_errors"] = [
            messages[a][:240] for (a,_),_end in ordered[limit:min(errors, limit+48)]]
        if errors > limit+48:
            packet["further_errors_in_log"] = errors-limit-48
    if errors:
        from .author_diagnostics import groups
        packet["repair_groups"] = groups(messages)
    return packet


def focused_messages(folder, *, limit=12):
    packet = diagnostic_packet(folder, limit=limit)
    return packet["diagnostic_count"], packet["diagnostics"]


def import_failure(request, record):
    """Distinguish the requested file from the failed direct prerequisite."""
    if not request.direct or not record.get("argv"):
        return {}
    relative = record["argv"][-1]
    if relative not in {request.modules[k] for k in request.target_imports}:
        return {}
    return {"failed_import": relative, "target_compiled": False,
            "previous_diagnostic": bool(request.blocked_import),
            "next_action": "Correct and check the named import first. Omit --brief to retry it unchanged."}


def failure_location(request, record):
    result = import_failure(request, record)
    if not result and request.direct and record.get("argv"):
        actual = record["argv"][-1]
        if actual != request.modules[request.module]:
            return {"failed_scope_file": actual,
                    "next_action": "A wider build failed in this file. Check its diagnostics separately. "
                                   "The failure does not establish a dependency on it."}
    return result


def slow_feedback(relative, seconds):
    """Only the interactive author check emits a progress hint. Keep stdout JSON."""
    print(f"Lean is still checking {relative} after {seconds} s. Let this check finish. "
          f"For one diagnostic later use python3 mpv_probe.py --once {shlex.quote(relative)}. "
          "Recheck the file after editing.", file=sys.stderr, flush=True)


def check_author_file(run, attempt, relative, *, candidate=None, brief=False):
    work, project = active_author(run, attempt)
    context = load_json(work / "controller-context.json")
    author = context["task"]
    store = Store(run)
    config = load_json(run / "request.json")
    if author["id"]=="primary_draft" and config.get("execution") in {"sequential","pipelined"}:
        from ..pipeline.backbone import working
        plan=working(run,work)
        if not (work/"working-graph.json").exists():
            write_json(work/"working-graph.json",plan)
            store.event("backbone_confirmed",{"attempt":attempt,"version":plan["version"]})
    source = inside(project, relative)
    require(source.is_file() and source.suffix == ".lean", "Select one existing Lean source file in the working project.")
    started = time.monotonic()
    cancelled = lambda: not store.attempt_current(author["id"], attempt, respect_control=True)
    request = DraftRequest(work, project, config["command_timeout_seconds"], cancelled=cancelled,
                           relative=source.relative_to(project).as_posix(), slow_feedback=slow_feedback)
    module = request.module
    request.collect_import_errors = True
    request.allow_previous_diagnostic = brief and candidate is None
    folder = work / "author-feedback" / uuid.uuid4().hex
    before = file_sha256(source)
    from .kernel_feedback import interruption_history
    interrupted = interruption_history(work, project, source.relative_to(project).as_posix(), through=time.time())
    if interrupted:
        print(interrupted["action"], shlex.join(interrupted["watch"]), file=sys.stderr, flush=True)
    reused = False
    try:
        folder, record, reused = request.build(folder)
        status = "passed"
    except ProcessFailure:
        folder = request.failed_directory or folder
        record = load_json(folder / "receipt.json")
        status = "blocked_import" if request.blocked_import else "failed"
    except (Interrupted, ContractError):
        if not (request.changed or request.stale()) or cancelled():
            raise
        status = "changed_during_build"
        if not (folder / "receipt.json").exists():
            return {"ok": False, "status": status, "file": relative, "module": module,
                    "local_author_feedback": True, "source_unchanged": False}
        record = load_json(folder / "receipt.json")
    packet = diagnostic_packet(folder)
    source_unchanged = not request.changed and not request.stale() and file_sha256(source) == before
    if not source_unchanged:
        status = "changed_during_build"
    output = {"status": status, "file": relative, "module": module, "local_author_feedback": True,
            "compiler": "lean-direct" if request.direct else "lake", "cached_modules": request.direct_hits,
            "assigned_items": file_assignment(work, source.relative_to(project).as_posix()),
            "source_sha256": before, "source_unchanged": source_unchanged,
            "elapsed_seconds": time.monotonic() - started, "exit_code": record["exit_code"],
            "build_reused": reused, "module_closure": list(request.modules),
            **packet,
            "full_log": (folder / "stdout.jsonl").relative_to(work).as_posix(),
            "receipt": (folder / "receipt.json").relative_to(work).as_posix()}
    if interrupted:
        output["previous_interrupted_checks"] = interrupted
    if source_unchanged and status in {"failed", "blocked_import"}:
        from .kernel_feedback import extra
        output.update(failure_location(request, record))
        if request.blocked_import:
            output["blocked_import"] = request.blocked_import
        if failed := output.get("failed_import"):
            output["import_items"] = file_assignment(work, failed)
        output.update(extra(work, failed or output.get("failed_scope_file", relative), folder))
        hint = output.get("kernel_feedback", {})
        if hint.get("kernel_timeouts") or hint.get("elaboration_timeouts"):
            # Lead with verified sites even for clients projecting just diagnostics.
            hints = timeout_summary(hint)
            if (work/"mpv_probe.py").is_file() and (work/".runtime/AuthorFrontend.lean").is_file():
                hint["probe"] = ["python3", "mpv_probe.py", "--once", hint["file"]]
            output["diagnostics"] = [*hints,*packet["diagnostics"]]
        if not output.get("import_items") and (work / "author-board.json").is_file():
            # Provisional primary checklists contain only headings. Supply a
            # compact locator, never use mutable board data to approve the file.
            try:
                board = read_json_at(work, "author-board.json")
                target = failed or output.get("failed_scope_file", relative)
                if board.get("state") == "candidate":
                    output["draft_locations"] = [
                        {"node": item["id"], "number": item["number"], "source_line": item["source"]["start_line"],
                         "role": "statement" if item["file"] == target and item["proof_file"] != target else
                                 "proof" if item["file"] != target else "section"}
                        for item in board["nodes"] if target in (item["file"], item["proof_file"])][:32]
            except (OSError, KeyError, ValueError, TypeError, AttributeError):
                pass
        if request.branch_failures and request.branch_failures[0][1] == folder:
            output["blocked_files"] = request.blocked_files
            output["repair_frontier"] = []
            for file, directory, cached in request.branch_failures:
                detail = packet if directory == folder else diagnostic_packet(directory, limit=1)
                output["repair_frontier"].append({
                    "file": file, "previous_diagnostic": cached,
                    "receipt": (directory / "receipt.json").relative_to(work).as_posix(),
                    "error_count": detail["error_count"], "first": detail["diagnostics"][:1],
                    "groups": [{k: g[k] for k in ("family", "count", "sample_lines")}
                               for g in detail.get("repair_groups", [])]})
            if len(request.branch_failures) > 1:
                # Some writers pipe the CLI through a projection that keeps
                # only diagnostics and additional_errors. Do not hide siblings.
                output["diagnostics"] = [*output["diagnostics"],
                    "Independent import failures (see repair_frontier): " +
                    ", ".join(item["file"] for item in output["repair_frontier"])]
    if config.get("execution_profile") == "prompt-paced" and author["id"] in {"primary_draft", "working_draft"}:
        from .early_author import live_working_evidence
        if source_unchanged and status == "failed" and not output.get("failed_scope_file") and author["id"] == "primary_draft":
            from .author_imports import import_advice
            output.update(import_advice(request, record))
        from ..pipeline.controller import isolated_draft
        if not (author["id"]=="primary_draft" and isolated_draft(
                {"execution":config.get("execution"),"author_only":context.get("context",{}).get("author_only")})):
            output.update(live_working_evidence(run, attempt, context["inputs"], work, store))
        placement = output.get("working_layout",{}).get("marker_placement")
        if placement and status=="passed":
            alerts = [f"{g['current_file']} -> {g['expected_file']} ({len(g['items'])} declarations)"
                      for g in placement["groups"][:3]]
            output["diagnostics"] = [*packet["diagnostics"], "Placement advice only. Check working_layout.marker_placement "
                f"before submission. {len(placement['ambiguous'])} ambiguous source markers. " + ", ".join(alerts)]
    if (source_unchanged and status == "passed" and not reused
            and (author.get("id") in {"primary_draft","working_draft"} or author.get("role") in {"statements","proofs"})):
        from .marker_feedback import inspect
        advice = inspect(work, project, source.relative_to(project).as_posix(),
                         request.direct_reports if request.direct else ())
        if advice:
            output["marker_review"] = advice
            sample = [f"{name}: {', '.join(str(n) for rows in issues.values() for n in rows[:5])}"
                      for name,issues in list(advice["by_file"].items())[:3]]
            output["diagnostics"] = [*output.get("diagnostics", []), "Nonblocking source marker advice: "
                + "; ".join(sample) + ". See marker_review. The build result is unchanged."]
    if candidate is not None and status == "passed":
        from .preflight import preview_lean_candidate, submission_checks
        try:
            output["candidate_check"] = preview_lean_candidate(
                run, attempt, candidate, compiled_dependencies=submission_checks(author["role"],author["options"],config))
        except (OSError, ValueError) as error:
            output["candidate_check"] = {"ok": False, "errors": [str(error)], "publication": False}
    output["ok"] = status == "passed" and (candidate is None or output.get("candidate_check", {}).get("ok", False))
    if request.previous_diagnostic:
        # Do not emit an observation or charge the previous compiler seconds twice.
        output.update(previous_diagnostic=True, compiler_ran=False, ok=False,
                      next_action="Edit the source or omit --brief to retry immediately.")
        return brief_feedback(work,output)
    # A native author may write in the assigned folder only. Only the controller
    # can publish a checkpoint, after checking the actual Lake outputs itself.
    log = {k: output[k] for k in ("file", "ok", "build_reused", "elapsed_seconds", "receipt")}
    if status == "changed_during_build":
        log["source_changed"] = True
    if "candidate_check" in output:
        log["candidate_check_ok"] = bool(output["candidate_check"].get("ok"))
    if source_unchanged:
        log["source_sha256"]=before
    if request.direct:
        log["direct_modules"] = request.direct_reports
        if output.get("repair_frontier"):
            log["failed_receipts"] = [entry["receipt"] for entry in output["repair_frontier"]]
        if request.blocked_import:
            log["blocked_import"] = request.blocked_import
    write_json(work / "author-feedback" / "observations" / (uuid.uuid4().hex + ".json"), log)
    return brief_feedback(work,output) if brief else output


def timeout_summary(hint):
    """A costly kernel failure must be visible even after many other errors."""
    rows = []
    if streak:=hint.get("same_file_kernel_failures"):
        rows.append(f"{len(streak)} consecutive kernel timeouts in {hint['file']} across builds. "
                    "Avoid another heartbeat-only change. Test the expensive term separately "
                    "and preserve the written reasoning with explicit equalities or projection lemmas.")
    for kind in ("kernel_timeouts","elaboration_timeouts"):
        for item in hint.get(kind,()):
            reason = ("kernel deterministic timeout" if kind=="kernel_timeouts" else
                      f"reached {item['heartbeats']} heartbeats during {item['operation']}")
            owner = " "+item["declaration"] if item.get("declaration") else ""
            rows.append(f"Draft advice: {hint['file']} line {item['line']}{owner} {reason}. "
                        "Isolate the reduction in a small lemma before another full check.")
    return rows


def brief_feedback(work,output):
    """Condense the transport only. Keep diagnostics, locations and all raw logs on disk."""
    path = "author-feedback/details/"+uuid.uuid4().hex+".json"
    write_json(inside(work,path,exists=False),output)
    keep = ("status","file","ok","source_unchanged","elapsed_seconds","build_reused","cached_modules",
            "error_count","diagnostic_count","failed_import","failed_scope_file","previous_diagnostic",
            "compiler_ran","next_action","blocked_files","candidate_check","full_log","receipt",
            "kernel_feedback","additional_errors","further_errors_in_log","marker_review",
            "draft_feedback","wide_import")
    result = {k:output[k] for k in keep if k in output}
    result.update(details=path,local_author_feedback=True)
    if output.get("working_layout",{}).get("marker_placement"):
        result["placement_alert"]=True
    if output.get("principal_claim_focus"):
        result["principal_claim_focus"]=output["principal_claim_focus"]
    if not output["ok"]:
        unique = list(dict.fromkeys(output["diagnostics"]))
        result["diagnostics"] = unique[:5]
        if len(unique)>5:
            result["omitted_diagnostics"] = len(unique)-5
            result["other_sites"] = [line.splitlines()[0][:160] for line in unique[5:] if line]
        result["groups"] = [{k:g[k] for k in ("family","count","sample_lines")} for g in output.get("repair_groups",())]
        if output.get("repair_frontier"):
            result["repair_frontier"] = [{k:r[k] for k in ("file","error_count","receipt")}
                                         for r in output["repair_frontier"]]
    elif output.get("diagnostic_count") or output.get("diagnostics"):
        result["diagnostics"] = output["diagnostics"][:1]
    return result


def direct_timing(work, project, row, relative, *, feedback=None):
    """Charge actual import and target processes once. Reused modules cost zero build time."""
    from math import isfinite
    from . import author_compiler
    from .lean import tools_for
    lean, _ = tools_for(project)
    settings = author_compiler.load(work, project, lean)
    records = row["direct_modules"]
    failures = row.get("failed_receipts", [])
    require(isinstance(failures, list) and (not failures or
            (not row["ok"] and failures[0] == row["receipt"]
             and all(isinstance(path, str) for path in failures)
             and len(set(failures)) == len(failures)
             and [r["path"] for r in records if r["path"] in failures] == failures)),
            "Inconsistent branch failures.")
    require(settings and records and (row["ok"] or failures or records[-1]["path"] == row["receipt"])
            and all(t["reused"] for t in records) == row["build_reused"], "Inconsistent compiler trace.")
    modules, elapsed = set(), 0.
    for i,entry in enumerate(records):
        require(type(entry["reused"]) is bool and re.fullmatch(
            r"(?:author-(?:feedback|imports)/[a-f0-9]{32}|author-dependencies/[a-f0-9]{32}/build)/receipt\.json",
            entry["path"]), "Unknown compiler process.")
        receipt = read_json_at(work, entry["path"])
        argv = receipt["argv"]
        target = inside(project, argv[-1]).relative_to(project).as_posix()
        if row["ok"]:
            require((entry["path"] == row["receipt"]) == (target == relative),
                    "Compiler feedback refers to another module.")
        product = inside(project, ".lake/build/lib/lean/" + target[:-5] + ".olean", exists=False)
        seconds = float(receipt["elapsed_seconds"])
        jobs = ["-j2"] if (work / "evidence-plan.json").is_file() else []
        require(target.endswith(".lean") and target not in modules and receipt["cwd"] == str(project)
                and argv == [str(lean), *settings["args"], *jobs, "-o", str(product), target]
                and isfinite(seconds) and seconds >= 0, "Unmatched direct compiler receipt.")
        branch = entry["path"] in failures
        if branch:
            require(not entry["reused"] and target != relative and receipt["exit_code"] == 1
                    and not receipt["timeout"] and not receipt["interrupted"]
                    and author_compiler.located_failure(inside(work, entry["path"]).parent, target),
                    "Missing failed import receipt.")
        else:
            require(not (failures or entry["reused"] or row["ok"] or i+1 < len(records))
                    or receipt["exit_code"] == 0 and not receipt["timeout"] and not receipt["interrupted"],
                    "An import or reused build failed.")
        modules.add(target)
        if feedback is not None and target!=relative and not entry.get("previous_error"):
            # An import can be rebuilt as part of a root request. Show that
            # observed result without adding a new compile or a formal verdict.
            feedback.append({"file":target,"ok":bool(receipt["exit_code"]==0 and not receipt["timeout"]
                                                    and not receipt["interrupted"]),
                             "reused":entry["reused"]})
        if entry.get("previous_error") is True:
            require((branch or i+1 == len(records)) and not entry["reused"] and not row["ok"]
                    and (entry["path"] != row["receipt"] or row.get("blocked_import") == target)
                    and target != relative
                    and author_compiler.source_error(inside(work, entry["path"]).parent, argv, project, recent=False),
                    "Unmatched import diagnostic.")
        elif not entry["reused"]:
            elapsed += seconds
    require(not failures or relative not in modules, "A blocked target cannot be counted as compiled.")
    require(("blocked_import" in row) == any(r["path"] == row["receipt"] and r.get("previous_error") is True
                                             for r in records),
            "Missing import diagnostic.")
    require(not row["ok"] or relative in modules, "Missing checked target.")
    return elapsed


def observe_file_checks(context, seen):
    """Read attempt-local diagnostics for timing only. Never grant a check."""
    from math import isfinite
    directory = inside(context.work, "author-feedback/observations", exists=False)
    if not directory.is_dir():
        return
    pending = []
    for path in directory.glob("*.json"):
        if path.name not in seen and re.fullmatch(r"[0-9a-f]{32}\.json", path.name):
            try:
                pending.append((path.lstat().st_mtime_ns, path))
            except OSError:
                continue
    # These files are atomically published at the end of each request. Their
    # UUIDs are random. A cache hit may refer to a much older compiler receipt.
    for _, path in sorted(pending):
        try:
            if path.is_symlink() or path.stat().st_size > 65536:
                continue
            row = load_json(path)
            require(row["file"].endswith(".lean")
                    and type(row["ok"]) is bool and type(row["build_reused"]) is bool,
                    "Unexpected local build diagnostic.")
            project = inside(context.work, "project")
            relative = inside(project, row["file"]).relative_to(project).as_posix()
            elapsed = float(row["elapsed_seconds"])
            require(isfinite(elapsed) and elapsed >= 0, "Invalid feedback time.")
            imports=[]
            if "direct_modules" in row:
                seconds = direct_timing(context.work, project, row, relative, feedback=imports)
                receipt = read_json_at(context.work, row["receipt"])
                failed = receipt["argv"][-1] if receipt["exit_code"] != 0 else None
            else:
                failed = None
                require("blocked_import" not in row and re.fullmatch(
                    r"author-feedback/[a-f0-9]{32}/receipt\.json", row["receipt"]), "Unknown feedback.")
                receipt = read_json_at(context.work, row["receipt"])
                seconds = float(receipt["elapsed_seconds"])
                require(receipt["cwd"] == str(project) and receipt["argv"][1:2] == ["build"]
                        and "+" + relative[:-5].replace("/", ".") in receipt["argv"]
                        and isfinite(seconds) and seconds >= 0
                        and (not row["ok"] or receipt["exit_code"] == 0 and not receipt["timeout"] and not receipt["interrupted"]),
                        "Unmatched local build diagnostic.")
        except (KeyError, ValueError, OSError, TypeError, AttributeError, OverflowError):
            continue
        seen.add(path.name)
        event = "author_import_blocked" if "blocked_import" in row else "author_file_check"
        diagnostics = {"import_feedback":imports} if imports else {}
        # Compiler exit and source/manifest readiness are different signals.
        # A stale source or a rejected ledger cannot turn a clean build into
        # a compiler error. None of these observations publish acceptance.
        if event == "author_file_check":
            diagnostics["compiler_ok"] = bool(receipt["exit_code"] == 0
                                              and not receipt["timeout"] and not receipt["interrupted"])
            if row.get("source_changed") is True:
                diagnostics["source_changed"] = True
            if diagnostics["compiler_ok"] and type(row.get("candidate_check_ok")) is bool:
                diagnostics["candidate_check_ok"] = row["candidate_check_ok"]
        if diagnostics.get("compiler_ok") is False:
            try:
                from .author_diagnostics import groups
                log = inside(context.work,row["receipt"]).parent
                lines = []
                for name in ("stdout.jsonl","stderr.txt"):
                    with inside(log,name).open(encoding="utf-8",errors="replace") as stream:
                        lines.extend(stream.read(256*1024).splitlines())
                group = groups(lines)
                if group:
                    diagnostics.update(first_error_family=group[0]["family"],
                                       first_error_line=group[0]["first"]["line"])
            except (ValueError,OSError):
                pass
        reported = row.get("source_sha256")
        if isinstance(reported,str) and re.fullmatch(r"[0-9a-f]{64}",reported):
            diagnostics["draft_source_sha256"]=reported
        context.emit(event, {**diagnostics, "file": relative, "ok": row["ok"], "build_reused": row["build_reused"],
                     **({"failed_file":failed} if failed else {}),
                     **({"blocked_import":row["blocked_import"]} if "blocked_import" in row else {}),
                     "compiler": "lean-direct" if "direct_modules" in row else "lake",
                     "cached_modules": sum(t["reused"] for t in row.get("direct_modules", [])),
                     "build_seconds": 0. if row["build_reused"] else seconds, "elapsed_seconds": elapsed,
                     "receipt": row["receipt"], "advisory_only": True})
