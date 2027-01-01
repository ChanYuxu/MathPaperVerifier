#!/usr/bin/env python3
"""Local research workbenches, Verifier questions and Writer preferences."""
from __future__ import annotations

import argparse
from collections import OrderedDict
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path, PurePosixPath
import re
import shutil
from stat import S_ISREG
import subprocess
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlsplit
from telemetry import validate_command, validate_counts
from writer_memory import DEFAULT_PROFILE as WRITER_MEMORY_PROFILE, revoke as revoke_writer_preference, view as writer_memory_view
from source_display import (READER_LOCATIONS, compiled_project_sources, frozen_bytes,
                            lean_project_presentation, node_presentations, pdf_page_geometry,
                            supplemental_lean_sources)
from problem_catalog import build_catalog, handoff_document, task_relations
from verification_report import review_view, source_order
from verifier_offline import MODULES_TAG, READER_POLICY, build_offline_report
from verifier_ai import ChatError, CodexChat, MAX_REQUEST_BYTES, evidence_for, request_body
from verifier_monitor import (BUILD_KINDS, COMMAND_ID, RuntimeMonitor, active_commands,
                              build_log_cache_key, log_tail, saved_build_log)
from verifier_monitor_evidence import command_meta, hash_matches, monitor_evidence
from verifier_phase_metrics import EVENTS as PHASE_EVENTS, snapshot as phase_metrics
from verification_task import TASK_FILE, is_report, read_task, resume_prompt as verifier_resume_prompt
from verification_review_edits import (MAX_REQUEST as SOURCE_EDIT_LIMIT, StaleEdit, draft as source_edit_draft,
                                       list_edits, reviewed_mappings, submit as save_source_edit)

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
ROLES = ("collector", "prover", "verifier", "writer")
SKIP = {".git", ".lake", ".venv", "node_modules", "__pycache__", ".runtime",
        "rules", "clean-source-build", "clean-source-build-2", "portable-tex-rebuild"}
TEXT = {".json", ".jsonl", ".txt", ".md", ".tex", ".lean", ".diff", ".bib", ".log", ".yaml", ".toml"}
RECORD_CACHE_SIZE = 2048
RECORD_CACHE_BYTES = 64 * 1024 * 1024
DISPLAY_RECORD_BYTES = 16 * 1024 * 1024
TYPE_PREVIEW_LENGTH = 16 * 1024

def working_files(run):
    try:
        work = safe_path(run, "work")
    except (OSError, ValueError):
        return
    count = 0
    for directory, directories, names in os.walk(work):
        directories[:] = sorted(n for n in directories if n not in SKIP and not n.startswith(".")
                                and not n.startswith("visual") and not (Path(directory) / n).is_symlink())
        for name in sorted(names):
            path = Path(directory) / name
            if not path.is_symlink() and not name.startswith(".") and path.suffix.lower() in TEXT | {".pdf", ".html", ".png", ".svg"}:
                if count >= 300:
                    return
                yield path
                count += 1


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_version(path, *, required=False):
    try:
        info = path.stat()
    except OSError:
        if required:
            raise
        return None
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode)


def version_matches(paths):
    return all(file_version(path) == stamp for path, stamp in paths.items())


def file_record(relative, stamp, group, sha256=None):
    if stamp and S_ISREG(stamp[5]):
        return {"path": relative, "name": PurePosixPath(relative).name, "bytes": stamp[2],
                "modified_ns": stamp[3], "group": group, "sha256": sha256}
    return None


def node_source_payload(display):
    payload = {key: display.get(key, []) for key in ("snippets", "supporting_snippets", "supplemental_snippets")}
    return dict(payload, version=digest(json.dumps(payload, sort_keys=True).encode()))


def compact_files(files):
    return [{k: v for k, v in f.items() if k != "bytes" and (k != "modified_ns" or f["group"] == "working")}
            for f in files]


def node_events(events):
    return [e for e in events if e["action"] == "live_progress"
            and isinstance(e.get("details"), dict) and e["details"].get("node_id")]


def display_source_evidence(value):
    """Keep archive bindings and decisions while omitting large expanded types from the live page."""
    if isinstance(value, list):
        return [display_source_evidence(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key in {"type", "lean_type"} and isinstance(item, str) and len(item) > TYPE_PREVIEW_LENGTH:
            result[key + "_in_archive"] = True
        else:
            result[key] = display_source_evidence(item)
    return result


def workbench_detail(detail):
    """Read-model projection for the four workbenches. Full receipts remain downloadable."""
    report = detail["role_data"].get("report", {})
    current = detail["role_data"].get("current_artifact")
    nodes = report.get("nodes")
    node_reviews = {n["review_id"] for n in nodes if isinstance(n, dict) and isinstance(n.get("review_id"), str)} if isinstance(nodes, list) else set()
    if isinstance(report.get("step5_review_id"), str):
        node_reviews.add(report["step5_review_id"])
    reviews = [r if (current and r["subject_id"] == current) or r["id"] in node_reviews else
               {k: r[k] for k in ("id", "subject_id", "verdict", "summary", "created_at")}
               for r in detail["reviews"]]
    presentation = dict(detail["presentation"])
    hashes, displays = set(), {}
    for node, display in presentation.get("nodes", {}).items():
        view = dict(display)
        payload = node_source_payload(display)
        for kind in ("snippets", "supporting_snippets", "supplemental_snippets"):
            view[kind] = [dict({k: v for k, v in row.items() if k not in ("code", "statement", "proof")},
                               has_proof=bool(row.get("proof", "").strip())) for row in payload[kind]]
        hashes.update(row["sha256"] for kind in ("snippets", "supplemental_snippets") for row in view[kind])
        view["snippet_version"] = payload["version"]
        displays[node] = view
    if "nodes" in presentation:
        presentation["nodes"] = displays

    commands = []
    for receipt in detail["commands"]:
        meta = {k: receipt[k] for k in ("id", "kind", "started_at", "exit_code", "node_id", "subject_id") if k in receipt}
        before, after = receipt.get("before"), receipt.get("after")
        if isinstance(before, dict) and isinstance(after, dict):
            meta["unchanged_sources"] = {path: sha for path, sha in after.items()
                                         if isinstance(sha, str) and sha in hashes and before.get(path) == sha}
        commands.append(meta)
    return dict({k: v for k, v in detail.items() if k != "exported_assessment"},
                presentation=presentation, commands=commands, files=compact_files(detail["files"]),
                reviews=reviews, events=node_events(detail["events"]))


def safe_path(root, relative):
    """All file access stays within an explicitly attached run/workspace."""
    root = Path(root).resolve()
    path = PurePosixPath(relative)
    if path.is_absolute() or not path.parts or any(p in {".", ".."} or p.startswith(".") for p in path.parts):
        raise ValueError("Invalid relative file path.")
    candidate = root.joinpath(*path.parts)
    current = root
    for part in path.parts:
        current /= part
        if current.is_symlink():
            raise ValueError("Symlink access is not allowed.")
    candidate = candidate.resolve()
    if not candidate.is_relative_to(root):
        raise ValueError("File is outside the attached workspace.")
    return candidate


def read_json(path, expected=None, *, byte_limit=DISPLAY_RECORD_BYTES):
    path = Path(path)
    if byte_limit is None and not expected:
        raise ValueError("Large records must bind a frozen file hash.")
    if byte_limit is not None and path.stat().st_size > byte_limit:
        raise ValueError("JSON record exceeds the display limit.")
    data = path.read_bytes()
    if expected and digest(data) != expected:
        raise ValueError("Recorded file hash mismatch: " + path.name)
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError("JSON record must be an object: " + path.name)
    return value


def read_run_record(run, role):
    """Reject malformed display records before they can affect other runs."""
    from research import read_ledger

    if safe_path(run, "run.json").stat().st_size > DISPLAY_RECORD_BYTES:
        raise ValueError("JSON record exceeds the display limit.")
    state = read_ledger(run)
    def expect(value, kind, field):
        if not isinstance(value, kind):
            raise ValueError("Malformed run field: " + field)
    for field in ("id", "role", "title", "created_at", "updated_at", "status"):
        expect(state.get(field), str, field)
    if state.get("schema_version") != "pmr-codex/1" or state["role"] != role:
        raise ValueError("Run role/schema does not match its attached workspace.")
    for field in ("created_at", "updated_at"):
        datetime.fromisoformat(state[field])
    for field in ("input", "budget", "artifacts", "commands"):
        expect(state.get(field), dict, field)
    for field in ("events", "exports"):
        expect(state.get(field), list, field)
    expect(state.get("human_review", "pending"), str, "human_review")
    def check_files(record, label):
        expect(record.get("files"), dict, label + ".files")
        for name, info in record["files"].items():
            expect(info, dict, label + ".files." + name)
            expect(info.get("sha256"), str, label + ".files." + name + ".sha256")
    check_files(state["input"], "input")
    for group in ("artifacts", "commands"):
        for item in state[group].values():
            expect(item, dict, group + " entry")
            expect(item.get("path"), str, group + ".path")
            check_files(item, group)
            if group == "artifacts":
                for field in ("kind", "created_at", "sha256"):
                    expect(item.get(field), str, group + "." + field)
                expect(item.get("metadata", {}), dict, group + ".metadata")
    for item in state["exports"]:
        expect(item, dict, "exports entry")
        for field in ("path", "manifest_sha256"):
            expect(item.get(field), str, "exports." + field)
    for item in state["events"]:
        expect(item, dict, "events entry")
        for field in ("time", "action"):
            expect(item.get(field), str, "events." + field)
    return state


def json_artifact(run, item, read=None):
    names = list(item.get("files", {}))
    if len(names) != 1 or not names[0].endswith(".json"):
        return None
    relative = item["path"] + "/" + names[0]
    path = safe_path(run, relative)
    if path.stat().st_size > 16 * 1024 * 1024:
        return None  # Large raw catalogues remain downloadable, not parsed into UI state.
    value = (read or read_json)(path, item["files"][names[0]]["sha256"])
    return value if isinstance(value, dict) else None


def short(value, limit=1200):
    return str(value or "")[:limit]


def display_title(run, state, read=None):
    """A derived label; never rename a run or trust unverified title bytes."""
    records = [item for item in reversed(list(state["artifacts"].values())) if item["kind"] != "review"]
    records.append({"path": "input", "files": state["input"]["files"]})
    for item in records:
        names = list(item.get("files", {}))
        if len(names) != 1 or not names[0].endswith(".json"):
            continue
        try:
            path = safe_path(run, item["path"] + "/" + names[0])
            if path.stat().st_size > 512000:
                continue
            value = (read or read_json)(path, item["files"][names[0]]["sha256"])
            if not isinstance(value, dict):
                continue
            value = value.get("problem", value)
            title = value.get("title") if isinstance(value, dict) else None
            if isinstance(title, str) and title.strip():
                return title.strip()[:240]
        except (OSError, ValueError, KeyError):
            continue
    return state["title"]


def tex_presentation(run, specific, files):
    """Read only exact frozen source bytes; macros are display data for KaTeX."""
    nodes = specific.get("report", {}).get("nodes", [])
    hashes = {n["source_sha256"] for n in nodes if isinstance(n, dict) and isinstance(n.get("source_sha256"), str)} if isinstance(nodes, list) else set()
    clean = specific.get("delivered", {}).get("clean/main.tex")
    result = {"tex_macros": {}}
    for file in files:
        if not file.get("sha256") or not file["path"].endswith(".tex"):
            continue
        if file["sha256"] not in hashes and file["path"] != clean:
            continue
        try:
            path = safe_path(run, file["path"])
            if path.stat().st_size > 512000:
                continue
            raw = path.read_bytes()
            if digest(raw) != file["sha256"]:
                continue
            text = raw.decode("utf-8")
            macros = {}
            for match in re.finditer(r"\\(?:newcommand|renewcommand)\{(\\[A-Za-z]+)\}(?:\[([0-9])\])?\{([^\n]*)\}\s*$", text, re.M):
                name, _, body = match.groups()
                if len(body) <= 512:
                    macros[name] = body
            result.setdefault("sources", {})[file["sha256"]] = {"tex_macros": macros}
            if "source_sha256" not in result or file["path"] == clean:
                result.update({"tex_macros": macros, "source_sha256": file["sha256"]})
        except (OSError, ValueError, UnicodeError):
            continue
    return result


def observation(value):
    if not isinstance(value, dict) or value.get("state") not in {"running", "waiting", "completed", "failed"}:
        raise ValueError("Invalid live observation.")
    for name in ("phase", "message", "updated_at"):
        if not isinstance(value.get(name), str):
            raise ValueError("Invalid live observation field: " + name)
    for name in ("schema_version", "run_id", "session_id", "node_id", "subject_id", "subject_sha256", "input_sha256"):
        if value.get(name) is not None and not isinstance(value[name], str):
            raise ValueError("Invalid live observation field: " + name)
    if value.get("source", "agent") not in {"agent", "process"}:
        raise ValueError("Invalid live observation source.")
    validate_counts(value.get("completed"), value.get("total"))
    result = {name: value[name] for name in ("schema_version", "run_id", "phase", "message", "updated_at", "state",
              "source", "session_id", "node_id", "subject_id", "subject_sha256", "input_sha256", "completed", "total") if name in value}
    result.update(command=validate_command(value.get("command")), acceptance=False)
    timestamp = datetime.fromisoformat(value["updated_at"])
    if timestamp.tzinfo is None or timestamp.timestamp() > time.time() + 5:
        raise ValueError("Invalid observation timestamp.")
    age = max(0, time.time() - timestamp.timestamp())
    expiry = 5 if value.get("source") == "process" else 120
    result.update(age_seconds=age, executing=value.get("source") == "process" and
                  value["state"] == "running" and age < expiry,
                  stale=value["state"] in {"running", "waiting"} and age >= expiry)
    return result


def node_observations(run, state, subject, warnings, read=None):
    result = {"subject_id": subject, "nodes": {}, "informational_only": True}
    if not subject or subject not in state["artifacts"]:
        return result
    try:
        saved = (read or read_json)(safe_path(run, "live/nodes.json"))
        if (not isinstance(saved, dict) or saved.get("schema_version") != "pmr-node-live/1" or saved.get("run_id") != state["id"]
                or saved.get("input_sha256") != state["input"]["sha256"]):
            raise ValueError("Node observations do not match this run/input.")
        subjects = saved.get("subjects", {})
        if not isinstance(subjects, dict) or not isinstance(subjects.get(subject, {}), dict):
            raise ValueError("Invalid node observation groups.")
        for nid, row in subjects.get(subject, {}).items():
            if (not isinstance(row, dict) or row.get("node_id") != nid or row.get("run_id") != state["id"]
                    or row.get("subject_id") != subject or row.get("acceptance") is not False
                    or row.get("input_sha256") != state["input"]["sha256"]
                    or row.get("subject_sha256") != state["artifacts"][subject]["sha256"]):
                continue
            try:
                result["nodes"][nid] = observation(row)
            except (ValueError, TypeError):
                continue
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError) as exc:
        warnings.append("节点进度：" + str(exc))
    return result


class Store:
    def __init__(self, workspaces, preview_root=None, author_memory_profile=WRITER_MEMORY_PROFILE):
        self.workspaces = {role: list(dict.fromkeys(Path(p).expanduser().resolve() for p in workspaces.get(role, [])))
                           for role in ROLES}
        self.lock = threading.RLock()
        self._catalog_lock = threading.Lock()
        self._record_lock = threading.Lock()
        self._layout_lock = threading.Lock()
        self._run_locks = {}
        self._records = OrderedDict()
        self._record_bytes = 0
        self.runs = {}
        self._revision = ("", 0.0)
        self._details = {}
        self._presentations = {}
        self._workbenches = {}
        self._observed_workflows = {}
        self._relations = {}
        self._verifier_evidence = {}
        self._interface_audits = OrderedDict()
        self._monitor_evidence = {}
        self._catalog = None
        self._pdf_locks = {}
        self.runtime_monitor = RuntimeMonitor()
        self.preview_root = Path(preview_root) if preview_root else ROOT / ".runtime/pdf-previews"
        self.author_memory_profile = Path(author_memory_profile).expanduser().resolve()

    def discover(self):
        found = {}
        for role, roots in self.workspaces.items():
            for root in roots:
                try:
                    runs = safe_path(root, "runs")
                except (OSError, ValueError):
                    continue
                for record in sorted(runs.glob("*/run.json")):
                    try:
                        record = safe_path(root, record.relative_to(root).as_posix())
                    except (OSError, ValueError):
                        continue
                    key = role + "-" + digest(str(record.parent).encode())[:20]
                    found[key] = (role, root, record.parent)
        with self.lock:
            self.runs = found
        return found

    def locate(self, key):
        known = self.runs.get(key)
        if known:
            _, workspace, run = known
            try:
                if safe_path(workspace, (run / "run.json").relative_to(workspace).as_posix()).is_file():
                    return known
            except (OSError, ValueError):
                pass
        found = self.discover()
        if key not in found:
            raise KeyError("Unknown run.")
        return found[key]

    def read_versioned(self, path, purpose, load):
        """Reuse decoded bytes only for the same physical file and binding."""
        key = path, purpose
        for _ in range(3):
            stamp = file_version(path, required=True)
            with self._record_lock:
                cached = self._records.get(key)
                if cached and cached[0] == stamp:
                    self._records.move_to_end(key)
                    return cached[1]
            value = load()
            if file_version(path) != stamp:
                continue
            if stamp[2] <= RECORD_CACHE_BYTES:
                with self._record_lock:
                    previous = self._records.pop(key, None)
                    self._records[key] = stamp, value
                    self._record_bytes += stamp[2] - (previous[0][2] if previous else 0)
                    while len(self._records) > RECORD_CACHE_SIZE or self._record_bytes > RECORD_CACHE_BYTES:
                        _, (old_stamp, _) = self._records.popitem(last=False)
                        self._record_bytes -= old_stamp[2]
            return value
        raise ValueError("File changed while being read: " + path.name)

    def record(self, path, expected=None, *, byte_limit=DISPLAY_RECORD_BYTES):
        return self.read_versioned(path, ("json", expected, byte_limit),
                                   lambda: read_json(path, expected, byte_limit=byte_limit))

    def interface_audit(self, run, state, report):
        """Cache only a validated Lean signature view for the exact archived binding."""
        from verification_interface import actual_audit, workbench_audit_view

        project = state["artifacts"][report["project_artifact"]]
        catalogue = state["artifacts"][report["declaration_catalog_artifact"]]
        command_id = report["project_commands"]["lean-dependency-audit"]
        command = state["commands"][command_id]
        filename, = catalogue["files"]
        archive = safe_path(run, catalogue["path"] + "/" + filename)
        receipt = safe_path(run, command["path"] + "/receipt.json")
        scripts = [ROOT / "scripts" / name for name in ("lean_environment_audit.py", "lean_environment_audit.lean.in")]
        key = (run, project["sha256"], catalogue["sha256"], catalogue["files"][filename]["sha256"],
               command_id, command["files"]["receipt.json"]["sha256"], command["files"]["stdout.txt"]["sha256"],
               state["rules"]["sha256"])
        paths = (archive, receipt, *scripts)
        for _ in range(3):
            stamp = tuple(file_version(path, required=True) for path in paths)
            with self._record_lock:
                cached = self._interface_audits.get(key)
                if cached and cached[0] == stamp:
                    self._interface_audits.move_to_end(key)
                    return cached[1]
            value = workbench_audit_view(actual_audit(run, state, report))
            if tuple(file_version(path) for path in paths) != stamp:
                continue
            with self._record_lock:
                self._interface_audits[key] = stamp, value
                self._interface_audits.move_to_end(key)
                while len(self._interface_audits) > 2:
                    self._interface_audits.popitem(last=False)
            return value
        raise ValueError("The frozen Lean audit changed while it was being read.")

    def run_snapshot(self, role, run):
        path = safe_path(run, "run.json")

        def load():
            state = read_run_record(run, role)
            # Artifact insertion order determines which checkpoint is current.
            version = digest(json.dumps(state, separators=(",", ":")).encode())
            return state, version, display_title(run, state, self.record)

        return self.read_versioned(path, ("run", role), load)

    def state(self, key):
        role, workspace, run = self.locate(key)
        state, _, _ = self.run_snapshot(role, run)
        return role, workspace, run, state

    def overview(self):
        result = {r: {"role": r, "runs": [], "workspaces": [str(p) for p in self.workspaces[r]], "warnings": []}
                  for r in ROLES}
        for key, (role, workspace, run) in self.discover().items():
            try:
                state, _, title = self.run_snapshot(role, run)
                result[role]["runs"].append(self.summary(key, run, state, title))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                result[role]["warnings"].append({"run": run.name, "message": str(exc)})
        for value in result.values():
            value["runs"].sort(key=lambda r: (r["updated_at"], r["id"]), reverse=True)
        return {"roles": result, "revision": self.revision(), "server_time": time.time()}

    def summary(self, key, run, state, title):
        activity = {}
        try:
            activity = observation(self.record(safe_path(run, "live/status.json")))
        except (OSError, ValueError, KeyError, TypeError):
            activity = {"executing": False, "state": "unobserved", "message": "没有实时活动记录"}
        return {"key": key, "id": state["id"], "role": state["role"],
                "title": state["title"], "created_at": state["created_at"], "updated_at": state["updated_at"],
                "display_title": title,
                "record_status": state["status"], "human_review": state.get("human_review", "pending"),
                "synthetic": state.get("synthetic", False), "budget": state.get("budget", {}),
                "counts": {"artifacts": len(state.get("artifacts", {})), "commands": len(state.get("commands", {})),
                           "reviews": sum(a["kind"] == "review" for a in state.get("artifacts", {}).values()),
                           "exports": len(state.get("exports", []))},
                "activity": activity, "display_status": "已导出" if state.get("exports") else
                ("已有研究记录" if state.get("artifacts") else "待开始")}

    def problem_catalog(self):
        with self._catalog_lock:
            revision = self.revision()
            if self._catalog and self._catalog[0] == revision:
                return self._catalog[1]
            details, relations, library, warnings = [], {}, [], []
            for key in self.discover():
                try:
                    data, links = self.catalog_data(key)
                    details.append(data)
                    relations[key] = links
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    warnings.append(str(exc))
            for workspace in self.workspaces["collector"]:
                try:
                    manifest = self.record(safe_path(workspace, "problems.json"))
                    if manifest.get("synthetic"):
                        continue
                    for item in manifest.get("problems", []):
                        try:
                            value = self.record(safe_path(workspace, item["path"]), item["sha256"])
                            library.append({"workspace": str(workspace), "problem": value.get("problem", value)})
                        except (OSError, ValueError, KeyError, TypeError) as exc:
                            warnings.append("问题记录：" + str(exc))
                except FileNotFoundError:
                    pass
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    warnings.append(str(exc))

            result = build_catalog(details, library, self.read_handoff,
                                   relations=lambda data: relations[data["run"]["key"]])
            result.update(revision=revision, warnings=warnings)
            self._catalog = revision, result
            return result

    def read_handoff(self, data, file):
        path = safe_path(Path(data["run_path"]), file["path"])
        if path.stat().st_size > 2_000_000:
            raise ValueError("Task handoff exceeds the navigation limit.")
        raw = path.read_bytes()
        if digest(raw) != file["sha256"]:
            raise ValueError("Task handoff hash mismatch.")
        return raw

    def handoff(self, data, file, relative):
        path = safe_path(Path(data["run_path"]), file["path"])
        return self.read_versioned(path, ("handoff", file["sha256"], data["run"]["role"]),
                                   lambda: handoff_document(data, file, relative, self.read_handoff))

    def revision(self):
        with self.lock:
            if time.monotonic() - self._revision[1] < .6:
                return self._revision[0]
            stamps = [("writer-author-memory", file_version(self.author_memory_profile))]
            for workspace in self.workspaces["collector"]:
                try:
                    path = safe_path(workspace, "problems.json")
                    stamps.append((str(workspace), "catalog", file_version(path)))
                    for row in self.record(path).get("problems", []):
                        record = safe_path(workspace, row["path"])
                        stamps.append((str(workspace), row["path"], file_version(record)))
                except (OSError, ValueError, KeyError, TypeError):
                    pass
            for key, (role, workspace, run) in self.discover().items():
                paths = [run / "run.json"]
                if role == "collector":
                    paths.append(workspace / "search-record.json")
                if role == "verifier":
                    paths.append(run / PHASE_EVENTS)
                    cached = self._details.get(key)
                    workflow = cached[2]["role_data"].get("workflow") if cached else None
                    expires = workflow.get("next_expiry") if workflow else None
                    if expires is not None and expires <= time.time():
                        stamps.append((key, "workflow-lease-expired", expires))
                paths += list((run / "live").glob("*.json*"))
                # Include uncommitted process output without treating it as accepted evidence.
                paths += list((run / "commands").glob("*/*.txt"))
                paths += list((run / "commands").glob("*/receipt.json"))
                paths += list(working_files(run))
                for path in sorted(set(paths)):
                    try:
                        path = safe_path(workspace, path.relative_to(workspace).as_posix())
                        stamp = file_version(path)
                        if stamp is not None:
                            stamps.append((key, str(path), stamp))
                    except (OSError, ValueError):
                        pass
                try:
                    activity = observation(self.record(safe_path(run, "live/status.json")))
                    stamps.append((key, "stale", activity["stale"]))
                except (OSError, ValueError, KeyError, TypeError):
                    pass
                if role == "verifier":
                    try:
                        registry = self.record(safe_path(run, "live/processes.json"))
                        if registry.get("processes"):
                            state, _, _ = self.run_snapshot(role, run)
                            stamps.append((key, "running-commands", sorted(active_commands(registry, state))))
                    except (OSError, ValueError, KeyError, TypeError):
                        pass
                try:
                    snapshots = self.record(safe_path(run, "live/nodes.json"))
                    groups = snapshots.get("subjects", {}) if isinstance(snapshots, dict) else {}
                    if isinstance(groups, dict):
                        for sid, nodes in groups.items():
                            if not isinstance(nodes, dict):
                                continue
                            for nid, row in nodes.items():
                                try:
                                    stamps.append((key, sid, nid, observation(row)["stale"]))
                                except (ValueError, KeyError, TypeError):
                                    pass
                except (OSError, ValueError, KeyError, TypeError):
                    pass
            value = digest(json.dumps(stamps, sort_keys=True).encode())
            self._revision = value, time.monotonic()
            return value

    def saved_records(self, key, role, workspace, run, state, snapshot):
        """Read a task's saved version independently of live transport revisions."""
        cached = self._details.get(key)
        if cached and cached[0] == snapshot:
            workflow = cached[2]["role_data"].get("workflow")
            expires = workflow.get("next_expiry") if workflow else None
            if version_matches(cached[1]):
                if expires is None or expires > time.time():
                    return cached[2]
            else:
                self._verifier_evidence.pop(run, None)
        dependencies = {}
        warnings, values, reviews, files, commands = [], [], [], {}, []

        def track(path):
            if path not in dependencies:
                dependencies[path] = file_version(path)
            return dependencies[path]

        def read(path, expected=None, *, byte_limit=DISPLAY_RECORD_BYTES):
            track(path)
            return (self.record(path, expected) if byte_limit == DISPLAY_RECORD_BYTES
                    else self.record(path, expected, byte_limit=byte_limit))

        if role == "verifier" and TASK_FILE in state.get("rules", {}).get("files", {}):
            track(run / "rules" / TASK_FILE)

        def add_file(relative, info=None, group="evidence"):
            # Informational observations must never remove frozen hash bindings.
            if files.get(relative, {}).get("sha256") and not (info or {}).get("sha256"):
                return
            try:
                path = safe_path(run, relative)
                record = file_record(relative, track(path), group, (info or {}).get("sha256"))
                if record:
                    files[relative] = record
            except (ValueError, OSError):
                pass
        for name, info in state.get("input", {}).get("files", {}).items():
            add_file("input/" + name, info, "input")
        for aid, artifact in state.get("artifacts", {}).items():
            for name, info in artifact.get("files", {}).items():
                add_file(artifact["path"] + "/" + name, info)
            try:
                value = json_artifact(run, artifact, read)
                if value is not None:
                    values.append((aid, value))
                    if artifact["kind"] == "review":
                        reviews.append(review_view(artifact, value))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                warnings.append(str(exc))
        for cid, item in state.get("commands", {}).items():
            try:
                receipt = read(safe_path(run, item["path"] + "/receipt.json"), item["files"]["receipt.json"]["sha256"])
                commands.append(receipt)
                for name, info in item["files"].items():
                    add_file(item["path"] + "/" + name, info, "command")
            except (OSError, ValueError, KeyError) as exc:
                warnings.append(str(exc))
        latest, export_prefix, assessment = None, "", {}
        if state.get("exports"):
            try:
                item = state["exports"][-1]
                export_prefix = item["path"]
                bundle = read(safe_path(run, export_prefix + "/manifest.json"), item["manifest_sha256"])
                for name, info in bundle["files"].items():
                    add_file(export_prefix + "/" + name, info, "export")
                for name, info in bundle["files"].items():
                    if name.startswith("subject/") and name.endswith(".json"):
                        latest = read(safe_path(run, export_prefix + "/" + name), info["sha256"])
                info = bundle["files"].get("assessment.json", {})
                assessment = read(safe_path(run, export_prefix + "/assessment.json"), info.get("sha256"))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                warnings.append("导出证据无法读取：" + str(exc))
                latest, assessment = None, {}
        specific = self.role_data(role, workspace, run, state, values, latest, export_prefix, warnings, read)
        resume = "Use $pmr-" + role + ". Continue this exact run using its frozen rules, input, budget and history: " + str(run)
        if role == "verifier":
            report = specific["report"]
            task = specific.get("verification_task")
            if task and specific["current_is_exported"] and assessment.get("verification_task") != task:
                specific["current_is_exported"] = False
                warnings.append("导出验收与冻结的核验任务不一致。")
            project_id = report.get("project_artifact")
            project = state["artifacts"].get(project_id) if isinstance(project_id, str) else None

            def logged_modules(cid, modules):
                command = state["commands"][cid]
                covered = set()
                for name in ("stdout.txt", "stderr.txt"):
                    item = files.get(command["path"] + "/" + name)
                    if not item or not item["sha256"]:
                        continue
                    try:
                        path = safe_path(run, item["path"])
                        expected = item["sha256"]
                        built, _ = self.read_versioned(path, build_log_cache_key(expected, modules),
                                                       lambda: saved_build_log(path, expected, modules))
                        covered.update(built)
                    except (OSError, ValueError):
                        continue
                return covered

            compiled = compiled_project_sources(project, report.get("project_commands"), commands,
                                                specific["current_artifact"], read_built=logged_modules)
            if compiled:
                if specific["current_is_exported"]:
                    prefix = project["path"] + "/"
                    for path, digest in list(compiled.items()):
                        alias = export_prefix + "/lean-project/" + path.removeprefix(prefix)
                        if files.get(alias, {}).get("sha256") == digest:
                            compiled[alias] = digest
                specific["compiled_project_sources"] = compiled
            resume = (None if specific.get("verification_task_error") else
                      verifier_resume_prompt(run, state, specific["current_artifact"], task))
        exported_assessment = assessment
        if specific.get("current_is_exported") is False:
            assessment = {"human_review": state.get("human_review", "pending"),
                          "current_candidate_unexported": True,
                          "note": "Current checkpoint differs from the last export; old acceptance does not apply."}
        result = {"snapshot": snapshot,
                  "role_data": specific, "assessment": assessment,
                  "exported_assessment": exported_assessment,
                  "reviews": reviews, "commands": commands, "events": state["events"],
                  "files": list(files.values()), "warnings": warnings,
                  "workspace": str(workspace), "run_path": str(run),
                  "resume_prompt": resume}
        self._details[key] = snapshot, dependencies, result
        return result

    def run_lock(self, key):
        with self.lock:
            return self._run_locks.setdefault(key, threading.RLock())

    def saved_view(self, key):
        role, workspace, run = self.locate(key)
        state, snapshot, title = self.run_snapshot(role, run)
        return (state, self.saved_records(key, role, workspace, run, state, snapshot),
                self.summary(key, run, state, title))

    def catalog_data(self, key):
        with self.run_lock(key):
            _, saved, summary = self.saved_view(key)
            data = dict(saved, run=summary)
            cached = self._relations.get(key)
            if not cached or cached[0] is not saved:
                relations = (set(), set()) if summary["synthetic"] else task_relations(
                    data, lambda file, path: self.handoff(data, file, path))
                self._relations[key] = saved, relations
            return data, self._relations[key][1]

    def source_record(self, run, file, kind, parse, limit):
        path = safe_path(run, file["path"])
        return self.read_versioned(path, (kind, file["sha256"], limit),
                                   lambda: parse(frozen_bytes(run, file, limit)))

    def presentation(self, key, run, state, saved):
        specific, files = saved["role_data"], saved["files"]
        report = specific.get("report", {})
        project_id = report.get("project_artifact")
        project = state["artifacts"].get(project_id) if isinstance(project_id, str) else None
        dependencies = self._details[key][1]
        sources = tuple((f["path"], f["sha256"], dependencies.get(run / f["path"]))
                        for f in files if f["sha256"] and (f["path"].endswith((".tex", ".pdf", ".lean"))
                                                           or f["name"] in {"lean-toolchain", "lakefile.toml"}))
        index_paths = {READER_LOCATIONS / (sha + ".json") for path, sha, _ in sources
                       if path.endswith(".pdf") and re.fullmatch(r"[0-9a-f]{64}", sha)}
        evidence = specific.get("source_evidence") or {}
        edition = (evidence.get("contract") or {}).get("edition") or {}
        supplemental = supplemental_lean_sources(run, state, report, reader=self.source_record) \
            if state["role"] == "verifier" else {}
        version = (report.get("nodes"), project, specific.get("delivered", {}).get("clean/main.tex"),
                   (edition.get("tex"), edition.get("pdf"), evidence.get("sha256")),
                   sources, supplemental, tuple((path, file_version(path)) for path in sorted(index_paths)))
        cached = self._presentations.get(key)
        if cached and cached[0] == version:
            return cached[1]
        presentation = tex_presentation(run, specific, files)
        if state["role"] == "verifier":
            with self._layout_lock:
                presentation["nodes"] = node_presentations(
                    run, specific, files, self.preview_root, reader=self.source_record,
                    supplemental=supplemental)
            presentation["lean_project"] = lean_project_presentation(
                run, project, {f["path"]: f for f in files}, reader=self.source_record)
        self._presentations[key] = version, presentation
        return presentation

    def live_files(self, run, state, activity, nodes, pending):
        files = []
        for path in working_files(run):
            item = file_record(path.relative_to(run).as_posix(), file_version(path), "working")
            if item:
                files.append(item)
        observed = [activity] + [row for row in nodes.values() if row.get("source") == "process"]
        paths = {item["command"]["path"] for item in observed if item.get("command") and
                 item["command"]["id"] not in state["commands"]}
        paths.update("commands/" + cid for cid in pending)
        for prefix in sorted(paths):
            for name in ("stdout.txt", "stderr.txt"):
                relative = prefix + "/" + name
                try:
                    item = file_record(relative, file_version(safe_path(run, relative)), "live")
                    if item:
                        files.append(item)
                except ValueError:
                    pass
        return files

    def running_commands(self, run, state, activity):
        try:
            pending = active_commands(self.record(safe_path(run, "live/processes.json")), state)
        except (OSError, ValueError, TypeError):
            pending = {}
        # A process already active at the time of an upgrade may only emit
        # the original single-command observation.
        command = activity.get("command") or {}
        cid = command.get("id", "")
        if (activity.get("executing") and command.get("pid") and COMMAND_ID.fullmatch(cid)
                and cid not in pending and cid not in state["commands"]):
            try:
                receipt = self.record(safe_path(run, "commands/" + cid + "/receipt.json"))
                pending[cid] = {"pid": command["pid"], "kind": command["kind"], "started_at": receipt["started_at"],
                                "heartbeat_at": activity["updated_at"], "node_id": receipt.get("node_id")}
            except (OSError, ValueError, KeyError, TypeError):
                pass
        return pending

    @staticmethod
    def phase_clock(activity, pending):
        # Heartbeats and terminal reports are observations, not phase end markers.
        stamps = [activity.get("updated_at"), *(row["heartbeat_at"] for row in pending.values())]
        return {"observed_at": max(filter(None, stamps), key=datetime.fromisoformat, default=None),
                "executing": bool(pending)}

    def verifier_monitor(self, key):
        with self.run_lock(key):
            state, saved, summary = self.saved_view(key)
            if state["role"] != "verifier":
                raise KeyError("The verification monitor requires a Verifier run.")
            run = Path(saved["run_path"])
            pending = self.running_commands(run, state, summary["activity"])
            cached = self._monitor_evidence.get(key)
            if cached is None or cached[0] is not saved:
                cached = saved, *monitor_evidence(run, state, saved, safe_path, self.read_versioned)
                self._monitor_evidence[key] = cached
            _, evidence, project = cached
            commands = saved["commands"][::-1]
            scoped = {row["command"] for row in evidence["checks"].values()}
            recent = [command_meta(row) for i, row in enumerate(commands) if i < 12 or row["id"] in scoped]
            milestones = self.timeline(run, saved["events"])[-25:]
            archive = evidence["build"]
            if project is None:
                archive = next((row for row in commands if row["kind"] in BUILD_KINDS), None)
            result = {"command_count": len(commands), "commands": recent, "evidence": evidence, "snapshot": saved["snapshot"],
                      "events": milestones, "activity": summary["activity"],
                      "phase_clock": self.phase_clock(summary["activity"], pending)}
        return {**result, **self.runtime_monitor.sample(run, state, pending, safe_path,
                                                        project=project, archive=archive)}

    def verifier_monitor_log(self, key, cid):
        with self.run_lock(key):
            state, saved, _ = self.saved_view(key)
            if state["role"] != "verifier" or not COMMAND_ID.fullmatch(cid) or cid not in state["commands"]:
                raise KeyError("Unknown archived Verifier command.")
            run, item = Path(saved["run_path"]), state["commands"][cid]
            logs = {}
            for name in ("stdout", "stderr"):
                file = name + ".txt"
                path = safe_path(run, item["path"] + "/" + file)
                expected = item["files"][file]["sha256"]
                def tail():
                    if not hash_matches(path, expected):
                        raise ValueError("Recorded log hash mismatch.")
                    return log_tail(path)
                logs[name] = self.read_versioned(path, ("monitor-tail", expected), tail)
            return logs

    def timeline(self, run, saved):
        def read_events(path):
            values = []
            with path.open("rb") as stream:
                stream.seek(max(0, os.fstat(stream.fileno()).st_size - 512000))
                for line in stream.read(512000).decode("utf-8", errors="replace").splitlines()[-150:]:
                    try:
                        values.append(json.loads(line))
                    except ValueError:
                        pass
            return values

        events = list(saved)
        try:
            path = safe_path(run, "live/events.jsonl")
            for row in self.read_versioned(path, "timeline", lambda: read_events(path)):
                try:
                    value = observation(row)
                    events.append({"time": value["updated_at"], "action": "live_progress", "details": value})
                except (ValueError, KeyError, TypeError):
                    pass
        except (OSError, ValueError):
            pass
        return sorted(events, key=lambda e: e["time"])[-300:]

    def detail(self, key):
        return self.run_view(key, None)

    def verifier_workflow(self, key, run, state, saved, warnings):
        from verification_workflow import Workflow, selection

        specific = saved["role_data"]
        if selection(state) is not None:
            return specific.get("workflow")
        cached = self._observed_workflows.get(key)
        if not cached or cached[0] is not saved:
            def read(aid):
                result = json_artifact(run, state["artifacts"][aid], self.record)
                if result is None:
                    raise ValueError("Unreadable workflow artifact: " + aid)
                return result

            workflow, error = None, None
            try:
                workflow = Workflow(run, state, read=read, read_scope=self.record,
                                    fallback=specific.get("current_artifact") or False).workbench()
            except (OSError, ValueError, KeyError, TypeError) as exc:
                error = "流程证据无法读取：" + str(exc)
            cached = self._observed_workflows[key] = saved, workflow, error
        if cached[2]:
            warnings.append(cached[2])
        return cached[1]

    def run_view(self, key, view):
        if view and view not in {"workbench", "files", "reviews", "logs"}:
            raise ValueError("Unknown run view.")
        with self.run_lock(key):
            state, saved, summary = self.saved_view(key)
            run, snapshot = Path(saved["run_path"]), saved["snapshot"]
            if view == "reviews":
                return {"snapshot": snapshot, "reviews": saved["reviews"]}
            if view == "logs":
                return {"snapshot": snapshot, "events": self.timeline(run, saved["events"]),
                        "commands": [{k: row[k] for k in ("id", "kind", "argv", "exit_code", "started_at") if k in row}
                                     for row in saved["commands"]]}

            warnings = list(saved["warnings"])
            nodes = node_observations(run, state, saved["role_data"].get("current_artifact"), warnings, self.record)
            activity = summary["activity"]
            is_verifier = state["role"] == "verifier"
            pending = self.running_commands(run, state, activity) if is_verifier else {}
            live = self.live_files(run, state, activity, nodes["nodes"], pending)
            if view == "files":
                return {"snapshot": snapshot, "files": saved["files"] + live}

            presentation = self.presentation(key, run, state, saved)
            base = saved
            if view == "workbench":
                cached = self._workbenches.get(key)
                if not cached or cached[0] is not saved or cached[1] is not presentation:
                    cached = saved, presentation, workbench_detail(dict(saved, presentation=presentation))
                    self._workbenches[key] = cached
                base = cached[2]
                live = compact_files(live)
            events = self.timeline(run, saved["events"])
            if view == "workbench":
                events = node_events(events)
            role_data = dict(base["role_data"], node_activity=nodes)
            if is_verifier:
                role_data["workflow"] = self.verifier_workflow(key, run, state, saved, warnings)
                role_data["phase_metrics"] = phase_metrics(run, state)
                role_data["phase_clock"] = self.phase_clock(activity, pending)
                # The live view should change only with its observed records.
                del role_data["phase_metrics"]["captured_at"]
                for phase in role_data["phase_metrics"]["steps"]:
                    del phase["running_seconds"]
            return dict(base, run=summary, role_data=role_data,
                        presentation=base.get("presentation", presentation), files=base["files"] + live,
                        events=events, warnings=warnings)

    def node_source(self, key, node, version):
        with self.run_lock(key):
            state, saved, _ = self.saved_view(key)
            run = Path(saved["run_path"])
            display = self.presentation(key, run, state, saved).get("nodes", {}).get(node)
            if display is None:
                raise KeyError("Unknown paper node.")
            payload = node_source_payload(display)
            if payload["version"] != version:
                raise ValueError("The bound Lean snippets changed. Refresh this node.")
            requested = {(s["path"], s["sha256"])
                         for group in ("snippets", "supporting_snippets", "supplemental_snippets")
                         for s in payload[group]}
            paths = {path for path, _ in requested}
            bindings = {f["path"]: f["sha256"] for f in saved["files"] if f["path"] in paths}
            for path, expected in requested:
                if not expected or bindings.get(path) != expected:
                    raise ValueError("Lean snippet source is no longer bound to this version.")
                if digest(safe_path(run, path).read_bytes()) != expected:
                    raise ValueError("Recorded file hash mismatch; refusing to serve changed evidence.")
            return payload

    def verifier_question(self, key, question):
        with self.run_lock(key):
            state, saved, _ = self.saved_view(key)
            if state["role"] != "verifier" or not saved["role_data"].get("current_artifact"):
                raise ChatError("当前任务没有冻结的核验报告。", 404, "report")
            run = Path(saved["run_path"])
            if question["subject"] != saved["role_data"]["current_artifact"]:
                raise ChatError("报告版本已更新。请刷新后继续提问。", 409, "stale")
            if "edit" in question and question["edit"]["subject_sha256"] != saved["role_data"].get("subject_sha256"):
                raise ChatError("修改请求与当前核验报告版本不符。", 409, "stale")
            return evidence_for(run, saved, self.presentation(key, run, state, saved), question)

    def submit_source_edit(self, key, value):
        with self.run_lock(key):
            role, _, run = self.locate(key)
            if role != "verifier":
                raise KeyError("Source edits require a Verifier run.")
            return save_source_edit(run, value, current=lambda _: self.saved_view(key)[1]["role_data"]["current_artifact"])

    def role_data(self, role, workspace, run, state, values, latest, prefix, warnings, read=None):
        read = read or self.record
        def current(predicate):
            return next(((aid, v) for aid, v in reversed(values) if predicate(v)), (None, latest or {}))
        def exported(aid):
            if not latest or not state.get("exports") or aid not in state.get("artifacts", {}):
                return False
            export = read(safe_path(run, prefix + "/manifest.json"), state["exports"][-1]["manifest_sha256"])
            if role == "verifier" and export.get("subject_id") != aid:
                return False
            return state["artifacts"][aid]["sha256"] == export.get("subject_sha256")
        if role == "collector":
            problems = []
            try:
                catalog = read(safe_path(workspace, "problems.json"))
                for item in catalog.get("problems", []):
                    try:
                        value = read(safe_path(workspace, item["path"]), item.get("sha256"))
                        problems.append(value.get("problem", value))
                    except (OSError, ValueError, KeyError) as exc:
                        warnings.append("问题记录：" + str(exc))
            except FileNotFoundError:
                pass
            except (OSError, ValueError, TypeError) as exc:
                warnings.append(str(exc))
            aid, candidate = current(lambda v: "question" in v or isinstance(v.get("problem"), dict))
            candidate = candidate.get("problem", candidate)
            try:
                searches = read(safe_path(workspace, "search-record.json"))
            except (OSError, ValueError):
                searches = {}
            return {"problems": problems, "candidate": candidate,
                    "sources": candidate.get("sources", []), "searches": searches,
                    "current_artifact": aid, "current_is_exported": exported(aid)}
        if role == "prover":
            aid, candidate = current(lambda v: "claims" in v and "target_statement" in v)
            if not candidate:
                names = list(state.get("input", {}).get("files", {}))
                if len(names) == 1:
                    name = names[0]
                    info = state["input"]["files"][name]
                    path = safe_path(run, "input/" + name)
                    raw = path.read_bytes()
                    if digest(raw) != info["sha256"]:
                        raise ValueError("Frozen target hash mismatch.")
                    if path.suffix.lower() in {".txt", ".md"}:
                        candidate = {"target_statement": raw.decode("utf-8")[:20000]}
                    elif path.suffix.lower() == ".json":
                        value = json.loads(raw)
                        value = value.get("problem", value)
                        candidate = {"target_statement": value.get("statement", value.get("question", {}).get("statement", ""))}
            return {"candidate": candidate, "versions": [{"id": aid, "summary": v.get("summary", ""),
                      "complete": v.get("complete", False), "claim_count": len(v.get("claims", [])), "candidate": v}
                     for aid, v in values if "claims" in v and "target_statement" in v],
                    "current_artifact": aid, "current_is_exported": exported(aid)}
        if role == "verifier":
            from research import change_impact, verifier_evidence
            from verification_evidence import SCHEMA as SOURCE_SCHEMA, enabled, review_evidence
            from verification_impact import SCHEMA as IMPACT_SCHEMA, SPLIT_SCHEMA, assess_review
            from verification_interface import DECISION, RECORD_KINDS, workbench_interfaces
            from verification_workflow import Workflow, selection

            aid, report = next(((aid, value) for aid, value in reversed(values)
                                if state["artifacts"][aid]["kind"] != "review" and is_report(value)),
                               (None, latest or {}))
            readable = dict(values)
            workflow = None
            if selection(state) is not None:
                try:
                    flow = Workflow(run, state, read=readable.__getitem__, read_scope=read, fallback=aid)
                    workflow = flow.workbench()
                    aid, report = flow.report, readable[flow.report]
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    warnings.append("流程证据无法读取：" + str(exc))
            if isinstance(report.get("nodes"), list) and all(isinstance(node, dict) for node in report["nodes"]):
                report = {**report, "nodes": sorted(report["nodes"],
                                                   key=lambda node: source_order(node, str(node.get("id", ""))))}
            task, task_error = None, None
            try:
                task = read_task(run, state, read)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                task_error = str(exc)
                warnings.append("冻结的核验任务无法读取：" + task_error)
            is_exported = task_error is None and exported(aid)
            impact, impact_path, evidence, evidence_path = None, None, None, None
            source_review, revision_review = None, None
            delivery = {}
            verified_interfaces = []
            if is_exported:
                try:
                    manifest = read(safe_path(run, prefix + "/manifest.json"), state["exports"][-1]["manifest_sha256"])
                    verified_interfaces = manifest.get("assessment", {}).get("interface_checks", [])
                    if manifest.get("delivery"):
                        delivery["delivery"] = manifest["delivery"]
                        mappings = reviewed_mappings(manifest.get("assessment", {}), manifest["delivery"].get("status"))
                        if mappings:
                            delivery["reviewed_source_mappings"] = mappings
                        for key, name in (("acceptance_path", "acceptance.json"), ("reproduction_path", "reproduction.json"),
                                          ("reproduction_check_path", "reproduction-check.json"),
                                          ("lean_zip", "lean-project.zip")):
                            if name in manifest["files"]:
                                delivery[key] = prefix + "/" + name
                    info = manifest["files"].get("change-impact.json")
                    if info:
                        path = prefix + "/change-impact.json"
                        data = read(safe_path(run, path), info["sha256"])
                        if (data["schema_version"] not in {IMPACT_SCHEMA, SPLIT_SCHEMA}
                                or data["after"]["subject_id"] != aid
                                or data["after"]["subject_sha256"] != state["artifacts"][aid]["sha256"]):
                            raise ValueError("Revision comparison does not match the current report.")
                        if data["status"] != "no_baseline" or data["schema_version"] == SPLIT_SCHEMA:
                            impact, impact_path = data, path
                    source = manifest["files"].get("source-evidence.json")
                    if source:
                        path = prefix + "/source-evidence.json"
                        data = read(safe_path(run, path), source["sha256"], byte_limit=None)
                        if data["schema_version"] != SOURCE_SCHEMA or data["input_sha256"] != state["input"]["sha256"]:
                            raise ValueError("Source evidence does not match the selected input.")
                        if task and data.get("verification_task") != task:
                            raise ValueError("Source evidence does not match the frozen Verifier task.")
                        evidence, evidence_path = data, path
                    elif task:
                        raise ValueError("Current export is missing its frozen Verifier task evidence.")
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    warnings.append("当前证据无法读取：" + str(exc))
                    if task:
                        is_exported = False
                        delivery = {}
            elif aid and task_error is None and enabled(state, report):
                try:
                    version = (aid, state["exports"][-1]["manifest_sha256"] if state["exports"] else None)
                    cached = self._verifier_evidence.get(run)
                    if cached is None or cached[0] != version:
                        evidence, context = verifier_evidence(
                            run, state, report, final=bool(report.get("project_artifact")))
                        if "source_registry" in report:
                            impact = change_impact(run, state, aid, report=report, evidence=evidence, context=context)
                        self._verifier_evidence[run] = version, evidence, impact
                    else:
                        _, evidence, impact = cached
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    warnings.append("当前登记或改动证据无法读取：" + str(exc))
            if aid and task_error is None and (evidence or impact):
                for review_id, review in reversed(values):
                    record = state["artifacts"][review_id]
                    if record["kind"] != "review":
                        continue
                    meta = record.get("metadata", {})
                    bound = meta.get("subject_id")
                    applies = (bound == aid or (review_id == report.get("step5_review_id")
                                               and bound == report.get("step5_checks_artifact")))
                    subject_record = state["artifacts"].get(bound, {})
                    if (not applies or not subject_record
                            or meta.get("subject_sha256") != subject_record["sha256"]
                            or meta.get("input_sha256") != state["input"]["sha256"]
                            or record["producer_session_id"] == subject_record.get("producer_session_id")):
                        continue
                    source = review.get("source_evidence_review")
                    if (source_review is None and evidence and isinstance(source, dict)
                            and source.get("evidence_sha256") == evidence["sha256"]):
                        source_review = review_evidence(evidence, review)
                    if (source_review is None and evidence and evidence["phase"] == "inventory"
                            and bound == aid and meta.get("verdict") == "passed"):
                        from verification_contract import graph_review_scope, validate_graph_review

                        if graph_review_scope(evidence):
                            try:
                                validate_graph_review(evidence, review)
                            except (ValueError, KeyError, TypeError):
                                continue
                            edition = evidence["contract"]["edition"]
                            if edition:
                                source_review = {"contract": {"edition": {edition["artifact"]: {
                                    "decision": review["inventory_contract"]["edition_decision"],
                                    "pages": [row["page"] for row in edition["pages"]],
                                    "reason": review["summary"],
                                }}}}
                    revision = review.get("change_impact_review")
                    if (revision_review is None and impact and bound == aid and isinstance(revision, dict)
                            and revision.get("impact_sha256") == impact["sha256"]):
                        revision_review = assess_review(impact, review)
                    if (not evidence or source_review is not None) and (not impact or revision_review is not None):
                        break
            if aid and task_error is None:
                accepted = next(((identifier, value) for identifier, value in reversed(values)
                                 if (state["artifacts"][identifier]["kind"] == "verifier-acceptance"
                                     and value.get("subject") == aid
                                     and value.get("subject_sha256") == state["artifacts"][aid]["sha256"]
                                     and value.get("input_sha256") == state["input"]["sha256"]
                                     and value.get("rules_sha256") == state["rules"]["sha256"])), None)
                if accepted:
                    identifier, value = accepted
                    item = state["artifacts"][identifier]
                    delivery["acceptance_path"] = item["path"] + "/" + next(iter(item["files"]))
                    delivery["acceptance_status"] = value["status"]
                    delivery["acceptance_blockers"] = value.get("assessment", {}).get("formalization_blockers")
                    mappings = reviewed_mappings(value.get("assessment", {}), value["status"])
                    if mappings:
                        delivery["reviewed_source_mappings"] = mappings
                    if "manuscript_review" in value.get("assessment", {}):
                        delivery["manuscript_review"] = value["assessment"]["manuscript_review"]
            interfaces = {}
            graph_id = report.get("source_graph_artifact", aid)
            if isinstance(graph_id, str):
                try:
                    graph = readable.get(graph_id, {})
                    for record_id, entry in state["artifacts"].items():
                        meta = entry.get("metadata", {})
                        if entry["kind"] in RECORD_KINDS and meta.get("graph") == graph_id:
                            if record_id not in readable or (entry["kind"] == DECISION and
                                    any(meta.get(key) not in readable for key in ("review", "translation"))):
                                raise ValueError("冻结的主干记录或审查证据无法读取。")
                    interfaces = workbench_interfaces(state, graph_id, graph, report.get("project_artifact"),
                                                      verified=verified_interfaces if is_exported else (),
                                                      draft=None if is_exported else (run, report),
                                                      audit_reader=self.interface_audit)
                    if interfaces:
                        report = {**report, "nodes": [
                            (node | interfaces.get(node["id"], {}).get("mapping", {}))
                            if not node.get("lean_declarations") else node for node in report["nodes"]
                        ]}
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    warnings.append("主干证据：" + str(exc))
            return {"report": report, "html": prefix + "/report.html" if prefix else None,
                    **delivery,
                    "workflow": workflow,
                    "interfaces": interfaces,
                    "interface_workflow": bool(interfaces) or (not state.get("synthetic")
                        and "verification_interface.py" in state.get("rules", {}).get("files", {})),
                    "correspondence": prefix + "/correspondence.json" if prefix else None,
                    "change_impact": impact, "change_impact_path": impact_path,
                    "source_evidence": display_source_evidence(evidence) if evidence_path else evidence,
                    "source_evidence_path": evidence_path,
                    "source_review": source_review, "revision_review": revision_review,
                    "verification_task": task, "verification_task_error": task_error,
                    "current_artifact": aid, "subject_sha256": state["artifacts"].get(aid, {}).get("sha256"),
                    "current_is_exported": is_exported}
        aid, delivery = current(lambda v: "requirements" in v)
        packet = delivery.get("delivery_packet_artifact")
        packet_record = state.get("artifacts", {}).get(packet, {})
        base = packet_record.get("path", "")
        delivered = {name: base + "/" + name for name in delivery.get("delivery_packet_files", delivery.get("delivered_files", {})) if base}
        return {"delivery": delivery, "delivered": delivered, "current_artifact": aid,
                "current_is_exported": exported(aid)}

    def file(self, key, relative, *, verify=True):
        # A committed file is identified by the validated run snapshot and its
        # digest. Dynamic file inventory still uses the workbench lock in run_view.
        _, _, run, state = self.state(key)
        path = safe_path(run, relative)
        folder, _, remainder = relative.partition("/")
        ident, _, member = remainder.partition("/")
        info, group = None, None
        if folder == "input":
            info, group = state["input"]["files"].get(remainder), "input"
        elif folder == "artifacts":
            artifact = state["artifacts"].get(ident, {})
            if artifact.get("path") == f"artifacts/{ident}":
                info, group = artifact["files"].get(member), "evidence"
        elif folder == "exports" and state["exports"]:
            export = state["exports"][-1]
            if export["path"] == f"exports/{ident}":
                manifest = self.record(
                    safe_path(run, export["path"] + "/manifest.json"), export["manifest_sha256"])
                info, group = manifest["files"].get(member), "export"
        if info is not None:
            item = file_record(relative, file_version(path), group, info.get("sha256"))
        else:
            files = self.run_view(key, "files")["files"]
            item = next((f for f in files if f["path"] == relative), None)
        if item is None:
            raise KeyError("File is not in the run's display manifest.")
        if verify and item.get("sha256") and digest(path.read_bytes()) != item["sha256"]:
            raise ValueError("Recorded file hash mismatch; refusing to serve changed evidence.")
        return path, item

    def offline_report(self, key, relative):
        with self.run_lock(key):
            state, saved, _ = self.saved_view(key)
            role = saved["role_data"]
            if state["role"] != "verifier" or not role["current_is_exported"] or relative != role["html"]:
                raise KeyError("当前版本暂无可下载的离线报告。")
            item = next((row for row in saved["files"] if row["path"] == relative
                         and row["group"] == "export" and row["sha256"]), None)
            if not item:
                raise KeyError("当前导出缺少已登记的 report.html。")
            run = Path(saved["run_path"])
            export = state["exports"][-1]
            prefix = export["path"]
            manifest = self.record(safe_path(run, prefix + "/manifest.json"), export["manifest_sha256"])
            if (manifest["run_id"] != state["id"] or manifest["input_sha256"] != state["input"]["sha256"]
                    or manifest["subject_sha256"] != state["artifacts"][role["current_artifact"]]["sha256"]):
                raise ValueError("导出与当前论文版本不一致。")
            raw = frozen_bytes(run, item, limit=item["bytes"])
            if MODULES_TAG.encode() in raw:
                return raw

        # Render older exports from their frozen state and recorded assessment.
        # The download leaves the saved export and the current run untouched.
        def archived_json(name, *, optional=False):
            if optional and name not in manifest["files"]:
                return None
            byte_limit = None if name == "source-evidence.json" else DISPLAY_RECORD_BYTES
            return self.record(safe_path(run, prefix + "/" + name), manifest["files"][name]["sha256"],
                               byte_limit=byte_limit)

        frozen = archived_json("run-record.json")
        subject = manifest["subject_id"]
        if frozen["artifacts"][subject]["sha256"] != manifest["subject_sha256"]:
            raise ValueError("归档的论文检查点与导出不一致。")
        report = json_artifact(run, frozen["artifacts"][subject], self.record)
        index = archived_json("correspondence.json")
        evidence = archived_json("source-evidence.json", optional=True)
        impact = archived_json("change-impact.json", optional=True)
        return build_offline_report(run, frozen, subject, report, saved["assessment"], index, evidence, impact).encode("utf-8")

    def pdf_info(self, key, relative):
        path, item = self.file(key, relative, verify=False)
        if path.suffix.lower() != ".pdf":
            raise ValueError("Choose a PDF file.")
        if not shutil.which("pdfinfo") or not shutil.which("pdftoppm"):
            raise ValueError("PDF image preview needs Poppler (pdfinfo and pdftoppm). The original PDF remains downloadable.")
        with path.open("rb") as stream:
            raw = stream.read(100 * 1024 * 1024 + 1)
        if len(raw) > 100 * 1024 * 1024:
            raise ValueError("PDF image preview is limited to 100 MB; download the full PDF.")
        sha = digest(raw)
        if item.get("sha256") and sha != item["sha256"]:
            raise ValueError("Recorded PDF hash mismatch; refusing to serve changed evidence.")
        cache = self.preview_root / sha
        with self.lock:
            lock = self._pdf_locks.setdefault(sha, threading.Lock())
        with lock:
            cache.mkdir(parents=True, exist_ok=True)
            source = cache / "source.pdf"
            if not source.exists():
                source.write_bytes(raw)
            info_path = cache / "info.json"
            info = read_json(info_path) if info_path.is_file() else {}
            if "page_sizes" not in info:
                try:
                    count, sizes = pdf_page_geometry(source)
                except (subprocess.SubprocessError, OSError) as exc:
                    raise ValueError("Unable to render this PDF; the original is still available.") from exc
                info = {"pages": count, "sha256": sha, "page_sizes": sizes}
                from telemetry import atomic_json
                atomic_json(info_path, info)
        return info, cache, lock

    def pdf_page(self, key, relative, number, version=None):
        info, cache, lock = self.pdf_info(key, relative)
        if version and info["sha256"] != version:
            raise ValueError("PDF source version changed.")
        if not 1 <= number <= info["pages"]:
            raise ValueError("Invalid PDF page number.")
        target = cache / ("page-" + str(number) + ".jpg")
        with lock:
            if not target.is_file():
                try:
                    subprocess.run(["pdftoppm", "-f", str(number), "-l", str(number),
                                    "-scale-to", "1400", "-jpeg", "-singlefile",
                                    str(cache / "source.pdf"), str(target.with_suffix(""))],
                                   capture_output=True, timeout=25, check=True)
                except (subprocess.SubprocessError, OSError) as exc:
                    raise ValueError("PDF page preview failed; the original is still downloadable.") from exc
        return target

    def node_statement_image(self, key, node_id, part, version=None):
        detail = self.detail(key)
        view = detail.get("presentation", {}).get("nodes", {}).get(node_id, {})
        regions = view.get("regions", [])
        if not 0 <= part < len(regions):
            raise ValueError("No exact PDF statement region for this node.")
        region = regions[part]
        if version and version != view.get("pdf_sha256"):
            raise ValueError("PDF source version changed.")
        info, cache, lock = self.pdf_info(key, view["pdf_file"])
        if info["sha256"] != view.get("pdf_sha256"):
            raise ValueError("PDF source version changed.")
        box = region["box"]
        if not all(isinstance(value, (int, float)) and 0 <= value <= 10000 for value in box) or min(box[2:]) <= 0:
            raise ValueError("Invalid statement region.")
        token = digest(json.dumps(region, sort_keys=True).encode())[:24]
        target = cache / ("statement-" + token + ".png")
        with lock:
            if not target.is_file():
                x, y, width, height = [round(value * 2) for value in box]
                try:
                    subprocess.run(["pdftoppm", "-f", str(region["page"]), "-l", str(region["page"]),
                                    "-r", "144", "-x", str(x), "-y", str(y), "-W", str(width), "-H", str(height),
                                    "-png", "-singlefile", str(cache / "source.pdf"), str(target.with_suffix(""))],
                                   capture_output=True, timeout=25, check=True)
                except (OSError, subprocess.SubprocessError) as exc:
                    raise ValueError("Unable to render this exact PDF statement region.") from exc
        return target


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, store, verifier_ai=None):
        self.store = store
        self.verifier_ai = verifier_ai
        self.stopping = threading.Event()
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if args and str(args[1:2]) and getattr(self.server, "verbose", False):
            super().log_message(fmt, *args)

    def headers_safe(self, content_type, length=None, *, sandbox=False, offline_report=False):
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if offline_report:
            self.send_header("Content-Security-Policy", "sandbox allow-scripts allow-downloads; " + READER_POLICY)
        elif sandbox:
            self.send_header("Content-Security-Policy", "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:;")
        else:
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; connect-src 'self'; frame-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'self'")
        if length is not None:
            self.send_header("Content-Length", str(length))

    def json(self, value, status=200):
        data = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.headers_safe("application/json; charset=utf-8", len(data))
        self.end_headers()
        self.wfile.write(data)

    def allowed_host(self):
        port = self.server.server_address[1]
        allowed = {"127.0.0.1:" + str(port), "localhost:" + str(port)}
        if self.headers.get("Host") not in allowed:
            return False
        origin = self.headers.get("Origin")
        return not origin or origin in {"http://" + host for host in allowed}

    def do_POST(self):
        self.close_connection = True
        path = urlsplit(self.path).path
        question = re.fullmatch(r"/api/runs/(verifier-[a-f0-9]{20})/ask", path)
        if question:
            self.ask_verifier(question[1])
            return
        source_edit = re.fullmatch(r"/api/runs/(verifier-[a-f0-9]{20})/source-edits", path)
        if source_edit:
            self.submit_source_edit(source_edit[1])
            return
        if path != "/api/writer-memory/revoke":
            self.json({"error": "The observer has no research mutation endpoints."}, 405)
            return
        if not self.allowed_host() or self.headers.get("Origin") != "http://" + self.headers.get("Host", ""):
            self.json({"error": "Use the local Writer workbench origin."}, 403)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096 or self.headers.get_content_type() != "application/json":
                raise ValueError("Provide one preference ID as JSON.")
            value = json.loads(self.rfile.read(length))
            if (not isinstance(value, dict) or set(value) != {"preference"}
                    or not isinstance(value["preference"], str)
                    or not re.fullmatch(r"PREF-[0-9a-f]{20}", value["preference"])):
                raise ValueError("Expected a Writer preference ID.")
            self.json(revoke_writer_preference(self.server.store.author_memory_profile, value["preference"]))
        except (ValueError, TypeError) as exc:
            self.json({"error": str(exc)}, 422)
        except OSError as exc:
            self.json({"error": str(exc)}, 500)

    def submit_source_edit(self, key):
        from research import unique_json_object

        if not self.allowed_host() or self.headers.get("Origin") != "http://" + self.headers.get("Host", ""):
            self.json({"error": "请从本机 Verifier 工作台提交审查编辑。"}, 403)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= SOURCE_EDIT_LIMIT or self.headers.get_content_type() != "application/json":
                raise ValueError("审查编辑需要一份有效的 JSON。")
            value = json.loads(self.rfile.read(length), object_pairs_hook=unique_json_object)
            self.json(self.server.store.submit_source_edit(key, value), 201)
        except StaleEdit as exc:
            self.json({"error": str(exc)}, 409)
        except (ValueError, TypeError, OSError, KeyError, subprocess.SubprocessError) as exc:
            self.json({"error": str(exc)}, 422)

    def ask_verifier(self, key):
        if not self.allowed_host() or self.headers.get("Origin") != "http://" + self.headers.get("Host", ""):
            self.json({"error": "请从本机 Verifier 页面提问。", "code": "origin"}, 403)
            return
        chat = self.server.verifier_ai
        if chat is None:
            self.json({"error": "本机工作台的 Codex 问答尚未启用。", "code": "unavailable"}, 503)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_REQUEST_BYTES or self.headers.get_content_type() != "application/json":
                raise ValueError("问题格式无效或近期对话过长。")
            question = request_body(json.loads(self.rfile.read(length)))
        except (ValueError, TypeError):
            self.json({"error": "问题格式无效或近期对话过长。", "code": "request"}, 422)
            return
        try:
            context, evidence = self.server.store.verifier_question(key, question)
            answer = chat.ask(context, evidence, question["messages"])
            self.json({**answer, "subject": question["subject"], "node": question["node"],
                       "subject_sha256": context["subject_sha256"]})
        except ChatError as exc:
            self.json({"error": str(exc), "code": exc.code}, exc.status)
        except KeyError:
            self.json({"error": "找不到这份核验报告或对应证据。", "code": "evidence"}, 404)
        except (OSError, ValueError, TypeError):
            self.json({"error": "当前版本的证据无法读取。请核对归档或刷新页面。", "code": "evidence"}, 422)

    def do_GET(self):
        if not self.allowed_host():
            self.json({"error": "Use the local dashboard origin."}, 403)
            return
        parsed = urlsplit(self.path)
        path, query = unquote(parsed.path), parse_qs(parsed.query)
        try:
            if path == "/api/health":
                self.json({"ok": True, "service": "pmr-live-workbenches", "read_only": False, "source_review_edits": True,
                           "writer_memory_revocation": True, "verifier_ai": self.server.verifier_ai is not None})
            elif path == "/api/verifier-ai/account":
                chat = self.server.verifier_ai
                if chat is None:
                    self.json({"mode": "disabled"})
                else:
                    account = getattr(chat, "account", None)
                    self.json(account() if account else {"mode": "unavailable"})
            elif path == "/api/writer-memory":
                self.json(writer_memory_view(self.server.store.author_memory_profile))
            elif path == "/api/overview":
                self.json(self.server.store.overview())
            elif path == "/api/problems":
                self.json(self.server.store.problem_catalog())
            elif path == "/api/events":
                self.events()
            elif path.startswith("/files/"):
                parts = path.strip("/").split("/", 2)
                if len(parts) != 3:
                    raise KeyError("Unknown file.")
                if query.get("offline") == ["1"]:
                    report = self.server.store.offline_report(parts[1], parts[2])
                    self.send_response(200)
                    self.headers_safe("text/html; charset=utf-8", len(report), offline_report=True)
                    self.send_header("Content-Disposition", 'attachment; filename="report.html"')
                    self.end_headers()
                    self.wfile.write(report)
                else:
                    file, item = self.server.store.file(parts[1], parts[2])
                    offline_report = (parts[1].startswith("verifier-") and item["group"] == "export" and
                                      re.fullmatch(r"exports/EXPORT-[^/]+/report\.html", item["path"]) is not None)
                    self.serve_file(file, download=query.get("download") == ["1"], offline_report=offline_report)
            elif path.startswith("/api/runs/"):
                parts = path.strip("/").split("/")
                if len(parts) == 3:
                    self.json(self.server.store.run_view(parts[2], query.get("view", [None])[0]))
                elif len(parts) == 4 and parts[3] == "monitor":
                    self.json(self.server.store.verifier_monitor(parts[2]))
                elif len(parts) == 4 and parts[3] == "monitor-log":
                    self.json(self.server.store.verifier_monitor_log(parts[2], query.get("command", [""])[0]))
                elif len(parts) == 4 and parts[3] == "node-source":
                    self.json(self.server.store.node_source(parts[2], query.get("node", [""])[0],
                                                           query.get("version", [""])[0]))
                elif len(parts) == 4 and parts[3] in {"source-edits", "source-edit-draft"}:
                    role, _, run, state = self.server.store.state(parts[2])
                    if role != "verifier":
                        raise KeyError("Source edits require a Verifier run.")
                    if parts[3] == "source-edits":
                        self.json({"edits": list_edits(run, state, query.get("node", [None])[0])})
                    else:
                        self.json(source_edit_draft(run, state, [query.get("edit", [""])[0]]))
                elif len(parts) == 4 and parts[3] == "node-statement-image":
                    self.serve_file(self.server.store.node_statement_image(
                        parts[2], query.get("node", [""])[0], int(query.get("part", ["0"])[0]),
                        query.get("version", [None])[0]))
                elif len(parts) == 4 and parts[3] in {"pdf-info", "pdf-page"}:
                    relative = query.get("path", [""])[0]
                    if parts[3] == "pdf-info":
                        info, _, _ = self.server.store.pdf_info(parts[2], relative)
                        self.json(info)
                    else:
                        page = self.server.store.pdf_page(parts[2], relative, int(query.get("page", ["1"])[0]),
                                                          query.get("version", [None])[0])
                        self.serve_file(page)
                elif len(parts) == 4 and parts[3] in {"file", "text"}:
                    file, item = self.server.store.file(parts[2], query.get("path", [""])[0])
                    if parts[3] == "text":
                        with file.open("rb") as stream:
                            if query.get("tail") == ["1"]:
                                stream.seek(max(0, file.stat().st_size - 250000))
                            raw = stream.read(250001)
                        self.json({"text": raw[:250000].decode("utf-8", errors="replace"),
                                   "truncated": file.stat().st_size > 250000,
                                   "tail": query.get("tail") == ["1"], "path": item["path"]})
                    else:
                        self.serve_file(file, download=query.get("download") == ["1"])
                else:
                    self.json({"error": "Unknown endpoint."}, 404)
            elif path == "/" or path.strip("/") in ROLES:
                self.serve_file(WEB / "index.html")
            elif path.startswith("/assets/"):
                self.serve_file(safe_path(WEB, path[len("/assets/"):]))
            elif path == "/favicon.ico":
                self.send_response(204)
                self.headers_safe("image/x-icon", 0)
                self.end_headers()
            else:
                self.json({"error": "Not found."}, 404)
        except (KeyError, FileNotFoundError) as exc:
            self.json({"error": str(exc)}, 404)
        except (ValueError, TypeError) as exc:
            self.json({"error": str(exc)}, 422)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except OSError as exc:
            self.json({"error": str(exc)}, 500)

    def serve_file(self, path, download=False, *, offline_report=False):
        if not path.is_file():
            raise FileNotFoundError("No such file.")
        size = path.stat().st_size
        start, end = 0, size - 1
        byte_range = self.headers.get("Range")
        status = 200
        if byte_range:
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", byte_range)
            if not match:
                self.send_response(416)
                self.headers_safe("text/plain", 0)
                self.send_header("Content-Range", "bytes */" + str(size))
                self.end_headers()
                return
            start = int(match.group(1))
            end = min(end, int(match.group(2))) if match.group(2) else end
            if start > end or start >= size:
                self.send_response(416)
                self.headers_safe("text/plain", 0)
                self.send_header("Content-Range", "bytes */" + str(size))
                self.end_headers()
                return
            status = 206
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix in TEXT:
            mime = "text/plain; charset=utf-8"
        self.send_response(status)
        self.headers_safe(mime, max(0, end - start + 1),
                          sandbox=not path.is_relative_to(WEB), offline_report=offline_report)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Disposition", ("attachment" if download else "inline") + "; filename*=UTF-8''" + quote(path.name))
        if status == 206:
            self.send_header("Content-Range", "bytes " + str(start) + "-" + str(end) + "/" + str(size))
        self.end_headers()
        with path.open("rb") as stream:
            stream.seek(start)
            left = end - start + 1
            while left > 0:
                data = stream.read(min(65536, left))
                if not data:
                    break
                self.wfile.write(data)
                left -= len(data)

    def events(self):
        self.send_response(200)
        self.headers_safe("text/event-stream; charset=utf-8")
        self.send_header("Connection", "close")
        self.end_headers()
        previous = self.headers.get("Last-Event-ID", "")
        last = 0
        try:
            while not self.server.stopping.is_set():
                revision = self.server.store.revision()
                if revision != previous:
                    self.wfile.write(("id: " + revision + "\nevent: revision\ndata: " +
                                      json.dumps({"revision": revision}) + "\n\n").encode())
                    previous = revision
                elif time.monotonic() - last > 10:
                    self.wfile.write(b": heartbeat\n\n")
                self.wfile.flush()
                last = time.monotonic() if revision != previous or time.monotonic() - last > 10 else last
                self.server.stopping.wait(1)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        self.close_connection = True


def parse_workspaces(args):
    result = {role: [ROOT / "projects" / role / "workspace"] for role in ROLES}
    if args.config.is_file():
        saved = read_json(args.config)
        if saved.get("schema_version") != "pmr-dashboard/1":
            raise ValueError("Unsupported dashboard configuration.")
        for role in ROLES:
            paths = saved.get("workspaces", {}).get(role, [])
            if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
                raise ValueError("Configured workspaces must be path lists.")
            result[role].extend(Path(p).expanduser().resolve() for p in paths)
    for mapping in args.workspace:
        role, sep, path = mapping.partition("=")
        if not sep or role not in ROLES or not path.strip():
            raise ValueError("Use --workspace ROLE=/absolute/workspace.")
        result[role].append(Path(path).expanduser().resolve())
    for file in args.case:
        stage = read_json(Path(file).expanduser())
        for role in ROLES:
            if role in stage and stage[role].get("run"):
                run = Path(stage[role]["run"]).expanduser().resolve()
                if run.parent.name != "runs":
                    raise ValueError("Case run must have a runs/ parent.")
                result[role].append(run.parent.parent)
    if args.run:
        run = Path(args.run).expanduser().resolve()
        if run.parent.name != "runs":
            raise ValueError("Use --run with an existing runs/<run-id> directory.")
        state = read_json(safe_path(run, "run.json"))
        role = state.get("role")
        if role not in ROLES:
            raise ValueError("Unknown role in the selected run.")
        read_run_record(run, role)
        result[role].append(run.parent.parent)
    return result


def main(argv=None, default_role=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--workspace", action="append", default=[])
    parser.add_argument("--case", action="append", default=[], help="Attach the four workspaces of a stage-record.json read-only")
    parser.add_argument("--run", help="Attach and open this exact runs/<run-id> directory, preserving its problem context")
    parser.add_argument("--role", choices=ROLES, default=default_role)
    parser.add_argument("--config", type=Path, default=ROOT / ".runtime/dashboard.json")
    parser.add_argument("--author-memory-profile", type=Path, default=WRITER_MEMORY_PROFILE,
                        help="Writer preference profile attached to this local workbench")
    parser.add_argument("--save-config", action="store_true", help="Remember attached workspace paths locally")
    parser.add_argument("--no-verifier-ai", action="store_true", help="Disable the Codex reader chat")
    parser.add_argument("--codex-home", type=Path, help="Use this locally authenticated Codex profile for reader chat")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("Invalid port.")
    try:
        store = Store(parse_workspaces(args), author_memory_profile=args.author_memory_profile)
        server = Server(("127.0.0.1", args.port), store,
                        verifier_ai=None if args.no_verifier_ai else CodexChat.discover(args.codex_home))
        if args.save_config:
            from telemetry import atomic_json
            atomic_json(args.config, {"schema_version": "pmr-dashboard/1",
                                     "workspaces": {r: list(map(str, p)) for r, p in store.workspaces.items()}})
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    base = "http://127.0.0.1:" + str(server.server_address[1])
    selected_path = "/" + args.role + "/" if args.role else "/"
    if args.run:
        selected_run = Path(args.run).expanduser().resolve()
        selected_role = read_run_record(selected_run, read_json(selected_run / "run.json")["role"])["role"]
        selected_key = next(key for key, (_, _, path) in store.discover().items() if path == selected_run)
        selected_path = "/" + selected_role + "/?run=" + selected_key
    print("Local: " + base + selected_path, flush=True)
    for role in ROLES:
        print(role + ": " + base + "/" + role + "/", flush=True)
    try:
        server.serve_forever(poll_interval=.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.stopping.set()
        server.server_close()


if __name__ == "__main__":
    main()
