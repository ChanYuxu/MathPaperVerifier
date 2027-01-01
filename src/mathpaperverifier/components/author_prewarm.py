"""Prime only the empty same-run Lake cache on a complete statement return.

The author directory supplies source only. The independent controller has
already built some closures in private directories. Recheck a matching
closure in the actual formal workspace before caching its products. No
review, dependency, compiler verdict or acceptance evidence is restored.
"""
from dataclasses import replace
from uuid import uuid4

from ..core.contracts import Interrupted, digest, require
from ..core.files import file_binding, inside, tree_manifest
from ..runtime.process import execute
from .incremental import build_workspace
from .lead_cache import UNAVAILABLE


def eligible(task, context):
    cfg = context.config
    return (task.role == "statements" and task.options.get("paper_batch")
            and not task.options.get("early_statement_section")
            and cfg.get("execution_granularity")=="paper" and cfg.get("author_mode")=="continuous"
            and cfg.get("incremental_checks") and not cfg.get("isolated_history")
            and not cfg.get("baseline") and cfg.get("fresh_manuscript"))


def best(entries, project, sources):
    for built,_,_ in sorted(reversed(entries),key=lambda r:-len(r[0].manifest["files"])):
        if built.compatible(project,sources):
            return built
    return None


def prime(context, history):
    from .lean import tools_for
    if context.cancelled() or not history.entries:
        return
    try:
        project = inside(context.work,"project")
        source = tree_manifest(project)
        warm = best(history.entries,project,source)
        if not warm:
            return
        require(warm.folder.resolve(strict=True).is_relative_to(history.folder.resolve(strict=True)),
                "A warm build must belong to this private controller session.")
        check = replace(context,audit_workspace="paper:batch")
        with build_workspace(check,project,empty_only=True) as target:
            if target is None or not warm.seed(target,source):
                return
            build = target/".lake/build"
            try:
                lean,lake = tools_for(target)
                require([file_binding(t) for t in tools_for(warm.folder)]==[file_binding(lean),file_binding(lake)],
                        "The compiler changed before the cache check.")
                receipt = execute([str(lake),"build","--no-build",*("+"+n for n in warm.modules)],
                                  target,context.work/"prebuild-check",timeout=15,cancelled=context.cancelled)
                require(receipt["exit_code"]==0 and tree_manifest(target)==source==tree_manifest(project)
                        and digest(tree_manifest(build))==warm.products,
                        "The provisional build or its source changed during the cache check.")
                context.emit("controller_cache_primed", {
                    "modules": list(warm.modules), "files":sorted(warm.manifest["files"]),
                    "source":digest(source),"closure":warm.manifest["sha256"], "products":warm.products,
                    "tools":[file_binding(lean),file_binding(lake)],"freshness_receipt":"prebuild-check/receipt.json",
                    "workspace":target.parent.name,"acceptance_inherited":False})
            except BaseException:
                # Keep rejected bytes separate. No guard will be written for
                # this workspace, so the formal task must start from source.
                if build.is_dir():
                    build.rename(target.parent/("untrusted-build-"+uuid4().hex))
                raise
    except (Interrupted,*UNAVAILABLE) as error:
        context.emit("controller_cache_deferred",{"reason":str(error)[:300]})
