"""Observe native event counters; cached input is a subset of input tokens."""
import json

from ..core.contracts import load_json


def observed_usage(work):
    """Read optional counters for a draft. Do not substitute a zero-cost run."""
    path = work / "usage-observation.json"
    return load_json(path) if path.is_file() else {}


def native_events(path):
    if path.exists():
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(event, dict):
                    yield event


def codex_observation(path):
    sessions, usage, completed = set(), {}, False
    for event in native_events(path):
        if event.get("type") == "thread.started":
            sessions.add(event.get("thread_id"))
        if event.get("type") == "turn.completed":
            completed = True
            for key, value in event.get("usage", {}).items():
                if type(value) is int and value >= 0:
                    # Native exec emits cumulative thread totals. The
                    # controller differences a resumed author's interval.
                    usage[key] = value
        elif event.get("type") == "turn.failed":
            completed = False
    if "input_tokens" in usage and "cached_input_tokens" in usage:
        usage["uncached_input_tokens"] = usage["input_tokens"] - usage["cached_input_tokens"]
    return {"sessions": sorted(s for s in sessions if isinstance(s, str)), "completed": completed, "usage": usage}


def author_subtotals(usages, *, partial=False):
    """Sum observed counters once, even if a sibling never reported a turn.

    This aggregate is for accounting only. A resumed lead must use the
    single-session primary_usage, never the subtotal from all contributors.
    """
    names = {"input_tokens", "cached_input_tokens", "uncached_input_tokens", "output_tokens"}
    total = {}
    for row in usages:
        partial |= any(type(row.get(k)) is not int or row[k] < 0 for k in names)
        for k, value in row.items():
            if type(value) is int and value >= 0:
                total[k] = total.get(k, 0) + value
    return {"usage": total, "partial_native_usage": partial}


def partition_usage(observations, expected):
    """Preserve partial costs. Never count a duplicated session twice."""
    by_session = {}
    for obs in observations:
        sid = obs.get("session_id")
        if not sid or obs.get("synthetic"):
            continue
        by_session.setdefault(sid, obs.get("usage") or {})
    partial = (len(by_session) != expected or len(observations) != expected or
               any(not row.get("completed") or row.get("partial_native_usage") for row in observations))
    return {"session_usage": by_session, **author_subtotals(by_session.values(), partial=partial)}


def retry_usage(before, after, *, complete):
    """Count new readers even if another reader violated session isolation."""
    old = set(before["sessions"])
    new = set(after["sessions"]) - old
    extra = {sid: row for sid, row in after.get("session_usage", {}).items() if sid in new}
    # Without per-reader receipts a mixed legacy aggregate cannot be split safely.
    fresh = extra.values() if old.intersection(after["sessions"]) else [after["usage"]]
    totals = author_subtotals([before["usage"], *fresh], partial=not complete or
                              before.get("partial_native_usage", False) or after.get("partial_native_usage", False))
    return {"session_usage": {**before.get("session_usage", {}), **extra}, **totals}


def observed_mcp_calls(path, server):
    counts = {}
    for event in native_events(path):
        item = event.get("item")
        if event.get("type") != "item.completed" or not isinstance(item, dict):
            continue
        if item.get("type") == "mcp_tool_call" and item.get("server") == server and isinstance(item.get("tool"), str):
            tool = item["tool"]
            counts[tool] = counts.get(tool, 0) + 1
    return counts
