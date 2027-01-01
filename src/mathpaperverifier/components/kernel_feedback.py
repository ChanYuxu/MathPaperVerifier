"""Localize kernel and elaboration timeouts. No cache hits or check results."""
from math import isfinite
import re
import time

from ..core.contracts import digest, load_json, write_json
from ..core.files import inside, file_sha256, read_json_at
from .author_requests import evidence_files


ACTION = ("Check the declaration at the reported line before another expensive build. "
          "Consider small named equalities for the exact same operations, explicit parameters and "
          "projection lemmas instead of reducing entire structures. Retain the statement, hypotheses "
          "and manuscript argument. Test a small isolated fragment with python3 mpv_probe.py --quick "
          "using explicit imports on stdin. For a slow proof try --trace or the draft_feedback command "
          "on the named module, then retry the full edit with incremental_lean_check. No acceptance credit.")
_INVALID = (KeyError, ValueError, TypeError, OSError, IndexError, OverflowError, AttributeError)


def _pointer(work, relative):
    return inside(work, ".runtime/author-diagnostics/" + digest(relative) + ".json", exists=False)


_HEARTBEATS = re.compile(
    r"^\s*\(deterministic\) timeout at \x60([a-zA-Z0-9_.]+)\x60, "
    r"maximum number of heartbeats \(([0-9]{1,12})\) has been reached\b")


def timeout_sites(lines, relative):
    """Read the exact Lean header or the line following a nested tactic failure."""
    from .author_diagnostics import HEADER
    previous = None
    for raw in lines:
        text = re.sub(r"\x1b\[[0-9;]*m", "", raw).removeprefix("error: ")
        header = HEADER.match(text)
        line, previous = previous, None
        if header:
            if header[1] != relative or not 0 < int(header[2]) <= 10_000_000:
                continue
            line, text = int(header[2]), header[4]
            if re.match(r"\(kernel\) deterministic timeout\b", text):
                yield line, "kernel_timeouts", {}
                continue
            if re.fullmatch(r"Tactic .* failed with a nested error:\s*", text):
                previous = line
                continue
        if line and (m := _HEARTBEATS.match(text)):
            yield line, "elaboration_timeouts", {"operation":m[1][:48], "heartbeats":int(m[2])}


def _locations(project, relative, folder):
    from .author_index import _declarations
    sites = {}
    for name in ("stdout.jsonl", "stderr.txt"):
        with inside(folder, name).open(encoding="utf-8", errors="replace") as log:
            for line, kind, detail in timeout_sites(log, relative):
                sites[line, kind] = detail
    if not sites:
        return {}
    text = inside(project, relative).read_text(encoding="utf-8")
    lines = text.splitlines()
    declarations = _declarations(text)
    rows = {}
    for line, kind in sorted(sites)[:12]:
        if line > len(lines):
            continue
        owners = [n for n, group in declarations.items() for d in group
                  if d["start_line"] <= line <= d["end_line"]]
        row = {"line": line, **sites[line, kind]}
        if len(owners) == 1:
            row["declaration"] = owners[0][:240]
        if line > 1 and (m := re.fullmatch(r"\s*set_option\s+maxHeartbeats\s+([0-9]+)\s+in\s*", lines[line-2])):
            row["local_maxHeartbeats"] = int(m[1])
        rows.setdefault(kind, []).append(row)
    return rows


def notice(work, relative, *, folder=None):
    """Return structured data only for a genuine, still-matching failure log.

    These are untrusted author-side observations. Reconstruct locations from
    the text. Never forward free-form compiler output as instructions.
    """
    try:
        record = read_json_at(work, _pointer(work, relative).relative_to(work).as_posix())
        name = record["folder"]
        if not re.fullmatch(r"author-(?:feedback|imports)/[0-9a-f]{32}", name):
            return
        previous = inside(work, name)
        if folder is not None and folder != previous:
            return
        project = inside(work, "project")
        if (record["file"] != relative or file_sha256(inside(project, relative)) != record["source"]
                or record["logs"] != evidence_files(previous)):
            return
        receipt = read_json_at(previous, "receipt.json")
        seconds = float(receipt["elapsed_seconds"])
        if (receipt["exit_code"] != 1 or receipt["timeout"] is not False or receipt["interrupted"] is not False
                or receipt["ended"] is None or receipt["cwd"] != str(project)
                or receipt["argv"][-1] != relative or not isfinite(seconds) or seconds < 0):
            return
        if found := _locations(project, relative, previous):
            return {"advisory_only": True, "file": relative, "source_sha256": record["source"],
                    **found, "seconds": round(seconds, 2), "next_action": ACTION}
    except _INVALID:
        return


def recent_failure(request, relative, key, argv, *, max_age):
    """No process timeout, interrupted build, missing output or successful check can hit."""
    from .author_compiler import source_error
    try:
        pointer = load_json(_pointer(request.work,relative))
        if (pointer.get("build_key") != key or pointer["file"] != relative
                or pointer["source"] != request.sources[relative]
                or not re.fullmatch(r"author-feedback/[a-f0-9]{32}",pointer["folder"])):
            return
        folder = inside(request.work,pointer["folder"])
        receipt = read_json_at(folder, "receipt.json")
        if (receipt["argv"] != argv or not 0 <= time.time()-receipt["ended"] < max_age
                or receipt["cwd"] != str(request.project) or receipt["exit_code"] != 1
                or receipt["interrupted"] is not False or receipt["timeout"] is not False
                or pointer["logs"] != evidence_files(folder)):
            return
        if source_error(folder,argv,request.project,recent=True) or notice(request.work,relative,folder=folder):
            return folder
    except _INVALID:
        return


def observe(request, relative, folder, failed, *, build_key=None):
    """Replace the last pointer, including on successful builds or interrupted retries."""
    try:
        path = _pointer(request.work, relative)
        write_json(path, {})
        if failed:
            write_json(path, {"file": relative, "source": request.sources[relative], "build_key":build_key,
                              "folder": folder.relative_to(request.work).as_posix(), "logs": evidence_files(folder)})
    except _INVALID:
        pass


def extra(work, relative, folder):
    item = notice(work, relative, folder=folder)
    if item and item.get("kernel_timeouts"):
        previous = kernel_streak(work,relative,folder)
        if len(previous)>1:
            item["same_file_kernel_failures"] = previous
    return {"kernel_feedback": item} if item else {}


def kernel_streak(work,relative,folder):
    """Count distinct consecutive compiler processes on one file, even when lines move."""
    try:
        current = read_json_at(folder, "receipt.json")
        events = _exits(work,current["cwd"],relative,through=current["ended"],limit=128)
        result = []
        for _,code,stopped,path in events:
            if stopped or code!=1 or (not result and path.parent!=folder):
                break
            lines = set()
            for name in ("stdout.jsonl","stderr.txt"):
                with inside(path.parent,name).open(encoding="utf-8",errors="replace") as stream:
                    lines.update(n for n,kind,_ in timeout_sites(stream,relative) if kind=="kernel_timeouts")
            if not lines:
                break
            result.append({"lines":sorted(lines)[:6],"receipt":path.relative_to(work).as_posix()})
            if len(result)==4:
                break
        return result
    except _INVALID:
        return []


def append_notes(root, questions, plans, advance, ready_early):
    """Resolve a prefix team by its originating index, never by its final queue position."""
    pending = {q["assignment"]: q for q in questions}
    for i, plan in enumerate(plans, 1):
        if plan["basis_sha256"] not in pending:
            continue
        try:
            source = root if i not in ready_early else advance.pins[ready_early[i]][1]
            work = inside(source, f"team-{ready_early.get(i,i):02d}")
            if hints := [item for name in plan["editable"] if (item := notice(work, name))]:
                pending[plan["basis_sha256"]]["last_draft_diagnostics"] = hints
        except _INVALID:
            continue


def _exits(work, project, relative, *, through, limit):
    from pathlib import Path
    project = Path(project).resolve()
    files = []
    for root in ("author-feedback", "author-imports"):
        try:
            directory = inside(work, root)
            files.extend(directory.glob("*/receipt.json"))
        except _INVALID:
            continue
    try:
        files = sorted(files, key=lambda f: f.stat().st_mtime_ns, reverse=True)[:limit]
    except _INVALID:
        return []
    events = []
    for file in files:
        try:
            path = inside(work, file.relative_to(work).as_posix())
            if path != file:
                continue
            record = load_json(path)
            ended = float(record["ended"])
            if (not isfinite(ended) or ended > through or not record["argv"]
                    or Path(record["cwd"]).resolve() != project
                    or record["argv"][-1] != relative or type(record["exit_code"]) is not int):
                continue
            events.append((ended,record["exit_code"],bool(record.get("timeout") or record.get("interrupted")),path))
        except _INVALID:
            continue
    return sorted(events,reverse=True)


def interruption_history(work, project, relative, *, through, limit=128):
    """Local process exits only. Never interpret SIGTERM as a theorem failure."""
    recent = []
    for ended,code,stopped,_ in _exits(work,project,relative,through=through,limit=limit):
        if not stopped and code >= 0:
            break
        recent.append(code)
    if not recent:
        return {}
    return {"file":relative,"consecutive_interruptions":len(recent),"exit_codes":recent[:5],
            "evidence":"recent same-file processes only", "acceptance_credit":False,
            "watch":["python3","mpv_probe.py","--once",relative],
            "action":"Inspect the active range and isolate the last slow declaration before another full build. "
                     "An interrupted process does not establish a Lean error. Recheck the complete file."}
