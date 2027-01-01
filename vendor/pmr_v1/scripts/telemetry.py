"""Non-accepting live observations, kept outside immutable research evidence."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import signal
import subprocess
import tempfile
import time

STATES = {"running", "waiting", "completed", "failed"}


def validate_counts(completed, total):
    if completed is None and total is None:
        return
    if (type(completed) is not int or type(total) is not int
            or total <= 0 or completed < 0 or completed > total):
        raise ValueError("Progress counts must be integers satisfying 0 <= completed <= total and total > 0.")


def validate_command(command):
    """Normalize the optional live-command descriptor before any UI consumer."""
    if command is None:
        return None
    if not isinstance(command, dict):
        raise ValueError("Live command must be an object or null.")
    cid, kind = command.get("id"), command.get("kind")
    if (not isinstance(cid, str) or not cid or len(cid) > 160 or cid.startswith(".")
            or "/" in cid or "\\" in cid
            or not isinstance(kind, str) or not kind.strip() or len(kind) > 120
            or command.get("path") != "commands/" + cid):
        raise ValueError("Invalid live command identity, kind or path.")
    if "argv" in command and (not isinstance(command["argv"], list)
                               or not all(isinstance(arg, str) for arg in command["argv"])):
        raise ValueError("Live command argv must be a list of strings.")
    pid = command.get("pid")
    if pid is not None and (type(pid) is not int or pid <= 0):
        raise ValueError("Live command pid must be a positive integer or null.")
    return {key: command[key] for key in ("id", "kind", "path", "argv", "pid") if key in command}


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@contextmanager
def live_lock(run):
    directory = Path(run) / "live"
    if directory.is_symlink():
        raise ValueError("Live observations must not follow symlinks.")
    directory.mkdir(parents=True, exist_ok=True)
    if any((directory / name).is_symlink() for name in (".lock", "status.json", "events.jsonl", "nodes.json", "processes.json")):
        raise ValueError("Live observations must not follow symlinks.")
    with (directory / ".lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield directory
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def node_context(run, record, node_id=None, subject=None):
    """Bind observations to an existing frozen node, never to an assumed verdict."""
    if node_id is None and subject is None:
        return {}
    if not isinstance(node_id, str) or not node_id.strip() or len(node_id) > 160 or not subject:
        raise ValueError("Node progress requires --node ID and --subject ARTIFACT-ID.")
    item = record.get("artifacts", {}).get(subject)
    if not isinstance(item, dict) or len(item.get("files", {})) != 1:
        raise ValueError("Node subject must be a frozen JSON report or proof candidate.")
    name, info = next(iter(item["files"].items()))
    if not name.endswith(".json"):
        raise ValueError("Node subject must be a frozen JSON report or proof candidate.")
    root = Path(run).resolve()
    relative = PurePosixPath(item["path"] + "/" + name)
    if relative.is_absolute() or any(p.startswith(".") for p in relative.parts):
        raise ValueError("Invalid node subject path.")
    path = root
    for part in relative.parts:
        path /= part
        if path.is_symlink():
            raise ValueError("Node subject must not follow symlinks.")
    if not path.resolve().is_relative_to(root):
        raise ValueError("Node subject is outside this run.")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != info["sha256"]:
        raise ValueError("Node subject hash mismatch.")
    value = json.loads(raw)
    nodes = value.get("nodes", value.get("claims", value.get("requirements", []))) if isinstance(value, dict) else []
    if not isinstance(nodes, list) or not any(isinstance(n, dict) and n.get("id") == node_id for n in nodes):
        raise ValueError("Unknown node in the frozen subject: " + node_id)
    return {"node_id": node_id, "subject_id": subject, "subject_sha256": item["sha256"],
            "input_sha256": record["input"]["sha256"]}


def publish(run, *, phase, message, state="running", session=None,
            completed=None, total=None, source="agent", command=None,
            event=True, node_id=None, subject=None, _node_context=None, _process=None):
    """A phase announcement is never a proof, review or whole-task acceptance."""
    run = Path(run).resolve()
    record = json.loads((run / "run.json").read_text(encoding="utf-8"))
    if record.get("schema_version") != "pmr-codex/1":
        raise ValueError("Unsupported run schema.")
    if state not in STATES or not phase.strip() or len(phase) > 120 or len(message) > 4000:
        raise ValueError("Supply a phase, a concise message and a valid live state.")
    validate_counts(completed, total)
    command = validate_command(command)
    context = _node_context if _node_context is not None else node_context(run, record, node_id, subject)
    value = {"schema_version": "pmr-live/1", "run_id": record["id"],
             "phase": phase, "message": message, "state": state, "source": source,
             "session_id": session, "updated_at": utc(), "command": command,
             "completed": completed, "total": total,
             "acceptance": False, **context}
    with live_lock(run) as directory:
        if event:
            with (directory / "events.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(value, ensure_ascii=False) + "\n")
        atomic_json(directory / "status.json", value)
        if _process is not None:
            observe_process(directory / "processes.json", record, value, _process)
        if context:
            path = directory / "nodes.json"
            snapshots = json.loads(path.read_text()) if path.is_file() else {}
            if not isinstance(snapshots, dict) or snapshots.get("run_id", record["id"]) != record["id"]:
                raise ValueError("Invalid node observation record.")
            subjects = snapshots.setdefault("subjects", {})
            if not isinstance(subjects, dict):
                raise ValueError("Invalid node observation subjects.")
            group = subjects.pop(context["subject_id"], {})
            if not isinstance(group, dict):
                raise ValueError("Invalid node observation group.")
            group[context["node_id"]] = {**value, "message": value["message"][:1200],
                "command": {k: command[k] for k in ("id", "kind", "path", "pid") if k in command} if command else None}
            subjects[context["subject_id"]] = group
            # Detailed history remains in events.jsonl; this is a bounded live view.
            while len(subjects) > 16:
                del subjects[next(iter(subjects))]
            snapshots.update(schema_version="pmr-node-live/1", run_id=record["id"],
                             input_sha256=record["input"]["sha256"], updated_at=value["updated_at"])
            atomic_json(path, snapshots)
    return value


def observe_process(path, record, value, process):
    """Track each actual wrapper process independently of the latest status."""
    binding = {"schema_version": "pmr-live-processes/1", "run_id": record["id"],
               "input_sha256": record["input"]["sha256"]}
    previous = json.loads(path.read_text()) if path.is_file() else binding
    if not isinstance(previous, dict) or any(previous.get(key) != expected for key, expected in binding.items()):
        raise ValueError("Live processes do not match this run.")
    active = previous.get("processes", {})
    if not isinstance(active, dict):
        raise ValueError("Invalid live processes.")
    cid = value["command"]["id"]
    if value["state"] == "running":
        active[cid] = {**process, "heartbeat_at": value["updated_at"], "pid": value["command"]["pid"],
                       "kind": value["command"]["kind"], "node_id": value.get("node_id"),
                       "subject_id": value.get("subject_id")}
    else:
        active.pop(cid, None)
    atomic_json(path, {**binding, "processes": active})


def run_process(run, argv, *, cwd, timeout, directory, cid, kind, node=None, env=None, sampler=None):
    """Stream real output before the final immutable receipt is committed."""
    directory = Path(directory)
    stdout_path, stderr_path = directory / "stdout.txt", directory / "stderr.txt"
    started = time.monotonic()
    runtime = {"started_at": utc(), "owner_pid": os.getpid()}
    code = 127
    warnings = []
    command = {"id": cid, "kind": kind, "argv": list(argv),
               "path": directory.relative_to(run).as_posix(), "pid": None}
    display_message = " ".join(map(str, argv))[:3900]
    def observe(**kwargs):
        try:
            publish(run, phase=kind, source="process", command=command, _node_context=node or {},
                    _process=runtime if command["pid"] else None, **kwargs)
        except (OSError, ValueError, TypeError) as exc:
            message = type(exc).__name__ + ": " + str(exc)
            if message not in warnings:
                warnings.append(message)
    process = None
    with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
        try:
            process = subprocess.Popen(argv, cwd=cwd, env=env, stdout=out, stderr=err,
                                       start_new_session=True)
            command["pid"] = process.pid
            observe(message=display_message)
            while True:
                code = process.poll()
                if code is not None:
                    break
                if time.monotonic() - started >= timeout:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait()
                    code = 124
                    err.write(b"\nProcess timeout.\n")
                    break
                if sampler is not None:
                    runtime["resources"] = sampler.sample(
                        {"pid": process.pid, "owner_pid": runtime["owner_pid"]}, cwd, run)
                time.sleep(0.5)
                observe(message=display_message, event=False)
        except OSError as exc:
            err.write(str(exc).encode("utf-8"))
        except BaseException:
            if process is not None and process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
            raise
        finally:
            if process is not None and process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
    observe(message="Process finished (exit " + str(code) + ").",
            state="completed" if code == 0 else "failed")
    return code, warnings
