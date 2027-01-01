"""Expose only the current blocked source rows. They never carry a positive judgment."""
from pathlib import Path
from ..core.contracts import digest, load_json, require, index_by_id
from ..core.files import inside, file_sha256

AUTHOR = "citations"
READER = "final_review/citation_sources"


def rows(job, value, inventory):
    """Keep citation identity and owner separate from the historical comparison."""
    uses = index_by_id(inventory.get("citation_uses",[]))
    if job == AUTHOR:
        negative = [(r["id"],r) for r in value.get("uses",[])
                    if r.get("source_status") in ("unavailable","unresolved")]
    else:
        negative = [(r["item"],r) for r in value.get("checks",[])
                    if r.get("aspect")=="citation_source" and r.get("decision")=="unresolved"]
    require(len({k for k,v in negative})==len(negative),"Duplicated outstanding citation.")
    result = []
    for key, row in sorted(negative):
        occurrence = uses.get(key)
        require(occurrence and (job == READER or row.get("external")==occurrence["external"]),
                "A returned citation has no matching owner in this edition.")
        location = occurrence.get("source") or {}
        result.append({"item":key,"node":occurrence["node"],"external":occurrence["external"],
                       "source":{k:location[k] for k in ("file","start_line","end_line") if k in location},
                       "reason":row.get("reason","")})
    return result


def _record(root,manifest,file):
    path = inside(root,file)
    require(file_sha256(path)==manifest["files"][file]["sha256"],
            "The blocked citation receipt changed.")
    return load_json(path)


def prior_questions(store, context, inventory):
    """A returned author may mark a preprint verified while requesting revision.
    Keep the last independent edition objection visible until it is reread.
    """
    history = context.get("context",{}).get("rework",[])
    previous = next((q.get("review") or {} for q in reversed(history)
                     if q["target"]==AUTHOR and (q.get("review") or {}).get("task")!=AUTHOR),{})
    if previous.get("task")!=READER or not previous.get("artifact") or previous.get("peer_reviews"):
        return None, []
    attempt = Path(previous["artifact"]).name
    saved = store.revision_submission(attempt,READER)
    require(saved and saved["manifest"]["sha256"]==previous.get("manifest_sha256")
            and digest(saved["manifest"]["files"])==saved["manifest"]["sha256"],
            "Changed or missing source objection.")
    root = Path(saved["artifact"]).resolve()
    require(root.is_relative_to(store.run.resolve()),"Unexpected source archive.")
    read = _record(root,saved["manifest"],"controller-context.json")
    returned = _record(root,saved["manifest"],"component-result.json")
    require(read["task"]["id"]==READER and returned==saved["result"]
            and returned["outcome"]=="needs_revision",
            "The previous source review could not be authenticated.")
    if any(read["inputs"].get(k)!=context["inputs"][k] for k in ("intake","inventory","proof_checks")):
        return None, []
    # The comparison pertains to a previous packet, never to the new author's
    # source decision. Only the open occurrence IDs are brought forward.
    return attempt, rows(READER,returned.get("data") or {},inventory)


def pending(store, jobs, inventory):
    """Read the two relevant receipt files only when the current branch is blocked."""
    states = index_by_id(jobs)
    name = next((k for k in (AUTHOR, READER) if states.get(k,{}).get("state")=="blocked"),None)
    if not name or not inventory:
        return None
    base = states[name]
    if not base.get("artifact") or not base.get("artifact_manifest"):
        return None
    (active,) = store.jobs(only={name})
    manifest = active.get("artifact_manifest") or {}
    require(active["attempt"]==base["attempt"] and active["state"]=="blocked"
            and manifest.get("sha256")==base["artifact_manifest"].get("sha256")
            and digest(manifest["files"])==manifest["sha256"],"The source hold changed.")
    root = inside(store.run,active["artifact"])
    context = _record(root,manifest,"controller-context.json")
    saved = _record(root,manifest,"component-result.json")
    require(context["task"]["id"]==name and saved==active["result"] and saved["outcome"]=="blocked",
            "Unbound source question.")
    required = {"intake","inventory","proof_checks"} | ({"citations"} if name==READER else set())
    require(required<=context["inputs"].keys(),"Missing source dependencies.")
    for key, ref in context["inputs"].items():
        owner = states.get(key) or {}
        require(owner.get("state")=="done" and owner.get("attempt")==ref["attempt"]
                and (owner.get("artifact_manifest") or {}).get("sha256")==ref["manifest_sha256"],
                "An obsolete source request cannot be inherited.")
    require(inventory["attempt"]==states["inventory"]["attempt"]
            and inventory["manifest"]["sha256"]==states["inventory"]["artifact_manifest"]["sha256"],
            "Inventory was superseded.")
    registry = inventory["result"]["data"]
    questions = rows(name,saved.get("data") or {},registry)
    if name==AUTHOR:
        prior_id, earlier = prior_questions(store,context,registry)
        marked = {q["item"] for q in questions}
        questions.extend({**q,"previous_review":prior_id} for q in earlier if q["item"] not in marked)
    if not questions:
        return None
    return {"job":name,"attempt":active["attempt"],"manifest_sha256":manifest["sha256"],
            "pending":questions,"accepted":False}


def notice(store,jobs,inventory):
    try:
        return pending(store,jobs,inventory)
    except (OSError,ValueError,KeyError,TypeError):
        # Never present possibly stale evidence as a current citation. The live
        # task stays blocked. A supplement calls pending() directly and fails closed.
        return None

