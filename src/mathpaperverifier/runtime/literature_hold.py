"""Keep an unresolved historical comparison out of the execution critical path.

A hold is a negative scheduling fact. It never creates a receipt, promotes a
finding, or permits a downstream verdict. All judgments stay on the original
native attempt. Incomplete, unbound and synthetic records cannot opt in.
"""
from pathlib import Path

from ..core.contracts import Context, Result, Task, digest, load_json, require, receipt_pointer
from ..core.files import inside, verify_tree, read_json_at
from ..core.policy import final_literature_requirements, validate_candidate
from ..core.review_reuse import sessions
from ..core.disputes import POSITIVES

JOB = "final_review/literature"
EVENT = "literature_quarantined"
PRIOR = frozenset(("prior_statement", "prior_proof", "prior_publication"))


def open_rows(data, issues, decisions):
    """Exhaust every dispute, including those after the first unresolved one."""
    rows = {(x["item"], x["aspect"]): x["decision"] for x in data["checks"]}
    findings = data["findings"]
    expected = {i["id"]: i["target"] for i in issues}
    require(expected and len(expected) == len(issues) == len(decisions)
            and len(rows) == len(data["checks"]) and findings
            and all(f["kind"] == "literature" for f in findings),
            "Incomplete literature hold.")
    unresolved = set()
    for item in decisions:
        require(set(item) == {"id","decision","reason","evidence","effect"} and item["id"] in expected
                and all(isinstance(item[k], str) and item[k].strip() for k in item),
                "Unbound literature dispute.")
        target = expected.pop(item["id"])
        value = item["decision"]
        if len(target) == 2:
            key, aspect = target
            require(aspect in PRIOR and (key, aspect) in rows, "Expected a comparison with a named prior.")
            marked = rows[key, aspect]
            linked = any(f.get("component") == "prior:" + key and f.get("contribution")
                         and key.startswith(f["contribution"] + "/") for f in findings)
            if value == "unresolved":
                require(linked and marked == value, "Unresolved prior lost its finding.")
                unresolved.add((key, aspect))
            else:
                require((value == "confirmed_finding" and linked and marked not in POSITIVES | {"unresolved"})
                        or (value == "resolved" and marked in POSITIVES - {"not_applicable"}),
                        "Literature decision contradicts its row.")
        else:
            fields = ("kind","node","scope","component","step","use","contribution")
            require(len(target) == len(fields) and target[0] == "literature" and target[3]
                    and any("prior:" + k == target[3] and a in PRIOR for k, a in rows),
                    "Unexpected historical objection.")
            linked = any(all(f.get(k) == v for k,v in zip(fields,target) if v) for f in findings)
            require(value == ("confirmed_finding" if linked else "resolved"),
                    "Unresolved or contradictory literature finding.")
    require(not expected and unresolved and unresolved == {k for k, v in rows.items() if v == "unresolved"},
            "An open literature item is missing from adjudication.")
    return [{"item":key, "aspect":aspect} for key,aspect in sorted(unresolved)]


def verify_hold(store, attempt):
    """Recheck archived identity, exact inputs and checklist before allowing other work."""
    job, = store.jobs(only={JOB})
    task = Task(**job["spec"])
    require(job["state"] == "blocked" and job["attempt"] == attempt and task.id == JOB
            and task.role == "final_review" and task.options.get("final_part") == "literature"
            and task.component == "codex.exec", "Expected a blocked native literature partition.")
    root = inside(store.run, job["artifact"])
    verify_tree(root, job["artifact_manifest"])
    def read(name):
        return read_json_at(root, name + ".json")
    result = Result(**job["result"])
    data, sid = result.data, result.session_id
    require(read("component-result") == job["result"] and not result.synthetic
            and sid and not any((result.additional_sessions, result.continuation, result.reused_items,
                                 result.origin, result.retry_self, result.rework_category, result.prior_producers))
            and sessions(job["result"]) == {sid} and result.outcome == data["verdict"] == "blocked"
            and data["reason"].strip(), "A local hold needs a fresh adverse adjudication.")
    observed = read("usage-observation")
    from .usage import codex_observation
    logged = codex_observation(inside(root, "execution/stdout.jsonl"))
    require(observed["synthetic"] is False and observed["completed"] and logged["completed"]
            and observed["session_id"] == sid and observed["sessions"] == logged["sessions"] == [sid],
            "Literature session was interrupted or unobserved.")
    cc, decision, req, answer = (read(k) for k in ("controller-context","revision-decision",
                                                 "dispute-request","adjudication"))
    config = load_json(store.run / "request.json")
    inputs = store.completed(only=set(task.dependencies))
    bindings = {k:receipt_pointer(v) for k,v in inputs.items()}
    require(cc["task"] == job["spec"] and cc["context"]["request_sha256"] == digest(config)
            and set(inputs) == set(task.dependencies) == {"intake","inventory","literature","historical_checks"}
            and bindings == cc["inputs"] == req["current_inputs"] == decision["inputs"],
            "Stale review inputs.")
    for v in inputs.values():
        verify_tree(Path(v["artifact"]), v["manifest"])
        require(sid not in sessions(v["result"]), "Adjudicator authored comparison evidence.")
    require(req["job"] == decision["job"] == JOB and req["action"] == "adjudicate"
            and decision["action"] == "hold" and decision["submitted"] == "blocked"
            and decision["adjudication_required"] is True and decision["session"] == sid
            and decision["attempt"] == attempt and decision["previous_attempt"] == answer["attempt"] == req["attempt"]
            and decision["issues"] == req["issues"] and set(answer) == {"attempt","decisions"},
            "Unbound literature adjudication.")
    previous = store.revision_submission(req["attempt"], JOB)
    require(previous and sid not in sessions(previous["result"]), "Missing independent return.")
    parent = Path(previous["artifact"])
    verify_tree(parent, previous["manifest"])
    require(load_json(parent / "revision-decision.json") == {k:v for k,v in req.items() if k!="current_inputs"},
            "Changed prior dispute.")
    expected = final_literature_requirements(inputs["literature"]["result"]["data"])
    validate_candidate(task, result, Context(store.run, root, attempt, config, inputs,
                                            lambda:False, lambda *_:None),
                       review_rows=expected, interface_ids=())
    require(result.outcome == "blocked", "Hold cannot replace a disposition.")
    unresolved = open_rows(data, req["issues"], answer["decisions"])
    return {"job":JOB,"attempt":attempt,"manifest_sha256":job["artifact_manifest"]["sha256"],
            "rows":len(expected),"issues":len(req["issues"]),"unresolved":unresolved,
            "accepted":False,"reason":data["reason"]}


def park_if_verified(store, aid):
    """Fall back to the ordinary global stop on any malformed response."""
    try:
        event = verify_hold(store, aid)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        return False
    store.event(EVENT, event)
    return True


def check_parked(store, *, recover=True):
    """A restart cannot silently change a parked comparison or reopen it."""
    rows = store.jobs(only={JOB}, with_results=False)
    if not rows or rows[0]["state"] != "blocked":
        return
    aid = rows[0]["attempt"]
    records = [e["payload"] for e in store.events(kind=EVENT) if e["payload"].get("attempt")==aid]
    if records:
        require(records == [verify_hold(store, aid)], "Parked historical evidence changed.")
        return records[0]
    elif recover:
        # The process may have stopped after commit but before the scheduling event.
        park_if_verified(store, aid)


def notice(store, jobs):
    """Display only the current quarantine. Never turn an objection into an approval."""
    row = next((r for r in jobs if r["id"] == JOB and r["state"] == "blocked"), None)
    if not row:
        return None
    entries = [e["payload"] for e in store.events(kind=EVENT)
               if row["attempt"] == e["payload"].get("attempt")
               and (row.get("artifact_manifest") or {}).get("sha256")==e["payload"].get("manifest_sha256")]
    if len(entries) != 1 or entries[0].get("accepted") is not False:
        return None
    event = entries[0]
    item, = store.jobs(only={JOB})
    if item["attempt"] != row["attempt"] or item["state"] != "blocked":
        return None
    data = item["result"]["data"]
    keys = {(x["item"], x["aspect"]) for x in event["unresolved"]}
    pending = [x for x in data["checks"] if (x["item"],x["aspect"]) in keys and x["decision"]=="unresolved"]
    return {"rows":event["rows"],"issues":event["issues"],"pending":pending,"reason":data["reason"],
            "findings":[{k:f.get(k) for k in ("component","node","use","analysis","evidence","source")}
                        for f in data["findings"] if any(f["component"]=="prior:"+k for k,_ in keys)]}

