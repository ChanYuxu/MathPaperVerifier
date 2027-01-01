"""Copied into the lead workspace as mpv_core.py. No verifier imports or model launches."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parent


def _load(path):
    return json.loads(path.read_text(encoding="utf8"))


def _send(group, action, data):
    if not re.fullmatch("[a-z][a-z0-9-]{0,47}",group):
        raise ValueError("Use a short lowercase group name.")
    path = ROOT/"core-orders"/(group+"."+action+".json")
    temp = path.with_suffix("."+uuid4().hex+".tmp")
    try:
        temp.write_text(json.dumps(data,ensure_ascii=False),encoding="utf8")
        os.link(temp,path)  # single publication, never replace an earlier order
    finally:
        temp.unlink(missing_ok=True)
    return group


def prepare(group, file, goals, route, *, draft=False):
    """Queue before the board. Use a TeX label, (file,proof line) or (file,first,last) for a subproof."""
    if not isinstance(goals, dict) or not goals:
        raise ValueError("Prepare named theorem headers in proof order.")
    project = ROOT/"project"
    pins = {}
    for base, dirs, names in os.walk(project):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "source"]
        for name in names:
            path = Path(base)/name
            if name.endswith(".lean") and not path.is_symlink():
                pins[path.relative_to(project).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    if file not in pins:
        raise ValueError("Create the actual target and its imports first.")
    anchors = [{"anchor":k, "header":v} for k,v in goals.items()]
    return _send(group,"submit",dict(file=file, anchors=anchors, route=route, pins=pins,
                                     base_sha256=pins[file], **({"draft":True} if draft else {})))


def submit(group, goals, route):
    """goals maps source node IDs in proof order to complete one-line theorem headers."""
    board = _load(ROOT/"author-board.json")
    if board["state"]!="candidate":
        raise ValueError("The working inventory is not ready. Continue with the shared interfaces.")
    rows = {n["id"]:n for n in board["nodes"]}
    files = {rows[k]["proof_file"] for k in goals}
    if len(files)!=1:
        raise ValueError("Use one proof section per group.")
    file = files.pop()
    target = (ROOT/"project"/file).resolve(strict=True)
    if not target.is_relative_to((ROOT/"project").resolve()):
        raise ValueError("Target outside project.")
    return _send(group,"submit",dict(file=file,goals=goals,route=route,
                 inventory=board["inventory"]["manifest_sha256"],
                 base_sha256=hashlib.sha256(target.read_bytes()).hexdigest()))


def status(*, full=False):
    board = _load(ROOT/"core-status.json")
    if not full:
        board["groups"] = {key:{k:v for k,v in row.items() if k in
                           ("state","names","file","reason","candidate_only") and v}
                           for key,row in board["groups"].items()}
    return board


def adopt(group):
    row = status(full=True)["groups"][group]
    if row["state"]!="ready":
        raise ValueError("Review a ready proposal before adopting.")
    artifact = ROOT/"core-proofs"/group/"proposal.lean"
    if hashlib.sha256(artifact.read_bytes()).hexdigest()!=row["proposal_sha256"]:
        raise ValueError("Proposal changed since verification.")
    return _send(group,"adopt",{"proposal_sha256":row["proposal_sha256"],"basis_sha256":row["basis_sha256"]})


def reclaim(group,reason):
    """Explicit lead takeover. Wait for reclaimed before writing this section."""
    return _send(group,"reclaim",{"reason":reason})


if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="adopt":
        print(adopt(sys.argv[2]))
    elif len(sys.argv)==4 and sys.argv[1]=="reclaim":
        print(reclaim(sys.argv[2],sys.argv[3]))
    else:
        print(json.dumps(status(full="--full" in sys.argv),ensure_ascii=False))
