"""Version-bound interim source for reading, separate from the accepted delivery."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import hashlib
import json

from ..core.contracts import digest, load_json, require
from ..core.files import inside, tree_manifest, file_sha256
from ..core.policy import data, payload_path

ARCHIVE = "review-source.zip"
FILES = {"lakefile.toml", "lean-toolchain", "lake-manifest.json"}
PREFIX = "node/"


def paper_pair(jobs, latest):
    """Expose a unique whole-paper interface while waiting for independent review.

    Proof writers can be split dynamically, even with paper_batch=True. Their
    project may contain only a single theorem. Wait for their normal merge.
    """
    active = {j["id"]:j for j in jobs if j["state"]=="done"}
    if (latest or not {"inventory","intake","graph_review"} <= active.keys()
            or {"citations","statements","proofs","delivery"} & active.keys()):
        return None
    authors={j["id"]:j for j in jobs if j["id"].startswith(PREFIX) and j["spec"]["role"]=="statements"}
    if len(authors)!=1:
        return None
    owner,=authors
    author=authors[owner]["spec"]
    targets=author["options"].get("target_nodes")
    if (owner not in active or "graph_review" not in author.get("dependencies",())
            or not author["options"].get("paper_batch") or not targets):
        return None
    checks=[]
    for job,j in active.items():
        if not job.startswith(PREFIX):
            continue
        opts=j["spec"]["options"]
        if (opts.get("capability")=="lean.audit" and opts.get("paper_batch")
                and opts.get("layout_phase")=="statement" and opts.get("project_job")==owner
                and owner in j["spec"]["dependencies"] and opts.get("target_nodes")==targets):
            checks.append(job)
    return (owner,checks[0]) if len(checks)==1 else None


def checked_batch(saved, owner):
    """The combined receipts are advisory until semantic review and merge."""
    candidates = [k for k in saved if k.startswith(PREFIX) and k != owner]
    if not candidates:
        return None
    require(len(candidates)==1, "Ambiguous reading project.")
    key, = candidates
    result=data(saved,key)
    for job, deps in ((owner, ("inventory","intake","graph_review")), (key, ("inventory","intake",owner))):
        record=saved[job]
        root=Path(record["artifact"])
        for name in ("component-result.json","controller-context.json"):
            require(file_sha256(inside(root,name)) == record["manifest"]["files"][name]["sha256"],
                    "Reading batch changed.")
        cc=load_json(root/"controller-context.json")
        require(load_json(root/"component-result.json")==record["result"] and cc["task"]["id"]==job
                and all(cc["inputs"][k]=={"attempt":saved[k]["attempt"],"manifest_sha256":saved[k]["manifest"]["sha256"]}
                        for k in deps),"Reading batch no longer matches its edition.")
    targets = {n["id"] for n in data(saved,"inventory")["nodes"]}
    require(result["ok"] is True and cc["task"]["options"]["project_job"]==owner
            and targets and targets==set(cc["task"]["options"]["target_nodes"])
            and len(targets)==len(result["mappings"]) and {m["node"] for m in result["mappings"]}==targets,
            "Partial batch cannot replace the paper in the reader.")
    return result


def choose(saved, merged):
    key=next((k for k in ("citations","proofs",merged,"statements") if k and k in saved),None)
    if not key:
        return None, {}, None
    if key.startswith(PREFIX):
        audit = checked_batch(saved,key)
        return key, (audit if audit is not None else data(saved,key).get("audit") or {}), (
            "batch" if audit is not None else "merge")
    audit=next((data(saved,k) for k in ("citation_checks","proof_checks","interface_checks")
                if k in saved and k=={"citations":"citation_checks","proofs":"proof_checks",
                                      "statements":"interface_checks"}[key]),{})
    return key, audit, key


def audit_identity(record, audit):
    """Identify both the exact committed attempt and the evidence inside it."""
    return {"attempt":record["attempt"], "manifest_sha256":record["manifest"]["sha256"],
            "correspondence_sha256":digest([audit["mappings"],audit.get("proof_steps",[])]),
            "certificates_sha256":digest(audit.get("checked_certificates",[]))}


def _audit_record(saved, key, kind):
    if kind == "batch":
        matches = [k for k in saved if k.startswith(PREFIX) and k != key]
        require(len(matches)==1,"A review snapshot needs a single matching interface check.")
        return saved[matches[0]]
    if kind == "merge":
        return saved[key]
    return saved[{"citations":"citation_checks","proofs":"proof_checks","statements":"interface_checks"}[key]]


def source_info(saved, key, audit, kind, manifest, binding):
    if not key or {"delivery","acceptance"} & saved.keys() or not audit.get("ok") or not audit.get("source_manifest"):
        return None
    if audit["source_manifest"] != manifest:
        require(kind!="batch","The separately checked source does not match the submitted project.")
        return None
    src=data(saved,key)["project"].rstrip("/")
    bound=saved[key]["manifest"]["files"]
    require(all(bound.get(src+"/"+n)==row for n,row in manifest.items()), "Reading project drifted.")
    selected = {n:entry for n,entry in manifest.items() if n in FILES or n.endswith(".lean")}
    if not selected or "lean-toolchain" not in selected:
        return None
    return {"kind":kind,"reader_binding":binding,"source_sha256":digest(selected),
            "audit":audit_identity(_audit_record(saved,key,kind),audit),
            "checked_manifest":digest(manifest),"lean_files":sum(k.endswith(".lean") for k in selected),
            "coverage":len(audit.get("mappings",[])), "portable_build_verified":False,
            "acceptance":False,"under_review":True}


def archive(run, binding):
    """Re-read verified original bytes, never export from the working directory."""
    from ..readmodel import selected, selection
    from .bundles import safe_names
    saved,merged,current=selected(run)
    require(binding and binding==current, "Select the current reader edition.")
    key, audit, kind=choose(saved,merged)
    require(key and "delivery" not in saved, "No review source.")
    project=payload_path(saved,key,data(saved,key)["project"])
    actual=tree_manifest(project)
    info=source_info(saved,key,audit,kind,actual,binding)
    require(info, "No matching machine-checked source.")
    members={"review.json":(json.dumps(info,ensure_ascii=False,sort_keys=True,indent=2)+"\n").encode()}
    for name,entry in actual.items():
        if name not in FILES and not name.endswith(".lean"):
            continue
        raw=inside(project,name).read_bytes()
        require(hashlib.sha256(raw).hexdigest()==entry["sha256"], "Changed source file.")
        members["project/"+name]=raw
    safe_names(members)
    stream=BytesIO()
    with ZipFile(stream,"w") as z:
        for name,raw in sorted(members.items()):
            item=ZipInfo(name,(1980,1,1,0,0,0))
            item.compress_type=ZIP_DEFLATED
            item.external_attr=0o100644<<16
            z.writestr(item,raw)
    with ZipFile(stream) as z:
        require(z.namelist()==sorted(members) and all(z.read(n)==raw for n,raw in members.items()),
                "Review copy differs from the selected edition.")
    require(selection(run)[2]==binding, "Evidence changed during download.")
    return stream.getvalue()
