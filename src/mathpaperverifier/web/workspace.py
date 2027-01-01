"""The Web client calls the same project planner, freezer and Python executor as the CLI."""
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock, Thread
import hashlib
import re
import shutil
import time
import uuid

from ..core.contracts import digest, load_json, require, write_json
from ..core.files import inside
from ..core.store import Store
from ..pipeline.controller import check_target
from ..project import (
    DEFAULT_CODEX, checked_controller_snapshot, code_manifest, create, inspect_plan, normalized_request,
)
from ..runtime.engine import engine_alive
from ..runtime.pending_evidence import pending
from .intake import unpack, main_file, managed_edition, import_project


def token():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-")+uuid.uuid4().hex[:10]


def monitor(run, controller=None):
    """Status snapshots are immutable per refresh. Never count a dead worker as running."""
    request = load_json(run/"request.json")
    view = load_json(run/"status.json") if (run/"status.json").is_file() else {}
    store = Store(run)
    state = store.control()
    if state in {"running", "reworking", "pause_requested"} and not engine_alive(run):
        state = "interrupted"
    pipeline = view.get("pipeline",{})
    issues = pending(store)
    bound = load_json(run/"bindings.json").get("controller")
    return {"held_comparisons":issues, "other_controller":controller is not None and bound!=controller,
            "title":request["title"], "edition":run.name, "mode":request.get("execution","legacy"),
            "model":request["codex"]["model"], "effort":request["codex"]["reasoning_effort"],
            "scope":request["scope"],"source_mode":request.get("source_mode","edition"),"state":state,
            "verdict":view.get("acceptance",{}).get("status","interim"),
            "nodes":len(view.get("nodes",[])), "delivery":view.get("delivery_available",False),
            "reader_binding":view.get("reader_binding"), "seconds":pipeline.get("active_seconds"),
            "phases":{key:{k:row.get(k) for k in ("jobs","done","state","seconds","running")}
                      for key,row in pipeline.get("phases",{}).items()},
            "usage":view.get("usage",{}), "modified":(run/"status.json").stat().st_mtime
                if (run/"status.json").is_file() else (run/"request.json").stat().st_mtime}


def request_options(value):
    require(isinstance(value,dict), "Use the task form.")
    title=str(value.get("title","")).strip()
    require(0<len(title)<=250,"Enter a title (up to 250 characters).")
    model=value.get("model") or DEFAULT_CODEX["model"]
    require(isinstance(model,str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}",model),"Invalid model name.")
    effort=value.get("effort") or DEFAULT_CODEX["reasoning_effort"]
    require(effort in ("low","medium","high","xhigh","max"),"Invalid reasoning effort.")
    params={"title":title,"codex":{"model":model,"reasoning_effort":effort},"proof_route":"required",
            "novelty_mode":value.get("novelty_mode","research"),"check_novelty":value.get("check_novelty",True)}
    require(type(params["check_novelty"]) is bool and params["novelty_mode"] in ("research","formal"),
            "Choose the research or formal comparison option.")
    if value.get("workers") is not None:
        require(type(value["workers"])==int and 3<=value["workers"]<=32, "Worker count must be 3 to 32.")
        params["workers"]=value["workers"]
    return params


class Workspace:
    """Only operator-included and locally prepared runs are addressable. No path-taking HTTP endpoints."""
    def __init__(self, home, include=()):
        self.controller = code_manifest()
        self.home = Path(home).resolve(strict=True)
        require((self.home/"manage.py").is_file(), "Set --formalizations to your managed Data/Formalizations directory.")
        self.root=self.home/"Runs/MathPaperVerifier"
        self.private=self.root/".workbench"
        self.private.mkdir(parents=True,exist_ok=True)
        self.lock=RLock()
        self.runs, self.children, self.launching, self.cache = {}, {}, {}, {}
        self.read_only=set()
        self.url = None
        for file in self.private.glob("*.json"):
            try:
                known=load_json(file)
                path=inside(self.root,known["relative"])
                if digest(load_json(path/"bindings.json"))==known["binding"] and file.stem==self.ident(path):
                    if not (path/"plan.json").is_file():
                        self.read_only.add(file.stem)
                    self.runs[file.stem]=path
            except (OSError,ValueError,KeyError,TypeError):
                continue
        for path in include:
            self.attach(Path(path).resolve(strict=True),persist=False)

    def ident(self, run):
        return hashlib.sha256(str(Path(run).resolve()).encode()).hexdigest()[:24]

    def attach(self, run, *, persist=True):
        identity=self.ident(run)
        binding=load_json(run/"bindings.json")
        req=load_json(run/"request.json")
        require((run/"state.sqlite3").is_file() and digest(req)==binding["request_sha256"],
                "The request does not match the run's bound inputs.")
        archived="execution" not in req or not (run/"plan.json").is_file()
        if archived:
            self.read_only.add(identity)
        with self.lock:
            if persist:
                write_json(self.private/(identity+".json"), {"relative":str(run.relative_to(self.root)),
                                                             "binding":digest(binding)})
            self.runs[identity]=run
        return identity

    def get(self,identity):
        require(isinstance(identity,str) and identity in self.runs, "Unknown task.")
        return self.runs[identity]

    def listing(self):
        rows=[]
        with self.lock:
            tasks=list(self.runs.items())
        for ident,run in tasks:
            try:
                stamp=tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in
                            (run/"status.json",run/"state.sqlite3",run/"state.sqlite3-wal",run/"bindings.json"))
                previous = self.cache.get(ident)
                if previous and previous[0]==stamp and previous[1]["state"] not in {"running","reworking","pause_requested"}:
                    row=previous[1]
                else:
                    row=monitor(run, self.controller)
                    self.cache[ident]=(stamp,row)
                rows.append(dict(row,id=ident,read_only=ident in self.read_only))
            except (KeyError,OSError,ValueError,TypeError) as exc:
                rows.append({"id":ident,"title":run.name,"state":"unavailable","error":str(exc),"modified":0})
        return sorted(rows,key=lambda r:(r["state"] in {"running","reworking"},r["modified"]),reverse=True)

    def reader(self,ident):
        from .reader import make_observer
        with self.lock:
            run=self.get(ident)
            if ident not in self.children:
                child=make_observer(run,"127.0.0.1",0,home=self.url+"?task="+ident,read_only=ident in self.read_only)
                self.children[ident]=child
                Thread(target=child.serve_forever,daemon=True).start()
            return "http://127.0.0.1:%d/"%self.children[ident].server_port

    def close(self):
        for child in self.children.values():
            child.shutdown()
            child.reader_service.shutdown()
            child.server_close()

    def _create(self,raw,run,until):
        config=normalized_request(raw)
        check_target(config,until)
        planned=inspect_plan(config)
        create(raw,run)
        ident=self.attach(run)
        plan=load_json(run/"plan.json")
        write_json(self.private/(ident+".target"), {"until":until})
        require(plan["plan_sha256"]==planned["plan_sha256"], "Prepared execution differs from the preview.")
        return {"id":ident,"title":config["title"],"execution":config["execution"],"until":until,
                "plan":plan,"nodes":len(load_json(run/"graphs/initial.json")["nodes"]),"started":False,
                "source":config["entrypoint"],"scope":config["scope"],"model":config["codex"]["model"],
                "effort":config["codex"]["reasoning_effort"]}

    def prepare(self,value):
        options=request_options(value)
        mode=value.get("mode","pipelined")
        require(mode in ("pipelined","sequential","external","scoped"),"Unknown task mode.")
        require(mode!="external" or value.get("trust") is True,"Explicitly authorize running the uploaded Lake project.")
        version="v"+token()
        paper="web-"+version.split("-")[-1]
        until=value.get("until","delivery")
        targets=value.get("targets",[])
        require(isinstance(targets,list) and len(targets)<=200 and all(isinstance(t,str) and 0<len(t)<=800 for t in targets),
                "Use a short list of target statements.")
        require(bool(targets)==(mode=="scoped"),"Specify target statements only in local verification mode.")
        require(until in ("formalization","verification","delivery") and not (
                until=="formalization" and mode in ("external","scoped")), "Select a valid stopping point.")
        with TemporaryDirectory(dir=self.private,prefix="staging-") as staging:
            root=Path(staging)/"source"
            files=unpack(value["manuscript"],root)
            entry=main_file(root,files,value.get("entrypoint",""))
            pdf=entry if entry.lower().endswith(".pdf") else next((f for f in files if f==str(Path(entry).with_suffix(".pdf"))),None)
            if value.get("pdf"):
                name=unpack(value["pdf"],Path(staging)/"reading")[0]
                require(name.lower().endswith(".pdf") and name not in files,"Use one distinct reading PDF.")
                shutil.copyfile(inside(Path(staging)/"reading",name),root/name)
                files.append(name)
                pdf=name
            source_mode="edition" if entry.lower().endswith(".pdf") or value.get("edition") is True else "tex"
            require(source_mode=="tex" or pdf, "Attach the selected PDF edition.")
            with self.lock:
                project,source=managed_edition(self.home,root,paper,version,entry,files,
                                              "Scoped Lean verification" if targets else "Whole manuscript, faithful proof routes")
            lean=import_project(value["lean"],project) if mode=="external" else project
            request=dict(options,source_root=str(source), entrypoint=entry, pdf=pdf, source_mode=source_mode,
                         files=sorted(set(files)-{entry,pdf}), scope="scoped" if targets else "whole-paper",
                         targets=targets,execution="legacy" if targets else mode,lean_project=str(lean),
                         trust_project_build=mode=="external",fresh_manuscript=mode!="external")
            return self._create(request,self.root/paper/version,until)

    def recheck(self,value):
        from ..readmodel import selection
        parent=self.get(value["id"])
        require(value["id"] not in self.read_only, "Historical tasks are read-only.")
        binding=selection(parent)[2]
        require(value.get("binding")==binding, "The selected edition changed. Reopen the reader.")
        records=Store(parent).completed(only={"inventory","interface_checks"})
        require("inventory" in records and "interface_checks" in records,
                "Formal rechecking requires a checked interface. Save a reader note until it is ready.")
        node=value["node"]
        require(node in {n["id"] for n in records["inventory"]["result"]["data"]["nodes"]},"Choose an actual manuscript item.")
        text=value.get("question","").strip()
        require(1<=len(text)<=4000, "State the exact concern or proposed repair.")
        intent=value.get("intent","challenge")
        require(intent in {"challenge","supplement","repair"},"Unknown recheck type.")
        raw=load_json(parent/"request.json")
        prior=parent/"inputs/manuscript"
        source,files=prior, list(load_json(parent/"bindings.json")["source"]["files"])
        version="review-"+token()
        if value.get("supplement"):
            with TemporaryDirectory(dir=self.private,prefix="supplement-") as staging:
                root=Path(staging)
                new=unpack(value["supplement"],root/"new")
                require(not set(files)&set(new), "Supplemental evidence must not overwrite frozen manuscript files.")
                shutil.copytree(prior,root/"source")
                shutil.copytree(root/"new",root/"source",dirs_exist_ok=True)
                files+=new
                paper="review-"+version.split("-")[-1]
                with self.lock:
                    _,source=managed_edition(self.home,root/"source",paper,version,raw["entrypoint"],files,"Reference supplement")
        request={"title":raw["title"]+" · "+node, "execution":"legacy", "scope":"revision","revision_scope":"scoped",
                 "source_root":str(source),"entrypoint":raw["entrypoint"],"files":files,"pdf":raw["pdf"],
                 "baseline":{"kind":"native","path":str(parent),"subject":None,"project":None},
                 "targets":[node],"required_nodes":[node],"source_mode":raw["source_mode"],"proof_route":"required",
                 "check_novelty":raw["check_novelty"],"novelty_mode":raw["novelty_mode"],"packages_dir":raw["packages_dir"],
                 "codex":{"model":raw["codex"]["model"],"reasoning_effort":raw["codex"]["reasoning_effort"]},
                 "review_request":{"node":node,"intent":intent,"question":text,"parent_binding":binding}}
        return self._create(request,self.root/("followup-"+value["id"])/version, "delivery")

    def control(self,value):
        from ..cli import spawn
        from ..pipeline.bundles import export_run
        ident=value["id"]
        with self.lock:
            run=self.get(ident)
            action=value["action"]
            store=Store(run)
            if action=="open":
                return {"url":self.reader(ident)}
            require(ident not in self.read_only, "Historical tasks are read-only.")
            if action=="plan":
                req=load_json(run/"request.json")
                where=self.private/(ident+".target")
                return {"id":ident,"title":req["title"],"execution":req["execution"],
                        "until":load_json(where)["until"] if where.is_file() else "delivery",
                        "plan":load_json(run/"plan.json"),"nodes":len(load_json(run/"graphs/initial.json")["nodes"]),
                        "source":req["entrypoint"],"model":req["codex"]["model"],"effort":req["codex"]["reasoning_effort"]}
            if action in {"snapshot","export"}:
                target=self.home.parent/"Exports/MathPaperVerifier"/ident/(action+"-"+token())
                return export_run(run,target,snapshot=action=="snapshot")
            if action=="pause":
                require(store.control() in {"running","reworking","pause_requested"} and engine_alive(run),
                        "No active executor to pause.")
                store.control("pause_requested")
                store.event("pause_requested",{"origin":"workbench"})
                return {"state":"pause_requested"}
            require(action in {"start","resume","publish"}, "Unknown task action.")
            require(not engine_alive(run) and store.control() not in {"complete","pause_requested"}
                    and time.monotonic()>=self.launching.get(ident,0),"Task already running, pausing or complete.")
            binding = load_json(run/"bindings.json")
            require(binding.get("controller")==self.controller,
                    "This task belongs to another controller version. Open its evidence or use the matching release.")
            checked_controller_snapshot(run, binding)
            held = pending(store)
            require(not held or not held["only_blocker"],
                    "An unresolved literature comparison needs new evidence and a revision. Resuming cannot clear it.")
            until=value.get("until","delivery")
            check_target(load_json(run/"request.json"),until)
            if action=="publish":
                require(until=="delivery" and store.control()=="paused" and "acceptance" in store.completed(only={"acceptance"}),
                        "Publish only a finished verification checkpoint.")
                child=spawn(run,"publish")
            else:
                child=spawn(run,"resume","--until",until)
            self.launching[ident]=time.monotonic()+4
            self.cache.pop(ident,None)
            return {"started":True, "pid":child["pid"],"id":ident,"until":until}
