"""Measure explicit Verifier phase intervals and observed native token counters."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re

from telemetry import atomic_json, live_lock

EVENTS = "work/verifier-phase-events.jsonl"
USAGE = "live/verifier-phase-usage.json"
ACTIVITY = "live/verifier-agent-activity.json"
ATTACHMENT = "phase-metrics.json"
SCHEMA = "pmr-verifier-phase-metrics/1"
USAGE_SCHEMA = "pmr-verifier-native-counter-observations/1"
NATIVE_METER = "codex-rollout/event_msg/token_count/info.total_token_usage"
STEPS = {
    1: "Freeze intake",
    2: "Inventory and graph",
    3: "Definitions and statements",
    4: "Proof formalization",
    5: "Checks and review",
    6: "Acceptance",
    7: "Delivery",
}
BASE_COUNTS = ("input_tokens", "output_tokens", "total_tokens")
COUNTS = (*BASE_COUNTS, "cached_input_tokens", "cache_write_input_tokens", "reasoning_output_tokens")
SESSION_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def instant(value):
    if not isinstance(value, str):
        raise ValueError("A phase or counter timestamp must be an ISO date/time with a timezone.")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("Invalid phase or counter timestamp.") from error
    if stamp.tzinfo is None:
        raise ValueError("A phase or counter timestamp must include a timezone.")
    return stamp.astimezone(timezone.utc)


def ledger_path(run, relative):
    path = Path(run)
    for part in Path(relative).parts:
        path = path / part
        if path.is_symlink():
            raise ValueError("Phase metrics must not follow symlinks.")
    if path.exists() and not path.is_file():
        raise ValueError("Phase metrics require a regular ledger file.")
    return path


def read_markers(run):
    path = ledger_path(run, EVENTS)
    if not path.is_file():
        return []
    content = path.read_text(encoding="utf-8")
    if content and not content.endswith("\n"):
        raise ValueError("The phase marker ledger has an incomplete final line.")
    return [json.loads(line) for line in content.splitlines() if line.strip()]


def phase_windows(markers, captured):
    """Use one coordinator timeline. Reentries contribute disjoint intervals."""
    windows = {step: [] for step in STEPS}
    previous = active = None
    for marker in markers:
        if not isinstance(marker, dict) or set(marker) != {"step", "event", "at"}:
            raise ValueError("Each phase marker requires step, event and at.")
        step, event, stamp = marker["step"], marker["event"], instant(marker["at"])
        if type(step) is not int or step not in STEPS or event not in ("start", "end"):
            raise ValueError("Use a Verifier step from 1 to 7 and a start or end marker.")
        if stamp > captured or (previous is not None and stamp < previous):
            raise ValueError("Phase markers must be chronological and cannot be in the future.")
        if event == "start":
            if active is not None:
                raise ValueError(f"End the open Step {active[0]} interval before starting another.")
            active = (step, stamp)
        else:
            if active is None or step != active[0]:
                raise ValueError(f"Step {step} has no matching open interval.")
            windows[step].append((active[1], stamp))
            active = None
        previous = stamp
    if active is not None:
        windows[active[0]].append((active[1], None))
    return windows


def mark_phase(run, step, event, at=None):
    captured = datetime.now(timezone.utc)
    stamp = instant(at) if at is not None else captured
    marker = {"step": step, "event": event, "at": stamp.isoformat()}
    with live_lock(run):
        path = ledger_path(run, EVENTS)
        markers = read_markers(run)
        if markers and at is not None:
            phase_windows(markers, captured)
            last = markers[-1]
            if last["step"] == step and last["event"] == event and instant(last["at"]) == stamp:
                return marker
        phase_windows([*markers, marker], captured)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(marker) + "\n")
    return marker


def read_activity(run, run_id):
    path = ledger_path(run, ACTIVITY)
    if not path.is_file():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if value.get("run_id") != run_id or not isinstance(value.get("agents"), dict):
        raise ValueError("The agent activity ledger belongs to a different run.")
    return value["agents"]


def mark_agent(run, run_id, session, step, event, at=None):
    captured = datetime.now(timezone.utc)
    stamp = instant(at) if at is not None else captured
    if not SESSION_ID.fullmatch(session):
        raise ValueError("Use the actual Codex session UUID for an agent activity interval.")
    marker = {"step": step, "event": event, "at": stamp.isoformat()}
    with live_lock(run):
        agents = read_activity(run, run_id)
        markers = agents.get(session, [])
        phase_windows(markers, captured)
        if not markers or markers[-1] != marker:
            phase_windows([*markers, marker], captured)
            agents[session] = [*markers, marker]
            atomic_json(ledger_path(run, ACTIVITY), {"run_id": run_id, "agents": agents})
    return {"session": session, **marker}


def agent_durations(step, agents, windows, captured):
    rows = []
    for identifier, scope in sorted(agents.items()):
        observed, open_since = [], None
        for start, end in scope[step]:
            for left, right in windows:
                beginning, finish = max(start, left), min(end or captured, right or captured)
                if beginning >= finish:
                    continue
                if end is None and right is None:
                    open_since = beginning.isoformat()
                else:
                    observed.append((finish - beginning).total_seconds())
        if observed or open_since:
            rows.append({"session_id": identifier, "elapsed_seconds": round(sum(observed), 6),
                         "open_since": open_since})
    return rows


def read_agent_windows(run, run_id, captured):
    activity = read_activity(run, run_id)
    if not all(SESSION_ID.fullmatch(session) for session in activity):
        raise ValueError("Invalid recorded agent ID.")
    return {session: phase_windows(markers, captured) for session, markers in activity.items()}


def meter_windows(session, step, start, end, agents):
    """Clip native counter publications to explicit activity when a session is tracked."""
    if session not in agents:
        return [(start, end)]
    overlaps = ((max(start, left), min(end, right or end)) for left, right in agents[session][step])
    return [(left, right) for left, right in overlaps if left < right]


def native_counts(value):
    if not isinstance(value, dict) or any(key not in value for key in BASE_COUNTS):
        raise ValueError("The native counter event does not provide input, output and total tokens.")
    selected = {key: value[key] for key in COUNTS if key in value}
    if any(type(count) is not int or count < 0 for count in selected.values()):
        raise ValueError("Native token counters must be nonnegative integers.")
    return selected


def native_rollout(path):
    """Read a selected rollout. Retain only times, an exact session ID and counters."""
    path = Path(path).expanduser()
    if not path.is_file() or path.suffix != ".jsonl":
        raise ValueError("Supply a native Codex rollout JSONL file.")
    session = started = initial_delta = None
    ancestors = set()
    samples = []
    with path.open("rb") as stream:
        for line in stream:
            # The append-only native log can have a final event in flight.
            if not line.endswith(b"\n"):
                break
            if b'"token_count"' not in line and b'"session_meta"' not in line:
                continue
            entry = json.loads(line)
            if not isinstance(entry, dict):
                continue
            payload = entry.get("payload")
            if not isinstance(payload, dict):
                continue
            if entry.get("type") == "session_meta":
                identifier = payload.get("id")
                if not isinstance(identifier, str) or not SESSION_ID.fullmatch(identifier):
                    raise ValueError("A native rollout must identify its session.")
                if session is not None and identifier in ancestors and not samples:
                    parent = payload.get("forked_from_id")
                    if isinstance(parent, str) and SESSION_ID.fullmatch(parent):
                        ancestors.add(parent)
                    continue
                if not path.name.endswith(f"-{identifier}.jsonl"):
                    raise ValueError("The native rollout name and its session ID differ.")
                if session is None:
                    session, started = identifier, instant(entry.get("timestamp")).isoformat()
                    parent = payload.get("forked_from_id")
                    if isinstance(parent, str) and SESSION_ID.fullmatch(parent):
                        ancestors.add(parent)
            elif (entry.get("type") == "event_msg" and payload.get("type") == "token_count"
                  and payload.get("info") is not None):
                info = payload["info"]
                if not isinstance(info, dict):
                    raise ValueError("The native usage event has unsupported counter data.")
                if session is None:
                    raise ValueError("Native counter events must follow identifiable session metadata.")
                counts = native_counts(info.get("total_token_usage"))
                if not samples:
                    try:
                        initial_delta = native_counts(info.get("last_token_usage"))
                    except ValueError:
                        pass
                samples.append({"at": instant(entry.get("timestamp")).isoformat(), "counts": counts})
    if session is None:
        raise ValueError("The selected rollout has no identifiable native session metadata.")
    return session, {"source": NATIVE_METER, "started_at": started,
                     "initial_delta": initial_delta, "samples": samples}


def validate_session(session, record):
    if not SESSION_ID.fullmatch(session) or record["source"] != NATIVE_METER:
        raise ValueError("Unknown native counter provenance.")
    steps = record["steps"]
    if not isinstance(steps, list) or not steps or any(type(step) is not int or step not in STEPS for step in steps):
        raise ValueError("A native counter source must name valid measured steps.")
    started = previous = instant(record["started_at"])
    samples = []
    for row in record["samples"]:
        stamp, counts = instant(row["at"]), native_counts(row["counts"])
        if stamp < previous:
            raise ValueError("Native counter observations must be chronological.")
        samples.append((stamp, counts))
        previous = stamp
    initial = None if record["initial_delta"] is None else native_counts(record["initial_delta"])
    return started, samples, initial


def load_usage(run, run_id):
    path = ledger_path(run, USAGE)
    if not path.is_file():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if value["schema_version"] != USAGE_SCHEMA or value["run_id"] != run_id or not isinstance(value["sessions"], dict):
        raise ValueError("The native counter ledger belongs to a different schema or run.")
    return value["sessions"]


def import_usage(run, run_id, paths, steps):
    imported = [native_rollout(path) for path in paths]
    with live_lock(run):
        sessions = load_usage(run, run_id)
        for session, record in imported:
            previous = sessions.get(session)
            scope = steps if steps is not None else previous["steps"] if previous else STEPS
            record["steps"] = sorted(set(scope))
            validate_session(session, record)
            if previous:
                original = previous["samples"]
                if (previous["started_at"] != record["started_at"]
                        or (original and previous["initial_delta"] != record["initial_delta"])
                        or original != record["samples"][:len(original)]):
                    raise ValueError("The selected native session no longer extends its imported observations.")
            sessions[session] = record
        atomic_json(ledger_path(run, USAGE), {"schema_version": USAGE_SCHEMA, "run_id": run_id,
                                              "sessions": sessions})


def usage_window(session, started, samples, initial, start, end):
    """Attribute disjoint publication windows (start, end] from the same counter."""
    if started > end:
        return None
    identity = {"session_id": session, "source": NATIVE_METER}
    baseline = None
    eligible = []
    for stamp, counts in samples:
        if stamp <= start:
            baseline = stamp, counts
        elif stamp <= end:
            eligible.append((stamp, counts))
        else:
            break
    if not eligible:
        return {**identity, "status": "unavailable", "reason": "no_observation_in_window"}
    baseline_kind = "counter_observation"
    origin = {}
    if baseline is None:
        # The first request's actual usage must agree with the initial cumulative reading.
        if not (start <= started and samples[0][1] == initial):
            return {**identity, "status": "unavailable", "reason": "missing_baseline"}
        baseline = started, dict.fromkeys(initial, 0)
        baseline_kind = "initial_delta"
        origin = {"initial_observation": {"at": samples[0][0].isoformat(), "counts": samples[0][1],
                                          "reported_initial_delta": initial}}
    series = [baseline, *eligible]
    first, last = baseline[1], eligible[-1][1]
    counts = {}
    for key in COUNTS:
        values = [row.get(key) for _, row in series]
        if None not in values and all(right >= left for left, right in zip(values, values[1:])):
            counts[key] = values[-1] - values[0]
    if any(key not in counts for key in BASE_COUNTS):
        return {**identity, "status": "unavailable", "reason": "counter_decreased"}
    return {**identity, "status": "observed", "counts": counts, "observations": len(eligible),
            "baseline": {"kind": baseline_kind, "at": baseline[0].isoformat(), "counts": first},
            "last_observation": {"at": eligible[-1][0].isoformat(), "counts": last}, **origin}


def aggregate_usage(items):
    observed = [row["counts"] for row in items if row["status"] != "unavailable"]
    if not observed:
        return {"status": "unavailable", "counts": None}
    return {"status": "observed" if all(row["status"] == "observed" for row in items) else "partial",
            "counts": {key: sum(counts[key] for counts in observed) for key in COUNTS
                       if all(key in counts for counts in observed)}}


def with_uncached(usage):
    counts = usage.get("counts")
    if counts is None or "cached_input_tokens" not in counts:
        return usage
    uncached = counts["input_tokens"] - counts["cached_input_tokens"]
    return {**usage, "counts": {**counts, "uncached_input_tokens": uncached}} if uncached >= 0 else usage


def breakdown(run, state, step, cuts, rollouts=()):
    """Split one recorded phase by counter publication times, without estimating tokens."""
    captured = datetime.now(timezone.utc)
    windows = phase_windows(read_markers(run), captured)[step]
    agents = read_agent_windows(run, state["id"], captured)
    if not windows or any(end is None for _, end in windows):
        raise ValueError("A breakdown requires recorded, closed intervals for that step.")
    boundaries = sorted(instant(cut) for cut in cuts)
    if len(set(boundaries)) != len(boundaries) or not all(
            any(start < cut < end for start, end in windows) for cut in boundaries):
        raise ValueError("Each cut must be a distinct time strictly inside a recorded step interval.")
    sessions = {sid: validate_session(sid, row) for sid, row in sorted(load_usage(run, state["id"]).items())
                if step in row["steps"]}
    supplemental = []
    for path in rollouts:
        sid, row = native_rollout(path)
        if sid in sessions:
            raise ValueError("The supplemental session is already included in this step's breakdown.")
        sessions[sid] = validate_session(sid, row | {"steps": [step]})
        supplemental.append(sid)
    intervals = []
    for start, end in windows:
        edges = [start, *(cut for cut in boundaries if start < cut < end), end]
        segments = [{"started_at": left.isoformat(), "ended_at": right.isoformat(),
                     "elapsed_seconds": (right - left).total_seconds(), "sessions": []}
                    for left, right in zip(edges, edges[1:])]
        readings = []
        for sid, (began, samples, initial) in sessions.items():
            for left, right in meter_windows(sid, step, start, end, agents):
                reading = usage_window(sid, began, samples, initial, left, right)
                if reading is None:
                    continue
                readings.append(with_uncached({**reading, "session_started_at": began.isoformat(),
                                               "attribution_start": left.isoformat(),
                                               "attribution_end": right.isoformat()}))
                active_segments = [(segment, min(segment_right, right))
                                   for segment, segment_left, segment_right in zip(segments, edges, edges[1:])
                                   if segment_left < right and left < segment_right
                                   and began <= min(segment_right, right)]
                if reading["status"] == "unavailable":
                    for segment, _ in active_segments:
                        segment["sessions"].append(reading)
                    continue
                updates = iter((stamp, counts) for stamp, counts in samples if left < stamp <= right)
                observed = next(updates, None)
                previous = last = reading["baseline"]["counts"]
                for segment, segment_end in active_segments:
                    publications = 0
                    while observed is not None and observed[0] <= segment_end:
                        last = observed[1]
                        publications += 1
                        observed = next(updates, None)
                    counts = {key: last[key] - previous[key] for key in reading["counts"]}
                    segment["sessions"].append(with_uncached({"session_id": sid, "status": "observed",
                                                              "counts": counts, "publications": publications}))
                    previous = last
        for segment in segments:
            segment["usage"] = with_uncached(aggregate_usage(segment["sessions"]))
        intervals.append({"started_at": start.isoformat(), "ended_at": end.isoformat(),
                          "elapsed_seconds": (end - start).total_seconds(),
                          "usage": with_uncached(aggregate_usage(readings)), "sessions": readings, "segments": segments})
    return {"run_id": state["id"], "step": step, "read_only": True,
            "source": NATIVE_METER, "attribution": "counter_publication_in_(start,end]",
            "supplemental_session_ids": sorted(supplemental), "intervals": intervals}


def snapshot(run, state, *, captured=None):
    diagnostics = []
    try:
        markers = read_markers(run)
        captured = captured or datetime.now(timezone.utc)
        windows = phase_windows(markers, captured)
    except (OSError, ValueError, TypeError, KeyError):
        captured = captured or datetime.now(timezone.utc)
        windows = {step: [] for step in STEPS}
        diagnostics.append("invalid_phase_markers")
    try:
        sessions = {session: (record["steps"], *validate_session(session, record))
                    for session, record in load_usage(run, state["id"]).items()}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        sessions = {}
        diagnostics.append("invalid_native_usage")
    try:
        agents = read_agent_windows(run, state["id"], captured)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        agents = {}
        diagnostics.append("invalid_agent_activity")
    steps = []
    for step, name in STEPS.items():
        intervals = []
        for start, end in windows[step]:
            readings = []
            for session, (measured_steps, *meter) in sorted(sessions.items()):
                if step in measured_steps:
                    for left, right in meter_windows(session, step, start, end or captured, agents):
                        row = usage_window(session, *meter, left, right)
                        if row is not None:
                            readings.append({**row, "attribution_start": left.isoformat(),
                                             "attribution_end": right.isoformat()})
            intervals.append({"started_at": start.isoformat(), "ended_at": end.isoformat() if end else None,
                              "elapsed_seconds": (end - start).total_seconds() if end else None,
                              "usage": {**aggregate_usage(readings), "sessions": readings}})
        elapsed = [row["elapsed_seconds"] for row in intervals if row["elapsed_seconds"] is not None]
        open_since = next((start for start, end in windows[step] if end is None), None)
        steps.append({"step": step, "name": name, "elapsed_seconds": round(sum(elapsed), 6) if elapsed else None,
                      "open_since": open_since.isoformat() if open_since is not None else None,
                      "running_seconds": (captured - open_since).total_seconds() if open_since is not None else None,
                      "intervals": intervals, "usage": aggregate_usage([row["usage"] for row in intervals])})
        if agents:
            steps[-1]["agents"] = agent_durations(step, agents, windows[step], captured)
    elapsed = [row["elapsed_seconds"] for row in steps if row["elapsed_seconds"] is not None]
    started = [row for row in steps if row["intervals"]]
    return {"schema_version": SCHEMA, "run_id": state["id"], "input_sha256": state["input"]["sha256"],
            "captured_at": captured.isoformat(), "acceptance": False, "diagnostics": diagnostics,
            "recorded": bool(started or sessions or agents or diagnostics), "steps": steps,
            "elapsed_seconds": round(sum(elapsed), 6) if elapsed else None,
            "usage": aggregate_usage([row["usage"] for row in started])}


def add_cli(sub):
    phase = sub.add_parser("verifier-phase", help="Record the observed time and native token counters of Verifier Steps 1–7")
    phase.add_argument("run")
    actions = phase.add_subparsers(dest="phase_action", required=True)
    for name in ("start", "end"):
        mark = actions.add_parser(name)
        mark.add_argument("step", type=int, choices=STEPS)
        mark.add_argument("--at", help="Previously captured timezone-aware timestamp")
        agent = actions.add_parser("agent-" + name)
        agent.add_argument("step", type=int, choices=STEPS)
        agent.add_argument("--session", required=True, help="Actual Codex agent session UUID")
        agent.add_argument("--at", help="Previously captured timezone-aware timestamp")
    actions.add_parser("status", help="Read phase metrics without changing the run")
    split = actions.add_parser("breakdown", help="Split a recorded step by session and optional timestamp cuts")
    split.add_argument("step", type=int, choices=STEPS)
    split.add_argument("--cut", action="append", default=[], help="Timezone-aware timestamp inside the recorded step")
    split.add_argument("--rollout", action="append", default=[], help="Include an extra local rollout in this audit only")
    ingest = actions.add_parser("import-codex", help="Import usage counters only from explicitly selected local rollout files")
    ingest.add_argument("rollout", nargs="+")
    ingest.add_argument("--step", action="append", type=int, choices=STEPS,
                        help="Set the attributed steps (repeatable, a refresh keeps the saved scope by default)")


def run_cli(args):
    run = Path(args.run).expanduser().resolve()
    state = json.loads(ledger_path(run, "run.json").read_text(encoding="utf-8"))
    if not isinstance(state, dict) or state.get("schema_version") != "pmr-codex/1" or state.get("role") != "verifier":
        raise ValueError("Phase metrics require a Verifier run.")
    action = args.phase_action
    if action in ("start", "end"):
        return mark_phase(run, args.step, action, args.at)
    if action in ("agent-start", "agent-end"):
        return mark_agent(run, state["id"], args.session, args.step, action.removeprefix("agent-"), args.at)
    if action == "breakdown":
        return breakdown(run, state, args.step, args.cut, args.rollout)
    if action == "import-codex":
        import_usage(run, state["id"], args.rollout, args.step)
    return snapshot(run, state)
