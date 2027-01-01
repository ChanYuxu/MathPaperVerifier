"""A proof author owns only the tactic bodies of pinned original theorems."""
from dataclasses import replace
import shutil

from ..core.contracts import Task, require, write_json, digest_without
from ..core.files import freeze_files, inside, tree_manifest
from ..core.schemas import SCHEMAS, validate
from ..runtime.process import draft_deadline
from ..runtime.process_slots import core_launch
from . import author_compiler
from .author_requests import DraftRequest
from .core_contract import skeleton, validate_suffix
from .lean import link_packages, prepare_project


def build(work, spec, config, cancelled, tag, cache):
    project = inside(work, "project")
    request = DraftRequest(work, project, config["command_timeout_seconds"], relative=spec["file"],
                           cancelled=cancelled)
    require(request.direct, "Core proof work requires the pinned direct compiler.")
    cache.seed(request)
    _, receipt, _ = request.build(work/tag)
    require(receipt["exit_code"]==0 and receipt["argv"][-1]==spec["file"]
            and not request.stale() and not cancelled(), "No current target build.")
    return {"file":spec["file"], "trace":request.direct_reports, "acceptance_inherited":False,
            "support_key":getattr(request,"support_key",None),"shared_imports":request.seed_hits}


def run(context, job, agent, cancelled, cache):
    """The private compiler directory is a sibling of the worker's writable project."""
    spec, root = job.spec, job.root
    config = {**context.config, "author_continuation":None, "rework":[],
              "agent_timeout_seconds":min(1200,context.config["agent_timeout_seconds"])}
    checker, work = root/"check", root/"author"
    target = spec["file"]
    check = prepare_project(root/"base",checker/"project",config)
    require(check["files"]==spec["inputs"], "Changed proof prerequisites.")
    author_compiler.prepare(checker,checker/"project",config["command_timeout_seconds"],cancelled)
    base = inside(checker/"project",target).read_text()
    baseline = build(checker,spec,config,cancelled,"base-check",cache)
    write_json(root/"input-build.json",baseline)
    require(tree_manifest(checker/"project")==spec["inputs"], "Build changed a source.")
    project = work/"project"
    prepare_project(root/"base",project,config)
    require(tree_manifest(project)==spec["inputs"], "Unstable proof input.")
    # Only controller-built prerequisites flow into the author's scratch tree.
    # The controller never accepts a worker binary in the reverse direction.
    built = checker/"project/.lake/build/lib/lean"
    if built.is_dir():
        shutil.copytree(built, project/".lake/build/lib/lean")
    path = inside(project,target)
    path.write_text(base+skeleton(spec))
    write_json(work/"core-contract.json",spec)
    inputs = {"intake":context.inputs["intake"]}
    if not spec.get("provisional"):
        inputs["inventory"] = job.source
    child = replace(context,work=work,config=config,inputs=inputs,cancelled=cancelled,
                    emit=lambda kind,data:context.emit(kind,{**data,"proof_group":job.key}))
    task = Task("primary_draft/core-"+job.key,agent.info.id,4,tuple(inputs),"core_proof",
                {"target_nodes":spec["targets"], "basis_sha256":spec["basis_sha256"]})
    require(not cancelled(), "Proof assignment withdrawn before launch.")
    job.started = True
    with core_launch(), draft_deadline(context.config["agent_timeout_seconds"], proof_target=target):
        result = agent.execute(task,child)
    job.result = result
    result.validate()
    require(result.session_id and not result.additional_sessions and not result.origin and not result.continuation
            and not result.prior_producers and not result.reused_items and result.synthetic==agent.info.synthetic,
            "Expected one fresh proof author with no inherited verdict.")
    require(result.outcome=="complete", result.message[:400] or "Proof author reported incomplete work.")
    validate(result.data,SCHEMAS["core_proof"])
    require(result.data["basis_sha256"]==spec["basis_sha256"] and
            digest_without(spec, "basis_sha256")==spec["basis_sha256"],
            "Wrong proof contract.")
    require(not cancelled() and inside(project,target)==path and not path.is_symlink(), "Changed target.")
    candidate = path.read_text()
    changed = tree_manifest(project)
    require(changed.keys()==spec["inputs"].keys() and
            all(changed[k]==v for k,v in spec["inputs"].items() if k!=target),
            "Branch changed shared sources or created additional files.")
    suffix = validate_suffix(base,candidate,spec)
    require(tree_manifest(checker/"project")==spec["inputs"], "Checker input changed.")
    inside(checker/"project",target).write_text(candidate)
    verified = build(checker,spec,config,cancelled,"proof-check",cache)
    require(tree_manifest(checker/"project")==changed,"Checked text differs from branch.")
    write_json(root/"proof-build.json",verified)
    return suffix


def check_join(context, jobs, controls, cache):
    """Rebuild proof modules together. Only controller Support inputs may be shared."""
    from .core_contract import inputs, names_in
    project = inside(context.work,"project")
    root = context.work/"core-proofs"/"joint-check"
    files, imports = {}, set()
    names = names_in(project)
    for job in jobs:
        file = job.spec["file"]
        require(all(names.get(n)==[file] for n in job.spec["names"]),
                "Missing or duplicate integrated declaration.")
        require(inside(project,file).read_text().count(job.suffix)==1,
                "The lead revised an adopted proof. Require a new formal author check.")
        files.update(inputs(project,file))
        imports.add(file[:-5].replace("/","."))
    require(all(files[k]==v for k,v in controls.items()) and not (project/"lakefile.lean").exists(),
            "Changed build settings at integration.")
    frozen = freeze_files(project,root/"project",list(files))
    require(frozen["files"]==files,"Joint input changed.")
    link_packages(root/"project",context.config)
    entry = "MPVCoreJoin.lean"
    with (root/"project"/entry).open("x") as out:
        for mod in sorted(imports):
            out.write("import "+mod+"\n")
    author_compiler.prepare(root,root/"project",context.config["command_timeout_seconds"],context.cancelled)
    receipt = build(root,{"file":entry},context.config,context.cancelled,"join-build",cache)
    current = tree_manifest(project)
    require(all(current.get(k)==v for k,v in files.items()),"Joint input changed during check.")
    write_json(root/"joint.json",{**receipt,"inputs":frozen,"modules":sorted(imports)})
    return frozen["sha256"]
