#!/usr/bin/env python3
"""Deterministic records for native Codex research; no model/API orchestration."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
from verification_task import (PROOF_ROUTES, SCOPES, TASK_FILE, TASK_SCHEMA, is_report,
                               read_task, resume_prompt, task_options)

ROLES = ("collector", "prover", "verifier", "writer")
SCHEMA = "pmr-codex/1"
SKIP = {".git", ".lake", ".venv", "node_modules", "__pycache__", ".DS_Store",
        ".runtime", "workspace", ".env", "auth.json"}
MANUSCRIPT_EXTENSIONS = {".tex", ".bib", ".sty", ".cls", ".bst", ".tikz"}
REPORT_FREEZE_EVENTS = {"checkpoint_saved", "round_saved", "step6-subject_saved"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":")) + "\n").encode()


def sha(value):
    return hashlib.sha256(value).hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def serialized(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def save(path, value, *, exclusive=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = serialized(value)
    if exclusive:
        with path.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        return
    fd, name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def ident(prefix):
    return prefix + "-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:10]


def valid_id(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", value),
            "Use a nonempty stable ID without path separators.")
    return value


def session_id(value):
    value = value or os.environ.get("CODEX_THREAD_ID")
    require(value and value.strip(), "Pass --session with the actual Codex thread/agent ID.")
    return value.strip()


@contextmanager
def locked(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def file_stamp(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@lru_cache(maxsize=32768)
def frozen_file_digest(path, stamp):
    with path.open("rb") as stream:
        require(file_stamp(os.fstat(stream.fileno())) == stamp,
                f"File changed while freezing evidence: {path}")
        return hashlib.file_digest(stream, "sha256").hexdigest()


def manifest(directory):
    directory = Path(directory)
    result = {}
    for path in sorted(directory.rglob("*")):
        require(not path.is_symlink(), f"Unexpected symlink in frozen evidence: {path}")
        if path.is_file():
            before = path.stat(follow_symlinks=False)
            stamp = file_stamp(before)
            digest = frozen_file_digest(path, stamp)
            require(file_stamp(path.stat(follow_symlinks=False)) == stamp,
                    f"File changed while freezing evidence: {path}")
            result[path.relative_to(directory).as_posix()] = {"sha256": digest, "bytes": before.st_size}
    return result


def copy_archive_file(source, destination):
    """Keep independent archive copies without duplicating large files on APFS."""
    source_path, target_path = Path(source), Path(destination)
    if sys.platform == "darwin" and source_path.stat().st_size >= 16 * 1024 * 1024:
        # macOS cp falls back to copying bytes on filesystems without clone support.
        subprocess.run(["/bin/cp", "-c", "-p", str(source_path.absolute()), str(target_path.absolute())],
                       check=True, capture_output=True)
        return destination
    return shutil.copy2(source, destination)


def manifest_path(name):
    return (isinstance(name, str) and "\\" not in name and "\0" not in name
            and all(part not in {"", ".", ".."} for part in name.split("/")))


def unique_json_object(pairs):
    value = {}
    for key, item in pairs:
        require(key not in value, f"Duplicate JSON key: {key}")
        value[key] = item

    return value


def verify_bundle(bundle, expected_manifest_sha256=None):
    """Check a native export against its own manifest and an optional prior digest."""
    base = Path(bundle).expanduser().resolve()
    require(base.is_dir(), f"Choose the directory containing manifest.json: {base}")
    path = base / "manifest.json"
    require(path.is_file() and not path.is_symlink(), "Bundle needs an ordinary manifest.json file.")
    raw = path.read_bytes()
    digest = sha(raw)
    if expected_manifest_sha256 is not None:
        require(digest == expected_manifest_sha256, "Bundle manifest SHA-256 does not match the expected version.")
    declared = json.loads(raw, object_pairs_hook=unique_json_object)
    require(isinstance(declared, dict) and declared.get("schema_version") == SCHEMA,
            f"Bundle manifest must use {SCHEMA}.")
    files = declared.get("files")
    require(isinstance(files, dict) and files, "Bundle manifest needs a nonempty file map.")
    for name, record in files.items():
        require(manifest_path(name) and name != "manifest.json", f"Invalid bundle file path: {name}")
        require(isinstance(record, dict) and set(record) == {"sha256", "bytes"}
                and isinstance(record["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", record["sha256"])
                and type(record["bytes"]) is int and record["bytes"] >= 0,
                f"Invalid SHA-256 or size in bundle manifest: {name}")
    for directory, field in (("input", "input_sha256"), ("subject", "subject_sha256")):
        if field in declared:
            prefix = directory + "/"
            tree = {name.removeprefix(prefix): info for name, info in files.items() if name.startswith(prefix)}
            require(tree and sha(encoded(tree)) == declared[field],
                    f"Bundle {directory} tree does not match its recorded SHA-256.")

    actual = manifest(base)
    require(actual.pop("manifest.json", None) == {"sha256": digest, "bytes": len(raw)},
            "Bundle manifest changed during verification.")
    missing = sorted(files.keys() - actual.keys())
    unexpected = sorted(actual.keys() - files.keys())
    changed = [{"path": name, "expected": files[name], "actual": actual[name]}
               for name in sorted(files.keys() & actual.keys()) if files[name] != actual[name]]
    result = {"ok": not (missing or unexpected or changed), "bundle": str(base),
              "schema_version": SCHEMA, "manifest_sha256": digest, "file_count": len(files),
              "missing": missing, "unexpected": unexpected, "changed": changed}
    for key in ("kind", "id", "run_id", "input_sha256", "subject_id", "subject_sha256"):
        if isinstance(declared.get(key), str):
            result[key] = declared[key]
    return result, raw, files


def handoff_input_files(source, bundle, files, raw):
    require(source.is_relative_to(bundle), "Choose an input file or directory inside the verified handoff bundle.")
    selected = source.relative_to(bundle).as_posix()
    declared = files | {"manifest.json": {"sha256": sha(raw), "bytes": len(raw)}}
    if source.is_file():
        require(selected in declared, "The selected input is absent from the verified handoff manifest.")
        return selected, {source.name: declared[selected]}
    prefix = "" if selected == "." else selected + "/"
    expected = {name.removeprefix(prefix): info for name, info in declared.items()
                if name.startswith(prefix) and not (set(name.removeprefix(prefix).split("/")) & SKIP)}
    require(expected, "The selected input directory has no files in the verified handoff manifest.")
    return selected, expected


def snapshot(source, destination):
    source, destination = Path(source).resolve(), Path(destination)
    require(source.exists(), f"Input does not exist: {source}")
    require(not destination.exists(), f"Refusing to replace frozen evidence: {destination}")
    require(source != destination.resolve() and source not in destination.resolve().parents,
            "Choose a workspace outside the input directory to avoid recursive snapshots.")
    destination.mkdir(parents=True)
    if source.is_file():
        copy_archive_file(source, destination / source.name)
    else:
        for path in sorted(source.rglob("*")):
            relative = path.relative_to(source)
            if any(part in SKIP for part in relative.parts):
                continue
            require(not path.is_symlink(), f"Include symlinked input explicitly as a real file: {path}")
            if path.is_file():
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                copy_archive_file(path, target)
    files = manifest(destination)
    require(files, "Input snapshot is empty.")
    return {"sha256": sha(encoded(files)), "files": files}


def verify_tree(path, record):
    actual = manifest(path)
    require(actual == record["files"] and sha(encoded(actual)) == record["sha256"],
            f"Frozen files changed or are missing: {path}")


def workspace(role, value=None):
    return Path(value).expanduser().resolve() if value else ROOT / "projects" / role / "workspace"


def read_ledger(run):
    from verifier_custody import check

    ledger = run / "run.json"
    require(ledger.is_file(), f"No such run: {run}")
    raw = ledger.read_bytes()
    state = json.loads(raw)
    require(isinstance(state, dict) and state.get("schema_version") == SCHEMA, "Unsupported run schema.")
    check(run, state, raw=raw)
    return state


def state_of(run):
    run = Path(run).expanduser().resolve()
    state = read_ledger(run)
    verify_tree(run / "input", state["input"])
    verify_tree(run / "rules", state["rules"])
    previous = None
    for event in state["events"]:
        content = {k: v for k, v in event.items() if k != "sha256"}
        require(content["previous"] == previous and sha(encoded(content)) == event["sha256"],
                "Run event chain failed validation.")
        previous = event["sha256"]
    for record in state["artifacts"].values():
        verify_tree(run / record["path"], record)
    for command in state["commands"].values():
        verify_tree(run / command["path"], command)
    return run, state


def persist(run, state, action, details, *, new_custody_run=None):
    content = {"time": now(), "action": action, "details": details,
               "previous": state["events"][-1]["sha256"] if state["events"] else None}
    state["events"].append(content | {"sha256": sha(encoded(content))})
    state["updated_at"] = now()
    from verifier_custody import permit, protected
    if protected(state):
        permit(new_custody_run or run, state, create=new_custody_run is not None)
    # The atomic run.json replacement is the commit marker. Unreferenced
    # immutable directories after interruption are evidence, never auto-accepted.
    save(run / "run.json", state)


def problem_from(run, state):
    names = list(state["input"]["files"])
    if len(names) == 1 and names[0].endswith(".json"):
        value = load(run / "input" / names[0])
        if isinstance(value, dict):
            if value.get("schema_version") == SCHEMA and "problem" in value:
                value = value["problem"]
            value = value.get("problem", value)
            question = value.get("question", {})
            return {**value, "statement": value.get("statement", question.get("statement", ""))}
    if len(names) == 1:
        path = run / "input" / names[0]
        if path.suffix in {".md", ".txt", ".tex"}:
            return {"title": state["title"], "statement": path.read_text(encoding="utf-8")}
    return {"title": state["title"], "statement": ""}


def new_run(role, source, *, output=None, title=None, rounds=None, seconds=None, synthetic=False,
            verification_task=None, entrypoint=None, edition_pdf=None, handoff_bundle=None, handoff_manifest_sha256=None,
            author_memory_profile=None, without_author_memory=False, cleanup=None, sealed=None):
    require((rounds is None or rounds > 0) and (seconds is None or seconds > 0), "Explicit budgets must be positive.")
    require(role == "verifier" or cleanup is None, "Process cleanup options apply only to Verifier.")
    require(role == "verifier" or not sealed, "Protected custody is for Verifier runs.")
    if sealed is None:
        sealed = role == "verifier" and not synthetic
    require(role == "writer" or not (author_memory_profile or without_author_memory),
            "Author memory options apply only to Writer.")
    if role == "writer" and not without_author_memory and (not synthetic or author_memory_profile):
        from writer_memory import DEFAULT_PROFILE, freeze as freeze_author_memory

        memory_path = Path(author_memory_profile or DEFAULT_PROFILE).expanduser().resolve()
        require(not synthetic or memory_path != DEFAULT_PROFILE.resolve(),
                "Use a separate author-memory profile for synthetic tests.")
    else:
        memory_path = None
    if verification_task is not None:
        require(role == "verifier", "Verification task options apply only to Verifier.")
        verification_task = task_options(**verification_task)
    elif role == "verifier" and not synthetic:
        raise ValueError("Use --verification-scope and --proof-route to freeze the new Verifier task.")
    if any(option is not None for option in (entrypoint, edition_pdf, handoff_bundle, handoff_manifest_sha256)):
        require(role == "verifier", "TeX entrypoint and handoff options apply only to Verifier.")
    if entrypoint is not None:
        require(manifest_path(entrypoint) and Path(entrypoint).suffix.lower() == ".tex",
                "Use a relative .tex path for --entrypoint.")
    if edition_pdf is not None:
        require(entrypoint and manifest_path(edition_pdf) and Path(edition_pdf).suffix.lower() == ".pdf",
                "Use a relative .pdf path for --edition-pdf and designate the TeX --entrypoint.")
    require(handoff_manifest_sha256 is None or handoff_bundle is not None,
            "--handoff-manifest-sha256 needs --handoff-bundle.")

    source = Path(source).expanduser().resolve()
    require(source.is_file() or source.is_dir(), f"Input must be a file or directory: {source}")
    runs = workspace(role, output) / "runs"
    require(not runs.resolve().is_relative_to(source), "Choose a workspace outside the input directory.")
    handoff, raw_manifest, expected_files = None, None, None
    if handoff_bundle is not None:
        checked, raw_manifest, files = verify_bundle(handoff_bundle, handoff_manifest_sha256)
        require(checked["ok"], "Handoff bundle failed validation. Run verify-bundle for file diagnostics.")
        bundle = Path(checked["bundle"])
        require(not runs.resolve().is_relative_to(bundle), "Choose a workspace outside the handoff bundle.")
        selected, expected_files = handoff_input_files(source, bundle, files, raw_manifest)
        handoff = {key: checked[key] for key in
                   ("kind", "id", "run_id", "subject_id", "subject_sha256", "manifest_sha256") if key in checked}
        handoff.update(selected_input=selected, manifest_path="rules/handoff-manifest.json")

    runs.mkdir(parents=True, exist_ok=True)
    run = runs / ident(role.upper())
    with tempfile.TemporaryDirectory(prefix=".pending-intake-", dir=runs) as directory:
        stage = Path(directory) / run.name
        frozen = snapshot(source, stage / "input")
        if expected_files is not None:
            require(frozen["files"] == expected_files, "Input changed after handoff verification.")
        if entrypoint is not None:
            require(entrypoint in frozen["files"], "The designated TeX entrypoint is absent from the frozen input.")
            frozen["entrypoint"] = {"path": entrypoint, **frozen["files"][entrypoint]}
        if edition_pdf is not None:
            require(edition_pdf in frozen["files"], "The designated reader PDF is absent from the frozen input.")
            frozen["edition_pdf"] = {"path": edition_pdf, **frozen["files"][edition_pdf]}

        rules = stage / "rules"
        rules.mkdir()
        shutil.copyfile(ROOT / "AGENTS.md", rules / "AGENTS.md")
        shutil.copyfile(ROOT / "projects" / role / "AGENTS.md", rules / "PROJECT.md")
        shutil.copytree(ROOT / ".agents" / "skills" / ("pmr-" + role),
                        rules / ".agents" / "skills" / ("pmr-" + role))
        (rules / "docs").mkdir()
        for name in ("RECORDS.md", "LIVE-WORKBENCHES.md", "LOCAL-RESEARCH-LIBRARY.md",
                     "PIPELINE-WORKFLOW.md"):
            shutil.copyfile(ROOT / "docs" / name, rules / "docs" / name)
        shutil.copyfile(ROOT / "scripts/research.py", rules / "record-tool.py")
        shutil.copyfile(ROOT / "scripts/telemetry.py", rules / "telemetry.py")
        if (ROOT / "scripts/verification_report.py").is_file():
            shutil.copyfile(ROOT / "scripts/verification_report.py", rules / "report-renderer.py")
        if (ROOT / "scripts/lean_source_audit.py").is_file():
            shutil.copyfile(ROOT / "scripts/lean_source_audit.py", rules / "lean-source-audit.py")
        if role == "verifier":
            shutil.copyfile(ROOT / "docs/VERIFIER-SPEC.md", rules / "docs/VERIFIER-SPEC.md")
            for name in ("verification_evidence.py", "verification_graph.py", "verification_interface.py",
                         "verifier_custody.py", "verification_inventory.py", "verifier_local_evidence.py",
                         "verification_proof.py", "verification_checks.py", "verification_check_rebind.py",
                         "verification_review_edits.py",
                         "verification_workflow.py", "lean_kernel_replay.lean",
                         "verification_acceptance.py", "verification_delivery.py", "verification_cleanup.py",
                         "verification_manuscript.py",
                         "verification_assurance.py", "verification_contract.py", "verification_historical.py",
                         "verification_impact.py", "source_display.py", "lean_lookup.py",
                         "verifier_offline.py", "verifier_phase_metrics.py", "verifier_monitor.py",
                         "verifier_resources.py",
                         "verification_task.py", "lean_environment_audit.py", "lean_environment_audit.lean.in"):
                shutil.copyfile(ROOT / "scripts" / name, rules / name)
            if verification_task is not None:
                save(rules / TASK_FILE, {"schema_version": TASK_SCHEMA, "input_sha256": frozen["sha256"],
                                         **verification_task})
            if handoff:
                (stage / handoff["manifest_path"]).write_bytes(raw_manifest)
        rule_files = manifest(rules)
        state = {"schema_version": SCHEMA, "id": run.name, "role": role,
                 "title": title or source.stem, "created_at": now(), "updated_at": now(),
                 "status": "ready", "human_review": "pending", "synthetic": bool(synthetic),
                 "verification_policy": "strict" if role == "verifier" else None,
                 "input_origin": str(source),
                 "input": frozen, "rules": {"files": rule_files, "sha256": sha(encoded(rule_files))},
                 "budget": {"max_rounds": rounds, "max_seconds": seconds, "completed_rounds": 0,
                            "segment_started_at": now()},
                 "artifacts": {}, "commands": {}, "exports": [], "events": []}
        shutil.copytree(stage / "input", stage / "work" / "input")
        creation = {"input_sha256": frozen["sha256"]}
        if role == "verifier":
            from verification_contract import WHOLE_PROOF_CITATION_POLICY
            creation["verifier_local_check_policy"] = WHOLE_PROOF_CITATION_POLICY
            state["cleanup_process_records"] = True if cleanup is None else cleanup
            creation["cleanup_process_records"] = state["cleanup_process_records"]
        if memory_path is not None:
            state["author_memory"] = freeze_author_memory(stage, memory_path)
            creation["author_memory_sha256"] = state["author_memory"]["sha256"]
        if verification_task is not None:
            creation["verification_task_sha256"] = rule_files[TASK_FILE]["sha256"]
        if handoff:
            state["handoff"] = handoff
            creation["handoff_manifest_sha256"] = handoff["manifest_sha256"]
        if entrypoint is not None:
            creation["input_entrypoint"] = frozen["entrypoint"]
        if edition_pdf is not None:
            creation["input_edition_pdf"] = frozen["edition_pdf"]
        if sealed:
            from verifier_custody import SCHEMA as CUSTODY
            state["custody"] = CUSTODY
            creation["custody"] = CUSTODY
        persist(stage, state, "created", creation, new_custody_run=run if sealed else None)
        result = {"run": str(run), "id": run.name, "input_sha256": frozen["sha256"], "role": role}
        if memory_path is not None:
            result["author_memory_revision"] = state["author_memory"]["revision"]
        if role == "verifier":
            result.update(input_path=str(run / "input"), input_file_count=len(frozen["files"]),
                          cleanup_process_records=state["cleanup_process_records"])
        if verification_task is not None:
            result["verification_task"] = read_task(stage, state)
        if entrypoint is not None:
            result["entrypoint"] = frozen["entrypoint"]
        if edition_pdf is not None:
            result["edition_pdf"] = frozen["edition_pdf"]
        if handoff:
            result["handoff"] = handoff
        if sealed:
            from verifier_custody import check, directory
            result["custody"] = check(run, state)
            result["custody_path"] = str(directory(run) / "intake.json")
        require(not run.exists() and not run.is_symlink(), "The new run path already exists.")
        stage.rename(run)
    return result


def add_artifact(run, state, source, producer, kind="checkpoint", metadata=None):
    aid = ident(kind.upper())
    relative = ("rounds/" if kind == "round" else "reviews/" if kind == "review" else "artifacts/") + aid
    record = snapshot(source, run / relative) | {
        "id": aid, "kind": kind, "path": relative, "producer_session_id": producer,
        "created_at": now(), "metadata": metadata or {}}
    state["artifacts"][aid] = record
    return record


def artifact_json(run, state, aid, *, unique_keys=False):
    require(aid in state["artifacts"], f"Unknown artifact: {aid}")
    record = state["artifacts"][aid]
    names = list(record["files"])
    require(len(names) == 1 and names[0].endswith(".json"), "This operation requires one JSON subject.")
    path = (run / record["path"] / names[0]).resolve()
    path.relative_to(run.resolve())
    raw = path.read_bytes()
    require(sha(raw) == record["files"][names[0]]["sha256"], "Frozen JSON artifact bytes changed.")
    value = json.loads(raw, object_pairs_hook=unique_json_object if unique_keys else None)
    require(isinstance(value, dict), "Artifact must be a JSON object.")
    return value


def checkpoint(run, source, producer, *, is_round=False, round_review=None):
    with locked(run):
        run, state = state_of(run)
        if is_round:
            budget = state["budget"]
            require(budget["max_rounds"] is None or budget["completed_rounds"] < budget["max_rounds"],
                    "Explicit round budget exhausted; continue only with user authorization.")
            if budget["max_seconds"] is not None:
                elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(budget["segment_started_at"])).total_seconds()
                require(elapsed <= budget["max_seconds"], "Time budget exhausted; save a checkpoint, then continue explicitly.")
        record = add_artifact(run, state, source, session_id(producer), "round" if is_round else "checkpoint")
        if state["role"] == "prover" and not is_round:
            try:
                candidate = artifact_json(run, state, record["id"])
            except ValueError:
                candidate = {}
            if "target_statement" in candidate or {"claims", "obligations"} <= candidate.keys():
                validate_research(candidate, problem_from(run, state), complete=False)
                validate_obligation_history(run, state, candidate, exclude=record["id"])
        if is_round:
            value = artifact_json(run, state, record["id"])
            if state["role"] == "prover":
                validate_research(value, problem_from(run, state), complete=False)
                # A challenge may discover new obligations in this round.
                # Save that exact research/challenge pair; subsequent work must
                # retain the newly discovered obligations from the review.
                validate_obligation_history(run, state, value, exclude=record["id"],
                                            exclude_reviews=(round_review,))
                require(round_review in state["artifacts"], "A completed Prover round requires --review from its actual independent challenge; use checkpoint for partial work.")
                challenge = state["artifacts"][round_review]
                require(challenge["kind"] == "review", "Round challenge is not an independent review.")
                reviewed_subject = challenge["metadata"]["subject_id"]
                checked_review(run, state, reviewed_subject, round_review,
                               ("passed", "ready_for_verifier", "needs_work", "inconclusive", "rejected", "quarantined"))
                require(challenge["metadata"]["subject_sha256"] == record["sha256"]
                        and challenge["producer_session_id"] != record["producer_session_id"],
                        "Round challenge does not cover these exact research bytes and producer.")
                require(not any(a["kind"] == "round" and a["metadata"].get("challenge_id") == round_review
                                for a in state["artifacts"].values()),
                        "That challenge already completed a round; a new round needs a fresh independent challenge.")
                record["metadata"]["challenge_id"] = round_review
            state["budget"]["completed_rounds"] += 1
        limit = state["budget"]["max_rounds"]
        state["status"] = "budget_exhausted" if limit is not None and state["budget"]["completed_rounds"] >= limit else "in_progress"
        persist(run, state, "round_saved" if is_round else "checkpoint_saved", {"artifact": record["id"]})
        return record


def review(run, subject, source, reviewer, evidence=(), *, claims=()):
    with locked(run):
        run, state = state_of(run)
        require(subject in state["artifacts"], "Review subject is missing.")
        original = state["artifacts"][subject]
        reviewer = session_id(reviewer)
        require(reviewer != original["producer_session_id"], "An independent reviewer cannot be the producer.")
        result = json.loads(Path(source).read_bytes(), object_pairs_hook=unique_json_object)
        require(isinstance(result, dict), "Independent review must be a JSON object.")
        require(result.get("verdict") in {"passed", "rejected", "quarantined", "needs_work", "inconclusive", "ready_for_verifier"}, "Invalid review verdict.")
        require(bool(result.get("summary")), "Review needs a substantive summary.")
        require(result.get("subject_sha256") == original["sha256"], "Review is not bound to this exact subject hash.")
        if result["verdict"] in {"passed", "ready_for_verifier"}:
            require(bool(result.get("checked_items")), "A passing review must identify what it checked.")
            require(not any(i.get("severity") in {"critical", "major", "high", "blocking"} for i in result.get("issues", [])), "A passing review still has blocking issues.")
        evidence_map = {}
        for aid in evidence:
            require(aid in state["artifacts"], "Review evidence artifact is missing.")
            evidence_map[aid] = state["artifacts"][aid]["sha256"]
        require(result.get("evidence_hashes", {}) == evidence_map,
                "Review evidence hashes must equal all --evidence-artifact bindings.")
        for aid, earlier in state["artifacts"].items():
            if earlier["kind"] == "review" and earlier["producer_session_id"] == reviewer:
                previous_file = next(iter(earlier["files"]))
                same_output = (run / earlier["path"] / previous_file).read_bytes() == Path(source).read_bytes()
                if (earlier["metadata"]["subject_id"] == subject and same_output
                        and earlier["metadata"]["evidence_hashes"] == evidence_map):
                    return earlier  # Idempotent recovery is not another review/round.
                previous = state["artifacts"][earlier["metadata"]["subject_id"]]
                # A single independent Step 3 sweep covers distinct nodes of
                # its frozen graph. Revisions and other stages need fresh review.
                if (original["kind"] == previous["kind"] == "interface"
                        and original["metadata"]["graph"] == previous["metadata"]["graph"]
                        and original["metadata"]["node"] != previous["metadata"]["node"]):
                    continue
                raise ValueError("A new independent review requires a fresh native reviewer session ID.")
        if state["role"] == "verifier" and "acceptance_review" in result:
            from verification_acceptance import review_contract, validate_review_contract
            from verification_review_edits import linked_edits
            report = artifact_json(run, state, subject, unique_keys=True)
            require(is_report(report), "An acceptance review needs a frozen Verifier report.")
            impact = change_impact(run, state, subject, report=report)
            validate_review_contract(result, review_contract(state, subject, report, impact,
                                                            edits=linked_edits(run, state, report)),
                                     passing=result["verdict"] == "passed")
        section_review = None
        if state["role"] == "verifier" and result["verdict"] == "passed":
            from verification_contract import enabled as contract_enabled, validate_graph_review
            from verification_inventory import enabled as sections_enabled, validate_graph_review as validate_sections
            from verification_workflow import selection
            chosen = selection(state)
            if ((contract_enabled(state) or sections_enabled(run, state))
                    and (result.get("inventory_contract") or result.get("section_inventory")
                         or (chosen and subject == chosen["graph"]))):
                check, graph = frozen_source_graph(run, state, subject)
                require(check["ok"], "Resolve the source graph diagnostics before saving a passing graph review.")
                if contract_enabled(state):
                    validate_graph_review(check["source_evidence"], result)
                section_review = validate_sections(run, state, subject, graph, check["source_evidence"], result, reviewer)
        metadata = {"subject_id": subject, "subject_sha256": original["sha256"],
                    "input_sha256": state["input"]["sha256"], "evidence_hashes": evidence_map,
                    "producer_session_id": original["producer_session_id"], "verdict": result["verdict"]}
        if section_review:
            metadata["section_inventory_sha256"] = section_review
        from verification_workflow import guard_receipt
        guarded = guard_receipt(run, state, "review", reviewer,
                                {**metadata, "structured_acceptance": "acceptance_review" in result}, claims)
        record = add_artifact(run, state, source, reviewer, "review", metadata)
        persist(run, state, "review_saved", {"artifact": record["id"], "subject": subject, **guarded})
        return record


def checked_review(run, state, subject, rid, verdicts=("passed",)):
    require(subject in state["artifacts"] and rid in state["artifacts"], "Subject or independent review is missing.")
    record = state["artifacts"][rid]
    require(record["kind"] == "review", "Expected an independent review record.")
    meta = record["metadata"]
    require(meta["subject_id"] == subject and meta["subject_sha256"] == state["artifacts"][subject]["sha256"], "Review is stale or refers to a different subject.")
    require(meta["input_sha256"] == state["input"]["sha256"], "Review refers to a different input.")
    require(meta["verdict"] in verdicts, "Independent review has not passed.")
    require(record["producer_session_id"] != state["artifacts"][subject]["producer_session_id"], "Review is not independent.")
    result = artifact_json(run, state, rid, unique_keys=True)
    require(result.get("verdict") == meta["verdict"], "Review verdict disagrees with its saved metadata.")
    if result["verdict"] in {"passed", "ready_for_verifier"}:
        require(not any(i.get("severity") in {"critical", "major", "high", "blocking"} for i in result.get("issues", [])),
                "A passing review still has blocking issues.")
    return result


def validate_research(value, problem, *, complete):
    require(value.get("target_statement") == problem.get("statement") and bool(problem.get("statement")), "Research changed or omitted the frozen target.")
    require(isinstance(value.get("claims"), list) and isinstance(value.get("obligations"), list), "Research requires claims and obligations arrays.")
    claims = {c["id"]: c for c in value["claims"]}
    require(len(claims) == len(value["claims"]), "Duplicate claim IDs.")
    visited, active = set(), set()

    def visit(cid):
        require(cid in claims, f"Undeclared dependency: {cid}")
        require(cid not in active, "Cyclic claim dependencies.")
        if cid in visited:
            return
        active.add(cid)
        for dep in claims[cid].get("dependencies", []):
            visit(dep)
        active.remove(cid)
        visited.add(cid)

    for cid in claims:
        visit(cid)
    obligations = value["obligations"]
    require(len({o["id"] for o in obligations}) == len(obligations), "Duplicate obligation IDs.")
    require(all(o.get("status") in {"open", "resolved"} for o in obligations), "Invalid obligation status.")
    require(all(o.get("resolution", "").strip() for o in obligations if o["status"] == "resolved"), "Closing an obligation requires a concrete resolution.")
    if not complete:
        return
    require(value.get("complete") is True and value.get("outcome") in {"proof_candidate", "counterexample_candidate"}, "Only a complete proof/counterexample can be handed off.")
    mains = [c for c in claims.values() if c.get("kind") == "main"]
    require(len(mains) == 1 and mains[0].get("statement") == problem["statement"], "Complete candidate must contain the exact original main statement.")
    require(all(c.get("status") == "candidate" and c.get("proof", "").strip() for c in claims.values()), "Open, conditional or missing claim proofs block handoff.")
    require(not any(o["status"] == "open" and o.get("kind") in {"proof", "definition"} for o in obligations), "Open mathematical obligations block handoff.")
    if value["outcome"] == "counterexample_candidate":
        require(bool(value.get("counterexample")), "A counterexample requires a concrete witness and hypothesis checks.")
    sources = {s["id"]: s for s in value.get("sources", [])}
    for claim in claims.values():
        for sid in claim.get("source_ids", []):
            require(sid in sources, "Undeclared source dependency.")
            source = sources[sid]
            require(source.get("verification_state") == "source_read" and all(source.get(k) for k in ("url", "locator", "statement", "definitions", "applicability", "evidence_artifact")), "A used source requires actual located text and applicability evidence.")


def validate_obligation_history(run, state, value, exclude=None, exclude_reviews=()):
    current = {o["id"]: o for o in value["obligations"]}
    previous = {}
    for aid, artifact in state["artifacts"].items():
        if aid == exclude or aid in exclude_reviews:
            continue
        try:
            content = artifact_json(run, state, aid)
        except ValueError:
            continue
        if artifact["kind"] == "review" or content.get("target_statement") == value["target_statement"]:
            for old in content.get("obligations", []):
                if old["id"] in previous:
                    require(previous[old["id"]].get("statement") == old.get("statement"),
                            f"Historical obligation has conflicting statements: {old['id']}")
                previous[old["id"]] = old
    for oid, old in previous.items():
        require(oid in current, f"Historical obligation disappeared: {oid}")
        require(current[oid].get("statement") == old.get("statement"), f"Historical obligation was rewritten: {oid}")


def command(run, argv, *, cwd, bindings=(), timeout=300, kind="other", node_id=None, subject=None, env=None):
    require(argv and timeout > 0, "Supply a command and a positive timeout.")
    run, initial_state = state_of(run)
    from telemetry import node_context, run_process
    from verifier_custody import protected, work_directory, worker_argv, worker_environment
    actual_argv = argv
    if protected(initial_state):
        work = work_directory(run)
        require(Path(cwd).resolve().is_relative_to(work), "Protected commands must execute inside the run's work directory.")
        actual_argv, env = worker_argv(work, argv), worker_environment(work, env)
    node = node_context(run, initial_state, node_id, subject)
    cid = ident("CMD")
    directory = run / "commands" / cid
    directory.mkdir(parents=True)
    paths = [Path(p).resolve() for p in bindings]
    require(all(p.is_file() for p in paths), "Every --bind must identify an existing file.")
    before = {str(p): sha(p.read_bytes()) for p in paths}
    receipt = {"id": cid, "argv": argv, "cwd": str(Path(cwd).resolve()), "kind": kind,
               "started_at": now(), "timeout": timeout, "before": before, "status": "running", **node}
    if initial_state["role"] == "verifier" and kind == "lean-kernel-replay" and "--run" in argv[:-1]:
        adapter = (ROOT / "scripts" / "lean_kernel_replay.lean").resolve()
        requested = (Path(cwd) / argv[argv.index("--run") + 1]).resolve()
        if requested == adapter and str(adapter) in before:
            raw = adapter.read_bytes()
            require(sha(raw) == before[str(adapter)], "The Lean replay adapter changed before execution.")
            (directory / adapter.name).write_bytes(raw)
    if kind == "lean-clean-build":
        outputs = []
        for directory_name, directories, names in os.walk(Path(cwd).resolve()):
            relative = Path(directory_name).relative_to(Path(cwd).resolve())
            # Shared dependencies may keep their compiled libraries. Project
            # outputs must be absent before this source rebuild starts.
            directories[:] = [name for name in directories
                              if name not in {".git", "node_modules", ".venv", "__pycache__"}
                              and not (relative.as_posix() == ".lake" and name == "packages")]
            outputs.extend((relative / name).as_posix() for name in names
                           if name.endswith((".olean", ".ilean")))
        receipt["clean_environment"] = {"observed": True, "outputs_before": sorted(outputs)}
    save(directory / "receipt.json", receipt)
    sampler = None
    if initial_state["role"] == "verifier" and kind.startswith("lean-"):
        from verifier_resources import CommandSampler
        sampler = CommandSampler()
    code, live_warnings = run_process(run, actual_argv, cwd=cwd, timeout=timeout, directory=directory,
                                      cid=cid, kind=kind, node=node, env=env, sampler=sampler)
    after = {str(p): sha(p.read_bytes()) if p.is_file() else None for p in paths}
    receipt.update(ended_at=now(), exit_code=code, status="finished", after=after,
                   inputs_unchanged=before == after)
    if sampler is not None and sampler.sampled is not None:
        receipt["resource_sample"] = sampler.sampled
    if live_warnings:
        receipt["live_observation_errors"] = live_warnings
    save(directory / "receipt.json", receipt)
    files = manifest(directory)
    with locked(run):
        run, state = state_of(run)
        state["commands"][cid] = {"path": directory.relative_to(run).as_posix(),
                                   "sha256": sha(encoded(files)), "files": files}
        persist(run, state, "command_finished", {"id": cid, "exit_code": code, "kind": kind})
    return receipt


def assess_verification(run, state, value, evidence=None, *, context=None):
    from verification_manuscript import enabled as manuscript_policy

    blockers, paper_blockers, conditional, node_checks = [], [], [], {}
    refuted = []
    current_manuscript = manuscript_policy(state)
    strict = state.get("verification_policy") == "strict"
    planned_checks = ("step5_checks_artifact" in value
                      or ("verification_checks.py" in state.get("rules", {}).get("files", {})
                          and not state.get("synthetic")))
    nodes = value.get("nodes", [])
    inventory = value.get("inventory", [])
    require(isinstance(nodes, list) and all(isinstance(node, dict) for node in nodes)
            and isinstance(inventory, list)
            and all(isinstance(sid, str) and sid.strip() for sid in inventory)
            and all(isinstance(node.get("id"), str) and node["id"].strip() for node in nodes),
            "Malformed Verifier nodes/inventory IDs.")
    if (not inventory or len(set(inventory)) != len(inventory)
            or set(inventory) != {n.get("id") for n in nodes}
            or len({n.get("id") for n in nodes}) != len(nodes)):
        blockers.append("Source inventory and node coverage are incomplete or inconsistent.")
    from verification_report import correspondence_index
    correspondence = correspondence_index(value)
    if correspondence["diagnostics"] or correspondence["unmapped_source_ids"] or correspondence["unmapped_nodes"]:
        blockers.append("The full correspondence index contains missing, duplicate or unmapped source items.")
    if value.get("coverage", {}).get("complete") is not True:
        blockers.append("Complete source coverage has not been established.")
    if not any(n.get("is_main") and n.get("kind") not in {"open_problem", "background"} for n in nodes):
        blockers.append("No main mathematical conclusion is identified.")
    for finding in value.get("findings", []):
        if finding.get("severity") in {"critical", "major", "high", "blocking"} and finding.get("status") != "resolved":
            # Only a specifically classified defect in the original prose can
            # leave the separately repaired formalization complete. Unscoped
            # findings are conservatively treated as formalization blockers.
            registered = (current_manuscript and isinstance(finding.get("id"), str)
                          and finding["id"] in value.get("source_registry", {}).get("findings", {}))
            target = paper_blockers if finding.get("scope") == "original_proof" or registered else blockers
            target.append("The current report has unresolved high-severity findings.")

    def receipt_problem(cid, kind, hashes, *, whole_project=False):
        if cid not in state["commands"]:
            return f"missing actual {kind} receipt"
        receipt = load(run / state["commands"][cid]["path"] / "receipt.json")
        if (receipt["kind"] != kind or receipt["exit_code"] != 0 or not receipt["inputs_unchanged"]
                or not hashes or not set(hashes) <= set(receipt["before"].values())):
            return f"{kind} failed or is not bound to the current source/proofs"
        if strict and kind not in {"lean-dependency-audit", "lean-placeholder-scan"}:
            argv = receipt.get("argv", [])
            tool = Path(argv[0]).name if argv else ""
            arguments = argv[1:]
            if any(arg in {"--help", "-h", "--version"} for arg in arguments) or (tool == "lean" and "-v" in arguments):
                return f"{kind} receipt only requested tool information"
            lake_build = tool == "lake" and arguments[:1] == ["build"]
            lean_check = (tool == "lean" or (tool == "lake" and
                         (arguments[:2] == ["env", "lean"] or arguments[:1] == ["lean"]))) and any(
                             arg.endswith(".lean") for arg in arguments)
            if kind == "lean-project-build":
                relevant = lake_build
            elif kind in {"lean-build", "lean-clean-build"}:
                relevant = lake_build or lean_check
                if kind == "lean-clean-build":
                    observed = receipt.get("clean_environment", {})
                    if observed.get("observed") is not True or observed.get("outputs_before") != []:
                        return "lean-clean-build did not start without project-local compiled proof outputs"
                    if whole_project:
                        relevant = lake_build
            elif kind in {"lean-type", "lean-axioms", "lean-trust"}:
                relevant = lean_check
            elif kind == "lean-kernel-replay":
                checker = tool
                checker_arguments = arguments
                if tool == "lake" and arguments[:1] in (["env"], ["exe"]):
                    checker = Path(arguments[1]).name if len(arguments) > 1 else ""
                    checker_arguments = arguments[2:]
                replay_target = any(not arg.startswith("-") and re.search(r"[A-Za-z_]", arg)
                                    for arg in checker_arguments)
                relevant = ((checker in {"leanchecker", "lean4checker"} and "--fresh" in arguments and replay_target)
                            or checker in {"lean4lean", "comparator", "nanoda", "nanoda_bin"}
                            or (tool == "lake" and arguments[:1] in (["check"], ["comparator"])))
            else:
                relevant = False
            if not relevant:
                return f"{kind} receipt did not run a relevant Lean build/check/replay command"
        return None

    # The mathematical dependency contract excludes context edges.
    graph = {n["id"]: n.get("dependencies", []) for n in nodes}
    from verification_impact import NON_PROOF, mapped_file, mapped_file_matches, names, source_graph_diagnostics
    try:
        graph_nodes = {n["id"]: {"math": n.get("kind") not in NON_PROOF,
                                  "dependencies": names(graph[n["id"]], "Prerequisites")} for n in nodes}
        invalid_graph = bool(source_graph_diagnostics(graph_nodes))
    except (ValueError, TypeError):
        invalid_graph = True
    if invalid_graph:
        blockers.append("The prerequisite graph has a missing node, a cycle or a non-proof premise.")

    def proof_files(node):
        declarations = node.get("lean_declarations")
        return ({mapped_file(node, name)[1] for name in declarations if isinstance(name, str)}
                if isinstance(declarations, list) and declarations else {mapped_file(node, "")[1]})

    for node in nodes:
        nid = node.get("id", "?")
        local = []
        if node.get("kind") in {"open_problem", "background"}:
            node_checks[nid] = {"evidence_complete": False, "proof_required": False,
                                "blockers": ["Non-proof item; it does not count as a proved result."]}
            continue
        allowed_status = {"defined", "proved"} if node.get("kind") == "definition" else {"proved"}
        checked_refutation = (current_manuscript and node.get("kind") != "definition"
                              and node.get("formal_status") == "refuted" and node.get("refutation_interfaces"))
        if checked_refutation:
            refuted.append(nid)
        elif node.get("formal_status") not in allowed_status:
            local.append("formal status is not proved/defined for the source item")
        if node.get("statement_fidelity") != "passed" or node.get("model_fidelity") != "passed":
            local.append("source/model correspondence is unresolved")
        if not node.get("source_locator") or not node.get("source_sha256"):
            local.append("missing source binding")
        if strict:
            for field in ("source_excerpt_sha256", "lean_declarations", "expanded_type_fingerprint"):
                if not node.get(field):
                    local.append(f"missing {field}")
            source_hashes = {state["input"]["sha256"]} | {f["sha256"] for f in state["input"].get("files", {}).values()}
            source_aid = node.get("source_artifact")
            if source_aid is not None and not isinstance(source_aid, str):
                local.append("source_artifact must be a string identifier")
            source_record = state["artifacts"].get(source_aid, {}) if isinstance(source_aid, str) else {}
            source_hashes.update(f["sha256"] for f in source_record.get("files", {}).values())
            if not isinstance(node.get("source_sha256"), str) or node["source_sha256"] not in source_hashes:
                local.append("source hash is not bound to the frozen input or an explicit source artifact")
            declarations = node.get("lean_declarations")
            if not isinstance(declarations, list) or not declarations or not all(isinstance(name, str) and name.strip() for name in declarations):
                local.append("lean_declarations must name the actual mapped declarations")
            if node.get("assumptions_relation") not in {"exact", "encoding_equivalent"} or node.get("conclusion_relation") not in {"exact", "encoding_equivalent"}:
                local.append("the public source interface is not exact or proved encoding-equivalent")
            if node.get("model_relation") not in {"exact", "definitionally_equivalent", "proved_equivalent", "representation_refinement_with_bridge"}:
                local.append("the actual source model/construction is unresolved")
            if node.get("coverage_status") not in {"exact_wrapper", "derived_wrapper"}:
                if not (node.get("numbered") is False and node.get("coverage_status") == "inlined" and node.get("owning_declaration")):
                    local.append("missing a public source-facing wrapper or justified internal owner")
            provenance = node.get("implementation_provenance")
            if provenance not in {"new", "adapted", "reused"} or (provenance != "new" and not node.get("implementation_origin")):
                local.append("missing implementation provenance/origin")
        proof_hashes = proof_files(node)
        if not planned_checks:
            try:
                checked_review(run, state, node.get("packet_id"), node.get("review_id"))
                packet_hashes = {f["sha256"] for f in state["artifacts"][node["packet_id"]]["files"].values()}
                require(proof_hashes <= packet_hashes, "Proof is missing from the independently reviewed packet.")
                if strict:
                    require(node.get("source_excerpt_sha256") in packet_hashes,
                            "Exact source excerpt is missing from the reviewed packet.")
            except (ValueError, KeyError, TypeError):
                local.append("missing independent proof/correspondence review of the exact proof")
            kinds = ("lean-build", "lean-type", "lean-axioms", "lean-clean-build")
            kinds += ("lean-kernel-replay",) if strict else ("lean-trust",)
            for kind in kinds:
                problem = receipt_problem(node.get("commands", {}).get(kind), kind, proof_hashes)
                if problem:
                    local.append(problem)
        if strict and not planned_checks:
            cid = node.get("commands", {}).get("lean-axioms")
            declarations = node.get("lean_declarations", [])
            if cid in state["commands"] and isinstance(declarations, list) and declarations:
                text = (run / state["commands"][cid]["path"] / "stdout.txt").read_text(encoding="utf-8", errors="replace")
                observed_axioms, missing = set(), []
                for declaration in declarations:
                    pattern = (r"'" + re.escape(declaration) + r"'\s+(?:depends on axioms:\s*\[([^\]]*)\]"
                               r"|does not depend on any axioms)")
                    match = re.search(pattern, text, re.DOTALL)
                    if not match:
                        missing.append(declaration)
                    elif match.group(1):
                        # Lean may print universe instantiations on an axiom
                        # name, including commas within .{u, v}. They do not
                        # change the underlying declaration being audited.
                        names = re.sub(r"\.\{[^{}]*\}", "", match.group(1))
                        observed_axioms.update(name.strip() for name in names.split(",") if name.strip())
                if missing:
                    local.append("actual axiom output is missing mapped declarations")
                if observed_axioms != set(node.get("axioms", [])):
                    local.append("reported axioms differ from the actual saved Lean output")
        if "axioms" not in node:
            local.append("actual transitive axiom output was not recorded")
        declared_external = {d.get("lean_name") for d in node.get("external_dependencies", [])}
        allowed_axioms = {"propext", "Classical.choice", "Quot.sound"}
        if not strict:
            allowed_axioms |= declared_external
        unknown_axioms = set(node.get("axioms", [])) - allowed_axioms
        if unknown_axioms:
            local.append(f"nonstandard/unproved axioms: {sorted(unknown_axioms)}")
        if node.get("kind") != "definition" and node.get("original_proof") not in {"faithful", "minor_completion"}:
            paper_blockers.append(f"{nid}: the original written proof still needs review or repair.")
        for dependency in node.get("external_dependencies", []):
            if dependency.get("status") == "assumed_pending":
                conditional.append(f"{nid}: {dependency.get('id', '?')}")
            elif dependency.get("status") == "published_axiom":
                if not all(dependency.get(k) for k in ("exact_statement", "proof_review_id", "publication_evidence", "applicability")):
                    local.append("published axiom lacks exact proof/publication evidence")
            elif dependency.get("status") != "proved":
                local.append("unresolved external dependency")
            if strict and dependency.get("status") != "proved":
                local.append("an external unproved premise cannot satisfy strict formalization")
        node_checks[nid] = {"evidence_complete": not local, "blockers": local}
        blockers.extend(f"{nid}: {message}." for message in local)

    if strict:
        project = state["artifacts"].get(value.get("project_artifact"), {})
        project_files = project.get("files", {})
        if (not any(name.endswith(".lean") for name in project_files)
                or "lean-toolchain" not in project_files
                or not ({"lakefile.toml", "lakefile.lean"} & set(project_files))
                or "lake-manifest.json" not in project_files or "REPRODUCE.md" not in project_files):
            blockers.append("The reproducible Lean source project, pins or REPRODUCE.md are missing.")
        from lean_environment_audit import PIN_FILES
        project_hashes = {entry["sha256"] for name, entry in project_files.items()
                          if name.endswith(".lean") or name in PIN_FILES}
        for node in nodes:
            if node.get("kind") not in NON_PROOF and not proof_files(node) <= project_hashes:
                blockers.append(f"{node.get('id', '?')}: the final project does not contain the reviewed proof bytes.")
        if not planned_checks:
            for kind in ("lean-project-build", "lean-clean-build", "lean-dependency-audit", "lean-placeholder-scan", "lean-kernel-replay"):
                problem = receipt_problem(value.get("project_commands", {}).get(kind), kind, project_hashes, whole_project=True)
                if problem:
                    blockers.append(f"Project: {problem}.")
        scan_id = value.get("project_commands", {}).get("lean-placeholder-scan")
        try:
            scan = load(run / state["commands"][scan_id]["path"] / "stdout.txt")
            require(scan.get("schema_version") == "pmr-lean-placeholder-scan/1"
                    and scan.get("complete") is True and scan.get("findings") == []
                    and set(scan.get("source_hashes", [])) == project_hashes,
                    "Incomplete, stale or nonempty source scan.")
            expected_files = {name: entry["sha256"] for name, entry in project_files.items()
                              if name.endswith(".lean") or name in PIN_FILES}
            require(scan.get("scanned_files") == expected_files, "Source scan omitted or changed project paths.")
        except (ValueError, KeyError, TypeError, OSError):
            blockers.append("The actual placeholder scan output is missing, stale, incomplete or has forbidden findings.")
        for name in (() if planned_checks else ("inventory", "graph")):
            try:
                checked_review(run, state, value.get(name + "_packet_id"), value.get(name + "_review_id"))
                packet = artifact_json(run, state, value[name + "_packet_id"])
                require(packet.get("input_sha256") == state["input"]["sha256"], "Stale source snapshot.")
                if name == "inventory":
                    require(packet.get("inventory") == inventory, "Different inventory.")
                else:
                    require(packet.get("prerequisites") == graph, "Different prerequisite graph.")
            except (ValueError, KeyError, TypeError):
                blockers.append(f"Independent whole-source {name} review is missing or stale.")
        try:
            audit_id = value.get("project_commands", {}).get("lean-dependency-audit")
            output = run / state["commands"][audit_id]["path"] / "stdout.txt"
            if context is None:
                catalogue = artifact_json(run, state, value.get("declaration_catalog_artifact"))
                require(catalogue == load(output), "Catalogue differs from actual audit output.")
                require(catalogue.get("schema_version") == "pmr-lean-declarations/1"
                        and catalogue.get("complete") is True and catalogue.get("includes_private") is True
                        and catalogue.get("includes_unused") is True
                        and set(catalogue.get("source_hashes", [])) == project_hashes,
                        "Incomplete or stale declaration audit.")
                entries = catalogue.get("declarations", [])
            else:
                with output.open("rb") as stream:
                    output_hash = hashlib.file_digest(stream, "sha256").hexdigest()
                require(output_hash == context["catalogue_file_sha256"]
                        and set(context["files"].values()) == project_hashes,
                        "Catalogue differs from actual audit output or the frozen project.")
                entries = [context["rows"][name] for name in context["declarations"]]
            require(isinstance(entries, list) and entries, "No declarations audited.")
            names = [entry.get("lean_name") for entry in entries]
            require(all(isinstance(name, str) and name for name in names) and len(set(names)) == len(names),
                    "Duplicate or missing audited declaration names.")
            mapped = {name for node in nodes if node.get("kind") not in {"open_problem", "background"}
                      for name in node.get("lean_declarations", [])}
            require(mapped <= set(names), "Mapped declarations missing from audit.")
            for entry in entries:
                require(entry.get("source_sha256") in project_hashes and entry.get("kind")
                        and isinstance(entry.get("type"), str) and bool(entry["type"])
                        and entry.get("expanded_type_fingerprint") == sha(entry["type"].encode("utf-8"))
                        and isinstance(entry.get("dependencies"), list)
                        and isinstance(entry.get("axioms"), list)
                        and set(entry["axioms"]) <= {"propext", "Classical.choice", "Quot.sound"},
                        "Unbound type/dependency record or unproved axiom in declaration audit.")
            by_name = {entry["lean_name"]: entry for entry in entries}
            for node in nodes:
                if node.get("kind") in {"open_problem", "background"}:
                    continue
                declarations = node.get("lean_declarations", [])
                fingerprints = node.get("expanded_type_fingerprints", {})
                if len(declarations) == 1:
                    fingerprints = {declarations[0]: node.get("expanded_type_fingerprint")}
                require(set(fingerprints) == set(declarations), "Missing mapped type fingerprints.")
                actual_axioms = set()
                for declaration in declarations:
                    entry = by_name[declaration]
                    require(fingerprints[declaration] == entry["expanded_type_fingerprint"]
                            and mapped_file_matches(node, entry),
                            "Mapped type/proof differs from actual declaration audit.")
                    actual_axioms.update(entry["axioms"])
                require(actual_axioms == set(node.get("axioms", [])), "Mapped axioms differ from declaration audit.")
        except (ValueError, KeyError, TypeError, OSError, AttributeError):
            blockers.append("The actual public/private declaration and dependency catalogue is missing, stale or incomplete.")
    if state.get("synthetic"):
        blockers.append("Synthetic evidence is test-only.")
    from verification_evidence import enabled
    if evidence is None and enabled(state, value):
        evidence, context = verifier_evidence(run, state, value)
    if evidence is not None:
        blockers.extend(evidence["diagnostics"])
        for uid, use in evidence["uses"].items():
            if use["status"] == "conditional":
                conditional.append(f"{use['node']}/{uid}: {use['declaration']}")
            elif use["status"] in {"unresolved", "unverified"}:
                blockers.append(f"{use['node']}/{uid}: operative external result still needs Lean evidence.")
            if use["role"] == "proof" and not evidence["results"][use["result"]]["source"]:
                paper_blockers.append(f"{use['node']}/{uid}: the exact cited source statement is unavailable.")
    interface_checks = []
    if "verification_interface.py" in state.get("rules", {}).get("files", {}) and not state.get("synthetic"):
        from verification_interface import final_interface_evidence
        interface_blockers, interface_checks = final_interface_evidence(run, state, value, context=context)
        blockers.extend(interface_blockers)
    proof_checks = {}
    if ("proof_handoff_artifacts" in value
            or ("verification_proof.py" in state.get("rules", {}).get("files", {}) and not state.get("synthetic"))):
        from verification_proof import final_proof_evidence
        proof_blockers, proof_paper_blockers, handoffs = final_proof_evidence(run, state, value, context=context)
        blockers.extend(proof_blockers)
        paper_blockers.extend(proof_paper_blockers)
        proof_checks["proof_handoffs"] = handoffs
    if planned_checks:
        from verification_checks import final_check_evidence
        check_blockers, check_paper, checked = final_check_evidence(run, state, value)
        blockers.extend(check_blockers)
        paper_blockers.extend(check_paper)
        proof_checks["step5"] = checked
        if checked is None:
            for node in node_checks.values():
                if node.get("proof_required") is not False:
                    node["evidence_complete"] = False
                    node["blockers"].append("Missing exact Step 5 checks and review.")
    formal_complete = strict and not blockers and not conditional and not refuted
    return {"verification_policy": "strict" if strict else "legacy_evidence",
            "strict_formalization_complete": formal_complete,
            "machine_paper_correctness_supported": not blockers and not paper_blockers and not conditional and not refuted,
            "formalization_blockers": blockers, "paper_proof_blockers": paper_blockers,
            "blockers": blockers + paper_blockers, "conditional_dependencies": conditional,
            "node_checks": node_checks, "interface_checks": interface_checks, **proof_checks,
            **({"refuted_nodes": sorted(refuted) if proof_checks.get("step5") else []} if current_manuscript else {}),
            "human_review": "pending", "assessment_scope": "Recorded evidence gates; semantic judgments require genuine independent reviews."}


def verified_catalogue(run, state, report):
    """Load the actual compiler catalogue and its receipt for the frozen project."""
    from lean_environment_audit import PIN_FILES, inspected_rows
    from verification_impact import catalogue_metadata, read_catalogue

    project = state["artifacts"][report["project_artifact"]]
    record = state["artifacts"][report["declaration_catalog_artifact"]]
    path = (run / record["path"]).resolve()
    path.relative_to(run.resolve())
    files = {name: row["sha256"] for name, row in project["files"].items()
             if name.endswith(".lean") or name.rsplit("/", 1)[-1] in PIN_FILES}
    require(len(record["files"]) == 1, "An actual catalogue must be a single JSON artifact.")
    name, info = next(iter(record["files"].items()))
    catalogue_path = (path / name).resolve()
    catalogue_path.relative_to(path)
    catalogue_bytes = catalogue_path.read_bytes()
    require(sha(catalogue_bytes) == info["sha256"], "Catalogue artifact bytes changed.")
    catalogue = json.loads(catalogue_bytes)
    del catalogue_bytes
    command_id = report["project_commands"]["lean-dependency-audit"]
    cmd = state["commands"][command_id]
    receipt_path = (run / cmd["path"] / "receipt.json").resolve()
    receipt_path.relative_to(run.resolve())
    raw_receipt = receipt_path.read_bytes()
    require(sha(raw_receipt) == cmd["files"]["receipt.json"]["sha256"], "Catalogue receipt bytes changed.")
    receipt = json.loads(raw_receipt)
    require(cmd["files"]["stdout.txt"]["sha256"] == info["sha256"]
            and receipt["kind"] == "lean-dependency-audit" and receipt["exit_code"] == 0
            and receipt["inputs_unchanged"] is True and receipt["before"] == receipt["after"]
            and set(catalogue.get("scanned_files", {}).values()) <= set(receipt["before"].values()),
            "Catalogue must match the successful command output and its exact input hashes.")
    if "source_registry" in report and not state.get("synthetic"):
        arguments = receipt.get("argv", [])
        root = Path(catalogue["project"])
        tool_hashes = catalogue.get("extractor", {})
        invocation = arguments[:2]
        if len(arguments) >= 3 and arguments[1] == "-B":
            invocation = [arguments[0], arguments[2]]
        require(any(Path(argument).name == "lean_environment_audit.py" for argument in invocation)
                and all(receipt["before"].get(str(root / name)) == digest for name, digest in files.items())
                and all(tool_hashes.get(field) in receipt["before"].values()
                        for field in ("wrapper_sha256", "template_sha256")),
                "Bind the actual Lean audit command, audited files and extractor sources.")
    declarations = read_catalogue(catalogue, files)
    metadata = catalogue_metadata(catalogue)
    rows = catalogue["declarations"]
    imported = catalogue.get("inspected_declarations", [])
    inspected = inspected_rows(catalogue, rows, metadata["imported"] or {},
                               {row["lean_name"] for row in imported})
    require(inspected == imported, "Imported declaration identity or type is stale.")
    def comparisons(field):
        values = catalogue.get(field, [])
        require(isinstance(values, list) and all(
            isinstance(row, dict) and set(row) == {"interface", "proof", "equal"}
            and all(isinstance(row[key], str) for key in ("interface", "proof")) and type(row["equal"]) is bool
            for row in values), f"Malformed Lean {field} output.")
        return values
    return {"files": files, "rows": {row["lean_name"]: row for row in rows + imported},
            "declarations": declarations, "metadata": metadata,
            "modules": catalogue["modules"], "scanned_files": catalogue["scanned_files"],
            "statement_comparisons": comparisons("statement_comparisons"),
            "statement_negations": comparisons("statement_negations"),
            "project_sha256": project["sha256"], "catalogue_sha256": record["sha256"],
            "catalogue_file_sha256": info["sha256"]}


def verifier_evidence(run, state, report, *, final=True, pdf_cache=None, checks_id=None):
    from verification_evidence import enabled, seal, source_evidence

    if not enabled(state, report) or (not final and "source_registry" not in report
                                      and TASK_FILE not in state["rules"]["files"]):
        return None, None
    context, error = None, None
    if final:
        try:
            context = verified_catalogue(run, state, report)
        except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
            error = f"Unavailable/stale actual Lean catalogue: {exc}"
    evidence = source_evidence(run, state, report, context["rows"] if context else None,
                               final=final, pdf_cache=pdf_cache,
                               comparisons=context["statement_comparisons"] if context else (),
                               negations=context["statement_negations"] if context else ())
    evidence.pop("sha256")
    if context:
        from verifier_local_evidence import reference_blobs
        reference_blobs(run, state, report, evidence, checks_id=checks_id)
        if evidence["diagnostics"]:
            evidence["status"] = "incomplete"
    if error:
        evidence["diagnostics"].append(error)
        evidence["status"] = "incomplete"
    if context:
        evidence["catalogue_sha256"] = context["catalogue_sha256"]
        evidence["project_sha256"] = context["project_sha256"]
    return seal(evidence), context


def verification_revision(run, state, subject, report=None, evidence=None, context=None):
    from verification_evidence import dimension_evidence
    from verification_impact import read_nodes, roots_diagnostics, source_graph_diagnostics
    from verification_report import correspondence_index

    report = artifact_json(run, state, subject) if report is None else report
    index = correspondence_index(report)
    diagnostics = list(index["diagnostics"])
    coverage = report.get("coverage")
    if not isinstance(coverage, dict) or coverage.get("complete") is not True:
        diagnostics.append("Mathematical source coverage is incomplete.")
    if index["unmapped_nodes"] or index["unmapped_source_ids"]:
        diagnostics.append("Some source items or nodes are unmapped.")
    if report.get("input_sha256") != state["input"]["sha256"]:
        diagnostics.append("The report does not bind its frozen input.")

    def source_binding(entry):
        aid, digest = entry.get("source_artifact"), entry.get("source_sha256")
        record = state["artifacts"][aid] if isinstance(aid, str) and aid in state["artifacts"] else state["input"]
        available = {f["sha256"] for f in record["files"].values()}
        if aid is not None and (not isinstance(aid, str) or aid not in state["artifacts"]):
            diagnostics.append(f"{entry['id']}: unknown frozen source artifact.")
        if digest is not None and (not isinstance(digest, str)
                                   or digest != record["sha256"] and digest not in available):
            diagnostics.append(f"{entry['id']}: source hash does not bind the named snapshot.")
        return record["sha256"]

    nodes, unmatched = read_nodes(report, index, source_binding)
    if unmatched:
        diagnostics.append("The node inventory differs from the graph: " + ", ".join(unmatched))
    if any(not node.get("source_sha256") or not node.get("source_excerpt_sha256")
           for node in report["nodes"] if nodes[node["id"]]["math"]):
        diagnostics.append("Some mathematical nodes lack frozen source/excerpt bindings.")
    diagnostics.extend(source_graph_diagnostics(nodes))

    binding = {"run_id": state["id"], "subject_id": subject,
               "subject_sha256": state["artifacts"][subject]["sha256"],
               "input_sha256": state["input"]["sha256"],
               "project_sha256": None, "catalogue_sha256": None}
    declarations, metadata, files = {}, None, {}
    if evidence is None:
        evidence, context = verifier_evidence(run, state, report)
    try:
        if context is None:
            context = verified_catalogue(run, state, report)
        declarations, metadata, files = (context[key] for key in ("declarations", "metadata", "files"))
        rows = context["rows"]
        diagnostics.extend(roots_diagnostics(report, nodes, rows))
        binding.update({key: context[key] for key in ("catalogue_sha256", "project_sha256")})
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as error:
        diagnostics.append(f"Unavailable/stale Lean comparison evidence: {error}")
    dimensions = None
    if evidence is not None and "source_registry" in report:
        dimensions = dimension_evidence(run, state, report, evidence, context["rows"] if context else None)
    manuscript = {}
    if evidence and evidence.get("manuscript_policy"):
        from verification_manuscript import literature_snapshot, revision_inputs
        revision = revision_inputs(evidence)
        manuscript.update(manuscript=revision, literature=literature_snapshot(evidence, revision))
    return {"binding": binding, "nodes": nodes, "files": files, "declarations": declarations,
            "catalogue": metadata, "dimensions": dimensions,
            "diagnostics": sorted(set(diagnostics)), **manuscript}


def change_impact(run, state, subject, *, previous=None, report=None, evidence=None, context=None):
    from verification_impact import compare

    require(state["role"] == "verifier", "Change impact supports only Verifier runs.")
    report = artifact_json(run, state, subject) if report is None else report
    require(isinstance(report.get("nodes"), list) and isinstance(report.get("inventory"), list),
            "Change impact requires a frozen Verifier report.")
    if previous is None and "revision_baseline_artifact" in report:
        from verification_acceptance import selected_baseline
        previous = selected_baseline(run, state, report["revision_baseline_artifact"])
    if previous is None:
        # Use the last earlier export whose revision review is clear. A
        # partial export cannot hide nodes pending review in a later edition.
        baseline = None
        matched = False
        for event in state["events"]:
            details = event["details"]
            if event["action"] in REPORT_FREEZE_EVENTS and details.get("artifact") == subject:
                matched = True
                break
            if (event["action"] == "exported" and details.get("subject") != subject
                    and details.get("impact_review_status") in {None, "complete", "not_required"}):
                baseline = details["subject"]
        if matched and baseline:
            previous = run, state, baseline
    before = None
    if previous:
        before_run, before_state, before_subject = previous
        require(before_state["role"] == "verifier", "A baseline must be a Verifier run.")
        require(before_run != run or before_subject != subject, "Select two different report checkpoints.")
        before = verification_revision(before_run, before_state, before_subject)
    if before is None:
        return compare(None, {"nodes": report["nodes"], "dimensions": {} if "source_registry" in report else None, "binding": {
            "run_id": state["id"], "subject_id": subject,
            "subject_sha256": state["artifacts"][subject]["sha256"],
            "input_sha256": state["input"]["sha256"],
            "project_sha256": None, "catalogue_sha256": None,
        }})
    after = verification_revision(run, state, subject, report, evidence, context)
    if after["dimensions"] is not None:
        prior_numbers = {}
        for event in state["events"]:
            details = event["details"]
            if event["action"] in REPORT_FREEZE_EVENTS and details.get("artifact") == subject:
                break
            if event["action"] == "exported":
                prior_numbers.update(details.get("body_definition_numbers", {}))
        after["dimensions"]["historical_numbers"] = prior_numbers
    result = compare(before, after)
    if "manuscript" in after:
        from verification_assurance import enabled as local_enabled
        from verification_impact import seal
        from verification_manuscript import literature_queue, revision_changes
        changes = revision_changes(before.get("manuscript", {}), after["manuscript"])
        literature = literature_queue(before.get("literature", {}), after["literature"]) if local_enabled(state) else []
        if changes or literature:
            result.pop("sha256")
            if changes:
                result["manuscript_changes"] = changes
            if literature:
                result["literature_queue"] = literature
            result = seal(result)
    return result


def preflight(run, subject, phase="final"):
    """Read-only Verifier diagnostics before review; never an acceptance award."""
    run, state = state_of(run)
    require(state["role"] == "verifier", "preflight currently supports Verifier records only.")
    require(phase in {"inventory", "final"}, "Unknown preflight phase.")
    return preflight_report(run, state, subject, artifact_json(run, state, subject), phase)


def preflight_report(run, state, subject, value, phase, *, pdf_cache=None):
    require(isinstance(value.get("nodes"), list) and isinstance(value.get("inventory"), list),
            "Preflight requires a frozen Verifier inventory/report, not a review output.")
    require(all(isinstance(n, dict) for n in value["nodes"])
            and isinstance(value.get("source_items", []), list)
            and all(isinstance(sid, str) and sid.strip() for sid in value["inventory"])
            and all(isinstance(n.get("id"), str) and n["id"].strip() for n in value["nodes"]),
            "Malformed Verifier nodes/source_items/inventory IDs.")
    from verification_report import correspondence_index
    index = correspondence_index(value)
    diagnostics = list(index["diagnostics"])
    if index["unmapped_source_ids"] or index["unmapped_nodes"]:
        diagnostics.append("Some source items or nodes are unmapped.")
    if value.get("input_sha256") != state["input"]["sha256"]:
        diagnostics.append("Inventory/report is not bound to this frozen input.")
    for collection in (value.get("source_items", []), value["nodes"]):
        for entry in collection:
            if not isinstance(entry, dict):
                continue  # The correspondence index reports malformed items.
            aid = entry.get("source_artifact")
            if aid is not None and not isinstance(aid, str):
                diagnostics.append(f"{entry.get('id')}: source_artifact must be a string identifier.")
                continue
            record = state["artifacts"].get(aid) if aid else state["input"]
            if record is None:
                diagnostics.append(f"{entry.get('id')}: source artifact is not in this run: {aid}.")
            else:
                # Match the report contract: frozen input file/tree, or a file
                # of the named additional source artifact. An arbitrary artifact
                # manifest is not a source-file hash.
                hashes = {state["input"]["sha256"]} | {
                    f["sha256"] for f in state["input"]["files"].values()} | {
                    f["sha256"] for f in record["files"].values()}
                source_hash = entry.get("source_sha256")
                if not isinstance(source_hash, str) or source_hash not in hashes:
                    diagnostics.append(f"{entry.get('id')}: source hash is not in its declared source artifact/input.")
    bindings_ok = not diagnostics
    evidence, context = verifier_evidence(run, state, value, final=phase == "final", pdf_cache=pdf_cache)
    if evidence:
        diagnostics.extend(evidence["diagnostics"] + evidence["route_diagnostics"])
    assessment = (assess_verification(run, state, value, evidence, context=context)
                  if phase == "final" and bindings_ok else None)
    if assessment:
        diagnostics.extend(assessment["blockers"])
    diagnostics = list(dict.fromkeys(diagnostics))
    return {"ok": not diagnostics, "acceptance": False, "read_only": True,
            "phase": phase, "subject_id": subject,
            "subject_sha256": state["artifacts"][subject]["sha256"],
            "scope": "Metadata consistency/current source bindings" if phase == "inventory"
                     else "Metadata consistency/current source bindings and recorded evidence gates; final native review remains separate",
            "source_count": index["source_count"], "node_count": index["node_count"],
            "diagnostics": diagnostics, "recorded_assessment": assessment,
            **({"verification_task": evidence["verification_task"]}
               if evidence and "verification_task" in evidence else {}),
            **({"source_evidence": evidence} if evidence else {}),
            **({"change_impact": change_impact(run, state, subject, report=value,
                                               evidence=evidence, context=context)}
               if phase == "final" else {})}


def frozen_source_graph(run, state, subject, *, pdf_cache=None):
    from verification_graph import CHECK_SCHEMA, layout_diagnostics, source_binding_diagnostics

    require(state["role"] == "verifier", "Source graphs require a Verifier run.")
    report = artifact_json(run, state, subject, unique_keys=True)
    binding = {"run_id": state["id"], "input_sha256": state["input"]["sha256"],
               "subject_id": subject, "subject_sha256": state["artifacts"][subject]["sha256"]}
    diagnostics = layout_diagnostics(report)
    result = {"schema_version": CHECK_SCHEMA, "binding": binding, "read_only": True, "acceptance": False}
    if not diagnostics:
        check = preflight_report(run, state, subject, report, "inventory", pdf_cache=pdf_cache)
        diagnostics.extend(check["diagnostics"])
        evidence = check.get("source_evidence")
        if evidence is None:
            diagnostics.append("The frozen graph needs a current source registry.")
        else:
            diagnostics.extend(source_binding_diagnostics(report, evidence))
            result["source_evidence"] = evidence
        result.update(node_count=check["node_count"], source_count=check["source_count"],
                      coverage_complete_claim=report["coverage"]["complete"])
        if "verification_task" in check:
            result["verification_task"] = check["verification_task"]
    status = "invalid" if diagnostics else "checked" if report["coverage"]["complete"] else "partial"
    result.update(ok=not diagnostics, status=status, diagnostics=diagnostics)
    return result, report


def source_graph_impact(run, subject, baseline, baseline_run=None):
    from verification_graph import IMPACT_SCHEMA, compare_source_graphs, source_dimensions

    run, state = state_of(run)
    older = Path(baseline_run).expanduser().resolve() if baseline_run else run
    require(run != older or subject != baseline, "Select two different graph checkpoints.")
    older_state = state if older == run else state_of(older)[1]
    pdf_cache = {}
    before, previous_report = frozen_source_graph(older, older_state, baseline, pdf_cache=pdf_cache)
    after, current_report = frozen_source_graph(run, state, subject, pdf_cache=pdf_cache)
    if not before["ok"] or not after["ok"]:
        return {"schema_version": IMPACT_SCHEMA, "ok": False, "read_only": True, "acceptance": False,
                "baseline": before["binding"], "current": after["binding"],
                "diagnostics": [f"{edition}: {message}" for edition, snapshot in (("baseline", before), ("current", after))
                                for message in snapshot["diagnostics"]]}
    previous = source_dimensions(older, older_state, previous_report, before["source_evidence"])
    current = source_dimensions(run, state, current_report, after["source_evidence"])
    return compare_source_graphs(before, after, previous, current)


def export_run(run, subject, rid=None, *, completed_new_paper=None):
    with locked(run):
        run, state = state_of(run)
        if completed_new_paper is not None:
            require(state["role"] == "writer" and state.get("author_memory"),
                    "Completed new papers require a Writer task with author memory.")
            valid_id(completed_new_paper)
            earlier = {entry["completed_new_paper"] for entry in state["exports"] if "completed_new_paper" in entry}
            require(not earlier or earlier == {completed_new_paper}, "Reuse this task's completed paper ID.")
        if state["role"] == "verifier":
            from verification_delivery import export_verifier
            return export_verifier(run, state, subject, rid)
        value = artifact_json(run, state, subject)
        assessment = {"human_review": "pending", "synthetic": state.get("synthetic", False)}
        if state["role"] == "prover":
            validate_research(value, problem_from(run, state), complete=True)
            validate_obligation_history(run, state, value)
            critique = checked_review(run, state, subject, rid, ("passed", "ready_for_verifier"))
            require(set(critique.get("checked_claim_ids", [])) == {c["id"] for c in value["claims"]}, "Internal challenge must cover the exact current claims.")
            require(not any(o.get("status") == "open" and o.get("kind") in {"proof", "definition"} for o in critique.get("obligations", [])), "Challenge still declares open mathematical obligations.")
            for source in value.get("sources", []):
                if any(source["id"] in c.get("source_ids", []) for c in value["claims"]):
                    require(source["evidence_artifact"] in state["artifacts"], "Source evidence artifact is missing.")
                    require(source["evidence_artifact"] in state["artifacts"][rid]["metadata"]["evidence_hashes"], "Internal challenger did not receive the relied-on original source evidence.")
            assessment.update(internal_challenge="passed", formal_verification="not_started")
        elif state["role"] == "writer":
            assessment.update(submission_ready=False, author_approval="pending",
                              note="Draft/delivery export. Record acceptance against the run's frozen catalog "
                                   "and verification of the current manuscript.")
        if rid is not None:
            require(rid in state["artifacts"] and state["artifacts"][rid]["kind"] == "review", "Unknown review artifact.")
        eid = ident("EXPORT")
        destination = run / "exports" / eid
        destination.mkdir(parents=True)
        shutil.copytree(run / "input", destination / "input")
        shutil.copytree(run / state["artifacts"][subject]["path"], destination / "subject")
        shutil.copytree(run / "rules", destination / "rules")
        # Include the current run's complete evidence closure, rather than
        # leaving dangling absolute paths in a supposedly portable handoff.
        for aid, record in state["artifacts"].items():
            shutil.copytree(run / record["path"], destination / "evidence" / aid)
        for cid, record in state["commands"].items():
            shutil.copytree(run / record["path"], destination / "commands" / cid)
        save(destination / "problem.json", problem_from(run, state))
        save(destination / "assessment.json", assessment)
        save(destination / "run-record.json", state)
        files = manifest(destination)
        result = {"schema_version": SCHEMA, "kind": {"prover": "proof_candidate", "verifier": "verification_report", "writer": "writer_delivery", "collector": "collection_report"}[state["role"]],
                  "id": eid, "run_id": state["id"], "created_at": now(),
                  "synthetic": state.get("synthetic", False),
                  "input_sha256": state["input"]["sha256"], "subject_id": subject,
                  "subject_sha256": state["artifacts"][subject]["sha256"], "review_id": rid,
                  "assessment": assessment, "files": files}
        completion = {} if completed_new_paper is None else {"completed_new_paper": completed_new_paper}
        result.update(completion)
        save(destination / "manifest.json", result, exclusive=True)
        state["exports"].append({"id": eid, "path": destination.relative_to(run).as_posix(),
                                 "manifest_sha256": sha((destination / "manifest.json").read_bytes()), **completion})
        details = {"id": eid, "subject": subject, **completion}
        persist(run, state, "exported", details)
        return {"export": str(destination), "manifest": result}


def validate_problem(problem):
    for key in ("id", "category_id", "canonical_key", "title", "question", "origin", "status", "priority"):
        require(problem.get(key), f"Problem lacks {key}.")
    require(isinstance(problem.get("sources"), list), "Problem sources must be an array; it may be empty for a locally defined problem.")
    valid_id(problem["id"])
    valid_id(problem["category_id"])
    require(problem["question"].get("statement") and problem["question"].get("success_criterion"), "Problem requires an exact statement and success criterion.")
    origin = problem["origin"]
    require(origin.get("kind") in {"external_source", "researcher_defined", "agent_derived"}, "Invalid problem origin.")
    require(origin.get("description") and origin.get("verification_state") in {"unverified", "local_only", "search_checked", "source_verified"}, "Missing provenance scope.")
    status = problem["status"]
    require(status.get("value") in {"open", "preprint_solved", "solved"} and status.get("scope"), "Invalid or unscoped mathematical status.")
    sources = {s["id"]: s for s in problem["sources"]}
    require(len(sources) == len(problem["sources"]), "Duplicate source IDs.")
    for sid in origin.get("source_refs", []):
        require(sid in sources, "Origin refers to an unknown source.")
    if origin["kind"] == "external_source":
        require(origin.get("source_refs"), "External problem requires its original source.")
    for source in sources.values():
        require(all(source.get(k) for k in ("url", "title", "supports", "limitations")), "A source needs identity, support and limitations.")
        if origin["verification_state"] == "source_verified" and source["id"] in origin.get("source_refs", []):
            locator = source.get("evidence_locator", {})
            require(locator.get("value") and locator.get("excerpt") and source.get("evidence_artifact"), "Verified origin requires a located primary-text excerpt and evidence artifact.")
    if status["value"] != "open":
        resolution = status.get("resolution_source_ids", [])
        require(resolution and all(s in sources for s in resolution), "Resolution needs exact source bindings.")
        for sid in resolution:
            source = sources[sid]
            require(all(source.get(k) for k in ("version", "exact_statement", "applicability", "evidence_artifact", "publication_state")), "Resolution scope/version/publication evidence is incomplete.")
            if status["value"] == "solved":
                require(source["publication_state"] in {"published", "accepted"}, "A preprint alone does not support solved.")
    stars = problem["priority"].get("stars")
    require(type(stars) is int and stars in {1, 2, 3} and problem["priority"].get("reason"), "Priority requires 1-3 stars and a reason.")
    if stars == 3:
        require(all(problem["priority"].get(k) is True for k in ("longstanding", "broad_impact", "high_difficulty")), "Three stars requires all three supporting signals.")


def collector_commit(run, subject, rid):
    run, state = state_of(run)
    require(state["role"] == "collector", "Only Collector can commit a problem.")
    checked_review(run, state, subject, rid)
    candidate = artifact_json(run, state, subject)
    problem = candidate.get("problem", candidate)
    validate_problem(problem)
    evidence_hashes = state["artifacts"][rid]["metadata"]["evidence_hashes"]
    for source in problem["sources"]:
        aid = source.get("evidence_artifact")
        if aid:
            require(aid in evidence_hashes and aid in state["artifacts"], "Review did not receive the exact source artifact.")
    ws = run.parent.parent
    with locked(ws):
        catalog_path = ws / "problems.json"
        catalog = load(catalog_path) if catalog_path.exists() else {"schema_version": SCHEMA, "synthetic": state.get("synthetic", False), "revision": 0, "categories": {}, "problems": []}
        require(catalog.get("synthetic", False) == state.get("synthetic", False), "Do not mix synthetic and real collection records in one workspace.")
        pid, category = problem["id"], problem["category_id"]
        old = next((p for p in catalog["problems"] if p["id"] == pid), None)
        require(not any(p["canonical_key"] == problem["canonical_key"] and p["id"] != pid for p in catalog["problems"]), "A different ID already owns this canonical problem.")
        if old and old.get("subject_sha256") == state["artifacts"][subject]["sha256"]:
            return {"id": pid, "revision": old["revision"], "reused": True}
        revision = old["revision"] + 1 if old else 1
        record = {"schema_version": "2.0", "problem": problem,
                  "record": {"revision": revision, "created_at": old["created_at"] if old else now(), "updated_at": now()},
                  "audit": {"run_id": state["id"], "subject_id": subject,
                            "subject_sha256": state["artifacts"][subject]["sha256"], "review_id": rid,
                            "review_sha256": state["artifacts"][rid]["sha256"],
                            "reviewer_session_id": state["artifacts"][rid]["producer_session_id"]}}
        revision_path = Path("records") / "revisions" / pid / f"{revision:06d}.json"
        save(ws / revision_path, record, exclusive=True)
        digest = sha((ws / revision_path).read_bytes())
        relative = Path("problems") / category / (pid + ".json")
        entry = {"id": pid, "title": problem["title"], "summary": problem["question"].get("summary", ""),
                 "category_id": category, "canonical_key": problem["canonical_key"],
                 "status": problem["status"]["value"], "stars": problem["priority"]["stars"],
                 "revision": revision, "created_at": record["record"]["created_at"],
                 "path": relative.as_posix(), "revision_path": revision_path.as_posix(), "sha256": digest,
                 "subject_sha256": state["artifacts"][subject]["sha256"]}
        catalog["problems"] = [p for p in catalog["problems"] if p["id"] != pid] + [entry]
        catalog["problems"].sort(key=lambda p: (-p["stars"], p["id"]))
        catalog["categories"].setdefault(category, {"name": category})
        catalog["revision"] += 1
        # Immutable revision first; atomic catalog second; readable projection
        # last. The catalog always names a complete authoritative revision.
        save(catalog_path, catalog)
        save(ws / relative, record)
        return {"id": pid, "revision": revision, "path": str(ws / relative), "sha256": digest}


def search_record(run, source):
    run, state = state_of(run)
    require(state["role"] == "collector", "Search records belong to Collector.")
    value = load(source)
    require(value.get("mode") in {"baseline", "update"}, "Search mode must be baseline or update.")
    require(isinstance(value.get("queries"), list), "Search record needs actual query observations.")
    ws = run.parent.parent
    with locked(ws):
        path = ws / "search-record.json"
        ledger = load(path) if path.exists() else {"schema_version": SCHEMA, "queries": {}, "runs": [], "baseline_complete": False}
        for query in value["queries"]:
            require(all(query.get(k) for k in ("provider", "query", "status")), "Incomplete query observation.")
            require(query["status"] in {"success", "failed", "bounded", "exhausted"}, "Invalid search status.")
            key = sha(encoded({"provider": query["provider"], "query": " ".join(query["query"].lower().split())}))
            previous = ledger["queries"].get(key, {})
            observed = dict(query, observed_at=now(), run_id=state["id"])
            if query["status"] == "failed":
                observed["watermark"] = previous.get("watermark")
                observed["cursor"] = previous.get("cursor")
            observed["seen_ids"] = sorted(set(previous.get("seen_ids", [])) | set(query.get("seen_ids", [])))
            ledger["queries"][key] = observed
        summary = {"run_id": state["id"], "time": now(), "mode": value["mode"],
                   "coverage": value.get("coverage", "bounded"), "stable_rounds": value.get("stable_rounds", 0),
                   "complete": value.get("complete") is True and value.get("stable_rounds", 0) >= 2
                   and bool(value["queries"]) and value.get("frontier_closed") is True
                   and not value.get("synthetic", False) and not state.get("synthetic", False)
                   and not any(q["status"] in {"failed", "bounded"} for q in ledger["queries"].values())}
        ledger["runs"].append(summary)
        if value["mode"] == "baseline" and summary["complete"]:
            ledger["baseline_complete"] = True
        save(path, ledger)
        return summary


def continue_run(run, extra_rounds, seconds=None):
    require(extra_rounds > 0, "Explicit positive additional rounds are required.")
    with locked(run):
        run, state = state_of(run)
        old_limit = state["budget"]["max_rounds"]
        state["budget"]["max_rounds"] = ((old_limit if old_limit is not None else state["budget"]["completed_rounds"])
                                             + extra_rounds)
        if seconds is not None:
            require(seconds > 0, "Additional time must be positive.")
            state["budget"]["max_seconds"] = seconds
        state["budget"]["segment_started_at"] = now()
        state["status"] = "ready"
        persist(run, state, "continued", {"extra_rounds": extra_rounds, "segment_seconds": seconds})
        return {"run": str(run), "budget": state["budget"], "note": "Previous reviews/exports remain historical; review the new candidate separately."}


def source_graph_review_packet(run, state, subject, baseline, baseline_review):
    from verification_contract import graph_review_scope
    from verification_graph import (REVIEW_SCHEMA, evidence_artifacts, graph_summary,
                                    repeated_step_citations, review_revision, seal)

    require(not baseline_review or baseline, "A prior graph review needs its exact baseline graph.")
    require(not baseline or baseline != subject, "Select a different graph checkpoint as the baseline.")
    pdf_cache = {}
    current, report = frozen_source_graph(run, state, subject, pdf_cache=pdf_cache)
    require(current["ok"], "Current source graph: " + " ".join(current["diagnostics"]))
    source = current["source_evidence"]
    bound = set(evidence_artifacts(source))
    summary = graph_summary(current, report)
    scope = summary["node_ids"]
    revision = None
    if baseline:
        before, previous = frozen_source_graph(run, state, baseline, pdf_cache=pdf_cache)
        require(before["ok"], "Baseline source graph: " + " ".join(before["diagnostics"]))
        prior = checked_review(run, state, baseline, baseline_review,
                               verdicts=("passed", "needs_work", "inconclusive", "rejected")) if baseline_review else None
        revision = review_revision(run, state, before, current, previous, report, prior)
        scope = revision["inspect_node_ids"]
        bound.update(evidence_artifacts(before["source_evidence"]))
        bound.add(baseline)
        if baseline_review:
            bound.add(baseline_review)
    detail = {
        "schema_version": REVIEW_SCHEMA, "binding": current["binding"], "status": current["status"],
        "coverage_complete_claim": current["coverage_complete_claim"],
        **summary, "baseline_review": baseline_review, "revision": revision,
        "shared_step_citations": repeated_step_citations(source, set(scope)),
    }
    if registered := graph_review_scope(source):
        detail["inventory_contract"] = registered
    from verification_inventory import enabled as sections_enabled, source_packet
    if sections_enabled(run, state):
        detail["section_inventory"] = source_packet(run, state)
    return seal(detail), bound


def review_packet(run, subject, evidence=(), *, inventory=False, baseline=None, baseline_review=None):
    run, state = state_of(run)
    require(subject in state["artifacts"], "Review subject is missing.")
    require(inventory or not (baseline or baseline_review), "Use --inventory for a source graph baseline.")
    record = state["artifacts"][subject]
    proof = None
    step5 = None
    report = None
    source_edits = {}
    inventory_review = None
    if inventory:
        inventory_review, bound = source_graph_review_packet(run, state, subject, baseline, baseline_review)
        evidence = sorted(set(evidence) | bound)
    elif state["role"] == "verifier" and len(record["files"]) == 1 and next(iter(record["files"])).endswith(".json"):
        report = artifact_json(run, state, subject)
        if is_report(report) and report.get("revision_baseline_artifact"):
            evidence = sorted(set(evidence) | {report["revision_baseline_artifact"]})
        if is_report(report):
            from verification_review_edits import evidence_ids, linked_edits
            source_edits = linked_edits(run, state, report)
            evidence = sorted(set(evidence) | evidence_ids(source_edits))
    if state["role"] == "verifier" and record["kind"] in {"lean-checks", "step6-subject"}:
        from verification_checks import review_packet as lean_review_packet
        checked = artifact_json(run, state, subject, unique_keys=True)
        if record["kind"] == "lean-checks":
            check_record = checked
            step5 = lean_review_packet(run, state, check_record, checks_id=subject)
        else:
            checks = checked["step5_checks_artifact"]
            check_record = artifact_json(run, state, checks, unique_keys=True)
            step5 = lean_review_packet(run, state, check_record, checks_id=checks)
            step5["required_evidence_artifacts"] = sorted(set(step5["required_evidence_artifacts"])
                                                         | {checks, checked["step5_review_id"]})
        evidence = sorted(set(evidence) | set(step5["required_evidence_artifacts"]))
        reused = check_record.get("reused_machine_evidence")
        if reused:
            previous = {reused["checks"]: reused["checks_sha256"], reused["plan"]: reused["plan_sha256"]}
            require(all(state["artifacts"].get(aid, {}).get("sha256") == digest for aid, digest in previous.items()),
                    "Reused machine evidence differs from the recorded previous checks and plan.")
            evidence = sorted(set(evidence) | previous.keys())
            step5["reused_machine_evidence"] = reused
    if state["role"] == "verifier" and record["kind"] == "proof-preflight":
        from verification_proof import review_artifacts
        proof = artifact_json(run, state, subject, unique_keys=True)
        evidence = sorted(set(evidence) | set(review_artifacts(proof)))
    require(all(aid in state["artifacts"] for aid in evidence), "Review evidence is missing.")
    result = {"schema_version": SCHEMA, "role": state["role"], "run_id": state["id"],
            "subject_id": subject, "subject_sha256": record["sha256"],
            "producer_session_id": record["producer_session_id"],
            "subject_path": str(run / record["path"]), "subject_files": record["files"],
            "input_path": str(run / "input"), "input_sha256": state["input"]["sha256"],
            "rules_path": str(run / "rules"),
            "evidence_hashes": {aid: state["artifacts"][aid]["sha256"] for aid in evidence},
            "evidence_paths": {aid: str(run / state["artifacts"][aid]["path"]) for aid in evidence}}
    task = read_task(run, state) if state["role"] == "verifier" else None
    if task:
        result["verification_task"] = task
    if inventory:
        result["inventory_review"] = inventory_review
        return result
    if state["role"] == "verifier" and record["kind"] == "interface":
        from verification_interface import lean_packet
        result["lean_interface"] = lean_packet(run, state, subject)
    if proof is not None:
        result["proof_preflight"] = {
            "nodes": proof["nodes"], "required_evidence_artifacts": review_artifacts(proof),
            "source_evidence_sha256": proof["source_evidence"]["sha256"],
            "audit_receipt": str(run / state["commands"][proof["audit"]["project_commands"]["lean-dependency-audit"]]
                                 ["path"] / "receipt.json")}
    if step5 is not None:
        result["lean_checks"] = step5
    if source_edits:
        result["source_review_edits"] = source_edits
    if is_report(report):
        source, context = verifier_evidence(run, state, report)
        if source:
            result["source_evidence"] = source
        result["change_impact"] = change_impact(run, state, subject, report=report,
                                                evidence=source, context=context)
        impact = result["change_impact"]
        from verification_acceptance import review_contract
        result["acceptance_review"] = review_contract(state, subject, report, impact, edits=source_edits)
        if impact["before"]:
            baseline_id = impact["before"]["subject_id"]
            if report.get("revision_baseline_artifact"):
                from verification_acceptance import selected_baseline
                base_run, base_state, baseline_id = selected_baseline(run, state, report["revision_baseline_artifact"])
            else:
                base_run, base_state = run, state
            baseline = artifact_json(base_run, base_state, baseline_id)
            result["change_impact_files"] = {}
            for label, aid, owner, owner_state in (
                    ("baseline_report", baseline_id, base_run, base_state),
                    ("baseline_project", baseline.get("project_artifact"), base_run, base_state),
                    ("baseline_catalogue", baseline.get("declaration_catalog_artifact"), base_run, base_state),
                    ("current_project", report.get("project_artifact"), run, state),
                    ("current_catalogue", report.get("declaration_catalog_artifact"), run, state)):
                if isinstance(aid, str) and aid in owner_state["artifacts"]:
                    item = owner_state["artifacts"][aid]
                    result["change_impact_files"][label] = {
                        "artifact_id": aid, "sha256": item["sha256"], "path": str(owner / item["path"]),
                    }
    return result


def doctor(ws=None):
    problems = []
    for role in ROLES:
        skill = ROOT / ".agents" / "skills" / ("pmr-" + role) / "SKILL.md"
        if not skill.is_file():
            problems.append(f"Missing skill: {skill}")
    if ws:
        ws = Path(ws).resolve()
        for run_file in sorted((ws / "runs").glob("*/run.json")):
            try:
                run, state = state_of(run_file.parent)
                if state["role"] == "verifier":
                    read_task(run, state)
                for item in state["exports"]:
                    check, _, _ = verify_bundle(run / item["path"], item["manifest_sha256"])
                    require(check["ok"], "Export evidence changed.")
            except (ValueError, KeyError, OSError, json.JSONDecodeError) as exc:
                problems.append(f"{run_file.parent.name}: {exc}")
        catalog = ws / "problems.json"
        if catalog.exists():
            for entry in load(catalog)["problems"]:
                for key in ("path", "revision_path"):
                    path = ws / entry[key]
                    if not path.is_file() or sha(path.read_bytes()) != entry["sha256"]:
                        problems.append(f"Catalog {entry['id']}: invalid {key}; use the committed revision as recovery evidence.")
    return {"ok": not problems, "problems": problems,
            "tools": {name: shutil.which(name) for name in ("codex", "python3", "lake", "lean", "latexmk", "latexdiff",
                                                           "pdftotext", "pdfinfo", "pdftohtml", "pdftoppm", "qpdf")}}


def start_command(role, *, prompt="", ws=None, run=None, batch=False, model=None, dry_run=False, codex_bin=None):
    project = ROOT / "projects" / role
    text = f"Use $pmr-{role}. Read this project's AGENTS.md and perform the requested research using native Codex tools and the skill."
    sealed = False
    if run:
        selected, state = state_of(run)
        require(state["role"] == role, "The selected run belongs to a different project.")
        if role == "verifier":
            from verifier_custody import protected
            sealed = protected(state)
            subject = None
            for aid, record in reversed(state["artifacts"].items()):
                if record["kind"] == "review":
                    continue
                try:
                    if is_report(artifact_json(selected, state, aid)):
                        subject = aid
                        break
                except ValueError:
                    continue
            text = resume_prompt(selected, state, subject, read_task(selected, state))
        else:
            text += f"\nContinue this exact run using its frozen rules, input and history: {selected}. Do not create a replacement run or silently increase its budget."
    if ws:
        text += f"\nPersistent workspace: {workspace(role, ws)}"
    if prompt:
        text += "\n\nUser task:\n" + prompt
    elif not (run and role == "verifier"):
        text += "\nRead existing work if present; if no concrete task/input has been supplied, ask for it before starting research."
    executable = codex_bin or shutil.which("codex") or "codex"
    if sealed:
        from verifier_custody import codex_worker, work_directory, worker_environment
        work = work_directory(selected)
        text += ("\nThis run uses protected custody. You can write only under " + str(work) + ". "
                 "Prepare candidate files and report the exact host-side record commands. "
                 "The custodian executes commands that publish artifacts, reviews and acceptance.")
        argv = codex_worker(executable, selected, model, text, dry_run=dry_run)
        if dry_run:
            return {"argv": argv, "cwd": str(work), "skill": "pmr-verifier", "executes_model": False, "custody": True}
        os.execvpe(executable, argv, worker_environment(work))
    argv = [executable] + (["exec"] if batch else []) + ["--cd", str(project), "--sandbox", "workspace-write"]
    if ws and workspace(role, ws) != project and project not in workspace(role, ws).parents:
        argv += ["--add-dir", str(workspace(role, ws))]
    if run and project not in selected.parents:
        argv += ["--add-dir", str(selected)]
    if model:
        argv += ["--model", model]
    argv += [text]
    if dry_run:
        return {"argv": argv, "cwd": str(project), "skill": "pmr-" + role, "executes_model": False}
    if ws:
        workspace(role, ws).mkdir(parents=True, exist_ok=True)
    os.execvp(executable, argv)


def parser():
    from verification_cleanup import add_cleanup_option
    from verification_workflow import add_cli as add_workflow_cli, add_claim_option

    result = argparse.ArgumentParser(description=__doc__)
    sub = result.add_subparsers(dest="action", required=True)
    start = sub.add_parser("start", help="Start a native Codex session for one project")
    start.add_argument("role", choices=ROLES)
    start.add_argument("--prompt", default="")
    start.add_argument("--workspace")
    start.add_argument("--run")
    start.add_argument("--exec", dest="batch", action="store_true")
    start.add_argument("--model")
    start.add_argument("--dry-run", action="store_true")
    start.add_argument("--codex-bin")
    new = sub.add_parser("new", help="Freeze a task input and its current role rules")
    new.add_argument("role", choices=ROLES)
    new.add_argument("--input", required=True)
    new.add_argument("--workspace")
    new.add_argument("--title")
    new.add_argument("--max-rounds", type=int, help="Explicit user total-round cap; omitted means completion-driven continuation")
    new.add_argument("--max-seconds", type=int)
    new.add_argument("--verification-scope", choices=SCOPES, help="Verifier intake scope")
    new.add_argument("--proof-route", choices=PROOF_ROUTES, help="Verifier intake proof-route requirement")
    new.add_argument("--target", help="Exact authorized target for scoped Verifier work")
    new.add_argument("--require-source-id", action="append", default=[], help="A known source node the report must cover")
    new.add_argument("--proof-route-id", action="append", default=[], help="An explicit original-route target in a scoped task")
    new.add_argument("--entrypoint", help="Designated TeX main file relative to the frozen Verifier input")
    new.add_argument("--edition-pdf", help="Designated reader PDF relative to the frozen Verifier input")
    new.add_argument("--require-reproduction", action="store_true",
                     help="Require a fresh archived-project build and replay at formal Verifier delivery")
    add_cleanup_option(new)
    new.add_argument("--handoff-bundle", help="Native export directory containing the selected Verifier input")
    new.add_argument("--handoff-manifest-sha256", help="Manifest SHA-256 returned by verify-bundle")
    new.add_argument("--synthetic", action="store_true", help="Mark fixtures/test data; never grants real mathematical acceptance")
    new.add_argument("--sealed", action="store_true", default=None, help="Also enable protected custody for a synthetic Verifier run")
    worker = sub.add_parser("verifier-worker", help="Execute a command with only the selected Verifier work directory writable")
    worker.add_argument("run")
    worker.add_argument("argv", nargs=argparse.REMAINDER, help="Use -- followed by the worker command")
    memory = new.add_mutually_exclusive_group()
    memory.add_argument("--author-memory-profile", help="Use an explicitly selected Writer preference profile")
    memory.add_argument("--without-author-memory", action="store_true", help="Start a Writer run without recalled preferences")
    from writer_memory import add_cli as add_writer_memory_cli
    add_writer_memory_cli(sub)
    bundle = sub.add_parser("verify-bundle", help="Check every file in a native handoff manifest")
    bundle.add_argument("bundle")
    bundle.add_argument("--expected-manifest-sha256", help="Manifest SHA-256 received separately from the producer")
    pages = sub.add_parser("pdf-pages", help="Read a PDF's page count or render selected pages to PNG")
    pages.add_argument("pdf")
    pages.add_argument("--page", action="append", type=int, default=[], help="Physical page number starting at 1, repeat for more pages")
    pages.add_argument("--output", help="New directory for the requested PNG pages")
    pages.add_argument("--expected-sha256", help="Expected SHA-256 of the exact PDF file")
    pages.add_argument("--dpi", type=int, default=150, help="PNG resolution (default: 150)")
    from verification_contract import add_cli as add_contract_cli
    add_contract_cli(sub)
    from verification_inventory import add_cli as add_inventory_cli
    add_inventory_cli(sub)
    from verification_historical import add_cli as add_historical_cli
    add_historical_cli(sub)
    span = sub.add_parser("source-span", help="Generate a hash-bound excerpt from a frozen Verifier file")
    span.add_argument("run")
    span.add_argument("--file", required=True, help="File path relative to the frozen input or artifact")
    span.add_argument("--artifact", help="Frozen evidence checkpoint containing the file")
    selector = span.add_mutually_exclusive_group()
    selector.add_argument("--lines", nargs=2, type=int, metavar=("FIRST", "LAST"), help="Inclusive one-based text lines")
    selector.add_argument("--bytes", dest="offsets", nargs=2, type=int, metavar=("START", "END"),
                          help="Zero-based half-open UTF-8 byte range")
    selector.add_argument("--match", help="Exact unique text to select")
    span.add_argument("--page", type=int, help="One-based physical PDF page")
    span.add_argument("--box", nargs=4, type=int, metavar=("X", "Y", "WIDTH", "HEIGHT"),
                      help="PDF crop in points from the upper left")
    listing = sub.add_parser("list")
    listing.add_argument("role", choices=ROLES)
    listing.add_argument("--workspace")
    status = sub.add_parser("status")
    status.add_argument("run")
    progress = sub.add_parser("progress", help="Publish live phase observations without changing acceptance")
    progress.add_argument("run")
    progress.add_argument("--phase", required=True)
    progress.add_argument("--message", required=True)
    progress.add_argument("--state", choices=("running", "waiting", "completed", "failed"), default="running")
    progress.add_argument("--session")
    progress.add_argument("--completed", type=int)
    progress.add_argument("--total", type=int)
    progress.add_argument("--node", help="Stable node ID in the frozen report/candidate")
    progress.add_argument("--subject", help="Exact frozen report/candidate artifact for --node")
    from verifier_phase_metrics import add_cli as add_phase_cli
    add_phase_cli(sub)
    for name in ("checkpoint", "round"):
        cp = sub.add_parser(name)
        cp.add_argument("run")
        cp.add_argument("--file", required=True)
        cp.add_argument("--session")
        cp.add_argument("--review", help="Actual challenge review required to complete a Prover round")
    rev = sub.add_parser("review")
    rev.add_argument("run")
    rev.add_argument("--subject", required=True)
    rev.add_argument("--file", required=True)
    rev.add_argument("--session", required=True)
    rev.add_argument("--evidence-artifact", action="append", default=[])
    add_claim_option(rev)
    packet = sub.add_parser("review-packet", help="Read the exact packet bindings for a fresh native reviewer")
    packet.add_argument("run")
    packet.add_argument("--subject", required=True)
    packet.add_argument("--evidence-artifact", action="append", default=[])
    packet.add_argument("--inventory", action="store_true", help="Create a compact, source-only Step 2 review packet")
    packet.add_argument("--baseline", help="Earlier source graph checkpoint in this run (inventory only)")
    packet.add_argument("--baseline-review", help="Independent review of that exact baseline (inventory only)")
    pre = sub.add_parser("preflight", help="Read-only Verifier metadata/evidence diagnostics before review")
    pre.add_argument("run")
    pre.add_argument("--subject", required=True)
    pre.add_argument("--phase", choices=("inventory", "final"), default="final")
    graph = sub.add_parser("verify-graph", help="Check the structure and source bindings of a frozen Verifier graph")
    graph.add_argument("run")
    graph.add_argument("--subject", required=True)
    graph_view = graph.add_mutually_exclusive_group()
    graph_view.add_argument("--summary", action="store_true", help="Print checks, evidence digests and counts")
    graph_view.add_argument("--node", action="append", default=[], help="Print selected node evidence (repeatable)")
    graph_diff = sub.add_parser("graph-impact", help="Compare two frozen source graphs without Lean evidence")
    graph_diff.add_argument("run")
    graph_diff.add_argument("--subject", required=True)
    graph_diff.add_argument("--baseline", required=True, help="Earlier source graph checkpoint")
    graph_diff.add_argument("--baseline-run", help="Verifier run that contains the earlier checkpoint")
    from verification_interface import add_cli
    add_cli(sub)
    from verification_proof import add_cli as add_proof_cli
    add_proof_cli(sub)
    from verification_checks import add_cli as add_checks_cli
    from verification_check_rebind import add_cli as add_check_rebind_cli
    from verification_review_edits import add_cli as add_source_edit_cli
    add_checks_cli(sub)
    add_check_rebind_cli(sub)
    add_source_edit_cli(sub)
    from lean_lookup import add_cli as add_lean_lookup_cli
    add_lean_lookup_cli(sub)
    from verification_acceptance import add_cli as add_acceptance_cli
    add_acceptance_cli(sub)
    from verification_delivery import add_cli as add_delivery_cli
    add_delivery_cli(sub)
    add_workflow_cli(sub)
    impact = sub.add_parser("change-impact", help="Compare frozen Verifier reports; output the review queue as JSON")
    impact.add_argument("run")
    impact.add_argument("--subject", required=True)
    impact.add_argument("--baseline", help="Explicit older report checkpoint; default is the preceding export with no outstanding revision review")
    impact.add_argument("--baseline-run", help="Verifier run containing --baseline; defaults to this run")
    for name in ("export", "collector-commit"):
        exp = sub.add_parser(name)
        exp.add_argument("run")
        exp.add_argument("--subject", required=True)
        exp.add_argument("--review", required=name == "collector-commit")
        if name == "export":
            exp.add_argument("--completed-new-paper", metavar="PAPER-ID",
                             help="Count the completed full Writer manuscript under its stable paper ID")
    search = sub.add_parser("search-record")
    search.add_argument("run")
    search.add_argument("--file", required=True)
    cont = sub.add_parser("continue")
    cont.add_argument("run")
    cont.add_argument("--extra-rounds", required=True, type=int)
    cont.add_argument("--max-seconds", type=int)
    check = sub.add_parser("command", help="Save an actual process result and exact input bindings")
    check.add_argument("run")
    check.add_argument("--cwd", required=True)
    check.add_argument("--bind", action="append", default=[])
    check.add_argument("--timeout", type=int, default=300)
    check.add_argument("--node", help="Attach the actual process heartbeat to this node")
    check.add_argument("--subject", help="Exact frozen report/candidate artifact for --node")
    check.add_argument("--kind", default="other", choices=("other", "lean-build", "lean-type", "lean-axioms", "lean-trust", "lean-clean-build", "lean-kernel-replay", "lean-project-build", "lean-dependency-audit", "lean-placeholder-scan", "tex-build", "pdf-render"))
    doc = sub.add_parser("doctor")
    doc.add_argument("--workspace")
    return result


def main(argv=None):
    raw = list(sys.argv[1:] if argv is None else argv)
    process_argv = []
    cli = parser()
    if raw[:1] == ["command"]:
        if "--" in raw:
            boundary = raw.index("--")
            process_argv, raw = raw[boundary + 1:], raw[:boundary]
        elif "-h" not in raw and "--help" not in raw:
            cli.error("command requires -- followed by the actual process argv")
    args = cli.parse_args(raw)
    try:
        action = args.action
        if action == "start":
            result = start_command(args.role, prompt=args.prompt, ws=args.workspace, run=args.run,
                                   batch=args.batch, model=args.model, dry_run=args.dry_run, codex_bin=args.codex_bin)
        elif action == "new":
            task = None
            if (args.verification_scope is not None or args.proof_route is not None
                    or args.target is not None or args.require_source_id or args.proof_route_id or args.require_reproduction):
                task = {"scope": args.verification_scope, "proof_route": args.proof_route,
                        "target": args.target, "required_source_ids": args.require_source_id,
                        "required_proof_ids": args.proof_route_id, "require_reproduction": args.require_reproduction}
            result = new_run(args.role, args.input, output=args.workspace, title=args.title,
                             rounds=args.max_rounds, seconds=args.max_seconds, synthetic=args.synthetic,
                             verification_task=task, entrypoint=args.entrypoint, edition_pdf=args.edition_pdf,
                             handoff_bundle=args.handoff_bundle,
                             handoff_manifest_sha256=args.handoff_manifest_sha256,
                             author_memory_profile=args.author_memory_profile,
                             without_author_memory=args.without_author_memory, cleanup=args.cleanup, sealed=args.sealed)
        elif action == "verifier-worker":
            from verifier_custody import run_worker
            work_argv = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
            require(work_argv, "Supply a worker command after --.")
            return run_worker(args.run, work_argv)
        elif action == "writer-memory":
            from writer_memory import run_cli
            result = run_cli(args)
        elif action == "verify-bundle":
            result, _, _ = verify_bundle(args.bundle, args.expected_manifest_sha256)
        elif action == "pdf-pages":
            from source_display import render_pdf_pages
            result = render_pdf_pages(args.pdf, args.page, args.output,
                                      expected_sha256=args.expected_sha256, dpi=args.dpi)
        elif action == "intake-edition":
            from verification_contract import create_edition
            result = create_edition(args)
        elif action == "section-inventory":
            from verification_inventory import source_packet
            run, state = state_of(args.run)
            require(state["role"] == "verifier", "Section census requires a Verifier run.")
            result = source_packet(run, state)
        elif action == "section-inventory-save":
            from verification_inventory import save_observations
            result = save_observations(args)
        elif action == "history-check":
            from verification_historical import run_check
            result = run_check(args)
        elif action == "source-span":
            from verification_evidence import FrozenSources
            run, state = state_of(args.run)
            require(state["role"] == "verifier", "Source spans require a Verifier run.")
            try:
                result = FrozenSources(run, state).generate(args.file, artifact=args.artifact, lines=args.lines,
                                                            offsets=args.offsets, match=args.match,
                                                            page=args.page, box=args.box)
            except subprocess.CalledProcessError as error:
                detail = error.stderr.decode("utf-8", errors="replace").strip()
                raise ValueError(f"Cannot extract PDF source: {detail or error.cmd[0]}") from error
            except subprocess.TimeoutExpired as error:
                raise ValueError("PDF source extraction timed out.") from error
            result.update(ok=True, read_only=True, input_sha256=state["input"]["sha256"])
        elif action == "list":
            records = [load(p) | {"path": str(p.parent)} for p in (workspace(args.role, args.workspace) / "runs").glob("*/run.json")]
            result = [{k: r[k] for k in ("id", "title", "created_at", "status", "path")} for r in sorted(records, key=lambda r: (r["created_at"], r["id"]), reverse=True)]
        elif action == "status":
            _, result = state_of(args.run)
        elif action == "progress":
            from telemetry import publish
            result = publish(args.run, phase=args.phase, message=args.message,
                             state=args.state, session=session_id(args.session),
                             completed=args.completed, total=args.total, node_id=args.node, subject=args.subject)
        elif action == "verifier-phase":
            from verifier_phase_metrics import run_cli
            result = run_cli(args)
        elif action in {"checkpoint", "round"}:
            result = checkpoint(args.run, args.file, args.session, is_round=action == "round", round_review=args.review)
        elif action == "review":
            result = review(args.run, args.subject, args.file, args.session, args.evidence_artifact, claims=args.claim)
        elif action == "review-packet":
            result = review_packet(args.run, args.subject, args.evidence_artifact, inventory=args.inventory,
                                   baseline=args.baseline, baseline_review=args.baseline_review)
        elif action == "preflight":
            result = preflight(args.run, args.subject, args.phase)
        elif action == "verify-graph":
            run, state = state_of(args.run)
            result, report = frozen_source_graph(run, state, args.subject)
            if args.summary or args.node:
                from verification_graph import graph_summary, node_evidence
                result.update(graph_summary(result, report))
                source = result.pop("source_evidence", None)
                if args.node and result["ok"]:
                    require(set(args.node) <= set(result["node_ids"]), "Unknown source graph node.")
                    result["node_evidence"] = {nid: node_evidence(source, nid) for nid in sorted(set(args.node))}
        elif action == "graph-impact":
            result = source_graph_impact(args.run, args.subject, args.baseline, args.baseline_run)
        elif action.startswith("interface-"):
            from verification_interface import run_cli
            result = run_cli(args)
        elif action in {"proof-branch", "proof-preflight", "proof-handoff"}:
            from verification_proof import run_cli
            result = run_cli(args)
        elif action in {"lean-check-plan", "lean-check-run", "lean-check-handoff"}:
            from verification_checks import run_cli
            result = run_cli(args)
        elif action == "lean-check-rebind":
            from verification_check_rebind import rebind
            result = rebind(args)
        elif action in {"source-edit-submit", "source-edit-draft"}:
            from verification_review_edits import run_cli
            result = run_cli(args)
        elif action in {"acceptance-check", "acceptance-baseline"}:
            from verification_acceptance import run_cli
            result = run_cli(args)
        elif action in {"deliver", "verify-delivery", "reproduce-delivery"}:
            from verification_delivery import run_cli
            result = run_cli(args)
        elif action.startswith("workflow-"):
            from verification_workflow import run_cli
            result = run_cli(args)
        elif action == "change-impact":
            run, state = state_of(args.run)
            require(not args.baseline_run or args.baseline, "--baseline-run requires --baseline.")
            previous = None
            if args.baseline:
                base_run, base_state = state_of(args.baseline_run) if args.baseline_run else (run, state)
                previous = base_run, base_state, args.baseline
            result = change_impact(run, state, args.subject, previous=previous)
        elif action == "export":
            result = export_run(args.run, args.subject, args.review, completed_new_paper=args.completed_new_paper)
            if result["manifest"].get("kind") == "writer_delivery":
                from writer_memory import finish
                try:
                    result["author_memory"] = finish(args.run)
                except (OSError, ValueError) as error:
                    result["author_memory"] = {"error": str(error), "retry": "writer-memory finish"}
        elif action == "collector-commit":
            result = collector_commit(args.run, args.subject, args.review)
        elif action == "search-record":
            result = search_record(args.run, args.file)
        elif action == "lean-lookup":
            from lean_lookup import dispatch
            result = dispatch(args)
        elif action == "continue":
            result = continue_run(args.run, args.extra_rounds, args.max_seconds)
        elif action == "command":
            result = command(args.run, process_argv,
                             cwd=args.cwd, bindings=args.bind, timeout=args.timeout, kind=args.kind,
                             node_id=args.node, subject=args.subject)
        elif action == "doctor":
            result = doctor(args.workspace)
        else:
            raise ValueError("Unknown action.")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if action in {"doctor", "preflight", "verify-bundle", "verify-graph", "graph-impact",
                      "proof-preflight", "lean-check-run", "history-check", "verify-delivery",
                      "reproduce-delivery"} and not result["ok"]:
            return 2
        if action == "command" and result["exit_code"] != 0:
            return result["exit_code"] if 0 < result["exit_code"] < 126 else 1
        return 0
    except (ValueError, OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
