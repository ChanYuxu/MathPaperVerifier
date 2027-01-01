"""Transport a stopped 0.13.0 ledger to the reviewed drain-only compatibility release.

Only the five scheduling and interrupted-writer files listed below may differ.
No request, session, dispute, job state, build result or verdict is rewritten.
Future installations park native literature holds automatically.
"""
from argparse import ArgumentParser
from contextlib import closing
import fcntl
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time

from mathpaperverifier.components.browser_runtime import copy_browser_runtime
from mathpaperverifier.components.codex_runtime import restore_modes
from mathpaperverifier.components.interrupted_statement import EVENT as WRITER_EVENT, proposal
from mathpaperverifier.core.contracts import digest, load_json, require, write_json
from mathpaperverifier.core.files import file_binding, freeze_tree, inside, snapshot_copy, verify_tree
from mathpaperverifier.core.store import Store
from mathpaperverifier.project import ROOT, code_manifest, registry_for
from mathpaperverifier.runtime.engine import Engine
from mathpaperverifier.runtime.literature_hold import JOB, EVENT, verify_hold, check_parked

PAIR = ("8990118c4162a7b77210db1fe1e084b8c92b7530f07241f728566a32db529880",
        "28d78a20e160c3e6446e7230a08c754b883f5c05fb3ce4d7796d46e85e233236")
FILES = {"src/mathpaperverifier/"+k for k in (
    "core/store.py","runtime/engine.py","runtime/literature_hold.py",
    "components/author_remaining.py","components/interrupted_statement.py")}


def versions(original, current):
    require((original["sha256"],current["sha256"]) == PAIR
            and all(c["sha256"]==digest(c["files"]) for c in (original,current))
            and all(original[k]==current[k] for k in ("dependencies","policy","vendor_sha256")),
            "This migration only accepts the reviewed recovery release pair.")
    before,after = original["files"],current["files"]
    require(before.keys() <= after.keys() and {k for k,v in after.items() if before.get(k)!=v}==FILES,
            "Unexpected release change.")


def replay(store):
    jobs = store.jobs(with_results=False)
    blocked = [j for j in jobs if j["state"] in {"failed","blocked","running"}]
    require(store.control()=="blocked" and len(blocked)==1 and blocked[0]["id"]==JOB
            and blocked[0]["state"]=="blocked" and not store.events(kind=EVENT)
            and not store.events(kind="literature_drain_recovery"),
            "Expected a single outstanding literature stop.")
    hold = verify_hold(store, blocked[0]["attempt"])
    affected = {JOB}
    while True:
        more = {j["id"] for j in jobs if affected.intersection(j["spec"]["dependencies"])} - affected
        if not more:
            break
        affected.update(more)
    require({"final_review","acceptance","delivery"} <= affected
            and all(j["state"]=="pending" for j in jobs if j["id"] in affected-{JOB}),
            "The literature block must gate every final result.")
    latest={record["job"]:record for record in store.attempts()}
    drafts = []
    for j in jobs:
        record=latest.get(j["id"])
        if (j["state"]=="pending" and j["spec"]["role"]=="statements" and record
                and record["state"]=="interrupted" and j["spec"]["options"].get("paper_batch")):
            drafts.append(proposal(store, record))
    return hold, sorted(affected), drafts


def recover(source,destination):
    source=source.resolve(strict=True)
    destination=destination.resolve()
    require(not destination.exists() and destination.parent==source.parent, "Need a fresh sibling.")
    with (source/"engine.lock").open("rb") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        old=Store(source)
        initial=old.frontier_state()
        binding=load_json(source/"bindings.json")
        current=code_manifest()
        versions(binding["controller"],current)
        config=load_json(source/"request.json")
        require(not config.get("plugins") and not binding.get("report_recovery") and not binding.get("literature_drain"),
                "Unsupported recovery chain.")
        hold, blocked, drafts=replay(old)
        for path,checksum in binding["controller"]["files"].items():
            require(file_binding(inside(source/"rules/controller",path))["sha256"]==checksum,
                    "Original controller changed.")
        for a in old.attempts():
            if a["artifact"]:
                artifact=inside(source,a["artifact"])
                verify_tree(artifact,json.loads(a["artifact_manifest"]))
                require(load_json(artifact/"component-result.json")==a["result"],"Historical result changed.")
        with TemporaryDirectory(dir=source.parent,prefix="literature-drain-") as td:
            stage=Path(td)/"stage"
            stage.mkdir()
            for name in ("inputs","artifacts","rules","graphs","recovery","author-source-checkpoints","source-frontier"):
                if (source/name).is_dir() and any((source/name).iterdir()):
                    freeze_tree(source/name,stage/name)
            for adapter in binding["components"]["components"].values():
                if manifest:=adapter.get("bindings",{}).get("native_bundle"):
                    restore_modes(inside(stage,"rules/runtime/codex"),manifest)
            copy_browser_runtime(source,stage)
            for name in ("request.json","plan.json","adverse-graph-recovery.json"):
                if (source/name).exists():
                    snapshot_copy(source/name,stage/name)
            for path in FILES:
                target=stage/"rules/controller"/path
                if target.exists():
                    prior=stage/"recovery/before-literature"/path
                    prior.parent.mkdir(parents=True,exist_ok=True)
                    target.rename(prior)
                snapshot_copy(inside(ROOT,path),target)
            with closing(sqlite3.connect(old.path.as_uri()+"?mode=ro",uri=True)) as db, \
                    closing(sqlite3.connect(stage/"state.sqlite3")) as backup:
                db.backup(backup)
            notices=[{"attempt":item["attempt"],"sha256":digest(item),"advisory_only":True,
                      "modules":len(item["sources"]), "goals":len(item["index"].get("goals",{}))}
                     for item in drafts]
            epoch={"source":str(source),"at":time.time(),"original_binding":digest(binding),
                   "original_controller":PAIR[0],"controller":PAIR[1],"changed_files":sorted(FILES),
                   "blocked":blocked,"attempt":hold["attempt"],"accepted":False,"drafts":notices,
                   "timing":"Keep every attempt with original usage and timestamps. Same trial."}
            write_json(stage/"recovery/before-literature-bindings.json",binding)
            write_json(stage/"literature-drain.json",epoch)
            write_json(stage/"bindings.json",{**binding,"controller":current,
                       "literature_drain":{"sha256":digest(epoch),"attempt":hold["attempt"]}})
            engine=Engine(stage,registry_for(config))
            engine.verify_bindings()
            store=engine.store
            for item,notice in zip(drafts,notices,strict=True):
                write_json(stage/"interrupted-writers"/(item["attempt"]+".json"),item)
                store.event(WRITER_EVENT,notice)
            store.event(EVENT,hold)
            check_parked(store)
            require(store.attempts(with_results=False)==old.attempts(with_results=False)
                    and store.frontier_state()==initial==old.frontier_state(),
                    "Job or receipt changed during recovery.")
            store.event("literature_drain_recovery",epoch)
            store.control("ready")
            require(not destination.exists(), "Recovery destination conflict.")
            stage.rename(destination)
            return epoch


if __name__=="__main__":
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("--new-run",type=Path)
    args=parser.parse_args()
    if args.new_run:
        result=recover(args.source,args.new_run)
    else:
        held, blocked, drafts = replay(Store(args.source.resolve(strict=True)))
        result={"hold":held,"blocked":blocked,"private_drafts":len(drafts)}
    print(json.dumps(result,indent=2))
