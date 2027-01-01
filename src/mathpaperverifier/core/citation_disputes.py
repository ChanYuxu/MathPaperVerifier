"""Identify an unchanged primary-source objection across independent final readers."""
from dataclasses import asdict
from pathlib import Path

from .contracts import digest, load_json, require
from .files import inside, verify_tree, file_sha256
from .store import Store

PARTS = frozenset(("final_review/citation_sources","final_review/correspondence","final_review/report"))


def pinpoint(review, inventory, author):
    """Require equality of the complete set, irrespective of presentation order."""
    from .disputes import POSITIVES
    findings = review.get("findings") or []
    if review.get("verdict")!="needs_revision" or not findings:
        return None
    groups = {}
    for finding in findings:
        name = finding.get("use")
        if not isinstance(name, str) or not name:
            return None
        groups.setdefault(name, []).append(finding)
    if any(c["decision"] not in POSITIVES and
           (c["aspect"] != "citation_source" or c["item"] not in groups) for c in review["checks"]):
        return None
    occurrences = []
    for name, group in sorted(groups.items()):
        bound = _primary_binding(name, group, inventory, author)
        if bound is None:
            return None
        occurrences.append(bound)
    # Keep the original one-use record readable by existing diagnostic tools.
    return occurrences[0] if len(occurrences) == 1 else {"occurrences": occurrences}


def _primary_binding(name, findings, inventory, author):
    matching = [v for v in inventory["citation_uses"] if v["id"]==name]
    sources = [v for v in author["result"]["data"]["uses"] if v["id"]==name]
    if len(matching)!=1 or len(sources)!=1:
        return None
    use,source = matching[0],sources[0]
    if (use["role"]!="background" or source["decision"]!="background" or not source.get("source_file")
            or source["external"]!=use["external"] or not use.get("source")
            or any(f.get("kind")!="citation" or f.get("scope")!="source"
                   or f.get("use")!=name or f.get("node")!=use["node"]
                   or f.get("step")!=use.get("step") or f.get("source")!=use["source"] for f in findings)):
        return None
    path = source["source_file"]
    primary = author["manifest"]["files"][path]["sha256"]
    require(file_sha256(inside(Path(author["artifact"]),path))==primary,
            "The archived primary document differs from the citation reviewed.")
    return {"use":name, "source_sha256":primary, "occurrence_sha256":digest(use),
            "author_basis":digest({k:v for k,v in source.items() if k not in ("source_file","source_locator","reason")})}


def _previous_source(context, inputs):
    previous = next((r for r in reversed(context.config.get("rework",[])) if r["target"]=="citations"),None)
    notice = (previous or {}).get("review") or {}
    job = notice.get("task")
    if job not in PARTS or not notice.get("artifact") or notice.get("peer_reviews"):
        return None
    store = Store(context.run)
    prior = store.revision_submission(Path(notice["artifact"]).name,job)
    if not prior or prior["manifest"]["sha256"]!=notice.get("manifest_sha256"):
        return None
    root = Path(prior["artifact"])
    verify_tree(root,prior["manifest"])
    read = load_json(root/"controller-context.json")
    old = prior["result"]
    require(old==load_json(root/"component-result.json") and read["task"]["id"]==job,
            "Original citation objection does not match the archived reader.")
    if (old["synthetic"] or old["retry_self"] or old.get("rework_category")!="citation"
            or old["outcome"]!="needs_revision" or not old.get("session_id")
            or any(read["inputs"].get(k)!=inputs[k] for k in ("intake","inventory","proof_checks"))):
        return None
    ref = read["inputs"].get("citations")
    if not ref:
        return None
    author = store.committed_attempt(ref["attempt"])
    if not author or author["manifest"]["sha256"]!=ref["manifest_sha256"]:
        return None
    base = Path(author["artifact"])
    verify_tree(base,author["manifest"])
    require(author["result"]==load_json(base/"component-result.json")
            and load_json(base/"controller-context.json")["task"]["id"]=="citations",
            "The returned citation assignment is no longer bound to its author.")
    return job,prior,author


def remaining_source_questions(context, result, inputs):
    """An unanswered, previously reviewed primary document cannot be repaired by restating it."""
    if (result.synthetic or result.outcome!="needs_revision" or result.retry_self
            or result.rework_category!="citation" or not result.session_id
            or not {"intake","inventory","proof_checks"} <= inputs.keys()):
        return None
    reviewed = _previous_source(context, inputs)
    if not reviewed:
        return None
    job,prior,author = reviewed
    old = prior["result"]
    inventory = context.inputs["inventory"]["result"]["data"]
    repeated = pinpoint(old["data"],inventory,author)
    if not repeated or result.session_id == old["session_id"]:
        return None
    spots = repeated.get("occurrences",[repeated])
    wanted = {row["use"]:row["source_sha256"] for row in spots}
    rows = result.data.get("uses") or []
    mapping = {x["id"]:x for x in inventory["citation_uses"]}
    if (len(rows)!=len(mapping) or {x.get("id") for x in rows}!=mapping.keys()
            or any(x["role"]!="background" for x in mapping.values())):
        return None
    missing = {}
    for row in rows:
        key = row["id"]
        if row.get("external")!=mapping[key]["external"] or row.get("decision")!="background":
            return None
        if row.get("source_status")=="verified":
            continue
        if (row.get("source_status") not in ("unresolved","unavailable") or not row.get("source_file")
                or key not in wanted or not (row.get("reason") or "").strip()):
            return None
        path = inside(context.work,row["source_file"])
        missing[key] = file_sha256(path)
    if missing!=wanted:
        return None
    # A hard pause is allowed only after independent work has drained. If a
    # different task could still make progress, keep ordinary bounded routing.
    jobs = Store(context.run).jobs(with_results=False,manifest_summary=True)
    downstream = {"citations"}
    while extra := {v["id"] for v in jobs if downstream.intersection(v["spec"]["dependencies"])} - downstream:
        downstream.update(extra)
    if any(v["state"] not in ("done","blocked") and v["id"] not in downstream for v in jobs):
        return None
    return {"review":prior["attempt"],"job":job,"manifest_sha256":prior["manifest"]["sha256"],
            "author":author["attempt"],"primary_documents":missing,"accepted":False}


def repeated(task, context, result, inputs):
    """At most one author return per unchanged pinpoint before independent adjudication."""
    from .review_reuse import sessions
    if (task.id not in PARTS or result.synthetic or result.retry_self or not result.session_id
            or result.rework_category!="citation" or not {"intake","inventory","proof_checks","citations"}<=inputs.keys()):
        return None
    inventory = context.inputs["inventory"]["result"]["data"]
    current = context.inputs["citations"]
    spot = pinpoint(result.data, inventory, current)
    if not spot:
        return None
    reviewed = _previous_source(context,inputs)
    if not reviewed:
        return None
    job,prior,author = reviewed
    old = prior["result"]
    if current["attempt"]==author["attempt"]:
        return None
    if (spot!=pinpoint(old["data"],inventory,author)
            or not current["result"].get("session_id") or current["result"].get("synthetic")):
        return None
    def additional(v):
        return {row["sha256"] for name,row in v["manifest"]["files"].items() if name.startswith("citation-sources/")}
    return {**spot,"previous_job":job,"previous_review":prior["attempt"],
            "previous_manifest":prior["manifest"]["sha256"],"previous_author":author["attempt"],
            "current_author":current["attempt"],"additional_material_changed":additional(current)!=additional(author),
            "earlier_objections":[f["claim"] for f in old["data"]["findings"]],
            "excluded_sessions":sorted(sessions(old)|sessions(author["result"])|
                                       sessions(current["result"])|sessions(asdict(result)))}

