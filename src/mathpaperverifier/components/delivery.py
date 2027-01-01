"""Inspectable report candidate and immutable, actually rebuilt final delivery."""
import base64
from pathlib import Path
import time

from ..core.contracts import ComponentInfo, Result, digest, load_json, require, write_json
from ..core.files import freeze_tree, inside, snapshot_copy, tree_manifest, file_sha256
from ..core.policy import data, payload_path, source_span
from ..core.store import Store


def check_report_display(report, context, archive=None):
    from .browser_runtime import browser_command

    browser = browser_command(context.run)
    if browser is None:
        return None
    node, playwright = browser
    from ..runtime.process import execute
    harness = Path(__file__).resolve().parents[1] / "assets/report_check.mjs"
    receipts = context.work / "checks/report-display"
    command = [node, harness, report, playwright]
    if archive:
        command.append(archive)
    execute(command, context.work, receipts,
            timeout=min(90, context.config["command_timeout_seconds"]), cancelled=context.cancelled)
    outcome = load_json(receipts / "stdout.jsonl")
    require(outcome.get("status") in {"passed", "unavailable"},
            "Report display check failed: " + outcome.get("reason", "missing outcome"))
    return {**outcome, "report_sha256": file_sha256(report),
            "receipt": "checks/report-display/receipt.json", "observation": "checks/report-display/stdout.jsonl"}


class ReportDraft:
    info = ComponentInfo("report.draft", "5", ("report.draft",))

    def execute(self, task, context):
        from ..presentation import projection, page
        from ..readmodel import reader_data
        value = {**projection(context.run), **reader_data(context.run)}
        from ..core.interface_history import build_history
        value["interface_revisions"] = build_history(context.run, data(context.inputs, "inventory"))
        from .reader_links import check_links
        checked = data(context.inputs, "citation_checks")
        if checked.get("project") and value.get("mappings"):
            project = payload_path(context.inputs, "citation_checks", checked["project"])
            links = check_links(project, value["mappings"], value["proof_steps"], context.work / "reader-links.json",
                                [node["id"] for node in data(context.inputs, "inventory")["nodes"]])
            context.emit("reader_links_checked", links)
        value["report_kind"] = "pre-acceptance independent-review candidate"
        write_json(context.work / "reader-data.json", value)
        report = context.work / "report.html"
        start = time.monotonic()
        from ..pipeline.bundles import public_data
        report.write_text(page(public_data({**value, "run":context.run.name})), encoding="utf-8")
        context.emit("delivery_phase", {"phase": "draft_html", "seconds": time.monotonic() - start})
        display_check = check_report_display(report, context)
        return Result({"report": "report.html", "evidence": "reader-data.json", "reader_binding": value["reader_binding"],
                       "interface_revisions": value["interface_revisions"], "display_check": display_check})


class ArchiveReproduction:
    """Run the required fresh archive check alongside the recovery's report review."""
    info = ComponentInfo("delivery.reproduce", "1", ("delivery.reproduce",))

    def execute(self, task, context):
        from .lean import prepare_project, run_audit
        from .portable import checked_archive, extract_archive, make_archive, package_dependencies

        candidate = data(context.inputs, "citations")
        project = payload_path(context.inputs, "citations", candidate["project"])
        directory = context.work / "portable"
        directory.mkdir()
        previous = checked_archive(context, project, for_rebuild=True)
        if previous:
            root, receipt = previous
            plan, paths = package_dependencies(project)
            require(plan == receipt["dependency_plan"], "The ZIP dependency sources changed before reproduction.")
            overrides = {row["id"]: paths[row["id"]] for row in plan if row["kind"] == "git"}
            freeze_tree(root / "lean-project", directory / "lean-project")
            for name in ("lean-project.zip", "REPRODUCE.md"):
                snapshot_copy(root / name, directory / name)
        else:
            plan, overrides = make_archive(project, directory)
        checks = context.work / "checks"
        extracted = context.work / "reproduction-source"
        observed = extract_archive(directory, extracted, overrides)
        write_json(checks / "archive-extraction.json", observed)
        clean = context.work / "reproduction-project"
        prepare_project(extracted, clean, context.config)
        catalogue, _, replay = run_audit(context, clean, candidate["modules"],
                                         data(context.inputs, "citation_checks")["checked_certificates"],
                                         checks, replay=True, reuse=False)
        logs = ("archive-extraction.json", "full-build/receipt.json", "isolated-build/receipt.json",
                "audit/stdout.jsonl", "replay.json", "replay/receipt.json")
        receipt = {**observed, "ok": True, "cache_reuse": False, "dependency_plan": plan,
                   "declarations": len(catalogue["declarations"]), "kernel_replay": replay,
                   "candidate_source_sha256": digest(tree_manifest(project)),
                   "checks": {name: file_sha256(checks / name) for name in logs}}
        write_json(directory / "reproduction.json", receipt)
        return Result({"checked_attempt": context.inputs["citation_checks"]["attempt"], "portable_archive": {
            "receipt": "portable/reproduction.json", "checks_root": "checks", "archive_sha256": observed["archive_sha256"],
            "receipt_sha256": file_sha256(directory / "reproduction.json")}})


class Delivery:
    info = ComponentInfo("report.offline", "5", ("report.offline",))

    def execute(self, task, context):
        from ..presentation import projection, page
        from ..readmodel import reader_data
        from .lean import prepare_project, run_audit
        from .portable import checked_archive, extract_archive, make_archive
        from ..runtime.timing import timeline
        value = {**projection(context.run), **reader_data(context.run)}
        candidate = data(context.inputs, "citations")
        project = payload_path(context.inputs, "citations", candidate["project"])
        started = time.monotonic()
        checked = checked_archive(context, project)
        if checked:
            root, receipt = checked
            freeze_tree(root / "lean-project", context.work / "lean-project")
            for name in ("lean-project.zip", "REPRODUCE.md", "reproduction.json"):
                snapshot_copy(root / name, context.work / name)
            producer = "archive_reproduction" if "archive_reproduction" in context.inputs else "citation_checks"
            context.emit("archive_rebuild_shared", {"archive_sha256": receipt["archive_sha256"], "producer": producer})
        else:
            dependency_plan, overrides = make_archive(project, context.work)
            extracted = context.work / "reproduction-source"
            receipt = extract_archive(context.work, extracted, overrides)
            reproduction = context.work / "reproduction-project"
            prepare_project(extracted, reproduction, context.config)
            catalogue, _, replay = run_audit(context, reproduction, candidate["modules"],
                                            data(context.inputs, "citation_checks")["checked_certificates"],
                                            context.work / "reproduction-checks", replay=True, reuse=False)
            write_json(context.work / "reproduction.json", {**receipt, "ok": True, "declarations": len(catalogue["declarations"]),
                       "kernel_replay": replay, "cache_reuse": False, "dependency_plan": dependency_plan})
        context.emit("delivery_phase", {"phase": "archive", "seconds": time.monotonic() - started,
                                        "mode": "shared_checked_zip" if checked else "fresh_reproduction"})
        inventory = data(context.inputs, "inventory")
        original = payload_path(context.inputs, "intake", data(context.inputs, "intake")["view"])
        write_json(context.work / "source-evidence.json", {"registry": inventory,
                   "nodes": [{"node": node["id"], "statement": source_span(node["source"], original),
                              "proof": source_span(node["proof_source"], original) if node["proof_source"] else None,
                              "additional": [source_span(row["span"], original) for row in node["sources"]]} for node in inventory["nodes"]]})
        write_json(context.work / "correspondence.json", {"nodes": value["nodes"], "mappings": value["mappings"], "steps": value["proof_steps"],
                   "actual_lean": value.get("lean_packet"), "dependencies": value["dependency_comparison"], "local_steps": value["step_dependency_comparison"],
                   "dependency_fidelity": value["acceptance"].get("dependency_fidelity")})
        write_json(context.work / "change-impact.json", value["change_impact"])
        write_json(context.work / "assessment.json", value["acceptance"])
        write_json(context.work / "review-records.json", value["reviews"])
        write_json(context.work / "interface-revisions.json", value.get("interface_revisions", []))
        # Portable review receipts preserve original identity, code/source hashes
        # and execution logs; no account material or mutable working tree enters.
        completed = Store(context.run).completed()
        from ..core.bindings import historical_logs
        from ..workflow import final_part_id, terminal_parts
        check_roles = ("interface_checks", "proof_checks", "citation_checks", "archive_reproduction", "historical_checks", "graph_review", "statement_review",
                       "proof_review", "revision_review", "edition_review", "final_review", *map(final_part_id, terminal_parts(True)))
        for name in check_roles:
            if name in completed:
                record = completed[name]
                write_json(context.work / "checks" / (name + ".json"), {key: record[key] for key in ("result", "manifest", "attempt")})
                historical = historical_logs(record) if name == "historical_checks" else {}
                log_roots = ("checks/", "original-checks/", "conditional-targets-check/")
                for relative in record["manifest"]["files"]:
                    if relative in historical or (relative.startswith(log_roots) and relative.endswith((".json", ".jsonl", ".txt", ".lean"))):
                        target = context.work / "checks" / name / relative
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(inside(Path(record["artifact"]), relative).read_bytes())
        final = projection(context.run)
        require(all(job["state"] == "done" or job["id"] == task.id and job["state"] == "running" for job in final["jobs"]),
                "An offline delivery requires all preceding jobs to be complete.")
        final.update(control="complete", executor_alive=False)
        for job in final["jobs"]:
            if job["id"] == task.id:
                job["state"] = "done"
                final["stages"][str(job["stage"])]["done"] += 1
        delivery=final["pipeline"]["phases"]["delivery"]
        delivery.update(done=delivery["jobs"],state="done",running=[],unsettled=0)
        value.update(final)
        write_json(context.work / "graphs/backbone.json", load_json(context.run/"graphs/initial.json") if
                   (context.run/"graphs/initial.json").is_file() else {})
        write_json(context.work / "graphs/alignment.json", value["dependency_comparison"])
        write_json(context.work / "graphs/versions.json", value["graph_snapshot"])
        write_json(context.work / "graphs/source.json", value["nodes"])
        value["snapshot"] = {"kind": "final", "authority": "committed-controller-delivery"}
        value["timing"] = timeline(context.run)
        value["lean_zip"] = base64.b64encode((context.work / "lean-project.zip").read_bytes()).decode()
        if context.config.get("handoff"):
            write_json(context.work / "handoff-feedback.json", {"source": context.config["handoff"]["source"], "return_to": context.config["handoff"]["return_to"],
                       "request_sha256": value["request_sha256"], "assessment": value["acceptance"], "automatic_send": False})
        reader_fields = ("project_changes", "lean_files", "module_imports", "source_files", "mappings", "proof_steps", "repairs", "interface_revisions", "citations", "citation_materials", "literature", "literature_sources", "historical_receipts", "tex_preview", "pdfs", "pdf_pages", "pdf_anchors", "lean_zip", "dependency_comparison", "step_dependency_comparison", "registry", "certificates", "lean_packet", "machine_checks", "change_impact", "source_change_plan", "revision_review", "edition_review", "evidence_bindings")
        write_json(context.work / "reader-data.json", {key: value[key] for key in reader_fields if key in value})
        report = context.work / "report.html"
        started = time.monotonic()
        report.write_text(page(value), encoding="utf-8")
        context.emit("delivery_phase", {"phase": "final_html", "seconds": time.monotonic() - started})
        started = time.monotonic()
        display_check = check_report_display(report, context, context.work / "lean-project.zip")
        context.emit("delivery_phase", {"phase": "browser", "seconds": time.monotonic() - started,
                                        "mode": display_check["status"] if display_check else "unavailable"})
        display_check = display_check or {"status":"unavailable", "reason":"No frozen Playwright runtime.",
                                          "report_sha256":file_sha256(report)}
        write_json(context.work / "report-display.json", display_check)
        timing = timeline(context.run)
        write_json(context.work / "phase-metrics.json", {"pipeline":value["pipeline"],"stages": value["stages"], "usage": value["usage"], "timing": timing,
                   "delivery_interval": "through browser check; live timings include final publication"})
        write_json(context.work / "acceptance.json", value["acceptance"])
        from ..pipeline.bundles import publish_bundle
        publish_bundle(context.work, value["request_sha256"])
        write_json(context.work / "manifest.json", {"schema": "mpv-delivery/3", "files": tree_manifest(context.work),
                   "input_binding": digest(load_json(context.run / "bindings.json")), "request_sha256": value["request_sha256"],
                   "draft_reviewed": context.inputs["report_draft"]["manifest"]["sha256"] if "report_draft" in context.inputs else None})
        result = {"report": "report.html", "lean_zip": "lean-project.zip", "index": "correspondence.json",
                  "verification_zip":"verification.zip", "display":display_check["status"],
                  "acceptance": value["acceptance"]["status"]}
        if display_check["status"] != "passed" and not any(r["result"].get("synthetic") for r in completed.values()):
            return Result(result, outcome="blocked", message="Mathematical checks retained. Install or restore Chrome and rerun the offline report check.")
        return Result(result)
