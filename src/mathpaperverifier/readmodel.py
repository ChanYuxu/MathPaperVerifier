"""Read-only evidence selection shared by the live observer and offline bundle."""
import base64
import hashlib
import json
import re
from pathlib import Path

from .core.contracts import digest, load_json, parse_json, require, manifest_hashes
from .core.files import file_binding, inside, tree_manifest, file_sha256
from .core.policy import data, payload_path, written_proof_requirements
from .core.store import Store


def _reader_binding(run, inputs):
    """A superseded graph can supply versioned navigation only, never a current receipt."""
    graph = Path(run) / "graphs/current.json"
    if ({"candidate_snapshot", "intake"} <= inputs.keys() and not inputs.keys() &
            {"inventory", "statements", "proofs", "citations", "delivery"} and graph.is_file()):
        inputs = {**inputs, "_previous_navigation": file_sha256(inside(Path(run), "graphs/current.json"))}
    return digest(inputs) if inputs else None


def selection(run, *, jobs=None):
    if jobs is None:
        jobs = Store(run).jobs(with_results=False, manifest_summary=True)
    candidates = [row for row in jobs if row["state"] == "done" and
                  (row["id"] in {"intake", "tex_preview", "candidate_snapshot", "citation_sources", "inventory", "inventory_checks", "citation_checks", "proof_checks", "interface_checks", "citations", "proofs", "statements",
                   "literature", "historical_checks", "change_impact", "source_change_plan", "acceptance", "revision_review", "edition_review", "delivery", "report_draft"}
                   or row["spec"]["options"].get("capability",row["spec"]["component"]) == "nodes.merge")]
    merges = [row for row in candidates if row["spec"]["options"].get("phase") in {"statement", "proof"}]
    latest = max(merges, key=lambda row: (row["spec"]["options"]["phase"] == "proof", row["spec"]["options"]["merge_index"])) if merges else None
    ids = {row["id"] for row in candidates if not row["id"].startswith("node/")}
    if "citations" in ids or "delivery" in ids:
        ids.discard("citation_sources")
    from .pipeline.review_source import paper_pair
    pair = paper_pair(jobs,latest)
    if pair:
        ids.update((*pair,"graph_review"))
    elif latest:
        ids.add(latest["id"])
    binding = _reader_binding(run, {row["id"]: row["artifact_manifest"]["sha256"] for row in jobs if row["id"] in ids})
    return ids, pair[0] if pair else latest["id"] if latest else None, binding


def selected(run):
    ids, merged, binding = selection(run)
    saved = Store(run).completed(only=ids)
    actual = _reader_binding(run, manifest_hashes(saved))
    require(actual == binding, "Evidence changed while reading selected receipts.")
    return saved, merged, binding


def reader_response(run, requested, cache, *, media=None, supplement=None):
    """Call under the observer lock. Cache only fully bound, serialized snapshots."""
    store = Store(run)
    jobs = store.jobs(with_results=False, manifest_summary=True)
    ids, _, binding = selection(run, jobs=jobs)
    require(requested is None or requested == binding, "Evidence version changed.")
    if binding in cache:
        return cache[binding]
    if "delivery" in ids:
        record = store.completed(only={"delivery"}).get("delivery")
        expected = next(j["artifact_manifest"]["sha256"] for j in jobs if j["id"] == "delivery")
        require(record and record["manifest"]["sha256"] == expected, "Delivery version changed.")
        raw = (Path(record["artifact"]) / "reader-data.json").read_bytes()
        require(hashlib.sha256(raw).hexdigest() == record["manifest"]["files"].get("reader-data.json", {}).get("sha256"),
                "The checked reader file changed.")
        value = parse_json(raw.decode("utf-8"))
        require(isinstance(value, dict) and "reader_binding" not in value, "Invalid delivery reader data.")
    else:
        value = reader_data(run, include_media=False) if media is not None else reader_data(run)
        require(value["reader_binding"] == binding, "Live reader version changed.")
        if supplement:
            from .pipeline.navigation import attach_navigation
            attach_navigation(value, supplement)
    if media is not None:
        media.attach(value, jobs)
    value.pop("lean_zip", None)
    payload = json.dumps({"binding": binding, "data": value}, ensure_ascii=False).encode()
    require(selection(run)[2] == binding, "Evidence changed during snapshot assembly.")
    cache.clear()
    cache[binding] = payload
    return payload


def integrated_checks(saved):
    if "citation_checks" not in saved:
        return {}
    record = saved["citation_checks"]
    checked = record["result"]["data"]
    if not checked.get("ok") or not checked.get("kernel_replay"):
        return {}
    manifest = record["manifest"]["files"]
    processes = {}
    for name in ("full-build", "isolated-build", "scan", "audit", "replay"):
        relative = f"checks/{name}/receipt.json"
        if relative not in manifest:
            continue
        path = payload_path(saved, "citation_checks", relative)
        binding = file_binding(path)
        if binding["sha256"] != manifest[relative]["sha256"]:
            continue
        process = load_json(path)
        processes[name] = {"state": "passed" if process["exit_code"] == 0 and not process["timeout"] and not process["interrupted"] else "failed",
                           "receipt": relative, "sha256": binding["sha256"],
                           "exit_code": process["exit_code"], "elapsed_seconds": process.get("elapsed_seconds")}
    summary = checked.get("audit_summary", {})
    if "checks/scan/stdout.jsonl" in manifest:
        path = payload_path(saved, "citation_checks", "checks/scan/stdout.jsonl")
        if file_sha256(path) == manifest["checks/scan/stdout.jsonl"]["sha256"]:
            report = load_json(path)
            if "scan" in processes:
                processes["scan"].update(complete=report.get("complete"), findings=len(report.get("findings", [])))
    result = {"attempt": record["attempt"], "processes": processes, "audit_summary": summary}
    archive = checked.get("portable_archive") or {}
    relative = archive.get("receipt")
    if relative in manifest:
        path = payload_path(saved, "citation_checks", relative)
        if file_sha256(path) == manifest[relative]["sha256"] == archive.get("receipt_sha256"):
            proof = load_json(path)
            result["archive"] = {key: proof[key] for key in ("ok", "archive_sha256", "clean_extraction",
                                 "extracted_sha256", "declarations", "checks") if key in proof}
            result["archive"].update(receipt=relative, sha256=manifest[relative]["sha256"])
    return result


def reader_data(run, *, include_media=True):
    saved, merged, binding = selected(run)
    inventory = data(saved, "inventory") if "inventory" in saved else {}
    value = {"reader_binding": binding, "lean_files": {}, "module_imports": {}, "source_files": {}, "pdfs": {}, "pdf_pages": {},
             "mappings": [], "proof_steps": [], "repairs": [], "citations": [], "literature": {}, "dependency_comparison": {},
             "step_dependency_comparison": {}, "certificates": [], "change_impact": {}, "registry": inventory,
             "evidence_bindings": {key: {"attempt": record["attempt"], "sha256": record["manifest"]["sha256"]} for key, record in saved.items()}}
    if "inventory_checks" in saved:
        value["pdf_anchors"] = data(saved, "inventory_checks").get("pdf_anchors", {})
    if "intake" in saved:
        intake = data(saved, "intake")
        view = payload_path(saved, "intake", intake["view"])
        value["source_files"] = {name: inside(view, name).read_text(errors="replace") for name in tree_manifest(view)
                                 if name.endswith((".tex", ".txt", ".bib", ".sty", ".cls"))}
        for pdf in intake["pdfs"] + intake.get("reader_pdfs", []):
            if not include_media:
                continue
            value["pdfs"][pdf["source"]] = base64.b64encode(inside(run / "inputs/manuscript", pdf["source"]).read_bytes()).decode()
            value["pdf_pages"][pdf["source"]] = [base64.b64encode(payload_path(saved, "intake", image).read_bytes()).decode() for image in pdf["images"]]
    if "tex_preview" in saved:
        preview=data(saved,"tex_preview")
        value["tex_preview"]={k:preview.get(k) for k in ("compiled","labels","records","ambiguous","engine","pdf_sha256","reason","line_pages")}
        if include_media and (preview.get("pdf") or preview.get("supplied_pdf")):
            file=preview.get("pdf") or preview["supplied_pdf"]
            pdf=payload_path(saved,"tex_preview",file) if preview.get("pdf") else inside(run/"inputs/manuscript",file)
            require(file_sha256(pdf)==preview["pdf_sha256"],"Reading PDF changed.")
            value["pdfs"][file]=base64.b64encode(pdf.read_bytes()).decode()
            value["pdf_pages"][file]=[base64.b64encode(payload_path(saved,"tex_preview",n).read_bytes()).decode() for n in preview["pages"]]
    from .pipeline.review_source import choose, source_info
    key, checked, kind = choose(saved,merged)
    if not key and "candidate_snapshot" in saved:
        from .pipeline.navigation import read_candidate, prior_graph
        navigation = inventory or prior_graph(run, saved, value)
        read_candidate(saved, navigation, value)
        if navigation and not inventory:
            require(selection(run)[2] == binding, "Graph changed while locating candidate declarations.")
    if key:
        candidate = data(saved, key)
        project = payload_path(saved, key, candidate["project"])
        from .pipeline.checkpoints import compare_candidates
        value["project_changes"]=compare_candidates(saved, project)
        manifest = tree_manifest(project)
        info = source_info(saved,key,checked,kind,manifest,binding)
        if info:
            value["review_source"]=info
        value["lean_files"] = {name: inside(project, name).read_text() for name in manifest if name.endswith(".lean")}
        value.update(mappings=candidate["mappings"], proof_steps=candidate["proof_steps"], repairs=candidate["repairs"], citations=candidate.get("uses", []))
        value.update(mappings=checked.get("mappings", value["mappings"]), proof_steps=checked.get("proof_steps", value["proof_steps"]),
                     dependency_comparison=checked.get("source_dependency_comparison", {}), step_dependency_comparison=checked.get("step_dependency_comparison", {}),
                     certificates=checked.get("checked_certificates", []), lean_packet=checked.get("lean_packet", {}),
                     machine_checks={key: checked.get(key) for key in ("ok", "kernel_replay", "signature", "open_contexts", "conditional_targets")})
        value["machine_checks"].update(integrated_checks(saved))
    for name, source in value["lean_files"].items():
        from .components.lean import source_display_tool
        value["module_imports"][name] = re.findall(r"(?m)^\s*(?:public\s+)?import\s+([\w.']+)", source_display_tool().lean_mask(source))
    from .pipeline.citation_materials import citation_materials
    value["citation_materials"] = citation_materials(saved,value["citations"])
    for name in ("literature", "change_impact", "source_change_plan", "revision_review", "edition_review"):
        if name in saved:
            value[name] = data(saved, name)
    if "literature" in saved:
        # Only text files from the committed literature artifact are exposed.
        evidence = saved["literature"]["manifest"]["files"]
        result = value["literature"]
        documents = [problem["source"] for problem in result.get("problem_reviews", [])]
        documents.extend(prior[key] for claim in result["claims"] for prior in claim.get("priors", [])
                         for key in ("statement_source", "proof_source", "date_source") if prior.get(key))
        documents.extend(row[key] for row in result["comparisons"]
                         for key in ("prior_source", "proof_source", "publication_source"))
        paths = {document["file"] for document in documents}
        paths.update(name for name in evidence if name.startswith("literature-sources/"))
        value["literature_sources"] = {
            name: payload_path(saved, "literature", name).read_text(encoding="utf-8", errors="replace")
            for name in sorted(paths & evidence.keys()) if name.endswith((".md", ".txt", ".tex"))
        }
    if "historical_checks" in saved:
        value["historical_receipts"] = data(saved, "historical_checks")
    value["interface_revisions"] = data(saved, "report_draft")["interface_revisions"] if "report_draft" in saved else []
    return value


def semantic_status(checks, aspects, required=()):
    chosen = [row for row in checks if row["aspect"] in aspects]
    if not chosen:
        return "pending"
    if any(row["decision"] not in {"consistent", "valid", "minor_completion"}
           and (row["decision"] != "not_applicable" or row["aspect"] in required) for row in chosen):
        return "review_required"
    return "passed" if set(required) <= {row["aspect"] for row in chosen} else "pending"


def _written_progress(node, jobs):
    """Preliminary manuscript coverage, independent of accepted proof-route checks."""
    early = [job for job in jobs if job["spec"]["options"].get("capability") == "review.written-proofs"]
    if not early or node.get("scope_role") != "target":
        return None
    expected = written_proof_requirements([{"proof_steps": [], **node}])
    if not expected:
        return None
    # The complete review owns every missing assessment. Never match a node
    # by prefix alone, since both source IDs and step IDs can contain slashes.
    complete = [job for job in early if job["state"] == "done"]
    seen = [c for job in complete for c in (job.get("result") or {}).get("summary",{}).get("checks",[])
            if (c.get("item"),c.get("aspect")) in expected]
    exact = len(seen) == len(expected) and {(c["item"],c["aspect"]) for c in seen} == expected
    state = ("reported" if exact else "running" if any(j["state"]=="running" for j in early)
             else "deferred" if complete else "pending")
    return {"expected": len(expected), "reported": len(seen) if exact else 0, "state": state,
            "attention": sum(c.get("decision") not in {"valid","consistent"} for c in seen) if exact else 0}


_ACTIVE_AXIS = {"statement":"statement_code", "statement_check":"statement_code",
                "statement_review":"statement_semantics", "backtranslation":"statement_semantics",
                "proof":"proof_code", "proof_check":"proof_compiled", "proof_review":"proof_semantics",
                "written_review":"written", "proof_merge":"merge", "statement_merge":"merge"}


def progress_with_repairs(nodes, jobs, store, corrections, assessment, *, inventory=None):
    """Keep the last completed observations visible, separate from current gates."""
    from .core.pending_repairs import dependency_flags
    reopened, background = {}, {}
    flags = dependency_flags(nodes, jobs, corrections, assessment, reopened=reopened, background=background,
                             premises=(inventory or {}).get("premises", ()))
    progress = node_progress(nodes, jobs, inventory=inventory)
    for key, refs in background.items():
        progress[key]["background_warnings"] = refs
    for key, flag in flags.items():
        progress[key]["upstream"] = flag
    waiting = [n for n in nodes if flags.get(n["id"], {}).get("status") == "waiting"]
    if not waiting or not reopened:
        return progress
    targets = {n["id"] for n in waiting}
    prior = []
    for job in jobs:
        opts = job["spec"]["options"]
        if job["id"] in reopened and targets.intersection(opts.get("target_nodes", [opts.get("node")])):
            prior.append(job)
    if not prior:
        return progress
    saved = store.prior_progress([reopened[j["id"]]["attempt"] for j in prior])
    previous = []
    for job in prior:
        old = reopened[job["id"]]
        key = (job["id"], old.get("generation"), old["attempt"])
        if key in saved:
            previous.append({**job, "state": "done", "result": {"summary": {"checks": saved[key]}}})
    for key, row in node_progress(waiting, previous, inventory=inventory).items():
        display = {k: v for k, v in row.items() if (k.endswith(("_code", "_compiled", "_checked", "_semantics"))
                   and (v is True or v == "passed") and progress[key][k] in (False, "pending"))}
        if display:
            flags[key]["prior"] = display
    return progress


def node_progress(nodes, jobs, *, inventory=None):
    from .core.review_owners import checklist_owners, check_owners
    index = checklist_owners(inventory or {"nodes":nodes})
    keys = {n["id"] for n in nodes}
    by_owner = {}
    judgments = {}
    for row in jobs:
        opts = row["spec"]["options"]
        targets = set(opts.get("target_nodes", [opts.get("node")]))
        for target in targets:
            by_owner.setdefault(target, []).append(row)
        role = row["spec"]["role"]
        if role in {"statement_review","proof_review"} and row["state"] in {"done","needs_revision"}:
            for check in (row.get("result") or {}).get("summary", {}).get("checks", []):
                owners = check_owners(check, keys, index)
                if len(owners) == 1 and owners <= targets:
                    judgments.setdefault((next(iter(owners)), role), []).append(check)
    result = {}
    for node in nodes:
        own = by_owner.get(node["id"], [])
        phases = [(r, r["id"].split("/", 2)[-1].partition(":")[0]) for r in own]
        axes = sorted({_ACTIVE_AXIS[k] for row,k in phases if row["state"] == "running" and k in _ACTIVE_AXIS})
        def done(phase):
            return any(row["state"] == "done" and key == phase for row,key in phases)
        statement = judgments.get((node["id"], "statement_review"), [])
        proof = judgments.get((node["id"], "proof_review"), [])
        split = any(row["spec"]["options"].get("statement_review_part") for row in own)
        result[node["id"]] = {"statement_code": done("statement"), "statement_checked": done("statement_check"),
                             "statement_semantics": semantic_status(statement, {"direct", "round_trip", "model", "quantifiers", "construction", "scope", "clauses", "nonvacuity", "statement_dependency_difference"},
                                                                    {"direct", "round_trip"} if split else ()),
                             "proof_code": None if node["kind"] == "definition" else done("proof"),
                             "proof_compiled": None if node["kind"] == "definition" else done("proof_check"),
                             "proof_semantics": "not_applicable" if node["kind"] == "definition" else "outside_scope" if node["scope_role"] == "prerequisite" else semantic_status(proof, {"original_proof", "proof_route", "original_step", "dependency_difference", "step_dependency_difference"}),
                             "merged": done("statement_merge") and (node["kind"] == "definition" or done("proof_merge")),
                             "active": any(row["state"] == "running" for row in own),
                             "active_axes": axes, "written_preview": _written_progress(node, own),
                             "inherited": [row["spec"]["role"] for row in own if row["state"] == "done" and
                                           (((row.get("result") or {}).get("origin") or {}).get("kind") == "inherited" or
                                            any(item["node"] == node["id"] for item in (row.get("result") or {}).get("reused_items", [])))]}
    return result
