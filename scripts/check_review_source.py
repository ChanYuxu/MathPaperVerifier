"""Isolated diagnostic for a trusted native, machine-checked interim source ZIP.

This is an out-of-band reproducibility check. Neither the run nor the manuscript
verdict is changed. It works after the reader has moved on to a new revision.
"""
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from mathpaperverifier import __version__
from mathpaperverifier.components.lean import link_packages, run_audit
from mathpaperverifier.components.portable import make_archive
from mathpaperverifier.core.contracts import Context, digest, load_json, require, write_json
from mathpaperverifier.core.files import inside, tree_manifest, file_binding, verify_tree
from mathpaperverifier.core.store import Store
from mathpaperverifier.pipeline.review_source import ARCHIVE, FILES, audit_identity


def reference(run, snapshot, attempt, request):
    """The reference is an immutable native audit, never just the downloaded file."""
    meta=load_json(inside(snapshot,"snapshot.json"))
    require(meta["kind"]=="interim" and meta["request_sha256"]==digest(request)
            and load_json(run/"bindings.json")["request_sha256"]==digest(request),
            "The request or interim release has changed.")
    package=inside(snapshot,ARCHIVE)
    require(file_binding(package)["sha256"]==meta["files"][ARCHIVE]["sha256"],
            "Changed review archive.")
    with ZipFile(package) as z:
        require(z.namelist().count("review.json")==1, "Missing or duplicate review identity.")
        info=json.loads(z.read("review.json"))
        require(info["reader_binding"]==meta["reader_binding"] and info["acceptance"] is False
                and info["under_review"] is True and info["portable_build_verified"] is False,
                "Wrong review snapshot boundary.")
    identity=info.get("audit")
    if attempt == "auto":
        require(isinstance(identity,dict) and identity.get("attempt"),
                "This older archive needs its exact committed audit attempt.")
        attempt=identity["attempt"]
    record=Store(run).committed_attempt(attempt)
    require(record and not record["result"]["synthetic"], "Expected a committed native audit.")
    root=Path(record["artifact"])
    verify_tree(root,record["manifest"])
    require(load_json(root/"component-result.json")==record["result"], "Changed machine check.")
    data=record["result"]["data"]
    if info.get("kind")=="merge" and isinstance(data.get("audit"), dict):
        data=data["audit"]
    require(identity is None or identity==audit_identity(record,data),
            "Audit attempt, correspondence or certificates do not match this review version.")
    require(data.get("ok") is True and digest(data["source_manifest"])==info["checked_manifest"]
            and len(data["mappings"])==info["coverage"], "Audit does not cover the archived edition.")
    with gzip.open(inside(root,data["catalogue_file"])) as stream:
        catalogue=json.load(stream)
    require(catalogue["complete"] and sorted(catalogue["modules"])==sorted(data["audit_summary"]["modules"])
            and len(catalogue["declarations"])==data["audit_summary"]["local_declarations"],
            "Incomplete declaration catalogue.")
    return package,info,data,catalogue,attempt


def unpack(package, info, source, project):
    selected={n:v for n,v in source.items() if n in FILES or n.endswith(".lean")}
    require(digest(selected)==info["source_sha256"], "Source edition changed.")
    project.mkdir()
    with ZipFile(package) as z:
        require(sorted(z.namelist())==sorted({"review.json"}|{"project/"+n for n in selected}),
                "Unexpected member or incomplete archive.")
        for name, entry in selected.items():
            member=z.getinfo("project/"+name)
            require(member.file_size==entry["bytes"], "Wrong module length.")
            raw=z.read(member)
            require(sha256(raw).hexdigest()==entry["sha256"], "Module differs from machine receipt.")
            target=inside(project,name,exists=False)
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(raw)
    require(tree_manifest(project)==selected,"Extraction failed.")


def identities(catalogue):
    keys=("module","kind","source_sha256","type_expr_repr","body_expr_repr","axioms",
          "body_dependencies","type_dependencies","partial","unsafe","is_proof")
    result={d["lean_name"]:digest([d[k] for k in keys]) for d in catalogue["declarations"]}
    require(len(result)==len(catalogue["declarations"]), "Duplicate declaration names.")
    return result


def audit(run, snapshot, attempt, output, *, relocate=False):
    began=monotonic()
    request=load_json(run/"request.json")
    package,info,data,prior,attempt=reference(run,snapshot,attempt,request)
    require(not output.is_relative_to(run) and not output.is_relative_to(snapshot),
            "Keep diagnostic outputs outside both immutable inputs.")
    output.mkdir(parents=True,exist_ok=False)
    with TemporaryDirectory(dir=output) as td:
        folder=Path(td)
        project=folder/"project"
        unpack(package,info,data["source_manifest"],project)
        overrides=None
        if relocate:
            _,overrides=make_archive(project,folder/"portable",under_review=True)
        link_packages(project,request)
        config={**request,"workers":1,"isolated_history":True,"incremental_checks":False}
        ctx=Context(folder,folder,"independent-zip-diagnostic",config,{},lambda:False,lambda *_:None)
        checks=folder/"checks"
        certificates=data["checked_certificates"]
        require(len(certificates)==data["audit_summary"]["certificates"] and
                len({c["id"] for c in certificates})==len(certificates),
                "The machine check has incomplete or duplicate certificate identifiers.")
        catalogue,_,replay=run_audit(ctx, project, sorted(prior["modules"]), certificates, checks,
                                      replay=True,reuse=False,archive_overrides=overrides)
        before,after=identities(prior),identities(catalogue)
        require(catalogue["modules"]==prior["modules"] and before==after
                and digest(tree_manifest(project))==info["source_sha256"],
                "Module, declaration, type, body, dependency or axiom changed in the isolated build.")
        require(not replay["skipped"] and len(replay["declarations"])==len(before),
                "Kernel replay did not cover the entire archive.")
        scan=load_json(checks/"scan/stdout.jsonl")
        for name in ("scan/stdout.jsonl","replay/stdout.jsonl","replay.json"):
            (output/name.replace("/","-")).write_bytes((checks/name).read_bytes())
        if relocate:
            import shutil
            archive=folder/"portable/lean-project.zip"
            extraction=load_json(checks/"archive-extraction.json")
            require(extraction["clean_extraction"] and extraction["local_dependency_paths_relocated"]
                    and file_binding(archive)["sha256"]==extraction["archive_sha256"],
                    "The working archive differs from its relocation check.")
            copied=output/"review-relocatable.zip"
            shutil.copyfile(archive,copied)
            require(file_binding(copied)["sha256"]==extraction["archive_sha256"],"Changed archive copy.")
            write_json(output/"relocation.json",extraction)
        declarations=catalogue["declarations"]
        report={"schema":"mpv-review-source-check/1","version":__version__,"request":digest(request),
                "audit_attempt":attempt,"archive_sha256":file_binding(package)["sha256"],
                "source_sha256":info["source_sha256"],"declarations_sha256":digest(after),
                "module_counts":catalogue["module_declaration_counts"],"modules":catalogue["modules"],
                "kinds":dict(Counter(d["kind"] for d in declarations)),
                "items":info["coverage"],"proof_steps":len(data["proof_steps"]),
                "checked_certificates":len(certificates),"certificates_sha256":digest(certificates),
                "declarations":len(before),"replayed":len(replay["declarations"]),
                "skipped":replay["skipped"],"axioms":sorted({a for d in declarations for a in d["axioms"]}),
                "scan_findings":scan["findings"],"local_dependencies":True,"portable_build_verified":relocate,
                "rebuild_source":"review-relocatable.zip" if relocate else ARCHIVE,
                "rebuild_sha256":extraction["archive_sha256"] if relocate else file_binding(package)["sha256"],
                "shared_package_cache":bool(request.get("packages_dir")),
                "cross_machine_verified":False,
                "acceptance":False,"human_review":"pending",
                "scope":"Isolated source reconstruction and kernel replay only. No semantic or route verdict.",
                "seconds":round(monotonic()-began,3)}
    report["evidence"]=tree_manifest(output)
    write_json(output/"diagnostic.json",report)
    return report


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("run",type=Path)
    p.add_argument("snapshot",type=Path)
    p.add_argument("attempt")
    p.add_argument("output",type=Path)
    p.add_argument("--relocate",action="store_true",
                   help="Build a separate interim ZIP and verify a clean extraction with relocated local dependencies.")
    args=p.parse_args()
    print(json.dumps(audit(args.run.resolve(strict=True),args.snapshot.resolve(strict=True),args.attempt,args.output.resolve(),relocate=args.relocate),indent=2))
