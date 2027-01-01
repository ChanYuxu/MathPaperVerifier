"""Observe the native client's retry schedule. Never restart a throttled request."""
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median
import json
import re
import time

from .rework_cost import occupied_seconds

# Match a native log record, never a model command, an excerpt or a worker's
# explanation. Durations are the client's declared backoff, not net lost time.
DELAY = re.compile(
    r'^(?P<at>\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z)\s+WARN\s+'
    r'codex_core::responses_retry: retrying response stream\b[^\n]{0,1024}?\b'
    r'delay=(?P<seconds>\d+(?:\.\d+)?)(?P<unit>ms|s)\s+'
    r'error_kind="(?P<kind>request_timeout|server_overloaded|rate_limit|rate_limit_exceeded|too_many_requests|retry_limit)"'
    r'(?: http_status_code=(?P<status>\d+))?')


def retry_record(line):
    m = DELAY.search(line)
    if m is None:
        return None
    if m["kind"] == "retry_limit" and m["status"] != "429":
        return None
    try:
        at = datetime.fromisoformat(m["at"]).timestamp()
        seconds = float(m["seconds"]) / (1000 if m["unit"] == "ms" else 1)
    except (OverflowError, OSError, ValueError):
        return None
    if not 0 < seconds <= 86400:
        return None
    return {"at": at, "seconds": seconds, "reason": "rate_limit" if m["status"] == "429" else m["kind"]}


class DraftBackoff:
    """Bounded credit against a *controller* cap, never the user's deadline.

    Only elapsed, nonoverlapping intervals reported by this exact native
    process count. The official wall clock always includes the entire wait.
    """
    def __init__(self, started, hard, soft):
        self.started = started
        self.limit = max(0., min(hard - soft, soft))
        self.waits = set()

    def observe(self, row):
        begin = row["at"] - self.started
        if begin >= 0:
            self.waits.add((begin, begin + row["seconds"]))

    def credit(self, elapsed):
        return min(self.limit, occupied_seconds((a, min(b, elapsed)) for a,b in self.waits if a < elapsed))


class _LogTail:
    """Advance independently through a native stream, at most one block per poll."""
    def __init__(self, path: Path, publish):
        self.path, self.publish = path, publish
        self.offset, self.next_poll = 0, 0.
        self.partial = b""

    def _next(self, final, interval):
        now = time.monotonic()
        if not final and now < self.next_poll:
            return
        self.next_poll = now + interval
        try:
            with self.path.open("rb") as log:
                log.seek(self.offset)
                part = log.read(65536)
                self.offset = log.tell()
        except OSError:
            return
        return part


class RetryObserver(_LogTail):
    """Read only newly appended native stderr, in bounded chunks."""
    def poll(self, *, final=False):
        part = self._next(final, 1.)
        if part is None:
            return
        lines = (self.partial + part).split(b"\n")
        self.partial = b"" if final else lines.pop()[-2048:]
        for line in lines:
            if b"responses_retry:" in line and (record := retry_record(line.decode("utf-8", "replace"))):
                self.publish(record)


class FirstAction(_LogTail):
    """Observe one public CLI action, without retaining any message or arguments."""
    kinds = frozenset(("agent_message", "command_execution", "mcp_tool_call", "file_change",
                       "web_search", "collab_tool_call", "dynamic_tool_call"))

    def __init__(self, path, publish, fallback=None):
        super().__init__(path, publish)
        self.fallback = fallback
        self.observed = False
        self.skipping = False

    def poll(self, *, final=False):
        if self.observed and not self.fallback:
            return
        chunk = self._next(final, .5)
        if chunk is None:
            return
        lines = (self.partial + chunk).split(b"\n")
        self.partial = b"" if final and len(chunk) < 65536 else lines.pop()
        if self.skipping and lines:
            lines.pop(0)
            self.skipping = False
        if len(self.partial) > 131072:
            self.partial, self.skipping = b"", True
        for line in lines:
            if self.observed and b'Falling back from WebSockets to HTTPS transport.' not in line:
                continue
            try:
                item = json.loads(line)
                if not isinstance(item, dict) or item.get("type") not in ("item.started", "item.completed"):
                    continue
                body = item.get("item")
                kind = body.get("type") if isinstance(body, dict) else None
            except (ValueError, UnicodeError, RecursionError):
                continue
            if self.fallback and kind == "error" and item["type"] == "item.completed":
                message = body.get("message")
                if isinstance(message, str) and message.startswith("Falling back from WebSockets to HTTPS transport."):
                    self.fallback()
            if not self.observed and isinstance(kind, str) and kind in self.kinds:
                self.observed = True
                self.publish(kind)
                if not self.fallback:
                    return


def connection_stats(events, end):
    """Count real native initialization observations, without attributing thinking to the network."""
    launched = {e["payload"]["id"]: e["payload"] for e in events if
                e["kind"] == "managed_process_started" and e["payload"].get("track_connection")}
    first = {e["payload"]["id"]:e["payload"]["elapsed_seconds"] for e in events if
             e["kind"] == "native_first_action" and e["payload"]["id"] in launched}
    retries = []
    fallback = 0
    affected = set()
    for e in events:
        if e["kind"] not in {"native_transport_fallback","native_request_timeout"}:
            continue
        p = e["payload"]
        i = p["id"]
        if i not in launched:
            continue
        affected.add(i)
        if e["kind"] == "native_request_timeout":
            retries.append(p["seconds"])
        else:
            fallback += 1
    # Include only completed intervals with a first action. Union them across
    # concurrent workers. This is a latency observation, not a savings estimate.
    windows = [(p["started"], min(end, p["started"] + first[i])) for i,p in launched.items()
               if i in first and p["started"] <= end and first[i] >= 0]
    roles = defaultdict(list)
    for i, seconds in first.items():
        key = launched[i].get("job", "unknown")
        if key.startswith(("node/", "early-statement/")):
            key = key.rsplit("/", 1)[-1].split(":")[0]
        roles[key].append(seconds)
    return {"tracked":len(launched), "timeout_retries":len(retries), "https_fallbacks":fallback,
            "affected_processes":len(affected), "actions_observed":len(first),
            "first_action_by_job": {k: {"observed":len(v), "median_seconds":median(v),
                                        "over_90s":sum(t > 90 for t in v)} for k,v in sorted(roles.items())},
            "startup_union_seconds":occupied_seconds(windows) if windows else None,
            "longest_startup_seconds":max(first.values(),default=None),
            "retry_delay_worker_seconds":sum(retries)}


def capacity_stats(events, end, *, alive=False):
    """Clip to observed process boundaries, then union overlaps across roles."""
    finished = {e["payload"]["id"]: e["payload"]["ended"] for e in events if e["kind"] == "managed_process_finished"}
    started = {e["payload"]["id"]: e["payload"]["started"] for e in events if e["kind"] == "managed_process_started"}
    intervals, processes, current = defaultdict(list), defaultdict(list), set()
    rows = []
    for event in events:
        if event["kind"] != "native_backoff":
            continue
        p = event["payload"]
        if p["id"] not in started:
            continue
        a = max(started[p["id"]], p["at"])
        b = min(end, finished.get(p["id"], end), p["at"] + p["seconds"])
        if b <= a:
            continue
        rows.append((a, b))
        processes[p["id"]].append((a, b))
        intervals[p["job"]].append((a, b))
        if alive and p["id"] not in finished and p["at"] + p["seconds"] > end:
            current.add(p["id"])
    # A controller may be compiling while every active native session waits.
    # Quantify that overlap separately, without attributing end-to-end delay.
    native = {e["payload"]["id"] for e in events if e["kind"] == "managed_process_started"
              and e["payload"].get("native")} | processes.keys()
    launched, outside = [], []
    for iid in native:
        first, last = started[iid], min(end, finished.get(iid, end))
        if first >= last:
            continue
        launched.append((first, last))
        cursor = first
        for a, b in sorted(processes.get(iid, [])):
            if a > cursor:
                outside.append((cursor, a))
            cursor = max(cursor, b)
        if cursor < last:
            outside.append((cursor, last))
    all_waiting = max(0., occupied_seconds(launched) - occupied_seconds(outside))
    actions = {e["payload"]["id"]: e["payload"] for e in events if e["kind"] == "native_first_action"}
    lead = [e["payload"] for e in events if e["kind"] == "managed_process_started"
            and e["payload"].get("track_action") and e["payload"].get("job") == "primary_draft"
            and Path(e["payload"]["name"]).parts == ("execution",)]
    startup = None
    if lead:
        proc = lead[-1]
        iid = proc["id"]
        action = actions.get(iid)
        startup = {"observed": bool(action), "running": bool(alive and iid not in finished),
                   "seconds": action["elapsed_seconds"] if action else max(0., finished.get(iid, end) - proc["started"])}
    return {"connections": connection_stats(events, end), "notices": len(rows), "workers_waiting": len(current), "primary_startup": startup,
            "all_active_native_waiting_seconds": all_waiting,
            "scheduled_union_seconds": occupied_seconds(rows),
            "scheduled_worker_seconds": sum(occupied_seconds(windows) for windows in processes.values()),
            "jobs": {job: occupied_seconds(windows) for job, windows in sorted(intervals.items())}}
