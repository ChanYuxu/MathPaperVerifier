"""Read-only measurements for a native run. Never use a replay to estimate achieved speed."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from mathpaperverifier.core.contracts import load_json, require, digest
from mathpaperverifier.core.store import Store
from mathpaperverifier.pipeline.metrics import seconds
from mathpaperverifier.runtime.timing import timeline, suspended
from mathpaperverifier.presentation import projection
from mathpaperverifier.runtime.rework_cost import rework_cases


def compiler_result(run, payload):
    """Recover the compiler exit when old feedback also gated post-build evidence."""
    import re
    if type(payload.get("compiler_ok")) is bool:
        return payload["compiler_ok"]
    if payload.get("ok"):
        return True
    attempt, receipt = payload["attempt"], payload["receipt"]
    if re.fullmatch(r"[0-9a-f]{32}", attempt) and re.fullmatch(
            r"author-(?:feedback|imports)/[0-9a-f]{32}/receipt\.json", receipt):
        for area in ("artifacts", "work"):
            path = run / area / attempt / receipt
            try:
                if path.resolve(strict=True) != run.resolve() / area / attempt / receipt:
                    continue
                row = load_json(path)
                if type(row["exit_code"]) is int and all(type(row[k]) is bool for k in ("timeout", "interrupted")):
                    return row["exit_code"] == 0 and not row["timeout"] and not row["interrupted"]
            except (KeyError, TypeError, OSError, ValueError, RuntimeError):
                continue
    if payload.get("first_error_family") or payload.get("failed_file"):
        return False
    return None


def compiler_diagnosis(run, p):
    """Look up a local log when an older controller recorded only the receipt."""
    from mathpaperverifier.components.author_diagnostics import located
    import re
    if p.get("first_error_family"):
        return p["first_error_family"],p.get("first_error_line")
    if not re.fullmatch(r"[0-9a-f]{32}", p["attempt"]) or not re.fullmatch(
            r"author-(?:feedback|imports)/[0-9a-f]{32}/receipt\.json",p["receipt"]):
        return "unlocated", None
    for area in ("artifacts","work"):
        folder=run/area/p["attempt"]/Path(p["receipt"]).parent
        try:
            lines=[]
            for name in ("stdout.jsonl","stderr.txt"):
                path=folder/name
                if path.is_symlink() or not path.resolve().is_relative_to(run/area):
                    return "unlocated",None
                with path.open(encoding="utf-8",errors="replace") as stream:
                    lines.extend(stream.read(256*1024).splitlines())
            entry=next(located(lines),None)
            if entry:
                return entry["family"],entry["line"]
        except (OSError,ValueError):
            continue
    return "unlocated",None


def compile_feedback(events,run,origins=None):
    """One direct/lake request can include multiple imports. Count the request once.
    Nested model tool summaries may cover the same request and are reported separately.
    """
    files, seen, nested = defaultdict(Counter), set(), Counter()
    families, sites, failures = Counter(), Counter(), []
    for event in events:
        p=event["payload"]
        if event["kind"]=="native_author_feedback":
            nested.update(checks=p["checks"],failed=p["checks"]-p["passed"])
        if event["kind"] not in {"author_file_check","author_import_blocked"}:
            continue
        target=files[p.get("failed_file") or p.get("blocked_import") or p["file"]]
        target["requests"]+=1
        if p["build_reused"]:
            target["cache_hits"]+=1
        if p.get("source_changed"):
            target["changed_during_build"]+=1
        if p.get("candidate_check_ok") is False:
            target["candidate_check_rejected"]+=1
        key=(p["attempt"],p["receipt"])
        if event["kind"]=="author_import_blocked":
            target["waiting_for_import"]+=1
        elif not p["build_reused"] and key not in seen:
            seen.add(key)
            target["executed"]+=1
            target["build_seconds"]+=p["build_seconds"]
            source=(origins or {}).get(p["attempt"],run)
            status = compiler_result(source, p)
            if status is None:
                target["unknown_exit"]+=1
            elif status:
                target["passed"]+=1
                if not p["ok"]:
                    target["clean_build_unready"]+=1
            else:
                target["failed"]+=1
                family,line = compiler_diagnosis(source,p)
                label=p.get("failed_file") or p["file"]
                families[family]+=1
                if line is not None:
                    sites[(label,line,family)]+=1
                failures.append({"file":label, "target":p["file"], "line":line,
                                 "first_error":family,"build_seconds":p["build_seconds"]})
    return {"first_diagnostic_by_check":dict(families),"failures":failures,
            "recurring_locations":[{"file":f, "line":l, "family":k,"count":n}
                                    for (f,l,k),n in sites.most_common() if n>1],
            "files":dict(files),"observed":dict(sum(files.values(),Counter())),
            "native_tool_summary_separate":dict(nested),
            "basis":"Unique controller-observed compiler feedback requests, excluding cache and dependency blocks. "
                    "Clean builds with pending feedback or post-build evidence checks are counted separately. "
                    "Unknown exits are not assumed to be compiler errors. Native summaries can overlap and are never added."}


def connections(run, events, windows, origins=None):
    """Read only process latency, retry and transport tags. Never export prompts or output."""
    from mathpaperverifier.runtime.capacity import retry_record
    started = [e["payload"] for e in events if e["kind"]=="managed_process_started" and e["payload"].get("native")]
    first = {e["payload"]["id"]:e["payload"]["elapsed_seconds"] for e in events if e["kind"]=="native_first_action"}
    spans, lines = [], []
    def log_for(p):
        for parent in ("artifacts", "work"):
            root = (origins or {}).get(p["attempt"],run)/parent
            try:
                path = (root/p["attempt"]/p["name"]).resolve(strict=True)
                if path.is_relative_to(root/p["attempt"]) and path.is_relative_to(root) and path.is_dir():
                    return path
            except (OSError, RuntimeError, ValueError):
                pass
    for index,p in enumerate(started):
        delay=first.get(p["id"])
        if delay is not None:
            spans.append((p["started"],p["started"]+delay))
        log=log_for(p)
        retry_count=retry_delay=fallback=None
        if log:
            try:
                with (log/"stderr.txt").open(encoding="utf-8",errors="replace") as stream:
                    waits=[rec["seconds"] for line in stream if "responses_retry:" in line and
                           (rec:=retry_record(line)) and rec["reason"]=="request_timeout"]
                retry_count, retry_delay=len(waits),sum(waits)
                with (log/"stdout.jsonl").open("rb") as stream:
                    fallback=0
                    for l in stream:
                        if b"Falling back from WebSockets to HTTPS transport." not in l:
                            continue
                        try:
                            e=json.loads(l)
                        except (ValueError,UnicodeError,RecursionError):
                            continue
                        item=e.get("item") if isinstance(e,dict) else None
                        if isinstance(item,dict) and e.get("type")=="item.completed" and item.get("type")=="error":
                            fallback+=int(str(item.get("message","")).startswith("Falling back from WebSockets to HTTPS transport."))
            except (FileNotFoundError, PermissionError):
                pass
        lines.append({"index":index+1,"job":p["job"],"first_action_seconds":delay,
                      "timeout_retries":retry_count,"timeout_sleep_seconds":retry_delay,"https_fallbacks":fallback})
    return {"processes":lines,"tracked":len(lines),"first_actions":len(spans),
            "records_with_logs":sum(d["https_fallbacks"] is not None for d in lines),
            "awake_first_action_union_seconds":seconds(spans, windows) if spans else None,
            "observed_timeout_retries":sum(d["timeout_retries"] or 0 for d in lines),
            "observed_https_fallbacks":sum(d["https_fallbacks"] or 0 for d in lines),
            "basis":"Launch through first public action includes initialization and thinking. The union of simultaneous "
                    "intervals is not an estimate of savings. HTTPS switches and client retries are not mathematical returns."}


def recovered_logs(run, priors):
    """Recover missing process logs only for exact interrupted ledger identities.

    Callers supply every sibling from most recent to oldest. No path in a
    manuscript, process log or untrusted recovery note authorizes reading files.
    """
    if not priors:
        return {}
    current=run.resolve(strict=True)
    seen={current}
    origins={}
    for raw in priors:
        previous=Path(raw).resolve(strict=True)
        require(previous.parent==current.parent and previous not in seen,
                "Provide a distinct previous sibling of this experiment.")
        seen.add(previous)
        binding=load_json(current/"bindings.json")
        parent=load_json(previous/"bindings.json")
        require(parent["request_sha256"]==binding["request_sha256"]==digest(load_json(previous/"request.json"))
                and binding["request_sha256"]==digest(load_json(current/"request.json"))
                and parent["source"]==binding["source"], "Different manuscript or request.")
        joined=False
        for key,file in (("literature_drain","literature-drain.json"),
                         ("adverse_graph_recovery","adverse-graph-recovery.json")):
            if key not in binding:
                continue
            record=load_json(current/file)
            if record["controller"]!=binding["controller"]["sha256"]:
                continue
            require(digest(record)==binding[key]["sha256"] and record["source"]==str(previous)
                    and record["original_binding"]==digest(parent)
                    and record["original_controller"]==parent["controller"]["sha256"],
                    "Unbound original run.")
            joined=True
            break
        require(joined, "No matching recovery epoch.")
        attempts={a["id"]:a for a in Store(current).attempts(with_results=False)}
        for row in Store(previous).attempts(with_results=False):
            require(attempts.get(row["id"])==row, "The old attempt does not match this ledger.")
            if row["state"] in {"interrupted","failed"}:
                origins[row["id"]]=previous
        current=previous
    return origins


def parallel_evidence(attempts, jobs, windows):
    """Count observed work, not hypothetical speedup. Never clone a session per review row."""
    jobs={j["id"]:j for j in jobs}
    transitions=defaultdict(Counter)
    observed=set()
    excluded=Counter()
    for a in attempts:
        if a.get("synthetic") or a.get("inherited"):
            continue
        sessions={a.get("session_id"),*(a.get("additional_sessions") or [])}-{None,""}
        if not sessions:
            continue
        observed.update(sessions)
        if a["ended"] is None or a["ended"]<=a["started"]:
            excluded["no_complete_interval"]+=1
            continue
        name=a["job"]
        spec=jobs.get(name,{}).get("spec",{})
        role=spec.get("role")
        author=role in {"statements","proofs","core_proof","primary_draft","support_draft","interface_draft"} or name in {
            "primary_draft","support_draft","interface_draft"}
        reviewer=(role in {"statement_review","proof_review","backtranslation","graph_review","final_review",
                           "independent_inventory","revision_review"} or name=="early_statement_review"
                  or "/written_review:" in name)
        group="author" if author else "reader" if reviewer else "other"
        transitions[a["started"]][group]+=1
        transitions[a["ended"]][group]-=1
    running=Counter()
    prior=None
    spans=defaultdict(list)
    peak=0
    for at,delta in sorted(transitions.items()):
        if prior is not None and running:
            if running["author"] and running["reader"]:
                spans["author_reader"].append((prior,at))
            if running["author"]>=2:
                spans["multiple_authors"].append((prior,at))
            if running.total()>=2:
                spans["simultaneous_roles"].append((prior,at))
            if running["author"]:
                spans["author"].append((prior,at))
            if running["reader"]:
                spans["reader"].append((prior,at))
            peak=max(peak,running.total())
        running.update(delta)
        running=+running
        prior=at
    merges=[j["id"] for j in jobs.values() if j.get("state")=="done" and
            j["spec"].get("component")=="nodes.merge" and j["spec"].get("stage")==4]
    return {"observed_session_ids":len(observed),"peak_observed_tasks":peak,
            "current_proof_merge_jobs":sorted(merges),"excluded":dict(excluded),
            "interval_seconds":{k:seconds(spans[k],windows) for k in
                    ("author","reader","author_reader","multiple_authors","simultaneous_roles")},
            "basis":"Completed task intervals with identified non-synthetic, non-inherited sessions. "
                    "Concurrent tasks can wait on tools. A merge job need not be a separate autonomous proof."}


def measure(run,priors=()):
    run=Path(run).resolve(strict=True)
    store=Store(run)
    request=load_json(run/"request.json")
    bindings=load_json(run/"bindings.json")
    require(bindings["request_sha256"]==digest(request),"Request changed.")
    origins=recovered_logs(run,priors)
    view=projection(run)
    timeline_row=timeline(run)
    events=store.events(kinds=["rework","revision_decided","heartbeat","native_author_feedback",
        "author_file_check","author_import_blocked","codex_model_requested","codex_reasoning_effort",
        "managed_process_finished","managed_process_started","native_first_action","agent_input_size","graph_version"])
    windows=suspended([e for e in events if e["kind"]=="heartbeat"])
    attempts=list(store.accounting_attempts())
    by_job=defaultdict(list)
    for a in attempts:
        by_job[a["job"]].append(a)
    phases=view["pipeline"]
    roles={}
    for job, rows in by_job.items():
        spans=[(a["started"],a["ended"]) for a in rows if a["ended"] is not None]
        def count(field):
            values=[a["usage"][field] for a in rows if not a["synthetic"] and type(a["usage"].get(field)) is int]
            return sum(values) if values else None
        roles[job]={"attempts":len(rows),"unfinished":len(rows)-len(spans),"states":dict(Counter(a["state"] for a in rows)),
                    "active_finished_seconds":seconds(spans,windows),"reused_items":sum(a["reused"] or 0 for a in rows),
                    **{k:count(k) for k in ("input_tokens","uncached_input_tokens","cached_input_tokens","output_tokens")}}
    def tally(kind,field):
        return dict(Counter(e["payload"].get(field,"unknown") for e in events if e["kind"]==kind))
    st=timeline_row["from"]
    landmarks={k:{"offset_seconds":v["at"]-st,"awake_offset_seconds":seconds([(st,v["at"])],windows)}
               for k,v in timeline_row["milestones"].items() if v and v.get("at") and st}
    for name in ("intake","tex_preview","inventory","candidate_snapshot","primary_draft","literature"):
        completed=[a["ended"] for a in by_job.get(name,[]) if a["state"]=="done" and a["ended"]]
        if completed and st:
            landmarks[name]={"offset_seconds":min(completed)-st,"awake_offset_seconds":seconds([(st,min(completed))],windows)}
    selected={k:v for k,v in timeline_row.items() if k in ("wall_seconds","suspension_observed_seconds",
        "ready_wait_seconds","configured_tasks","configured_processes","longest_ready_wait_seconds")}
    if selected.get("suspension_observed_seconds") is not None and selected.get("wall_seconds") is not None:
        selected["awake_wall_seconds"]=selected["wall_seconds"]-selected["suspension_observed_seconds"]
    selected.update(active_union_seconds=phases["active_seconds"],overlap_seconds=phases["overlap_seconds"])
    if recovery := timeline_row.get("recovery_intervals"):
        selected["recovery"] = recovery
    compiled=compile_feedback(events,run,origins)
    verdict=view["acceptance"]
    return {"schema":"mpv-run-measurement/1","name":run.name,"scope":request["scope"],
            "source_sha256":bindings["source"]["sha256"],"controller_sha256":bindings["controller"]["sha256"],
            "request_sha256":bindings["request_sha256"], "policy":view["policy"],"execution":phases["mode"],
            "source_mode":view.get("source_mode"),"fresh":request.get("fresh_manuscript"),
            "baseline":bool(request.get("baseline")),"requested_models":tally("codex_model_requested","model"),
            "requested_efforts":tally("codex_reasoning_effort","effort"),"state":view["control"],"status":verdict["status"],
            "pending_literature_rows":len((view.get("literature_hold") or {}).get("pending",[])),
            "human_review":verdict.get("human_review"),"delivery_available":view["delivery_available"],
            "provisional_graph":view.get("graph_snapshot",{}).get("state"),"node_count":len(view["nodes"]),
            "concurrency":parallel_evidence(attempts,store.jobs(with_results=False),windows),
            "dependency_chain":timeline_row.get("critical_dependency_chain"),
            "time":selected,"milestones":landmarks,"phases":phases["phases"],"steps":view["stages"],
            "usage":view["usage"],"by_job":roles,"author_checks":compiled,
            "connections":connections(run, events, windows, origins),
            "historical_logs":{"supplied":len(priors),"eligible_interrupted_or_failed_attempts":len(origins)},
            "prompts":[{k:p.get(k) for k in ("job","role","prompt_bytes","request_bytes","input_from_disk")}
                       for e in events if e["kind"]=="agent_input_size" for p in [e["payload"]]],
            "rework":{"cases":rework_cases(events),"returns_by_target":tally("rework","target"),"dispositions":tally("revision_decided","action"),
                      "changed_graph_versions":tally("graph_version","job"),
                      "repeated_dispatch":sum(max(0,len(a)-1) for a in by_job.values())},
            "evidence_sequence":view["sequence"],"active_at_end":view["executor_alive"],
            "basis":"A checkpoint, interim report or blocked run is not time to acceptance. "
                    "Before 0.13 phase grouping is retrospective. Time and token counts are two views of the same ledger."}


if __name__=="__main__":
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    parser.add_argument("--prior",action="append",default=[],type=Path,
                        help="Explicit earlier sibling for interrupted logs, nearest first. Repeat for older epochs.")
    args=parser.parse_args()
    print(json.dumps(measure(args.run,args.prior),ensure_ascii=False,indent=2))
