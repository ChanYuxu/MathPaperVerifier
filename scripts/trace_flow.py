"""Read-only per-node dispatch trace. No worker, build or status transition."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import argparse
import json

from mathpaperverifier.core.contracts import require, write_json
from mathpaperverifier.core.store import Store
from mathpaperverifier.runtime.timing import KINDS, legacy_parents


def trace(run):
    store = Store(run)
    rows = store.jobs(with_results=False, include_inactive=True, manifest_summary=True)
    attempts = store.attempts(with_results=False)
    by_id = {r["id"]: r for r in attempts}
    jobs = {r["id"]: r for r in rows}
    tasks = {r["id"]: r["spec"] for r in rows}
    by_kind = defaultdict(list)
    for event in store.events(kinds=KINDS):
        by_kind[event["kind"]].append(event)
    starts = {e["payload"]["attempt"]: e["payload"] for e in by_kind["task_started"]}
    costs = defaultdict(float)
    for e in by_kind["managed_process_finished"]:
        process = e["payload"]
        if Path(process["name"]).name == "execution":
            costs[process["attempt"]] += process["monotonic_seconds"]
    instructions = store.rework_instructions()
    t0 = min((r["started"] for r in attempts), default=0)

    def relative(t):
        return None if t is None else round(t - t0, 4)

    prereqs = {}
    for row in attempts:
        aid = row["id"]
        direct = starts.get(aid, {}).get("input_attempts")
        if direct is None:
            direct = legacy_parents(run, row)
        prereqs[aid] = direct
    # A later attempt may carry partial evidence or lessons from an old one.
    # Count only actual input-attempt edges, never infer mathematical reuse.
    delivery = jobs.get("delivery", {})
    linked = set()
    closed = delivery.get("state") == "done" and delivery.get("attempt") in by_id
    pending = [delivery["attempt"]] if closed else []
    missing = []
    while pending:
        key = pending.pop()
        if key in linked:
            continue
        linked.add(key)
        if prereqs.get(key) is None:
            missing.append(key)
        else:
            pending.extend(prereqs[key])
    node_rows = defaultdict(list)
    totals = defaultdict(lambda: {
        "calls_seconds": 0., "linked_seconds": 0., "invalidated_seconds": 0., "attempts": 0})
    ledger = {}
    for row in attempts:
        aid, job = row["id"], row["job"]
        spec = tasks.get(job, {})
        obs = starts.get(aid, {})
        result = row["result"] or {}
        role = obs.get("role") or spec.get("role") or spec.get("component") or job
        item = totals[role]
        item["attempts"] += 1
        item["calls_seconds"] += costs[aid]
        if aid in linked:
            item["linked_seconds"] += costs[aid]
        next_row = jobs.get(job, {})
        current = bool(next_row.get("active", True)) and next_row.get("attempt") == aid
        invalidations = []
        for event in instructions:
            p = event["payload"]
            if event["at"] < row["started"] or job not in p.get("affected", []):
                continue
            explicit = p.get("reopened")
            if explicit is not None and (explicit.get(job) or {}).get("attempt") != aid:
                continue
            if explicit is None and any(other["job"] == job and row["started"] < other["started"] <= event["at"] for other in attempts):
                continue
            invalidations.append({"event": event["seq"], "t": relative(event["at"]), "target": p["target"],
                                  "origin": (p.get("review") or {}).get("task"), "issue_sha256": p.get("issue_sha256"),
                                  "reason": p["reason"], "inferred": explicit is None})
            if explicit is None:
                break
        if invalidations:
            item["invalidated_seconds"] += costs[aid]
        ready = obs.get("ready_seconds")
        parents = [by_id[x] for x in prereqs[aid] or [] if x in by_id and by_id[x]["ended"] is not None]
        last = max(parents, key=lambda p: p["ended"], default=None)
        opts = spec.get("options", {})
        phase = (job.split("/", 2)[-1].split(":", 1)[0] if job.startswith("node/") else
                 "early:" + job.rsplit("/", 1)[-1] if job.startswith("early-statement/") else job)
        reported = result.get("usage") or {}
        targets = opts.get("target_nodes") or ([opts["node"]] if opts.get("node") else [])
        ledger[aid] = {"job": job, "role": role, "phase": phase, "part": opts.get("statement_review_part"),
            "generation": row["generation"], "state": row["state"], "current": current,
            "synthetic": result.get("synthetic"), "scheduler_ready_t": relative(row["started"]-ready) if ready is not None else None,
            "ready_wait_seconds": ready, "started_t": relative(row["started"]), "ended_t": relative(row["ended"]),
            "latest_direct_input": ({"job": last["job"], "attempt": last["id"], "ended_t": relative(last["ended"])} if last else None),
            "agent_seconds": costs[aid], "in_delivery_input_chain": (aid in linked if closed else None),
            "invalidations": invalidations, "targets": targets, "retained_items": len(result.get("reused_items", [])),
            "tokens": {key: reported.get(key) for key in ("cached_input_tokens", "uncached_input_tokens", "output_tokens")}}
        for nid in targets:
            node_rows[nid].append(aid)
    active = {key for key, job in jobs.items() if job.get("active", True) and job["state"] == "done"}
    unresolved = {key: [name for name in spec.get("dependencies", []) if name not in active]
                  for key, spec in tasks.items() if jobs[key].get("active", True) and key not in active}
    for row in totals.values():
        row["delivery_link_fraction"] = (row["linked_seconds"] / row["calls_seconds"]
                                         if closed and not missing and row["calls_seconds"] else None)
        if not closed:
            row["linked_seconds"] = None
    return {"schema": "mpv-flow-observations/1", "run": run.name, "origin": t0, "control": store.control(),
            "basis": "Times from first dispatch. Ready is reconstructed from observed queue wait. A completed check is a receipt, not a mathematical verdict. Direct delivery lineage omits semantic reuse and indirect learning. Invalidated cost is not recoverable wall time.",
            "delivery": delivery.get("attempt") if closed else None, "missing_edges": missing,
            "roles": dict(totals), "nodes": dict(node_rows), "attempts": ledger, "pending_dependencies": unresolved}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        require(not args.output.exists() and not args.output.resolve().is_relative_to(args.run.resolve()),
                "Write into a new file outside the selected run.")
        write_json(args.output, trace(args.run))
    else:
        print(json.dumps(trace(args.run), ensure_ascii=False, indent=2))
