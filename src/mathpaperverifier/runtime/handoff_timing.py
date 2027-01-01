"""Observed process windows. No forecasts or substitution of queue entries for launches."""
from collections import defaultdict
from pathlib import Path


def parallel(windows):
    changes = sorted((at,sign) for a,b in windows if b>a for at,sign in ((a,1),(b,-1)))
    previous = busy = peak = 0
    occupied = overlap = 0.
    for at,sign in changes:
        if busy:
            occupied += at - previous
        if busy >= 2:
            overlap += at - previous
        busy += sign
        peak = max(peak,busy)
        previous = at
    return dict(peak=peak, occupied_seconds=occupied, parallel_seconds=overlap)


def profile(events):
    """Account per primary attempt. Incomplete process pairs never produce durations."""
    roles = defaultdict(lambda:defaultdict(list))
    starts, ended, events_by_attempt = {}, {}, defaultdict(lambda:defaultdict(list))
    for event in events:
        row, kind = event["payload"], event["kind"]
        attempt = row.get("attempt")
        if kind == "managed_process_finished":
            ended[row["id"]] = row.get("ended")
        if kind == "managed_process_started" and row.get("job") == "primary_draft":
            starts[row["id"]] = row
        if attempt and (kind.startswith(("core_proof_", "local_evidence_", "local_statement_"))
                        or kind == "attempt_timing" and row["job"] == "primary_draft"):
            events_by_attempt[attempt][kind].append(event)
    queues = defaultdict(list)
    for pid,row in starts.items():
        attempt = row["attempt"]
        parts = Path(row["name"]).parts
        if parts[-1] == "execution" and row.get("native"):
            role = ("core" if "core-proofs" in parts else
                    "local" if {"local-evidence","early-local-evidence"}.intersection(parts) else "lead")
        elif parts[-1] != "execution":
            role = "tools"
        else:
            continue
        if row.get("queue_seconds") is not None:
            queues[attempt].append(row["queue_seconds"])
        if (stop := ended.get(pid)) is not None and stop >= row["started"]:
            roles[attempt][role].append((row["started"],stop))
    out = []
    for aid in sorted(set(roles) | set(events_by_attempt)):
        runs, by_kind = roles[aid], events_by_attempt[aid]
        lead = runs["lead"]
        last = max((b for _,b in lead),default=None)
        final = max((e["payload"]["ended"] for e in by_kind["attempt_timing"]),default=None)
        def since(t):
            return t-last if last is not None and t is not None and t>=last else None
        def phase(key):
            return min((e["at"] for e in by_kind[key]),default=None)
        def during(name):
            intervals = [(max(a,x),min(b,y)) for a,b in lead for x,y in runs[name]]
            return parallel(intervals)["occupied_seconds"] if lead else None
        def gaps(first,second):
            begin = {e["payload"]["group"]:e["at"] for e in by_kind[first]}
            return {e["payload"]["group"]:e["at"]-begin[e["payload"]["group"]]
                    for e in by_kind[second] if e["payload"]["group"] in begin
                    and e["at"]>=begin[e["payload"]["group"]]}
        out.append(dict(attempt=aid, closed_windows={k:len(runs[k]) for k in ("lead","core","local","tools")},
                        core=parallel(runs["core"]), local=parallel(runs["local"]),
                        core_during_lead= during("core"), local_during_lead=during("local"),
                        tools_during_lead=during("tools"), longest_slot_wait=max(queues[aid],default=None),
                        lead_to_join_seconds=since(phase("local_evidence_joined")),
                        lead_to_receipt_seconds=since(final),
                        core_wait=gaps("core_proof_reserved","core_proof_dispatched"),
                        ready_to_merge=gaps("core_proof_ready","core_proof_integrated"),
                        staged_to_binding=gaps("core_proof_staged","core_proof_rebound")))
    return out
