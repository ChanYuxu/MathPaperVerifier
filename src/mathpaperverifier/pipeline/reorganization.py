"""Produce a new, explicitly unaccepted source edition without changing the input run."""
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import shutil

from ..core.contracts import Context, digest, load_json, require, write_json
from ..core.files import freeze_tree, inside, tree_manifest, file_sha256
from .migration import compare_declarations, edition


MODULE = re.compile(r"[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)+")


def layout_plan(snapshot):
    """Report both locations, even when a theorem is stated in an earlier section."""
    uses=defaultdict(list)
    nodes={n["id"]:n for n in snapshot.inventory["nodes"]}
    for row in snapshot.audit["mappings"]:
        n=nodes[row["node"]]
        for field in ("statement","proof","construction"):
            if row.get(field) and row[field] in snapshot.rows:
                target=snapshot.rows[row[field]]
                section=n.get("proof_section") if field=="proof" else None
                uses[target["module"]].append({"node":n["id"],"part":field,"section":section or n["section"],
                                              "declaration":row[field],"range":target.get("source_range")})
    return {"schema":"mpv-layout-plan/1","source":snapshot.reference(),"acceptance_inherited":False,
            "modules":[{"name":mod,"assignments":uses[mod],
                        "sections":sorted({r["section"] for r in uses[mod] if r["section"]})}
                       for mod in sorted(snapshot.audit["audit_summary"]["modules"])]}


def validated_moves(plan, selected):
    require(isinstance(selected,dict) and set(selected)=={"source","moves"} and
            selected["source"]==plan["source"],"Supply the exact plan source and moves only.")
    names={m["name"] for m in plan["modules"]}
    moves=selected["moves"]
    require(isinstance(moves,dict) and moves,"Choose one or more complete modules to move.")
    unavailable={m.casefold() for m in names}
    for start,end in moves.items():
        require(isinstance(start,str) and isinstance(end,str) and MODULE.fullmatch(start)
                and MODULE.fullmatch(end) and start in names and start.split(".")[0]==end.split(".")[0],
                "Move an existing submodule within its current Lake library. Use ordinary Lean module names.")
        require(end.casefold() not in unavailable,"Duplicate or occupied destination module.")
        unavailable.add(end.casefold())
    return moves


def move_modules(project, moves):
    """Preserve exact original source bytes. Retain public import paths for old consumers."""
    paths=[]
    for start,end in sorted(moves.items()):
        old=inside(project,start.replace(".","/")+".lean")
        new=inside(project,end.replace(".","/")+".lean",exists=False)
        require(old.is_file() and not new.exists(),"A source file is missing or its destination already exists.")
        code=old.read_text(encoding="utf-8")
        require(not re.search(r"(?m)^\s*prelude\b",code),"A custom Lean prelude needs a manual module plan.")
        wrapper=("module\npublic import " if re.search(r"(?m)^\s*module\s*(?:--.*)?$",code) else "import ") + end + "\n"
        sha=file_sha256(old)
        new.parent.mkdir(parents=True,exist_ok=True)
        old.rename(new)
        require(file_sha256(new)==sha,"Moved Lean text changed.")
        old.write_text(wrapper,encoding="utf-8")
        paths.append({"before":start,"after":end,"source_sha256":sha,"forwarder":wrapper.strip()})
    return paths


def consumers(snapshot, current, changed):
    """Include consumers of support declarations and of any old names lost in the move."""
    from ..components.route_consumers import named_consumers
    mappings={m["node"]+"/"+k:{"proof":m[k]} for m in snapshot.audit["mappings"]
              for k in ("statement","proof","construction") if m.get(k)}
    result={}
    for label,rows in (("before",snapshot.rows),("after",current)):
        result[label]=named_consumers(rows,changed,mappings,snapshot.audit["checked_certificates"])
    return result


def rebuild(snapshot, folder, moves):
    from ..components.lean import link_packages, run_audit
    from ..components.portable import make_archive
    project=folder/"project"
    copied=freeze_tree(snapshot.project,project)
    require(copied["files"]==snapshot.audit["source_manifest"],"Changed project while preparing the new edition.")
    paths=move_modules(project,moves)
    original=tree_manifest(project)
    checks=folder/"checks"
    package=folder/"portable"
    _,overrides=make_archive(project,package,under_review=True)
    link_packages(project,snapshot.request)
    config={**snapshot.request,"workers":1,"isolated_history":True,"incremental_checks":False}
    context=Context(folder,folder,"independent-layout-check",config,{},lambda:False,lambda *_:None)
    obligations=snapshot.audit["checked_certificates"]
    modules=set(snapshot.audit["audit_summary"]["modules"])|set(moves.values())
    require(len(obligations)==snapshot.audit["audit_summary"]["certificates"]
            and len({c["id"] for c in obligations})==len(obligations),"Mismatch in prior certificate coverage.")
    catalogue,_,replay=run_audit(context,project,sorted(modules),obligations,checks,
                                replay=True,reuse=False,archive_overrides=overrides)
    current={item["lean_name"]:item for item in catalogue["declarations"]}
    require(current and len(current)==len(catalogue["declarations"]) and set(catalogue["modules"])==modules
            and tree_manifest(project)==original,"The rebuilt module or source coverage differs from the plan.")
    require(not replay["skipped"] and len(replay["declarations"])==len(current),
            "The rebuilt candidate has incomplete kernel coverage.")
    extraction=load_json(checks/"archive-extraction.json")
    require(extraction["clean_extraction"] and extraction["local_dependency_paths_relocated"]
            and file_sha256(package/"lean-project.zip")==extraction["archive_sha256"],
            "The candidate archive differs from the clean rebuild.")
    changes=compare_declarations(snapshot.rows,current)
    changed={d["name"] for d in changes["rows"] if d["changes"]!=["exact"]}
    affected=sorted({m["node"] for m in snapshot.audit["mappings"]
                     if any(m.get(k) in changed for k in ("proof","statement","construction"))}
                    | {r["node"] for r in snapshot.audit.get("proof_step_bindings",[])
                       if r["owner"] in changed or changed.intersection(r["mapping"]["declarations"])})
    return {"schema":"mpv-layout-result/1","acceptance_inherited":False,"status":"rebuilt_candidate",
            "source":snapshot.reference(),"modules":sorted(modules),"moves":paths,
            "archive_sha256":extraction["archive_sha256"],"certificates":len(obligations),
            "replayed":len(current),"declarations":changes,"directly_affected_items":affected,
            "consumer_paths":consumers(snapshot,current,changed),
            "action":"Run ordinary external-project verification for this candidate. No review transferred."}


def reorganize(run, step=None, selection=None, output=None, trusted=False):
    source=edition(run,step)
    plan=layout_plan(source)
    if selection is None:
        require(output is None and not trusted,"A new edition needs an explicit source-bound move list.")
        return plan
    require(output is not None and trusted, "Choose a new output and explicitly trust the Lake build.")
    moves=validated_moves(plan,load_json(selection))
    output=output.resolve()
    require(not output.is_relative_to(run.resolve()) and not output.exists(),
            "Create a distinct new output outside the frozen run.")
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent,prefix=".mpv-layout-") as temp:
        folder=Path(temp)
        report=rebuild(source,folder,moves)
        require(source.reference()==edition(run,source.step).reference(),
                "The input checkpoint changed during the build. Publish against a fixed edition.")
        result=folder/"result"
        result.mkdir()
        package=result/"lean-candidate.zip"
        shutil.copyfile(folder/"portable/lean-project.zip",package)
        require(file_sha256(package)==report["archive_sha256"],"Candidate copy changed.")
        write_json(result/"changes.json",report)
        write_json(result/"original-layout.json",plan)
        for key in ("replay.json","archive-extraction.json","scan/stdout.jsonl"):
            shutil.copyfile(folder/"checks"/key,result/key.replace("/","-"))
        require(not output.exists(),"Output appeared during the build.")
        result.rename(output)
    return {k:v for k,v in report.items() if k not in {"declarations","consumer_paths"}} | {
        "counts":report["declarations"]["counts"],"output":str(output)}

