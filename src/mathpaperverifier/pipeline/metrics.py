"""Two views of the same attempt ledger, never additive across dimensions."""
from .controller import phase, MILESTONES
from ..runtime.timing import suspended
from collections import Counter

COUNTERS = ("input_tokens","cached_input_tokens","uncached_input_tokens","output_tokens")


def seconds(intervals, windows):
    union=[]
    for a,b in sorted(intervals):
        if b<=a:
            continue
        if union and a<=union[-1][1]:
            union[-1][1]=max(b,union[-1][1])
        else:
            union.append([a,b])
    elapsed=sum(b-a for a,b in union)
    for w in windows or ():
        duration=w["through"]-w["from"]
        if duration>0:
            overlap=sum(max(0,min(b,w["through"])-max(a,w["from"])) for a,b in union)
            elapsed-=overlap*min(1,w["suspended_seconds"]/duration)
    return max(0,elapsed)


def overview(jobs,attempts,stamp,heartbeats,mode,partial=()):
    windows=suspended(heartbeats)
    phases={k:{"jobs":0,"done":0,"running":[],"unsettled":0,"attempts":0,
               "intervals":[],"repeated_attempts":0,"repeated":dict.fromkeys(COUNTERS),**dict.fromkeys(COUNTERS)}
            for k in ("initialization",*MILESTONES)}
    def owner(job,stage):
        return "verification" if mode=="external" and job=="candidate_snapshot" else phase(job,stage)
    states={k:Counter() for k in phases}
    for row in jobs:
        k=owner(row["id"],row["spec"]["stage"])
        bucket=phases[k]
        bucket["jobs"]+=1
        bucket["done"]+=row["state"]=="done"
        states[k][row["state"]]+=1
        if row["state"]=="running":
            bucket["running"].append(row["id"])
    seen=set()
    all_intervals=[]
    for row in attempts:
        k=owner(row.get("job",""),row["stage"])
        bucket=phases[k]
        bucket["attempts"]+=1
        interval=(row["started"],row["ended"] if row["ended"] is not None else stamp)
        bucket["intervals"].append(interval)
        all_intervals.append(interval)
        repeat=row.get("job") in seen
        seen.add(row.get("job"))
        bucket["repeated_attempts"]+=repeat
        if row.get("synthetic"):
            continue
        usage=row.get("usage") or {}
        if (row["id"] in partial or row.get("state") in ("failed", "interrupted")
                or (row.get("session_id") and not all(type(usage.get(key))==int for key in COUNTERS))
                or row["ended"] is None):
            bucket["unsettled"]+=1
        for key in COUNTERS:
            if type(usage.get(key))==int:
                bucket[key]=(bucket[key] or 0)+usage[key]
                if repeat:
                    bucket["repeated"][key]=(bucket["repeated"][key] or 0)+usage[key]
    for key,bucket in phases.items():
        spans=bucket.pop("intervals")
        bucket["seconds"]=seconds(spans,windows)
        bucket["worker_seconds"]=sum(max(0,b-a) for a,b in spans)
        s=states[key]
        bucket["state"]=next((k for k in ("failed","blocked","needs_revision","running") if s[k]),
                              "skipped" if not bucket["jobs"] else "done" if bucket["jobs"]==bucket["done"] else "pending")
    return {"mode":mode,"phases":phases,"active_seconds":seconds(all_intervals,windows),
            "suspension_observed":windows is not None,
            "overlap_seconds":max(0,sum(x["seconds"] for x in phases.values())-seconds(all_intervals,windows))}
