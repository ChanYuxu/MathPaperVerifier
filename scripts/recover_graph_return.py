"""Replay one sealed, adverse source adjudication. Only a revision can be requested.

The new execution epoch keeps every original job attempt, CLI record and blocker.
It cannot publish a verdict. Use with the source release plus the two-file fix.
"""
from argparse import ArgumentParser
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import fcntl
import json
import sqlite3
import time

from mathpaperverifier.components import graph_adjudication as ga
from mathpaperverifier.components.browser_runtime import copy_browser_runtime
from mathpaperverifier.components.codex_runtime import restore_modes
from mathpaperverifier.components.review_transport import preflight_graph_candidate
from mathpaperverifier.core import disputes
from mathpaperverifier.core.contracts import Context, Result, Task, digest, load_json, require, write_json
from mathpaperverifier.core.files import freeze_tree, inside, snapshot_copy, verify_tree, file_binding
from mathpaperverifier.core.policy import validate_candidate
from mathpaperverifier.core.review_reuse import independent_review_inputs
from mathpaperverifier.core.store import Store
from mathpaperverifier.project import ROOT, code_manifest, registry_for
from mathpaperverifier.runtime.engine import Engine
from mathpaperverifier.runtime.branch_reviews import receipt

ALLOW = {"src/mathpaperverifier/components/graph_adjudication.py",
         "src/mathpaperverifier/core/disputes.py"}


def versions(original, current):
    require(all(original[k] == current[k] for k in ("dependencies","policy","vendor_sha256")),
            "A compatibility recovery cannot change policy, tools or dependencies.")
    require(original["sha256"] == digest(original["files"]) and current["sha256"] == digest(current["files"]),
            "Incorrect controller fingerprint.")
    require(original["files"].keys() == current["files"].keys(), "Different controller inventory.")
    changes = sorted(k for k, v in current["files"].items() if original["files"][k] != v)
    require(set(changes) <= ALLOW, "Use the matching release with only the adjudication fix.")
    return changes


def prepare_controller(source, trusted, output):
    """Stage a compatibility entrypoint from an operator-trusted matching checkout.

    Never execute code from a submitted run. Copy only files in the frozen
    controller set and the digest-checked vendor inventory. No credentials.
    """
    source, trusted, output = source.resolve(strict=True), trusted.resolve(strict=True), output.resolve()
    require(not output.exists() and not output.is_relative_to(source) and not output.is_relative_to(trusted),
            "Use a new directory outside the run and trusted source.")
    old = load_json(source/"bindings.json")["controller"]
    require(digest(old["files"]) == old["sha256"] and ALLOW <= old["files"].keys(),
            "Missing or inconsistent original release.")
    files = {}
    for name, expected in old["files"].items():
        require(Path(name).as_posix()==name and (name.startswith(("src/",".agents/skills/")) or name in {
            "pyproject.toml","AGENTS.md","requirements.lock","mpv","run.py","docs/VERIFIER-SPEC.md"}),
            "Unexpected controller path.")
        local = inside(trusted,name)
        require(file_binding(local)["sha256"]==expected, "The trusted release differs at "+name)
        files[name]=inside(ROOT,name) if name in ALLOW else local
    meta=inside(trusted,"vendor/manifest.json")
    vendor=load_json(meta)
    require(digest(vendor)==old["vendor_sha256"], "Compatibility library differs.")
    files["vendor/manifest.json"]=meta
    for name, entry in vendor["files"].items():
        local = inside(trusted/"vendor/pmr_v1",name)
        require(file_binding(local)["sha256"]==entry["sha256"],"Changed compatibility file.")
        files["vendor/pmr_v1/"+name]=local
    files["scripts/recover_graph_return.py"]=Path(__file__).resolve()
    with TemporaryDirectory(dir=output.parent,prefix="compatibility-") as td:
        staging=Path(td)/"release"
        staging.mkdir()
        for name,src in files.items():
            target=inside(staging,name,exists=False)
            target.parent.mkdir(exist_ok=True,parents=True)
            snapshot_copy(src,target)
            require(file_binding(src)["sha256"]==file_binding(target)["sha256"], "File changed while staging.")
        require(not output.exists(), "Destination already exists.")
        staging.rename(output)
    return {"controller":str(output),"compatible_with":old["sha256"],
            "only_replaced":sorted(ALLOW),"launched":False}


def replay(run):
    store = Store(run)
    job, = store.jobs(only={"graph_review"})
    require(store.control()=="blocked" and job["state"]=="blocked" and job["artifact"]
            and not any(j["state"]=="running" for j in store.jobs(with_results=False)),
            "Need a stopped, blocked graph adjudication.")
    root = inside(run,job["artifact"])
    verify_tree(root,job["artifact_manifest"])
    require(load_json(root/"component-result.json")==job["result"], "Published partial result changed.")
    context = load_json(root/"controller-context.json")
    task = Task(**context["task"])
    require(task.id == task.role == "graph_review" and context["task"]==job["spec"], "Changed task.")
    old = disputes.previous(store, task)
    require(old["attempt"] == job["attempt"] and old["action"] == "hold" and old["adjudication_required"]
            and old.get("reason") == "Adjudication requires one current match for every census observation."
            and old.get("submitted") == "blocked", "No scoped transport failure to recover.")
    request = load_json(root/"dispute-request.json")
    require(request["attempt"] == old["previous_attempt"] and request["issues"] == old["issues"]
            and old["inputs"] == request["current_inputs"] == context["inputs"],
            "The original dispute or its inputs changed.")
    inputs = ga.wave_inputs(store,receipt(run, job))
    current = store.completed(only=set(inputs))
    require(set(current)==set(inputs), "Missing inputs.")
    for name, record in inputs.items():
        require(record == current[name], "The source graph changed.")
        verify_tree(Path(record["artifact"]),record["manifest"])
    payload = load_json(root/"response.json")
    observed = load_json(root/"usage-observation.json")
    require(observed["completed"] and observed["sessions"] == [job["result"]["session_id"]]
            and observed["session_id"] == old["session"] and not job["result"]["synthetic"],
            "No single native judge on the actual submission.")
    raw = replace(Result(**job["result"]),outcome=payload["outcome"],rework_category=payload["rework_category"],
                  message=payload["reason"])
    require(ga.requested_inventory_repair(raw) and ga.RECEIPT not in job["artifact_manifest"]["files"],
            "Only an unassembled explicit adverse response can trigger recovery.")
    packet = ga.plan(store,job["attempt"],request,inputs)
    require(packet, "No verified scoped assignment.")
    preflight = preflight_graph_candidate(root,payload["payload_path"])
    require(preflight["ok"], "The archived preflight failed.")
    merged, proof = ga.certify(root,packet,raw.data,inputs,raw.session_id)
    complete = ga.assembled_return(replace(raw,data=merged),root,request,inputs)
    require(preflight["assembled_checks"] == len(merged["checks"]), "Preflight count mismatch.")
    config = load_json(run/"request.json")
    require(digest(config) == load_json(run/"bindings.json")["request_sha256"] == context["context"]["request_sha256"],
            "Different request.")
    with TemporaryDirectory() as td:
        work = Path(td)/"replay"
        freeze_tree(root,work)
        (work/disputes.RECORD).rename(work/"original-hold.json")
        write_json(work/ga.RECEIPT,proof)
        flow = Context(run,work,job["attempt"],{**config,"adjudication":request,
            "rework":context["context"].get("rework",[])},inputs,lambda:False,lambda *_:None)
        require(independent_review_inputs(task,complete,flow), "No independent review.")
        validate_candidate(task,complete,flow)
        last = {k:v for k,v in request.items() if k!="current_inputs"}
        revised = disputes.conclude(task,flow,complete,last,request["current_inputs"])
        decision = load_json(work/disputes.RECORD)
    require(revised.outcome=="needs_revision" and revised.rework_category=="inventory"
            and decision["action"]=="revise" and decision["registry_repairs"][-1]["sites"],
            "The independently adjudicated finding is not eligible for a local repair.")
    return task, job, revised, {"old_decision":digest(old), "attempt":job["attempt"], "acceptance":False,
        "artifact_sha256":job["artifact_manifest"]["sha256"],"registry_repairs":decision["registry_repairs"],
        "counts":proof["counts"],"matches":len(merged["matches"]),"disputes":len(decision["decisions"]),
        "independent_recheck":"all graph items","merged_sha256":proof["merged_sha256"],
        "finding_ids":[f["id"] for f in merged["findings"]]}


def recover(source, destination):
    """Prepare a new directory only. This function neither starts nor fabricates model sessions."""
    source = source.resolve(strict=True)
    destination = destination.resolve()
    require(not destination.exists() and not destination.is_relative_to(source), "Need a fresh sibling run.")
    store=Store(source)
    with (source/"engine.lock").open("rb") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        original = load_json(source/"bindings.json")
        require(not original.get("adverse_graph_recovery") and not original.get("report_recovery"),
                "One technical re-entry per run.")
        controller = code_manifest()
        changed = versions(original["controller"],controller)
        before = store.frontier_state()
        task, job, result, epoch = replay(source)
        config = load_json(source/"request.json")
        require(not config.get("plugins"), "Recovery does not import external plugins.")
        for name, expected in original["controller"]["files"].items():
            require(file_binding(inside(source/"rules/controller",name))["sha256"]==expected,
                    "The old controller changed.")
        for row in store.attempts():
            if not row["artifact"]:
                continue
            root = inside(source,row["artifact"])
            verify_tree(root,json.loads(row["artifact_manifest"]))
            require(load_json(root/"component-result.json")==row["result"], "Changed historical attempt.")
        with TemporaryDirectory(dir=destination.parent,prefix="graph-recovery-") as td:
            stage = Path(td)/"stage"
            stage.mkdir()
            for name in ("inputs","artifacts","rules","graphs","author-source-checkpoints","source-frontier"):
                if (source/name).is_dir() and any((source/name).iterdir()):
                    freeze_tree(source/name,stage/name)
            for adapter in original["components"]["components"].values():
                if manifest := adapter.get("bindings",{}).get("native_bundle"):
                    restore_modes(inside(stage,"rules/runtime/codex"),manifest)
            copy_browser_runtime(source,stage)
            for name in ("request.json","plan.json"):
                snapshot_copy(source/name,stage/name)
            for name in changed:
                target = stage/"rules/controller"/name
                prior = stage/"recovery/original"/name
                prior.parent.mkdir(parents=True,exist_ok=True)
                target.rename(prior)
                snapshot_copy(ROOT/name,target)
            with closing(sqlite3.connect(store.path.as_uri()+"?mode=ro",uri=True)) as db, \
                    closing(sqlite3.connect(stage/"state.sqlite3")) as copy:
                db.backup(copy)
            epoch.update(kind="adverse-graph-transport", source=str(source),at=time.time(),
                         original_controller=original["controller"]["sha256"],controller=controller["sha256"],
                         changed_files=changed, original_binding=digest(original),
                         timing="Keep original attempts. Report continuation and downtime separately.")
            write_json(stage/"recovery/original-bindings.json",original)
            write_json(stage/"adverse-graph-recovery.json",epoch)
            write_json(stage/"bindings.json",{**original, "controller":controller,
                "adverse_graph_recovery":{"attempt":job["attempt"],"sha256":digest(epoch)}})
            engine = Engine(stage, registry_for(config))
            engine.verify_bindings()
            require(engine.rework(task,result,receipt(destination,job)), "No inventory revision route.")
            current = engine.store
            held = disputes.previous(current,task)
            require(held["adjudication_required"] and held["action"]=="hold"
                    and held["registry_repairs"]==epoch["registry_repairs"], "Must preserve the previous repair guard.")
            require(all(row["state"]=="pending" for row in current.jobs(only={"graph_review","inventory"})),
                    "The graph may not be cleared during recovery.")
            require(current.attempts(with_results=False)==store.attempts(with_results=False),
                    "Recovery must leave historical attempts intact.")
            current.control("ready")
            current.event("adverse_graph_recovery",epoch)
            require(store.frontier_state()==before, "Original changed during recovery.")
            require(not destination.exists(), "Destination was created concurrently.")
            stage.rename(destination)
    from mathpaperverifier.presentation import write_live
    write_live(destination)
    return epoch


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path)
    action=p.add_mutually_exclusive_group()
    action.add_argument("--new-run",type=Path,help="Prepare a sibling epoch. The default operation is read-only.")
    action.add_argument("--prepare-controller",nargs=2,metavar=("TRUSTED_RELEASE","OUTPUT"),type=Path,
                        help="Stage just the two source fixes in a separate copy of a trusted matching checkout.")
    opts=p.parse_args()
    if opts.prepare_controller:
        result = prepare_controller(opts.source,*opts.prepare_controller)
    elif opts.new_run:
        result = recover(opts.source,opts.new_run)
    else:
        result = replay(opts.source.resolve())[-1]
    print(json.dumps(result,indent=2))

