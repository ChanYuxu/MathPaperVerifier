"""Loopback preview of a running author's Lean files. Never a source of evidence."""
from contextlib import ExitStack
from pathlib import Path
import hashlib
import os
import re
import stat

from ..core.contracts import digest, require
from ..core.store import Store

MAX_SIZE = 2 * 1024 * 1024
DIRECTORY = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


def active_writer(store, attempt):
    """Only a current manuscript writer can expose its isolated Lean sources."""
    require(isinstance(attempt,str) and re.fullmatch("[a-f0-9]{32}",attempt)
            and store.control()=="running", "Author attempt changed.")
    rows = [row for row in store.jobs(with_results=False, manifest_summary=True)
            if row["state"]=="running" and row["attempt"]==attempt]
    require(len(rows)==1, "Author attempt changed.")
    job=rows[0]
    require(job["id"] in {"primary_draft","working_draft"}
            or job["spec"].get("role") in {"statements","proofs"}, "Select an active Lean writer.")
    return job["id"]


def _project_files(parent, prefix="", depth=0, *, budget=None):
    # All traversal is relative to pinned directory descriptors. No links or
    # hidden directories (in particular .lake/packages) enter this preview.
    if budget is None:
        budget = [4096]
    with os.scandir(parent) as entries:
        for entry in entries:
            budget[0] -= 1
            if budget[0] < 0:
                raise ValueError("Draft directory too large.")
            name = entry.name
            if name.startswith(".") or not name.isprintable() or "\\" in name:
                continue
            meta = os.stat(name,dir_fd=parent,follow_symlinks=False)
            path = prefix + name
            if stat.S_ISDIR(meta.st_mode) and depth<12:
                subdir = os.open(name,DIRECTORY,dir_fd=parent)
                try:
                    yield from _project_files(subdir, path+"/", depth+1, budget=budget)
                finally:
                    os.close(subdir)
            elif (name.endswith(".lean") and stat.S_ISREG(meta.st_mode) and
                    meta.st_nlink==1 and 0<meta.st_size<=MAX_SIZE):
                yield parent,name,path,meta


def _stamp(attempt,path,meta):
    return digest([attempt,path,meta.st_ino,meta.st_size,meta.st_mtime_ns,meta.st_ctime_ns])


def preview(run:Path,attempt,selected=None):
    """The client may request an opaque catalogue key, never a filesystem path."""
    store = Store(run)
    job = active_writer(store, attempt)
    require(selected is None or re.fullmatch("[0-9a-f]{64}",selected), "Invalid draft selector.")
    history, recent = {}, None
    for ev in store.events(kinds=("author_file_check","author_import_blocked","author_module_built")):
        data = ev["payload"]
        if data.get("attempt")!=attempt or data.get("job")!=job:
            continue
        if ev["kind"] == "author_module_built":
            # This is an isolated diagnostic and can predate subsequent edits.
            if isinstance(data.get("module"),str) and len(data["module"]) <= 180:
                recent = {"at":ev["at"], "module":data["module"], "outcome":"observed"}
            continue
        for row in data.get("import_feedback",()):
            history[row["file"]]={"at":ev["at"],"outcome":"ok" if row["ok"] else "failed",
                                  "via":data["file"],"reused":row["reused"]}
        history[data["file"]] = {"at":ev["at"], "source_sha256":data.get("draft_source_sha256"),
                                 "family":data.get("first_error_family"),"line":data.get("first_error_line"),
                                 "failed_file":data.get("failed_file"), "outcome":("waiting" if ev["kind"]=="author_import_blocked" or data.get("failed_file") not in (None,data["file"])
                                else "changed" if data.get("source_changed")
                                else "ok" if data.get("ok")
                                else "checks" if data.get("compiler_ok") else "failed")}
        recent = {"at":ev["at"], "module":data.get("failed_file") or data["file"],
                  "outcome":history[data["file"]]["outcome"]}
    files, source = [], None
    with ExitStack() as stack:
        fd = None
        for component in (run, "work",attempt,"project"):
            fd = os.open(component,DIRECTORY,dir_fd=fd)
            stack.callback(os.close,fd)
        for parent, name, path, meta in _project_files(fd):
            key = _stamp(attempt,path,meta)
            files.append({"file":path, "key":key, "size":meta.st_size, "last_feedback":history.get(path)})
            if selected==key:
                with os.fdopen(os.open(name,FILE,dir_fd=parent),"rb") as stream:
                    before = os.fstat(stream.fileno())
                    require(stat.S_ISREG(before.st_mode) and before.st_nlink==1 and
                            _stamp(attempt,path,before)==key,"Draft changed.")
                    raw = stream.read(MAX_SIZE+1)
                    require(_stamp(attempt,path,os.fstat(stream.fileno()))==key and
                            len(raw)==meta.st_size, "Draft changed during read.")
                source = {"key":key,"file":path,"sha256":hashlib.sha256(raw).hexdigest(),"text":raw.decode("utf-8")}
    require(selected is None or source, "Draft changed. Refresh the file index.")
    require(job == active_writer(store,attempt), "Author attempt changed during read.")
    return {"kind":"author_preview","advisory_only":True,"attempt":attempt,"job":job,"recent":recent,
            "files":sorted(files,key=lambda row:row["file"]),"source":source}
