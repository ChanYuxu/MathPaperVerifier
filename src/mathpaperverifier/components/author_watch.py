"""Foreground, author-side Lean diagnostics. No project output or controller input."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import sys
from threading import Thread
import time


def stamp(path):
    st = path.stat()
    return str(path), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def fingerprint(project, plan, editing=None):
    """Stop on another local source edit, rebuilt product or root/config change."""
    for name, expected in plan["controls"].items():
        path = project/name
        if path.resolve() != path or sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError("Project configuration changed.")
    if str((project/".lake/packages").resolve()) != plan["packages"]:
        raise ValueError("Imported packages changed.")
    root = project/".lake/build/lib/lean"
    products = [stamp(p) for p in root.rglob("*") if p.is_file()
                and (".olean" in p.name or p.suffix in {".ir", ".dylib", ".so"})]
    for directory, dirs, files in os.walk(project):
        dirs[:] = [name for name in dirs if not name.startswith(".")]
        for name in files:
            path = Path(directory)/name
            if path != editing and name.endswith(".lean"):
                products.append(stamp(path))
    return sorted(products)


def target(project, filename):
    if not re.fullmatch(r"(?:[\w']+/)*[\w']+\.lean",filename):
        raise ValueError("Select one local Lean file relative to project/.")
    file = project/filename
    if not file.is_file() or file.resolve() != file or not file.is_relative_to(project):
        raise ValueError("Expected a regular project source, without links.")
    return file


@contextmanager
def frontend(argv, env):
    stream = Queue()
    process = subprocess.Popen(argv,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                               encoding="utf-8",errors="replace")
    def reader():
        try:
            for line in process.stdout:
                stream.put(line)
        finally:
            stream.put(None)
    thread = Thread(target=reader,daemon=True)
    thread.start()
    try:
        yield process,stream
    finally:
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        thread.join(timeout=1)
        process.stdin.close()
        process.stdout.close()


def dispatch(server, body, filename, changed, *, timeout=90, warn=4):
    """Report the range Lean is processing, without guessing the cause of a stall."""
    process,stream = server
    start = last = time.monotonic()
    process.stdin.write(json.dumps(body,ensure_ascii=False)+"\n")
    process.stdin.flush()
    sent = 0
    place = None
    poll = start
    while True:
        now = time.monotonic()
        if now-start > timeout:
            return None
        if now >= poll:
            if changed():
                return None
            poll = now+.25
        if now-last > warn:
            message = "processing header or imports"
            if place:
                line,column,end,x = place
                message = f"waiting on {filename}:{line}:{column} through {end}:{x}"
            print(f"Draft {now-start:.1f}s, {message}.",flush=True)
            last,warn = now,12
        try:
            item = stream.get(timeout=.25)
        except Empty:
            continue
        if item is None:
            raise ValueError("Lean diagnostic session ended. Use incremental_lean_check.")
        if not item.startswith("MPV-DRAFT "):
            if sent < 12000:
                print(item[:2000],end="",flush=True)
                sent += len(item)
            continue
        row = json.loads(item[len("MPV-DRAFT "):])
        if not isinstance(row, dict):
            raise ValueError("Malformed draft message.")
        if row["kind"] == "progress":
            value = tuple(row[k] for k in ("line","column","endLine","endColumn"))
            if value[:2] != value[2:]:
                place = value
        elif row["kind"] == "message":
            if sent < 12000 or row["error"] and sent < 24000:
                print(row["text"][:5000].rstrip(),flush=True)
                sent += len(row["text"])
        elif row["kind"] == "finished":
            if type(row["errors"]) is not int or row["errors"] < 0 or type(row["imported"]) is not bool:
                raise ValueError("Malformed draft result.")
            return row


def run(work, project, plan, lean, env, experiment, filename, *, idle=105, once=False):
    file = target(project,filename) if filename else None
    name = filename or "Scratch.lean"
    driver = work/".runtime/AuthorFrontend.lean"
    if driver.resolve() != driver or sha256(driver.read_bytes()).hexdigest() != plan["preview"]["frontend"]:
        raise ValueError("The diagnostic frontend changed.")
    module = name[:-5].replace("/",".")
    argv = [str(lean),"-j2","--run",str(driver),name,module,*[v[2:] for v in plan["args"]]]
    # No listening socket or persistent service. Only this foreground
    # process owns the worker. It exits on clean diagnostics or inactivity.
    baseline = fingerprint(project,plan,file)
    previous = None
    deadline = time.monotonic()+600
    with frontend(argv,env) as server:
        for edit in range(30):
            if file:
                wait = time.monotonic()+idle
                last_checked = time.monotonic()
                while True:
                    if time.monotonic() >= min(deadline,wait):
                        print("Draft session expired. No build was recorded.",flush=True)
                        return 124
                    if time.monotonic()-last_checked >= 1:
                        if server[0].poll() is not None or fingerprint(project,plan,file) != baseline:
                            raise ValueError("Session or local imports changed. Rebuild imports before retrying.")
                        last_checked = time.monotonic()
                    text = target(project,name).read_text(encoding="utf-8")
                    if once and not text.strip():
                        raise ValueError("Empty Lean source.")
                    if text.strip() and text != previous:
                        break
                    time.sleep(.25)
            else:
                text = sys.stdin.read()
            with experiment(work,project):
                if baseline != fingerprint(project,plan,file):
                    raise ValueError("Local imports changed. Restart diagnostics after rebuilding them.")
                started = time.monotonic()
                print(f"Draft input {edit+1} {name}, SHA-256 {sha256(text.encode()).hexdigest()[:16]}.",flush=True)
                def changed():
                    return bool(file and target(project,name).read_text(encoding="utf-8") != text)
                result = dispatch(server,text,name,changed)
                if result is None or changed() or fingerprint(project,plan,file) != baseline:
                    print("Draft interrupted by a new edit, changed imports or the 90s limit. "
                          "No verdict. Inspect the last range and retry.",flush=True)
                    return 124
            print(f"Draft {name} {time.monotonic()-started:.2f}s, {result['errors']} errors. "
                  "For a build and evidence use incremental_lean_check.",flush=True)
            if not result["imported"]:
                return 1
            if not result["errors"]:
                return 0
            if once or not file:
                return 1
            previous = text
            print(f"Waiting up to {idle}s for a correction in {name}. Save this file to recheck.",flush=True)
    return 124
