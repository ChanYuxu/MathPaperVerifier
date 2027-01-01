"""Observed wall time, suspension, dispatch, and exact attempt dependencies."""
from collections import defaultdict
from pathlib import Path
import sys
import time

from ..core.contracts import digest, load_json
from ..core.store import Store
from .rework_cost import observed_cost
from .capacity import capacity_stats
from .handoff_timing import profile


PHASES = ("archive_rebuild_shared", "lean_audit_phase", "delivery_phase", "native_author_feedback", "author_module_built",
         "author_file_check", "author_import_blocked", "early_statement_feedback", "working_statements_adopted", "draft_yielded_to_frozen_graph",
          "archive_candidate_ready", "proof_frontier_rebatched", "early_literature_search", "item_evidence_reuse",
          "archive_replay_precheck_reused", "reader_links_checked", "author_index_expanded", "early_statement_frontier")
AUTHOR_EVENTS = ("core_proof_staged","core_proof_rebound","local_offer_adopted","local_offer_deferred",
                 "local_statement_offer","core_proof_reserved","core_proof_dispatched","core_proof_ready","core_proof_integrated",
                 "core_proof_returned","core_proof_controller_failed","core_proof_join_checked",
                 "continuous_author_capture", "continuous_section_adopted", "continuous_source_adopted",
                 "continuous_source_seeded", "author_capture_incomplete", "author_capture_deferred",
                 "local_capture_deferred", "prepared_proof_candidate", "primary_author_source_checkpoint",
                 "early_local_dispatched", "early_local_comparison", "early_local_deferred",
                 "local_evidence_dispatched", "local_evidence_submitted", "local_evidence_deferred", "local_evidence_joined")
KINDS = ("adverse_graph_recovery", "literature_drain_recovery", "report_recovery", "agent_input_size","final_partition_retry","graph_adjudication_assigned", "graph_adjudication_assembled", "graph_round_summary", "core_proof_window", "created", "heartbeat", "task_started", "attempt_timing", "managed_process_started", "managed_process_finished",
         "native_request_timeout", "native_transport_fallback", "native_backoff", "native_first_action", *PHASES, *AUTHOR_EVENTS)


def author_flow(request, by_kind, starts, milestones):
    """Count native executions separately from controller-only candidate jobs."""
    roles = ("primary_draft", "core_proof", "evidence_draft", "working_draft", "interface_draft", "support_draft", "statements", "proofs")
    calls = {role: 0 for role in roles}
    finished = {row["payload"]["id"]: row["payload"] for row in by_kind["managed_process_finished"]}
    seconds, closed = 0., 0
    for event in by_kind["managed_process_started"]:
        proc = event["payload"]
        role = starts.get(proc["attempt"], {}).get("role") or proc["job"]
        if role == "primary_draft" and "core-proofs" in Path(proc["name"]).parts:
            role = "core_proof"
        if role == "primary_draft" and {"local-evidence", "early-local-evidence"}.intersection(Path(proc["name"]).parts):
            role = "evidence_draft"
        if role in calls and Path(proc["name"]).name == "execution":
            calls[role] += 1
            if proc["id"] in finished:
                closed += 1
                seconds += finished[proc["id"]]["monotonic_seconds"]
    first = {key: by_kind[key][0]["at"] for key in AUTHOR_EVENTS if by_kind[key]}
    graph = milestones.get("graph_review", {}).get("at")
    section = first.get("continuous_section_adopted")
    return {"mode": request.get("author_mode", "staged"), "native_launches": calls,
            "native_finished": closed, "finished_process_seconds": seconds,
            "candidate_events": {key: len(by_kind[key]) for key in AUTHOR_EVENTS},
            "first_observed": first, "first_section_lead_seconds": graph - section if graph and section else None}


def sleep_clock():
    if sys.platform == "darwin":
        clocks = ("CLOCK_MONOTONIC_RAW", "CLOCK_UPTIME_RAW")
    elif sys.platform.startswith("linux"):
        clocks = ("CLOCK_BOOTTIME", "CLOCK_MONOTONIC")
    else:
        return None
    try:
        elapsed, awake = (time.clock_gettime(getattr(time, clock)) for clock in clocks)
    except (AttributeError, OSError):
        return None
    return {"elapsed": elapsed, "awake": awake}


def suspended(events):
    previous = {}
    windows = []
    supported = False
    for event in events:
        row = event["payload"]
        if not row.get("clock") or not row.get("clock_session"):
            continue
        supported = True
        current = row["clock"]
        prior = previous.get(row["clock_session"])
        if prior:
            clock, at = prior
            interval = max(0, current["elapsed"] - clock["elapsed"])
            asleep = interval - max(0, current["awake"] - clock["awake"])
            if asleep >= 1:
                windows.append({"from": at, "through": event["at"], "suspended_seconds": asleep})
        previous[row["clock_session"]] = (current, event["at"])
    return windows if supported else None


def legacy_parents(run, row):
    artifact = run / "artifacts" / row["id"] / "controller-context.json"
    if not artifact.is_file():
        return None
    saved = load_json(artifact)
    alias = saved["task"]["options"].get("input_aliases", {})
    inputs = {name: value for name, value in saved["inputs"].items() if name not in alias}
    if digest({"inputs": inputs, "context": saved.get("context")}) != row["inputs_sha256"]:
        return None
    return sorted({value["attempt"] for value in inputs.values()})


def dependency_chain(run, attempts, starts, durations):
    weighted, previous, metadata = {}, {}, {}
    seen = 0
    for row in attempts:
        key = row["id"]
        metadata[key] = row["job"]
        start = starts.get(key, {})
        parents = start.get("input_attempts")
        if parents is None:
            parents = legacy_parents(run, row)
        if parents is not None:
            seen += 1
        after = [parent for parent in (parents or []) + start.get("rework_attempts", []) if parent in weighted]
        parent = max(after, key=weighted.get, default=None)
        ready = start.get("ready_seconds")
        weighted[key] = weighted.get(parent, 0.) + durations.get(key, 0.) + (ready if ready is not None else 0.)
        previous[key] = parent
    current = max(weighted, key=weighted.get, default=None)
    seconds = weighted.get(current, 0.)
    chain = []
    while current is not None:
        chain.append({"attempt": current, "job": metadata[current], "worker_seconds": durations.get(current),
                      "ready_wait_seconds": starts.get(current, {}).get("ready_seconds")})
        current = previous[current]
    return {"seconds": seconds, "attempts": chain[::-1], "bound_attempts": seen, "observed_attempts": len(attempts)}


def process_usage(events, starts, ends, end):
    launched, finished = {}, {}
    for event in events:
        row = event["payload"]
        if event["kind"] == "managed_process_started":
            launched[row["id"]] = row
        if event["kind"] == "managed_process_finished":
            finished[row["id"]] = row
    def counters():
        return {"count": 0, "process_seconds": 0., "queue_seconds": 0., "longest_queue_seconds": 0.}

    roles, operations, bounds = defaultdict(counters), defaultdict(counters), []
    for key, row in launched.items():
        role = starts.get(row["attempt"], {}).get("role") or row["job"]
        done = finished.get(key)
        through = min(end, done["ended"]) if done else (ends.get(row["attempt"]) or end)
        operation = Path(row["name"]).name
        for stats in (roles[role], operations[operation]):
            stats["count"] += 1
            stats["queue_seconds"] += row["queue_seconds"]
            stats["longest_queue_seconds"] = max(stats["longest_queue_seconds"], row["queue_seconds"])
            if done:
                stats["process_seconds"] += done["monotonic_seconds"]
        if through > row["started"]:
            bounds.extend(((row["started"], 1), (through, -1)))
    peak = active = 0
    for _, value in sorted(bounds):
        active += value
        peak = max(peak, active)
    return {"launched": len(launched), "finished": len(finished),
            "peak": peak if launched else None, "roles": dict(roles), "operations": dict(operations)}


def recovery_intervals(attempts, events, end):
    """Partition elapsed time at verified recovery events. No subtraction from worker costs."""
    cuts = sorted({e["at"] for e in events if e["kind"] in {"adverse_graph_recovery", "literature_drain_recovery", "report_recovery"}})
    if not cuts or not attempts:
        return None
    bounds = []
    for cut in cuts:
        prior = [a for a in attempts if a["started"] < cut]
        future = [a for a in attempts if a["started"] >= cut]
        if not prior or any(a["ended"] is None or a["ended"]>cut for a in prior):
            return None
        stopped = max(a["ended"] for a in prior)
        restarted = min((a["started"] for a in future), default=None)
        if restarted is None or restarted > end or (bounds and stopped < bounds[-1][1]):
            return None
        bounds.append((stopped,restarted))
    start = min(a["started"] for a in attempts)
    spans = [b-a for a,b in zip([start]+[b for _,b in bounds], [a for a,_ in bounds]+[end],strict=True)]
    return {"before_seconds":spans[0], "continued_seconds":sum(spans[1:]),
            "between_seconds":sum(b-a for a,b in bounds), "epochs":len(spans),
            "wall_excluding_recovery_seconds":sum(spans)}


def timeline(run, *, alive=None, end=None):
    from .engine import engine_alive

    run = Path(run)
    store = Store(run)
    attempts = store.attempts(with_results=False)
    events = store.events(kinds=KINDS)
    by_kind = defaultdict(list)
    for row in events:
        by_kind[row["kind"]].append(row)
    starts = {row["payload"]["attempt"]: row["payload"] for row in by_kind["task_started"]}
    durations = {row["payload"]["attempt"]: row["payload"]["monotonic_seconds"] for row in by_kind["attempt_timing"]}
    heartbeat = by_kind["heartbeat"][-1]["at"] if by_kind["heartbeat"] else None
    if alive is None:
        alive = engine_alive(run)
    now = time.time()
    stale = alive and heartbeat is not None and now - heartbeat > 15
    if end is None:
        end = now if alive and not stale else max(heartbeat or 0, *(row["ended"] or 0 for row in attempts), 0)
    if not end:
        end = by_kind["created"][0]["at"]
    request = load_json(run / "request.json")
    binding = load_json(run / "bindings.json")
    windows = suspended(by_kind["heartbeat"])
    waits = [row["ready_seconds"] for row in starts.values() if row.get("ready_seconds") is not None]
    attempts_at = min((row["started"] for row in attempts), default=None)
    milestones = {}
    checkpoints = {"graph_review", "interface_checks", "proof_checks", "citation_checks", "archive_reproduction",
                   "final_review", "acceptance", "delivery"}
    first = {"statement": "first_statement_author", "statement_review": "first_independent_statement_review_receipt",
             "statement_merge": "first_independently_checked_statement_batch",
             "proof": "first_proof_author", "proof_check": "first_machine_checked_proof_candidate",
             "proof_merge": "first_independently_checked_proof_batch"}
    for row in attempts:
        if row["job"] in checkpoints and row["state"] == "done":
            milestones[row["job"]] = {"attempt": row["id"], "at": row["ended"]}
        parts = row["job"].split("/", 2)
        phase = parts[2].split(":", 1)[0] if len(parts) == 3 and parts[0] == "node" else None
        if phase in first:
            when = row["started"] if phase in {"statement", "proof"} else row["ended"] if row["state"] == "done" else None
            name = first[phase]
            if when is not None and (name not in milestones or when < milestones[name]["at"]):
                milestones[name] = {"job": row["job"], "attempt": row["id"], "at": when}
    if by_kind["author_module_built"]:
        built = by_kind["author_module_built"][0]
        milestones["first_author_module"] = {**built["payload"], "at": built["payload"].get("ended", built["at"])}
    for event in by_kind["early_statement_feedback"]:
        if event["payload"].get("available") and event["payload"].get("observations", 0) > 0:
            milestones["first_early_statement_feedback"] = {**event["payload"], "at": event["at"]}
            break
    if by_kind["working_statements_adopted"]:
        adopted = by_kind["working_statements_adopted"][0]
        milestones["first_working_candidate_adopted"] = {**adopted["payload"], "at": adopted["at"]}
    control = store.control()
    if not alive and control in {"running", "pause_requested", "reworking"}:
        control = "interrupted"
    return {"schema": "mpv-run-timing/1", "controller_sha256": binding["controller"]["sha256"],
            "request_sha256": binding["request_sha256"], "control": control, "executor_alive": alive,
            "recovery_intervals": recovery_intervals(attempts,events,end),
            "last_heartbeat": heartbeat, "heartbeat_stale": stale, "from": attempts_at, "through": end,
            "wall_seconds": max(0, end - attempts_at) if attempts_at is not None else None,
            "suspension_observed_seconds": sum(row["suspended_seconds"] for row in windows) if windows is not None else None,
            "suspend_windows": windows, "ready_wait_seconds": sum(waits) if waits else None,
            "timed_dispatches": len(waits), "configured_tasks": request["workers"],
            "configured_processes": request.get("process_workers"),
            "author_flow": author_flow(request, by_kind, starts, milestones),
            "handoffs": profile(events), "longest_ready_wait_seconds":max(waits,default=None),
            "input_counters": {"prepared":len(by_kind["agent_input_size"]),
                               "prompt_bytes":sum(e["payload"]["prompt_bytes"] for e in by_kind["agent_input_size"]),
                               "request_on_disk":sum(e["payload"]["input_from_disk"] for e in by_kind["agent_input_size"]),
                               "partition_retries":[e["payload"] for e in by_kind["final_partition_retry"]]},
            "graph_rounds": [row["payload"] for row in by_kind["graph_round_summary"]],
            "graph_adjudications": [row["payload"] for row in by_kind["graph_adjudication_assigned"]],
            "graph_assemblies": [row["payload"] for row in by_kind["graph_adjudication_assembled"]],
            "proof_windows": [row["payload"] for row in by_kind["core_proof_window"]],
            "provider_backoff": capacity_stats(events, end, alive=alive and not stale),
            "work_cost": observed_cost(attempts, starts, [e["payload"] for e in by_kind["managed_process_finished"]],
                                       store.rework_instructions(), durations),
            "critical_dependency_chain": dependency_chain(run, attempts, starts, durations),
            "processes": process_usage(events, starts, {row["id"]: row["ended"] for row in attempts}, end), "milestones": milestones,
            "phases": [{"kind": row["kind"], "at": row["at"], **row["payload"]}
                       for row in events if row["kind"] in PHASES]}
