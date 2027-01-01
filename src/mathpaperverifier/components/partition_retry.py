"""One fresh reader for a mechanically incomplete final partition, preserving every peer."""
from collections import Counter

from ..core.contracts import load_json, require, write_json
from ..runtime.usage import retry_usage


def retry_wave(work, sessions, usage, run, *, displaced=()):
    """Account for both waves, including partial observations on interruption."""
    ledger = work / "usage-observation.json"
    before = load_json(ledger)
    require(before["sessions"] == sessions and before["usage"] == usage and before["completed"],
            "Mismatched first reader receipts.")
    ids = extra = None
    try:
        results, ids, extra = run()
    finally:
        after = load_json(ledger)
        fresh = list(dict.fromkeys(s for s in after["sessions"] if s not in sessions))
        complete = (bool(fresh) and fresh == after["sessions"] == ids
                    and after["usage"] == extra and after["completed"])
        totals = retry_usage(before, after, complete=complete)
        combined = [s for s in sessions if s not in displaced] + fresh + list(displaced)
        write_json(ledger, {**before, **totals, "sessions": combined, "session_id": combined[0],
                            "additional_sessions": combined[1:], "completed": complete})
    require(complete, "A replacement reader requires a new recorded session.")
    return results, ids, combined, totals["usage"]


def coverage_only(result, expected):
    """Restrict the fast path to missing or duplicated affirmative checklist rows."""
    if (not result.retry_self or result.outcome!="needs_revision"
            or not result.data.get("controller_error") or result.rework_category):
        return False
    candidate = result.data.get("candidate")
    if (not isinstance(candidate,dict) or candidate.get("verdict")!="passed"
            or candidate.get("findings")!=[] or any(candidate.get(key)
                 for key in ("matches","proof_assessments","repair_decisions","interface_revision_decisions"))):
        return False
    checks = candidate.get("checks")
    if not isinstance(checks,list) or not all(isinstance(row,dict) and row.get("decision") in ("consistent","valid")
            and isinstance(row.get("item"),str) and isinstance(row.get("aspect"),str)
            and isinstance(row.get("reason"),str) and row["reason"].strip() for row in checks):
        return False
    counts = Counter((row["item"],row["aspect"]) for row in checks)
    return bool(expected) and counts.keys() <= expected and counts != Counter(expected)


def complete(task, context, scopes, dispatch, run, original):
    results, sessions, usage = original
    chosen = {key:(key,sid) for key,sid in zip(scopes,sessions,strict=True)}
    if (len(scopes)<2 or context.cancelled() or context.config.get("adjudication")
            or task.options.get("final_part") not in ("literature","citation_sources","citation_application")):
        return results,sessions,usage,chosen
    retries = {}
    for key,result in zip(scopes,results,strict=True):
        if (result.synthetic or not result.session_id or result.origin or result.continuation
                or result.additional_sessions or result.reused_items):
            return results,sessions,usage,chosen
        if coverage_only(result, scopes[key]):
            retries[key+"-retry"] = key
        elif result.outcome!="complete" or result.retry_self:
            return results,sessions,usage,chosen
    if not retries or len(retries)==len(scopes):
        return results,sessions,usage,chosen

    require(retries.keys().isdisjoint(scopes),"Invalid retry partition.")
    original_by_scope = dict(zip(scopes,results,strict=True))
    write_json(context.work/"checks/final-incomplete.json",
               {k:{"session":original_by_scope[k].session_id,"diagnostic":original_by_scope[k].data}
                for k in retries.values()})
    context.emit("final_partition_retry",dict(retried=list(retries.values()),preserved=len(scopes)-len(retries)))
    def retry(parent,local,name,rows):
        return dispatch(parent,local,retries[name],rows)
    second, ids, combined, total = retry_wave(
        context.work, sessions, usage,
        lambda: run(task, context, {key: scopes[v] for key,v in retries.items()}, retry, "final-retry"),
        displaced=[chosen[key][1] for key in retries.values()])
    for name,result,sid in zip(retries,second,ids,strict=True):
        key = retries[name]
        chosen[key] = (name,sid)
        original_by_scope[key] = result
    return list(original_by_scope.values()),combined,total,chosen
