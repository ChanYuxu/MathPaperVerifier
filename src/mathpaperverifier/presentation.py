"""One compact evidence projection for live observation and standalone reports."""
from __future__ import annotations
import html
import json
from pathlib import Path
import time

from .core.contracts import POLICY, digest, load_json, write_json
from .core.policy import data
from .core.store import Store

ASSETS = Path(__file__).parent / "assets"


def waiting_on(jobs):
    """Explain a stopped run from current dependencies only. Never infer a mathematical verdict."""
    states = {j["id"]: j["state"] for j in jobs}
    unresolved, roots = {}, []
    for job in jobs:
        name = job["id"]
        if job["state"] == "done":
            continue
        missing = {key: states.get(key, "missing") for key in job["spec"]["dependencies"]
                   if states.get(key) != "done"}
        if missing:
            unresolved[name] = missing
        if not missing or job["state"] != "pending":
            roots.append({"job": name, "state": job["state"], "attempt":job["attempt"],
                          "reason": job["error"] or (job["result"] or {}).get("message")
                          or ("No runnable transition" if job["state"] == "pending" else None)})
    return {"roots": roots, "prerequisites": unresolved}


def projection(run: Path):
    store = Store(run)
    jobs = store.jobs(with_results=False, manifest_summary=True)
    from .runtime.engine import engine_alive
    from .readmodel import progress_with_repairs, selection
    alive, events, control = engine_alive(run), store.event_summary(), store.control()
    observed = "interrupted" if control in {"running", "pause_requested", "reworking"} and not alive else control
    request = load_json(run / "request.json")
    keys = ("input_tokens", "cached_input_tokens", "uncached_input_tokens", "output_tokens")
    totals = {**dict.fromkeys(keys), "observed_sessions": 0, "reported_sessions": 0, "unreported_sessions": 0,
              "synthetic_sessions": 0, "inherited_records": 0, "observed_turns": 0,
              "author_continuations": 0, "reused_review_items": 0}
    native_sessions = set()
    stages = {}
    for row in jobs:
        stage = stages.setdefault(str(row["spec"]["stage"]), {"done": 0, "total": 0, "seconds": 0, "worker_seconds": 0, **dict.fromkeys(keys)})
        stage["total"] += 1
        stage["done"] += row["state"] == "done"
    measured = {row["payload"]["attempt"]: row["payload"]["monotonic_seconds"] for row in store.events(kind="attempt_timing")}
    partial_native = {row["payload"]["attempt"] for kind in ("support_draft_finished", "early_written_proof_audit", "partial_review_usage")
                      for row in store.events(kind=kind) if row["payload"].get("partial_native_usage")}
    for stage in stages.values():
        stage.update(measured_worker_seconds=0, measured_attempts=0, unmeasured_attempts=0)
    intervals = {key: [] for key in stages}
    stamp = time.time() if alive else events["at"]
    attempts=list(store.accounting_attempts())
    from .runtime.recovery.history import summarize
    recovery = summarize(store.events(kind="recovery"), attempts, partial_native)
    totals["observed_turns"] += recovery["owner_turns"]
    from .pipeline.metrics import overview, seconds
    from .runtime.timing import suspended
    heartbeats=store.events(kind="heartbeat")
    windows=suspended(heartbeats)
    pipeline=overview(jobs,attempts,stamp,heartbeats,request.get("execution","legacy"),partial_native)
    for attempt in attempts:
        stage_id = str(attempt["stage"])
        stage = stages[stage_id]
        end = attempt["ended"] if attempt["ended"] is not None else stamp
        stage["worker_seconds"] += max(0, end - attempt["started"])
        if attempt["id"] in measured:
            stage["measured_worker_seconds"] += measured[attempt["id"]]
            stage["measured_attempts"] += 1
        else:
            stage["unmeasured_attempts"] += 1
        intervals[stage_id].append((attempt["started"], end))
        result = attempt
        totals["reused_review_items"] += result["reused"] or 0
        if result["inherited"]:
            totals["inherited_records"] += 1
        if result.get("synthetic"):
            totals["synthetic_sessions"] += bool(result.get("session_id"))
            continue
        usage = result.get("usage", {})
        sessions = {result.get("session_id"), *result.get("additional_sessions", []),
                    *result.get("accounting_sessions", [])} - {None}
        totals["observed_turns"] += len(sessions)
        totals["author_continuations"] += bool(result.get("continuation"))
        if sessions:
            native_sessions.update(sessions)
            complete_counters = (all(type(usage.get(key)) is int for key in keys)
                                 and attempt["id"] not in partial_native and attempt["state"] not in {"failed", "interrupted"})
            totals["reported_sessions" if complete_counters else "unreported_sessions"] += len(sessions)
        for key in keys:
            if type(usage.get(key)) is int:
                totals[key] = (totals[key] or 0) + usage[key]
                stage[key] = (stage[key] or 0) + usage[key]
    totals["observed_sessions"] = len(native_sessions)
    for key, values in intervals.items():
        stages[key]["seconds"] = seconds(values, windows)
    completed = store.completed(only={"inventory", "tex_preview", "candidate_snapshot", "acceptance", "graph_review", "statement_review", "proof_review", "final_review",
                                      "delivery", "revision_review", "edition_review",
                                      "final_review/citation_sources"}, manifest_summary=True)
    acceptance = data(completed, "acceptance") if "acceptance" in completed else {"status": "interim", "blockers": [], "human_review": "pending"}
    nodes = data(completed, "inventory")["nodes"] if "inventory" in completed else []
    graph={}
    if (run/"graphs/initial.json").is_file():
        from .pipeline.backbone import save_view
        backbone=load_json(run/"graphs/initial.json")
        nodes,graph=save_view(run,store,completed,backbone)
        graph["versions"]=[row["payload"] for row in store.events(kind="graph_version")]
        if graph["state"]=="extracted":
            confirmed=store.events(kind="backbone_confirmed")
            if confirmed:
                item=confirmed[-1]["payload"]
                from .pipeline.backbone import working
                try:
                    from .core.files import inside
                    snapshot=working(run,inside(run/"work",item["attempt"]))
                    if snapshot["version"]==item["version"]:
                        nodes=snapshot["nodes"]
                        graph.update(state="working",version=item["version"])
                except (ValueError,OSError,TypeError,KeyError):
                    pass
    if "tex_preview" in completed:
        from .components.tex_preview import numbered_nodes
        nodes=numbered_nodes(nodes,data(completed,"tex_preview"))
    if "candidate_snapshot" in completed:
        candidate=data(completed,"candidate_snapshot")
        pipeline["candidate"]=candidate
        if candidate.get("zip_sha256"):
            pipeline["candidate_binding"]=completed["candidate_snapshot"]["manifest"]["sha256"]
        if not candidate.get("external") and candidate.get("status")!="candidate_complete":
            pipeline["phases"]["formalization"]["state"]="partial"
    from .pipeline.checkpoints import transition
    pipeline["checkpoints"]=transition(completed,pipeline["mode"])
    _, _, reader_binding = selection(run, jobs=jobs)
    module_events = store.events(kind="module_evidence_reuse")
    from .runtime.literature_hold import notice
    from .runtime.source_questions import notice as citation_notice
    from .runtime.rework_cost import rework_cases
    corrections = store.rework_instructions()
    progress = progress_with_repairs(nodes, jobs, store, corrections, acceptance.get("manuscript_review"),
                                     inventory=data(completed,"inventory") if "inventory" in completed else None)
    report_recovery = load_json(run / "report-recovery.json") if (run / "report-recovery.json").is_file() else None
    return {"schema": "mpv-reader/2", "pipeline":pipeline,"graph_snapshot":graph, "title": request["title"], "run": str(run), "control": observed, "executor_alive": alive,
            "report_recovery": report_recovery, "literature_hold": notice(store, jobs),
            "citation_hold": citation_notice(store,jobs,completed.get("inventory")),
            "waiting_on": waiting_on(jobs) if observed in {"interrupted", "blocked", "failed"} else None,
            "math_returns":[row for row in rework_cases(corrections) if row['mathematical_items']],
            "revision_history":[row["payload"] for row in store.events(kind="revision_decided")],
            "proof_impact":[row["payload"] for row in store.events(kind="proof_impact")],
            "verification_scope": {key: request[key] for key in ("scope", "revision_scope", "targets", "proof_route", "proof_route_nodes")},
            "request_sha256": digest(request), "policy": POLICY, "stages": stages, "usage": totals,
            "recovery":recovery,
            "execution_granularity": request.get("execution_granularity", "node"),
            "source_mode":request.get("source_mode","edition"),"novelty_mode":request.get("novelty_mode","formal"),
            "review_request":request.get("review_request"),
            "acceptance": acceptance, "nodes": nodes, "node_progress": progress,
            "jobs": [{"id": row["id"], "stage": row["spec"]["stage"], "role": row["spec"]["role"],
                       "node": row["spec"]["options"].get("node"),
                       "target_nodes": row["spec"]["options"].get("target_nodes", []),
                       "batch_sections": row["spec"]["options"].get("batch_sections", []),
                       "state": "interrupted" if row["state"] == "running" and not alive else row["state"],
                       "attempt": row["attempt"], "error": row["error"] or ((row["result"] or {}).get("message") if row["state"] in {"needs_revision", "failed", "blocked"} else None), "origin": (row["result"] or {}).get("origin"),
                       "elapsed_seconds": max(0, (row["ended"] or stamp) - row["started"]) if row["started"] else None,
                       "usage": (row["result"] or {}).get("usage", {}), "backend": row["spec"]["component"],
                       "continuation": bool((row["result"] or {}).get("continuation")),
                       "reused_items": (row["result"] or {}).get("reused_items", []),
                       "synthetic": bool(row["result"] and row["result"].get("synthetic"))} for row in jobs],
            "source_reviews": [row for row in data(completed, "final_review/citation_sources")["checks"]
                               if row["aspect"] == "citation_source"]
                              if "final_review" not in completed and "final_review/citation_sources" in completed else [],
            "reviews": {key: data(completed, key) for key in ("graph_review", "statement_review", "proof_review", "final_review", "revision_review", "edition_review") if key in completed},
            "delivery_available": "delivery" in completed, "reader_binding": reader_binding,
            "delivery_binding": completed["delivery"]["manifest"]["sha256"] if "delivery" in completed else None,
            "cache": {"hits": len(store.events(kind="audit_cache_hit")), "misses": len(store.events(kind="audit_cache_miss")),
                      "reused_modules": sum(row["payload"]["reused_modules"] for row in module_events),
                      "fresh_modules": sum(row["payload"]["fresh_modules"] for row in module_events)},
            "sequence": events["sequence"]}


def math_scripts():
    # Embed the pinned local distribution and license. MathML needs no web font request.
    dist=ASSETS.parents[2]/"vendor/pmr_v1/web/vendor/katex"
    return ("<script>/*"+(dist/"LICENSE").read_text()+"*/\n"+
            (dist/"katex.min.js").read_text().replace("</script", "<\\/script")+"\n</script>"+
            "<script>"+(ASSETS/"tex.js").read_text()+"</script>")


def page(value, *, live=False, follow=False):
    raw = json.dumps(value, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    styles = "\n".join((ASSETS / name).read_text() for name in ("theme.css", "reader.css", "assistant.css"))
    scripts = ["ui.js", "reader.js", "assistant.js"]
    if live and (follow or not value.get("read_only")):
        scripts.append("drafts.js")
    code = "\n".join((ASSETS / name).read_text() for name in scripts)
    return ("<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>" + html.escape(value["title"]) + " · MathPaperVerifier</title><style>" + styles +
            "</style><body data-live='" + str(live).lower() + "'>" + (ASSETS / "reader.html").read_text()
            + (ASSETS / "assistant.html").read_text() + math_scripts() + "<script type='application/json' id='initial'>"
            + raw + "</script><script>" + code + "</script></body></html>")


def write_live(run):
    value = projection(run)
    write_json(run / "status.json", value)
    target = run / "progress.html"
    if not target.exists():
        target.write_text(page(value, live=True), encoding="utf-8")


# Stable import path retained for configured component registrations.
from .components.delivery import Delivery
