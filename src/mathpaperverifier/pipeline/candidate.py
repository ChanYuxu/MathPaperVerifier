"""A Phase 1 snapshot is a checked input, never an assertion about the paper."""
from ..core.contracts import ComponentInfo, ContractError, Result, digest, require, write_json
from ..core.files import tree_manifest, read_json_at
from ..core.policy import AXIOMS, payload_path
from .backbone import working


def capture_names(nodes):
    result={}
    for key,item in nodes.items():
        names = ([item] if isinstance(item,str) else
                 [item[k] for k in ("statement","proved","proof","construction") if item.get(k)])
        if names:
            result[key]=list(dict.fromkeys(names))
    return result


def author_map(work, reviewed):
    """Use the existing Lean marker parser once. Never overwrite an explicit author choice."""
    from ..components.author_capture import capture
    graph_nodes=reviewed["nodes"]
    explicit=read_json_at(work, "candidate-map.json") if (work/"candidate-map.json").exists() else {}
    require(isinstance(explicit,dict), "Expected candidate-map.json object.")
    missing={n["id"] for n in graph_nodes}-explicit.keys()
    if not missing:
        return explicit, []
    obj=capture(work,{"nodes":graph_nodes,"premises":[],"citation_uses":[],"sections":[],"references":[]})
    captured={k:v for k,v in capture_names(obj["index"]["nodes"]).items() if k in missing}
    return {**captured,**explicit}, sorted(captured)


def coverage(nodes, mapping, rows):
    require(isinstance(mapping,dict), "Expected candidate-map.json object.")
    known={n["id"] for n in nodes}
    missing=[]
    def sound(row):
        return (row.get("kind")!="axiom" and not row.get("partial") and not row.get("unsafe")
                and isinstance(row.get("axioms"),list) and set(row["axioms"])<=AXIOMS)
    for n in nodes:
        names=mapping.get(n["id"],[])
        names=[names] if isinstance(names,str) else names
        if not (isinstance(names,list) and names and all(isinstance(k,str) and k in rows and sound(rows[k]) for k in names)
                and (any(not rows[k].get("is_proof") for k in names) if n["kind"] in {"definition","construction"}
                     else any(rows[k].get("is_proof") for k in names))):
            missing.append(n["id"])
    return {"unmatched":missing,"unknown":sorted(mapping.keys()-known),"scope_reviewed":False}


def branches_finished(draft):
    """A checked branch is insufficient until its exact integration was rebuilt."""
    team = draft.get("core_proofs") or {}
    if team.get("unresolved") or team.get("problem"):
        return False
    integrated = False
    for row in team.get("groups",()):
        if row.get("state") not in {"integrated","reclaimed"}:
            return False
        integrated |= row["state"]=="integrated"
    return not integrated or bool(team.get("join_input_sha256"))


class Candidate:
    info=ComponentInfo("pipeline.candidate","1",("pipeline.candidate",))

    def execute(self,task,context):
        from ..components.incremental import legacy_api
        from ..components.lean import prepare_project, relocate_paths, run_audit
        external=task.options["external"]
        record={"schema":"mpv-candidate/1","external":external,"acceptance_inherited":False,
                "source":context.inputs["intake"]["manifest"]["sha256"],"status":"partial"}
        draft=context.inputs.get("primary_draft",{}).get("result",{})
        if not external and (not draft["data"].get("available") or draft.get("synthetic")):
            return Result({**record,"reason":"No native mathematical project was submitted."}, synthetic=bool(draft.get("synthetic")))
        source=payload_path(context.inputs,"intake","baseline") if external else payload_path(context.inputs,"primary_draft","project")
        project=context.work/"project"
        frozen=prepare_project(source,project,context.config)
        record.update(project="project",manifest=frozen["sha256"])
        try:
            # This catalogue is advisory. The independent final rebuild still runs from the delivery archive.
            if external:
                # Resolve relative path dependencies against the original only
                # in the run-local copy. The submitted sources remain immutable.
                from pathlib import Path
                relocate_paths(project, Path(context.config["lean_project"]))
                files = tree_manifest(project)
                frozen = {"files": files, "sha256": digest(files)}
                record.update(submitted_manifest=record["manifest"], manifest=frozen["sha256"])
            api=legacy_api()
            _,modules=api.source_snapshot(project,layout_timeout=context.config["command_timeout_seconds"])
            catalogue,rows,_=run_audit(context,project,sorted(modules),[],context.work/"checks",replay=False)
            require(catalogue["modules"]==modules and rows, "Missing project modules or declarations.")
            require(tree_manifest(project)==frozen["files"],"Candidate changed while being checked.")
            index={k:{f:r.get(f) for f in ("kind","module","source_file","source_range","is_proof",
                     "type_dependencies","body_dependencies","dependencies","axioms","unsafe","partial")} for k,r in rows.items()}
            write_json(context.work/"declarations.json",index)
            record.update(status="build_passed",modules=modules,declarations=len(index),index_sha256=digest(index))
            if not external:
                root=source.parent
                reviewed=working(context.run,root)
                mapping,automatic=author_map(root,reviewed)
                record["automatically_mapped"]=automatic
                check=coverage(reviewed["nodes"],mapping,rows)
                write_json(context.work/"working-graph.json",reviewed)
                write_json(context.work/"candidate-map.json",mapping)
                record.update(coverage=check,working_version=reviewed["version"])
                if (reviewed["nodes"] and not check["unmatched"] and not check["unknown"]
                        and draft["data"].get("native_response_complete") and not draft["data"].get("open_proof_return")
                        and branches_finished(draft["data"])
                        and not reviewed["cycle"]):
                    record["status"]="candidate_complete"
        except (OSError,ValueError,ContractError) as error:
            # A partial first draft can be repaired through the ordinary authorship path.
            record.update(status="partial",reason=str(error)[:600])
            if external:
                return Result(record,outcome="blocked",message=record["reason"])
        if record.get("manifest") == digest(tree_manifest(project)):
            from .bundles import candidate_zip
            record["zip_sha256"] = candidate_zip(context.work, record)
        context.emit("candidate_checked",record)
        return Result(record)
