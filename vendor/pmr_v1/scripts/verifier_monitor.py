"""Read actual command heartbeats, processes and bounded compiler output."""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
from threading import Lock
import time

from verifier_resources import MachineSampler, process_groups, process_usage, try_read, workspace_storage


ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
LAKE_JOB = re.compile(
    r"^[ \t]*(?:[✔ℹ⚠✖][ \t]+)?\[(\d+)/(\d+)\][ \t]+"
    r"(Built|Replayed|Ran|Fetched|Building|Running)[ \t]+(\S+)", re.M)
LAKE_SUCCESS = re.compile(r"Build completed successfully\s*\((\d+) jobs?\)")
COMMAND_ID = re.compile(r"CMD-[A-Za-z0-9-]+\Z")
BUILD_KINDS = {"lean-build", "lean-project-build", "lean-clean-build"}


def timestamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("Unzoned command time.")
    return stamp.timestamp()


def active_commands(data, state, *, now=None):
    now = time.time() if now is None else now
    if (not isinstance(data, dict) or data.get("schema_version") != "pmr-live-processes/1"
            or data.get("run_id") != state["id"] or data.get("input_sha256") != state["input"]["sha256"]
            or not isinstance(data.get("processes"), dict)):
        return {}
    active = {}
    for cid, row in data["processes"].items():
        if (not COMMAND_ID.fullmatch(cid) or cid in state["commands"] or not isinstance(row, dict)
                or type(row.get("pid")) is not int or row["pid"] <= 1
                or type(row.get("owner_pid")) is not int or row["owner_pid"] <= 1
                or not isinstance(row.get("kind"), str)):
            continue
        try:
            first, latest = timestamp(row["started_at"]), timestamp(row["heartbeat_at"])
            if first <= latest and -2 <= now - latest < 5:
                active[cid] = row
        except (ValueError, TypeError, KeyError):
            continue
    return active


def clean_output(text):
    return ANSI.sub("", text).replace("\r\n", "\n").replace("\r", "\n")


def log_tail(path, size=18_000):
    try:
        with path.open("rb") as stream:
            total = os.fstat(stream.fileno()).st_size
            stream.seek(max(0, total - size))
            result = stream.read(size).decode("utf-8", errors="replace")
        if total > size:
            # Replay logs can consist of a single long JSON line.
            complete_lines = result.partition("\n")[2]
            if complete_lines:
                result = complete_lines
        return clean_output(result).strip()
    except OSError:
        return ""


def lake_progress(text):
    complete = list(LAKE_SUCCESS.finditer(text))
    if complete and int(complete[-1][1]) > 0:
        total = int(complete[-1][1])
        return {"completed": total, "total": total, "last_completed": None}
    # A job announced as Building or Running has yet to finish.
    finished = [match for match in LAKE_JOB.finditer(text) if match[3] not in {"Building", "Running"}]
    if not finished:
        return None
    job = finished[-1]
    completed, total = int(job[1]), int(job[2])
    if not 0 < completed <= total:
        return None
    return {"completed": completed, "total": total, "last_completed": job[4]}


def lake_build(receipt):
    argv = receipt.get("argv")
    return (receipt.get("kind") in BUILD_KINDS and isinstance(argv, list) and len(argv) >= 2
            and all(isinstance(arg, str) for arg in argv)
            and Path(argv[0]).name == "lake" and argv[1] == "build"
            and not {"--help", "-h", "--version", "--no-build"}.intersection(argv))


def binds_project(receipt, files):
    cwd, before = receipt.get("cwd"), receipt.get("before")
    return (bool(files) and isinstance(cwd, str) and Path(cwd).is_absolute() and isinstance(before, dict)
            and all(before.get(str(Path(cwd) / name)) == digest for name, digest in files.items()))


def built_modules(text):
    return {m[4] for m in LAKE_JOB.finditer(text)
            if m[3] in {"Built", "Replayed"} and 0 < int(m[1]) <= int(m[2])}


def build_log_cache_key(expected_hash, modules):
    return ("monitor", ("lake", tuple(sorted(modules))), expected_hash)


def saved_build_log(path, expected_hash, modules):
    sha = hashlib.sha256()
    completed = set()
    progress = None
    with path.open("rb") as stream:
        for line in stream:
            sha.update(line)
            text = clean_output(line.decode("utf-8", errors="replace"))
            completed.update(built_modules(text) & modules)
            progress = lake_progress(text) or progress
    if sha.hexdigest() != expected_hash:
        raise ValueError("Recorded build log hash mismatch.")
    return completed, progress


class LiveBuildLog:
    def __init__(self):
        self.identity = None
        self.offset = 0
        self.partial = b""
        self.completed = set()

    def update(self, path, modules):
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            identity = stat.st_dev, stat.st_ino
            if self.identity != identity or stat.st_size < self.offset:
                self.__init__()
                self.identity = identity
            stream.seek(self.offset)
            # Catch up in bounded chunks even if first opened late in a build.
            raw = stream.read(2_000_000)
            self.offset = stream.tell()
        if raw:
            prefix, _, self.partial = (self.partial + raw).rpartition(b"\n")
            self.partial = self.partial[-32_000:]
            self.completed.update(built_modules(clean_output(prefix.decode("utf-8", errors="replace"))) & modules)
        return self.completed


class RuntimeMonitor:
    def __init__(self):
        self.samples = {}
        self.build_logs = {}
        self.storage_samples = {}
        self.machine = MachineSampler()
        self.lock = Lock()

    def storage_sample(self, run):
        now = time.monotonic()
        with self.lock:
            cached = self.storage_samples.get(run)
            if cached and now - cached[0] < 10:
                return cached[1]
            storage = try_read(lambda: workspace_storage(run))
            self.storage_samples = {path: record for path, record in self.storage_samples.items()
                                    if now - record[0] < 120}
            self.storage_samples[run] = now, storage
            return storage

    def estimate(self, run_id, command_id, progress, now):
        key = (run_id, command_id)
        completed, total = progress["completed"], progress["total"]
        with self.lock:
            self.samples = {name: rows for name, rows in self.samples.items() if now - rows[-1][0] < 120}
            rows = self.samples.setdefault(key, deque(maxlen=12))
            if rows and (rows[-1][2] != total or rows[-1][1] > completed):
                rows.clear()
            if not rows or completed > rows[-1][1]:
                rows.append((now, completed, total))
            seconds = rows[-1][0] - rows[0][0]
            advanced = completed - rows[0][1]
            if (completed == total or advanced <= 0 or seconds < 2
                    or now - rows[-1][0] > max(12, seconds * 2)):
                return None
            return math.ceil((total - completed) * seconds / advanced)

    def module_progress(self, run, cid, paths, project, now):
        key = run, cid, project["sha256"]
        with self.lock:
            self.build_logs = {name: item for name, item in self.build_logs.items() if now - item[0] < 120}
            readers = self.build_logs.get(key, (0, [LiveBuildLog() for _ in paths]))[1]
            self.build_logs[key] = now, readers
            seen = set()
            for reader, path in zip(readers, paths):
                seen.update(try_read(lambda: reader.update(path, project["modules"]), set()))
        return {"completed": len(seen), "total": len(project["modules"]), "basis": "log"}

    def sample(self, run, state, active, safe_path, *, project=None, archive=None):
        now = time.time()
        groups = process_groups() if any(not row.get("resources") for row in active.values()) else None
        jobs = []
        for cid, row in sorted(active.items(), key=lambda item: item[1]["started_at"]):
            root = "commands/" + cid + "/"
            try:
                receipt = json.loads(safe_path(run, root + "receipt.json").read_text(encoding="utf-8"))
                if receipt["id"] != cid or receipt["kind"] != row["kind"] or receipt["status"] != "running":
                    continue
                resource = row.get("resources") or {}
                usage = resource.get("process") or process_usage(row, groups, receipt["cwd"])
                if not resource and groups is not None and usage is None:
                    continue
                stdout, stderr = (safe_path(run, root + name) for name in ("stdout.txt", "stderr.txt"))
                out, err = log_tail(stdout), log_tail(stderr)
                build = modules = None
                if row["kind"] in BUILD_KINDS:
                    build = lake_progress(out) or lake_progress(err)
                    if build:
                        build["eta_seconds"] = self.estimate(state["id"], cid, build, now)
                    if project and lake_build(receipt) and binds_project(receipt, project["files"]):
                        modules = self.module_progress(run, cid, (stdout, stderr), project, now)
                elapsed = timestamp(row["heartbeat_at"]) - timestamp(row["started_at"])
                jobs.append({"id": cid, "kind": row["kind"], "node": row.get("node_id"),
                             "started_at": row["started_at"], "elapsed_seconds": max(0, int(elapsed)),
                             "resources": usage, "build": build, "modules": modules, "stdout": out, "stderr": err,
                             "resource_sample": resource})
            except (OSError, ValueError, TypeError, KeyError):
                continue
        # A current host reading and an archived build reading are distinct.
        recent_build = next((job for job in reversed(jobs) if job["kind"] in BUILD_KINDS), None)
        recent = recent_build or (jobs[-1] if jobs else None)
        recorded = (recent or archive or {}).get("resource_sample") or {}
        machine = recorded.get("machine")
        origin = "live" if recent else "archived" if machine else "host"
        if machine is None:
            with self.lock:
                machine = try_read(lambda: self.machine.sample(run))
        if machine and not machine["io"] and (recorded.get("process") or {}).get("io"):
            machine = {**machine, "io": recorded["process"]["io"]}
        return {"sampled_at": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds"), "jobs": jobs,
                "machine": machine, "machine_origin": origin, "peak_rss_bytes": recorded.get("peak_rss_bytes"),
                "workspace_storage": self.storage_sample(run)}
