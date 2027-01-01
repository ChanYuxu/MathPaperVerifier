"""Narrow a documentary return without inheriting any acceptance decision."""
from dataclasses import replace
from pathlib import Path

from ..core.contracts import Result, Task, digest, load_json, require
from ..core.contracts import receipt_pointer as reference
from ..core.files import tree_manifest, verify_tree
from ..core.policy import data, unique
from ..core.review_reuse import sessions
from ..core.store import Store
from ..core.source_access import access_limit
from .scheduled_review import (
    RECEIPT, POSITIVE_DECISIONS, citation_rechecks, plan_for, requests_document_rework, retained_rows,
)

JOB = "final_review/citation_sources"


def open_sources(units, answers, known):
    """The entire affected source family must stay open, even across different copies."""
    if not units or known.get("localized_document_rework") is not True:
        return set(units)
    if known.get("part")!="citation_sources" or not answers.get("findings"):
        return set(units)
    expected = {tuple(pair) for unit in units.values() for pair in unit["rows"]}
    rows = answers["checks"]
    if (len(rows)!=len(expected) or {(r["item"],r["aspect"]) for r in rows}!=expected
            or any(not r["reason"].strip() for r in rows)):
        return set(units)
    for finding in answers["findings"]:
        key = finding.get("use")
        if (finding.get("kind")!="citation" or finding.get("scope") not in {"source","citation"}
                or key not in units or finding.get("node") not in units[key]["nodes"]):
            return set(units)
    affected = citation_rechecks(units,answers,POSITIVE_DECISIONS,"citation_sources")
    if not affected or sorted(affected)!=known.get("citation_rechecks"):
        return set(units)
    return affected


def checked(record):
    root = Path(record["artifact"])
    verify_tree(root,record["manifest"])
    require(load_json(root/"component-result.json")==record["result"],
            "A previous documentary response differs from its committed result.")
    return load_json(root/"controller-context.json")


def review_return(context):
    """Reopen the precise negative receipt. A new final audit still owns every use."""
    from .citation_sources import validate_documentary_uses

    history = context.config.get("rework") or []
    last = next((r for r in reversed(history) if r["target"]=="citations"),None)
    review = (last or {}).get("review") or {}
    if (review.get("task")!=JOB or review.get("peer_reviews") or context.config.get("adjudication")
            or not review.get("artifact") or not (context.run/"state.sqlite3").is_file()):
        return None
    store = Store(context.run)
    aid = Path(review["artifact"]).name
    prior = store.revision_submission(aid,JOB)
    attempts = store.attempts(only=JOB,with_results=False)
    if not prior or not attempts or attempts[-1]["id"]!=aid:
        return None
    require(prior["manifest"]["sha256"]==review["manifest_sha256"],
            "Citation source return differs from the selected review.")
    record = Result(**prior["result"])
    if record.synthetic or not requests_document_rework("citation_sources",record):
        return None
    previous = checked(prior)
    task = Task(**previous["task"])
    if (task.id!=JOB or task.options.get("final_part")!="citation_sources"
            or set(previous["inputs"])!={"intake","inventory","proof_checks","citations"}):
        return None
    saved = store.committed_attempt(previous["inputs"]["citations"]["attempt"])
    if not saved or previous["inputs"]["citations"]!=reference(saved):
        return None
    source = saved["result"]
    if (source["outcome"]!="complete" or not source.get("session_id") or source["synthetic"]
            or source.get("additional_sessions") or source.get("prior_producers")
            or source.get("reused_items") or source.get("continuation")
            or (source.get("origin") or {}).get("kind") not in (None,"merged_citation_sources")):
        return None
    current = {k:reference(v) for k,v in context.inputs.items()}
    # The original author must have written for the same proof, source and edition.
    original = checked(saved)
    if (original["task"]["id"]!="citations" or original["inputs"]!=current
            or any(ref!=current.get(k) for k,ref in previous["inputs"].items() if k!="citations")
            or previous["context"]["request_sha256"]!=original["context"]["request_sha256"]
            or original["context"]["request_sha256"]!=digest(load_json(context.run/"request.json"))
            or sessions(source)&sessions(prior["result"])):
        return None
    uses = unique(data(context.inputs,"inventory")["citation_uses"])
    old = unique(source["data"]["uses"])
    if (uses.keys()!=old.keys() or any(r["role"]!="background" for r in uses.values())
            or any(r["source_status"]!="verified" and not access_limit(r) for r in old.values())):
        return None
    inputs = {k:context.inputs[k] for k in ("intake","inventory","proof_checks")}
    prior_context = replace(context,inputs={**inputs,"citations":saved})
    basis = load_json(Path(prior["artifact"])/RECEIPT) if RECEIPT in prior["manifest"]["files"] else {}
    _,units,keys = plan_for(task,prior_context)
    if set(units)!=set(uses) or basis.get("bindings")!=keys:
        return None
    reopened = open_sources(units,record.data,basis)
    if not reopened or reopened==set(uses):
        return None
    _,origins = retained_rows(task,prior_context,units,keys,synthetic=False)
    if set(origins)!=set(uses)-reopened:
        return None
    retained = [row for row in source["data"]["uses"] if row["id"] in origins]
    documents = validate_documentary_uses([uses[k] for k in origins], retained, Path(saved["artifact"]))
    return saved, {"uses":retained, "documents":documents,
                   "return_scope":{"review":reference(prior),"reopen":sorted(reopened),
                                   "same_author_inputs":digest(current)}}

def unchanged_background(uses, before, after, findings):
    """A manuscript step locator may move without changing any documentary use."""
    if not uses or not findings or not all(u.get("role") == "background" for u in uses):
        return False
    if any(f.get("kind") != "proof" or f.get("scope") != "proof_step"
           or not f.get("node") or not f.get("step") for f in findings):
        return False
    affected = {(f["node"],f["step"]) for f in findings}
    if any((u.get("node"),u.get("step")) in affected or
           (not u.get("step") and u.get("node") in {n for n,_ in affected}) for u in uses):
        return False
    for key in before.keys() | after.keys():
        if key != "proof_steps" and (key not in before or key not in after or before[key] != after[key]):
            return False
    old, new = (obj["proof_steps"] for obj in (before, after))
    keys = [(i["node"],i["step"]) for i in old]
    return (len(set(keys)) == len(keys) and keys == [(i["node"],i["step"]) for i in new]
            and {key for key,a,b in zip(keys,old,new) if a!=b} == affected)


def after_locator_change(context, current):
    """Re-present the original author's documents. Carry no review verdict or release."""
    from .citation_sources import validate_documentary_uses

    history = context.config.get("rework") or []
    if not history:
        return None
    last = history[-1]
    review = last.get("review") or {}
    job = review.get("task")
    if job != "final_review/correspondence" or review.get("peer_reviews") or last.get("target")=="citations":
        return None
    store = Store(context.run)
    returned = store.revision_submission(Path(review["artifact"]).name,job)
    if (not returned or returned["manifest"]["sha256"] != review["manifest_sha256"]
            or returned["result"]["outcome"] != "needs_revision"
            or returned["result"].get("rework_category")!="proof" or returned["result"].get("retry_self")
            or returned["result"].get("synthetic")):
        return None
    receipt = checked(returned)
    if receipt["task"]["id"] != job or receipt["task"]["role"] != "final_review":
        return None
    cited = receipt["inputs"]["citations"]
    saved = store.committed_attempt(cited["attempt"])
    if not saved or reference(saved)!=cited:
        return None
    records = [a for a in store.attempts(only="citations",with_results=False) if a["id"]!=context.attempt]
    if not records or records[-1]["id"] != cited["attempt"] or records[-1]["state"]!="done":
        return None
    source = saved["result"]
    if (not source.get("session_id") or source.get("synthetic") or source.get("outcome")!="complete"
            or source.get("additional_sessions") or source.get("prior_producers")
            or source.get("continuation") or source.get("reused_items")
            or (source.get("origin") or {}).get("kind") not in (None,"merged_citation_sources")
            or sessions(source)&sessions(returned["result"])):
        return None
    prior = checked(saved)
    fixed = {"inventory","intake","citation_sources"}
    names = fixed | {"proof_checks","proofs"}
    if (prior["task"]["id"]!="citations" or prior["task"]["role"]!="citations"
            or set(context.inputs)!=names or set(prior["inputs"])!=names
            or prior["context"].get("rework")!=history[:-1]
            or prior["context"]["request_sha256"]!=digest(load_json(context.run/"request.json"))
            or prior["context"]["request_sha256"]!=receipt["context"]["request_sha256"]
            or any(reference(context.inputs[k])!=prior["inputs"][k] for k in fixed)
            or any(prior["inputs"][k]!=receipt["inputs"].get(k) for k in names-{"citation_sources"})):
        return None
    original = source["data"]
    uses = data(context.inputs,"inventory")["citation_uses"]
    before = {key:value for key,value in original.items() if key!="uses"}
    if not unchanged_background(uses,before,current,returned["result"]["data"]["findings"]):
        return None
    root = Path(saved["artifact"])
    old_project = tree_manifest(root / "project")
    audit = data(context.inputs,"proof_checks")
    if not audit.get("ok") or old_project!=audit["source_manifest"]:
        return None
    if any((u["source_status"]!="verified" and not access_limit(u)) or u["decision"]!="background" for u in original["uses"]):
        return None
    primary = validate_documentary_uses(uses,original["uses"],root)
    files = {k:v["sha256"] for k,v in saved["manifest"]["files"].items() if k.startswith("citation-sources/")}
    if not primary.items() <= files.items() or any(u["source_file"] not in primary for u in original["uses"]):
        return None
    # Keep supplemental files as well as all primary PDFs. The independent
    # citation, correspondence and release gates still see the new submission.
    return saved, {"uses":original["uses"],"documents":files,
                   "locator_return":{"review":reference(returned),"documents_from":reference(saved),
                                     "steps":[[f["node"],f["step"]] for f in returned["result"]["data"]["findings"]]}}

