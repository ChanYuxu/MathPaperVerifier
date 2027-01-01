"""Measured rework attribution. No counterfactual wall savings or token estimates."""
from collections import Counter, defaultdict
from pathlib import Path


def rework_cases(events):
    """Separate scheduler invalidation from mathematical work and actual dispatch."""
    cases=[]
    for e in events:
        if e.get("kind","rework")!="rework":
            continue
        p=e["payload"]
        review=p.get("review") or {}
        opened=p.get("reopened") or {}
        cases.append({"sequence":e["seq"],"target":p["target"],"at":e["at"],
                      "affected_tasks":len(p.get("affected",[])),
                      "prior_states":dict(Counter(i["state"] for i in opened.values())),
                      "mathematical_items":review.get("mathematical_rework_nodes"),
                      "items_by_category":review.get("mathematical_rework_nodes_by_category")})
    return cases


def occupied_seconds(intervals):
    end = total = 0.0
    for a, b in sorted(intervals):
        total += max(0.0, b - max(a, end))
        end = max(end, b)
    return total


def observed_cost(attempts, dispatches, processes, instructions, durations):
    """Charge a repeat only if a prior attempt actually existed.

    A single revision can invalidate several targets sharing descendants. Each
    new attempt is charged at most once, with every triggering event retained.
    Missing costs are unknown, including interrupted worker counters.
    """
    by_job, finished = defaultdict(list), defaultdict(list)
    for row in attempts:
        by_job[row["job"]].append(row)
    for proc in processes:
        if Path(proc["name"]).name == "execution":
            finished[proc["attempt"]].append(proc)
    issues, causes = [], defaultdict(list)
    for row in instructions:
        event = row["payload"]
        review = event.get("review") or {}
        origin = review.get("task")
        seq = row["seq"]
        target = event["target"]
        affected = event.get("affected", [target])
        old = event.get("reopened")
        impacted = {}
        for key in affected:
            earlier = [a for a in by_job[key] if a["started"] <= row["at"]]
            if old is not None:
                earlier = [a for a in earlier if a["id"] == old.get(key, {}).get("attempt")]
            if not earlier:
                continue
            prior = earlier[-1]
            impacted[key] = prior["id"]
            later = next((a for a in by_job[key] if a["started"] > row["at"]
                          and a["generation"] > prior["generation"]), None)
            if later:
                causes[later["id"]].append(seq)
        issues.append({"event": seq, "at": row["at"], "target": target, "origin": origin,
                       "issue_sha256": event.get("issue_sha256"), "affected_jobs": len(affected),
                       "nodes": review.get("mathematical_rework_nodes", []),
                       "previous_attempts": impacted, "prior_binding": "recorded" if old is not None else "from_timestamps"})
    def metrics(rows):
        procs = [p for row in rows for p in finished[row["id"]]]
        usage = [(r["result"] or {}).get("usage") or {} for r in rows]
        counted = [durations[r["id"]] for r in rows if r["id"] in durations]
        data = {"attempt_count": len(rows), "timed_attempts": len(counted),
                "attempt_seconds": sum(counted) if counted else None,
                "finished_agent_calls": len(procs),
                "agent_process_seconds": sum(p["monotonic_seconds"] for p in procs),
                "agent_occupied_seconds": occupied_seconds((p["started"], p["ended"]) for p in procs),
                "agent_queue_seconds": sum(p["queue_seconds"] for p in procs),
                "dispatch_wait_seconds": sum(dispatches.get(r["id"], {}).get("ready_seconds") or 0 for r in rows)}
        for key in ("uncached_input_tokens", "cached_input_tokens", "output_tokens"):
            values = [v[key] for v in usage if isinstance(v.get(key), int)]
            data[key] = sum(values) if values else None
            data[key + "_coverage"] = len(values)
        return data
    costs, repeated, roles = [], [], defaultdict(list)
    for row in attempts:
        aid = row["id"]
        role = dispatches.get(aid, {}).get("role") or row["job"].split("/")[-1].split(":")[0]
        roles[role].append(row)
        if aid in causes:
            repeated.append(row)
            costs.append({"job": row["job"], "role": role, "attempt": aid, "events": causes[aid], **metrics([row])})
    # Use recorded invalidations, not a round number or job name, as the cause.
    # Show only measured counters. Missing responses must never look free.
    by_return = defaultdict(list)
    for row, cost in zip(repeated, costs, strict=True):
        role = cost["role"]
        if row["job"].startswith("final_review/"):
            role = row["job"]
        by_return[role].append(row)
    return {"events": issues, "repeated": costs, "repeat_totals": metrics(repeated), "all": metrics(attempts),
            "repeat_by_role": {role:metrics(rows) for role,rows in sorted(by_return.items())},
            "by_role": {role: metrics(rows) for role, rows in sorted(roles.items())},
            "basis": "Observed repeated dispatch after invalidation, not avoidable time. Occupied time is the union of finished execution intervals."}
