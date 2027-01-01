"""Frozen baseline import and source/implementation comparison components."""
from pathlib import Path
from copy import deepcopy

from ..core.contracts import ComponentInfo, Result, digest, load_json, require, write_json
from ..core.files import freeze_tree, inside, tree_manifest, verify_tree, read_json_at
from ..core.policy import data, payload_path
from ..core.revision import effective_scope, impact
from ..core.store import Store
from ..core.environment import compact_environments


def ancestor_materials(root):
    """Walk earlier native imports as code material, never as current verdicts."""
    seen = set()
    current = root / "inputs/baseline"
    while (current / "baseline.json").is_file() and str(current.resolve()) not in seen:
        seen.add(str(current.resolve()))
        prior = load_json(current / "baseline.json")
        yield current, prior
        origin = prior.get("origin")
        if prior.get("kind") != "native" or not origin:
            break
        current = Path(origin) / "inputs/baseline"


def import_baseline(spec, destination):
    """Read old evidence without using current code to relabel old acceptance."""
    root = Path(spec["path"]).resolve(strict=True)
    kind = spec["kind"]
    if kind == "auto":
        kind = "native" if (root / "state.sqlite3").is_file() else "legacy"
    destination.mkdir(parents=True, exist_ok=False)
    if kind == "native":
        binding, request = load_json(root / "bindings.json"), load_json(root / "request.json")
        require(binding["request_sha256"] == digest(request), "Baseline request differs from its frozen binding.")
        verify_tree(root / "inputs/manuscript", binding["source"])
        current = Store(root).completed()
        completed = Store(root).checkpoint(spec["subject"]) if spec["subject"] else current
        # An exact mathematical checkpoint need not depend on the PDF/literature
        # siblings. Retain only completed source-only siblings whose actual
        # prerequisite attempts are already in that checkpoint.
        extra_source_records = []
        if spec["subject"]:
            for key in ("edition_review", "literature"):
                if key in completed or key not in current:
                    continue
                saved = current[key]
                original = load_json(Path(saved["artifact"]) / "controller-context.json")
                if all(name in completed and completed[name]["attempt"] == item["attempt"]
                       for name, item in original["inputs"].items()):
                    completed[key] = saved
                    extra_source_records.append(key)
        require("inventory" in completed, "A baseline needs a frozen inventory.")
        merged = [(key, row) for key, row in completed.items() if row["result"]["data"].get("merge", {}).get("ok")
                  and row["result"]["data"].get("audit", {}).get("ok")]
        require("interface_checks" in completed or merged, "A baseline needs checked actual interfaces or a checked node-merge checkpoint.")
        for value in completed.values():
            verify_tree(Path(value["artifact"]), value["manifest"])
            require(load_json(Path(value["artifact"]) / "component-result.json") == value["result"], "Baseline ledger result differs from its frozen actual artifact.")
        freeze_tree(root / "inputs/manuscript", destination / "manuscript")
        project_job = next((key for key in ("citations", "proofs", "statements") if key in completed), None)
        if project_job is None:
            project_job = max(merged, key=lambda item: (item[1]["result"]["data"]["merge"]["phase"] == "proof",
                                                      item[1]["result"]["data"]["merge"]["index"]))[0]
        project = payload_path(completed, project_job, data(completed, project_job)["project"])
        freeze_tree(project, destination / "project")
        records = {}
        for key, saved in completed.items():
            # Preserve complete actual responses and the original artifact/input
            # bindings, not invented fresh sessions or a copied "accepted" flag.
            original_spec = load_json(Path(saved["artifact"]) / "controller-context.json")["task"]
            require(original_spec["id"] == key, "A completed baseline record has another frozen task identity.")
            records[key] = {"spec": original_spec, "result": deepcopy(saved["result"]),
                            "manifest": saved["manifest"], "attempt": saved["attempt"],
                            "raw_result_sha256": saved["manifest"]["files"]["component-result.json"]["sha256"],
                            "result_projection": "shared-node-environments/1"}
            compact_environments(records[key]["result"]["data"])
        reusable = []
        for key, record in records.items():
            if record["spec"]["role"] not in {"statements", "proofs"} or not record["spec"]["options"].get("node"):
                continue
            candidate = record["result"]["data"]
            relative = "reuse/" + record["attempt"] + "/project"
            source = payload_path(completed, key, candidate["project"])
            manifest = freeze_tree(source, destination / relative)
            base_relative = None
            if record["spec"]["role"] in {"statements", "proofs"}:
                original = load_json(Path(completed[key]["artifact"]) / "controller-context.json")
                base_key = record["spec"]["options"].get("base_job")
                if base_key in completed and original["inputs"][base_key]["attempt"] == completed[base_key]["attempt"]:
                    base_relative = "reuse/" + record["attempt"] + "/base"
                    freeze_tree(payload_path(completed, base_key, data(completed, base_key)["project"]), destination / base_relative)
                elif original.get("branch_base"):
                    original_base = inside(root, original["branch_base"]["path"])
                    verify_tree(original_base, original["branch_base"]["manifest"])
                    base_relative = "reuse/" + record["attempt"] + "/base"
                    freeze_tree(original_base, destination / base_relative)
            checked = [name for name, row in records.items() if row["spec"]["options"].get("project_job") == key and row["result"]["data"].get("ok")]
            reusable.append({"job": key, "attempt": record["attempt"], "role": record["spec"]["role"],
                             "nodes": [row["node"] for row in candidate["mappings"]], "project": relative,
                             "source_manifest": manifest, "mappings": candidate["mappings"],
                             "base_project": base_relative,
                             "local_goals": candidate["local_goals"], "local_contexts": candidate["local_contexts"],
                             "local_checks": candidate["local_checks"], "proof_steps": candidate["proof_steps"],
                             "repairs": candidate["repairs"], "modules": candidate["modules"],
                             "checked_records": checked, "acceptance_inherited": False})
        seen_materials = {(row["attempt"], row["source_manifest"]["sha256"]) for row in reusable}
        for material_root, earlier in ancestor_materials(root):
            origin_binding = digest(earlier)
            for item in earlier.get("reuse_candidates", []):
                identity = (item["attempt"], item["source_manifest"]["sha256"])
                if identity in seen_materials:
                    continue
                source = inside(material_root, item["project"])
                verify_tree(source, item["source_manifest"])
                relative = "reuse/history-" + item["attempt"] + "-" + item["source_manifest"]["sha256"][:12]
                freeze_tree(source, destination / relative / "project")
                base_relative = None
                if item.get("base_project"):
                    base_relative = relative + "/base"
                    freeze_tree(inside(material_root, item["base_project"]), destination / base_relative)
                reusable.append({**deepcopy(item), "project": relative + "/project", "base_project": base_relative,
                                 "source_material_only": True, "acceptance_inherited": False,
                                 "material_origin": {"baseline_sha256": origin_binding, "source_edition": earlier.get("binding", {}).get("source", {}).get("sha256")}})
                seen_materials.add(identity)
        value = {"schema": "mpv-baseline/3", "kind": kind, "origin": str(root), "request": request,
                 "binding": binding, "inventory": data(completed, "inventory"), "records": records,
                 "project": "project", "source": "manuscript", "policy": binding["controller"]["policy"],
                 "acceptance_inherited": False, "selected_checkpoint": spec["subject"],
                 "project_record": project_job, "partial": "interface_checks" not in completed}
        value["extra_source_records"] = extra_source_records
        value["reuse_candidates"] = reusable
        # Keep the integrated receipt and distinct checked phase snapshots.
        # Only development checks can rebind these; final replay executes anew.
        compiler_key = next((key for key in ("citation_checks", "proof_checks", "interface_checks") if key in completed), None)
        compiler_key = compiler_key or project_job
        phase_keys = [key for key, row in records.items() if row["spec"]["options"].get("paper_batch")
                      and row["spec"]["component"] == "lean.audit"]
        witnessed, phase_evidence = set(), []
        for key in dict.fromkeys([compiler_key, "proof_checks", "interface_checks", *phase_keys]):
            if key not in completed:
                continue
            checked = data(completed, key)
            audit = checked.get("audit", checked)
            source_sha = digest(audit.get("source_manifest"))
            if not audit.get("ok") or not audit.get("catalogue_file") or source_sha in witnessed:
                continue
            witnessed.add(source_sha)
            relative = "compiler-evidence/" + completed[key]["attempt"]
            manifest = freeze_tree(Path(completed[key]["artifact"]), destination / relative)
            evidence = {"artifact": relative, "manifest": manifest, "record": key, "nested_audit": "audit" in checked}
            if key == compiler_key:
                value["compiler_evidence"] = evidence
            else:
                phase_evidence.append(evidence)
        if phase_evidence:
            value["phase_compiler_evidence"] = phase_evidence
        if spec.get("inventory_subject"):
            registry_root = Path(spec.get("inventory_path") or root).resolve(strict=True)
            registry_binding = load_json(registry_root / "bindings.json")
            registry_request = load_json(registry_root / "request.json")
            require(registry_binding["request_sha256"] == digest(registry_request), "Registry request differs from its frozen binding.")
            verify_tree(registry_root / "inputs/manuscript", registry_binding["source"])
            require(registry_binding["source"]["files"] == binding["source"]["files"], "A separate registry checkpoint belongs to a different manuscript edition.")
            require(effective_scope(registry_request) == effective_scope(request) and
                    all(registry_request.get(key) == request.get(key) for key in
                        ("targets", "required_nodes", "proof_route", "proof_route_nodes", "entrypoint", "pdf", "check_novelty")),
                    "The separate registry checkpoint has a different authorized scope.")
            revised = Store(registry_root).checkpoint(spec["inventory_subject"])
            require("inventory" in revised, "Select a committed native inventory candidate.")
            saved = revised["inventory"]
            require(saved["spec"]["role"] == "inventory", "The selected registry candidate has another role.")
            verify_tree(Path(saved["artifact"]), saved["manifest"])
            require(load_json(Path(saved["artifact"]) / "component-result.json") == saved["result"], "Registry candidate differs from its frozen artifact.")
            relative = "preferred-inventory"
            freeze_tree(Path(saved["artifact"]), destination / relative)
            value["inventory_candidate"] = {"artifact": relative, "manifest": saved["manifest"], "attempt": saved["attempt"],
                                             "result": saved["result"], "spec": saved["spec"]}
            value["registry_controller"] = registry_binding["controller"]
            value["registry_records"] = {}
            for name in ("independent_inventory", "graph_review"):
                if name in revised:
                    row = revised[name]
                    verify_tree(Path(row["artifact"]), row["manifest"])
                    require(load_json(Path(row["artifact"]) / "component-result.json") == row["result"], "Registry review differs from its frozen artifact.")
                    relative = "registry-records/" + name
                    freeze_tree(Path(row["artifact"]), destination / relative)
                    value["registry_records"][name] = {**row, "artifact": relative}
            original_context = load_json(Path(saved["artifact"]) / "controller-context.json")
            evidence = []
            for item in original_context.get("context", {}).get("rework", []):
                review = item.get("review")
                if not review:
                    continue
                location = Path(review["artifact"])
                require(location.resolve().is_relative_to(registry_root), "Registry evidence escaped its native archive.")
                relative = "registry-evidence/" + location.name
                if not (destination / relative).exists():
                    manifest = freeze_tree(location, destination / relative)
                    require(manifest["sha256"] == review["manifest_sha256"], "Registry supporting evidence changed.")
                    evidence.append({"artifact": relative, "manifest": manifest, "reason": item["reason"]})
            value["registry_evidence"] = evidence
        if "literature" in completed:
            freeze_tree(Path(completed["literature"]["artifact"]), destination / "materials/literature")
            value["literature_materials"] = "materials/literature"
        if "citations" in completed or "citation_sources" in completed:
            from .literature_revision import archive_citation_documents
            value.update(archive_citation_documents(completed, destination))
    else:
        from .legacy import inspect_legacy
        checked = inspect_legacy(root, subject=spec["subject"])
        require(checked.get("ok", True) is True, "The legacy baseline failed its own frozen validation.")
        # Exact v1 exports contain their report and source archive. Native v2
        # semantic decisions are intentionally not synthesized from v1 prose.
        if (root / "run-record.json").is_file():
            manifest = load_json(root / "manifest.json"); ledger = load_json(root / "run-record.json")
            subject = manifest["subject_id"]; name, = ledger["artifacts"][subject]["files"]
            report = read_json_at(root, "subject/" + name)
            project = inside(root, spec["project"] or "lean-project")
        else:
            ledger = load_json(root / "run.json"); subject = spec["subject"]
            require(subject in ledger["artifacts"], "Select the exact legacy report artifact as baseline.subject.")
            artifact = ledger["artifacts"][subject]; name, = artifact["files"]
            report = read_json_at(root, artifact["path"] + "/" + name)
            require(spec["project"], "For an unexported legacy run supply its exact checked project path in baseline.project.")
            project = Path(spec["project"]).resolve(strict=True)
        freeze_tree(project, destination / "project")
        write_json(destination / "legacy-report.json", report)
        write_json(destination / "legacy-ledger.json", ledger)
        value = {"schema": "mpv-baseline/2", "kind": "legacy", "origin": str(root), "inventory": {"nodes": []},
                 "records": {}, "project": "project", "source": None, "legacy_validation": checked,
                 "legacy_subject": subject, "policy": "legacy-frozen", "acceptance_inherited": False}
    write_json(destination / "baseline.json", value)
    return {"files": tree_manifest(destination), "sha256": digest(tree_manifest(destination))}


def baseline(run):
    path = run / "inputs/baseline/baseline.json"
    return load_json(path) if path.is_file() else None


def reuse_sources(run, *, containing=None):
    """Current-run checked epochs precede the user's original version baseline."""
    index = run / ".runtime/reuse-checkpoints.json"
    snapshots = load_json(index) if index.is_file() else []
    for item in reversed(snapshots):
        if containing and not any(name.startswith(containing) for name in item["manifest"]["files"]):
            continue
        root = inside(run, item["root"])
        verify_tree(root, item["manifest"])
        yield root, load_json(root / "baseline.json")
    prior = baseline(run)
    if prior:
        yield run / "inputs/baseline", prior


def capture_rework_checkpoint(run, store, *, include_completed=False):
    """Freeze reusable math before program-routed rework invalidates its jobs.

    Verdicts are not restored wholesale. The ordinary inheritance gates compare
    each source dimension and current compiler bindings with this exact epoch.
    """
    rows = store.jobs(with_results=False)
    available = {row["id"]: row for row in rows if row["state"] == "done"}
    if include_completed and "interface_checks" not in available:
        return None  # No complete frozen stem boundary yet.
    selected = next((available[name] for name in ("proof_checks", "interface_checks") if name in available), None)
    if selected is None:
        merges = [row for row in available.values() if row["spec"]["options"].get("phase") in {"statement", "proof"}
                  and row["spec"]["options"].get("candidate_job")]
        if not merges:
            return None
        selected = max(merges, key=lambda row: (row["spec"]["options"].get("phase") == "proof", row["spec"]["options"].get("merge_index", -1)))
    subject = ("completed-" + digest({key: row["attempt"] for key, row in available.items()})) if include_completed else selected["attempt"]
    relative = ".runtime/reuse-checkpoints/" + subject
    directory = run / relative
    index = run / ".runtime/reuse-checkpoints.json"
    previous = load_json(index) if index.is_file() else []
    if any(row["subject"] == subject for row in previous):
        return previous[-1]
    manifest = import_baseline({"path": str(run), "kind": "native", "subject": None if include_completed else subject, "project": None}, directory)
    value = {"root": relative, "manifest": manifest, "subject": subject,
             "kind": "completed-frontier" if include_completed else "exact-checkpoint"}
    write_json(index, previous + [value])
    store.event("rework_checkpoint", {"subject": subject, "root": relative, "manifest_sha256": manifest["sha256"], "kind": value["kind"]})
    return value


def bindings_by_node(records, key="citation_checks"):
    record = records.get(key) or records.get("proof_checks") or records.get("interface_checks")
    if record:
        return record["result"]["data"].get("node_bindings", {})
    merged = [row["result"]["data"] for row in records.values() if row["result"]["data"].get("merge", {}).get("ok")]
    return max(merged, key=lambda row: (row["merge"]["phase"] == "proof", row["merge"]["index"]))["audit"].get("node_bindings", {}) if merged else {}


class SourceChangePlan:
    info = ComponentInfo("revision.source", "2", ("revision.source",))

    def execute(self, task, context):
        prior = baseline(context.run)
        inventory = data(context.inputs, "inventory")
        previous = prior["inventory"] if prior else {"nodes": []}
        unknown = bool(prior and (prior["policy"] != "mpv-paper/2" or not previous["nodes"]))
        if prior and prior["source"]:
            from ..core.source import source_context_changed
            current_view = context.run / "inputs/manuscript"
            old_root = context.run / "inputs/baseline" / prior["source"]
            unknown |= source_context_changed(old_root, previous, current_view, inventory, prior["request"].get("pdf"), context.config["pdf"])
            if context.config["entrypoint"].endswith(".pdf"):
                unknown |= data(context.inputs, "intake")["files"] != prior["binding"]["source"]["files"]
        past_nodes = [row for saved in Store(context.run).attempts() if saved["job"] == "node_plan" and saved["state"] == "done"
                      for row in (saved.get("result") or {}).get("data", {}).get("nodes", [])]
        old_numbers = {row.get("supplement_number"): row["id"] for row in previous["nodes"] + past_nodes if row.get("supplement_number")}
        for node in inventory["nodes"]:
            number = node.get("supplement_number")
            require(number not in old_numbers or old_numbers[number] == node["id"], "A historical supplemental number cannot be reused for another definition.")
            original = next((row for row in previous["nodes"] if row["id"] == node["id"]), None)
            require(not original or original.get("supplement_number") == number, "Keep a prose definition's stable supplemental number across revisions.")
        value = impact(previous, inventory, source_unknown=unknown)
        value["baseline"] = bool(prior)
        value["baseline_binding"] = digest(prior) if prior else None
        value["baseline_policy"] = prior["policy"] if prior else None
        value["code_reuse_available"] = bool(prior and prior["project"])
        write_json(context.work / "source-change-impact.json", value)
        return Result(value)


class ImplementationChangePlan:
    info = ComponentInfo("revision.implementation", "3", ("revision.implementation",))

    def execute(self, task, context):
        prior = baseline(context.run)
        inventory, current = data(context.inputs, "inventory"), data(context.inputs, "citation_checks")
        records = prior["records"] if prior else {}
        original = next((records[key] for key in ("citation_checks", "proof_checks", "interface_checks") if key in records), None)
        environment = original and original["result"]["data"]["signature"]["environment"]
        changed = bool(environment and current["signature"]["environment"] != environment)
        value = impact(prior["inventory"] if prior else {"nodes": []}, inventory,
                       environment_changed=changed, source_unknown=data(context.inputs, "source_change_plan")["source_unknown"],
                       lean_before=bindings_by_node(prior["records"]) if prior else None,
                       lean_after=current.get("node_bindings", {}))
        value["baseline"] = bool(prior)
        value["baseline_binding"] = digest(prior) if prior else None
        # Later source documents and contribution judgments can invalidate an
        # earlier reuse decision even if the manuscript inventory did not move.
        for field, dimension in (("citations", "citation"), ("literature", "contribution")):
            old = prior["records"].get(field) if prior else None
            from ..core.handoff import document_bindings
            if old and (old["result"]["data"] != data(context.inputs, field) or document_bindings(old) != document_bindings(context.inputs[field])):
                rows = inventory["citation_uses"] if field == "citations" else inventory["contributions"]
                existing = {(row["node"], row["dimension"]) for row in value["literature"]}
                for row in rows:
                    if (row["id"], dimension) not in existing:
                        value["literature"].append({"node": row["id"], "dimension": dimension, "reason": "current_document_or_judgment_changed", "after": row})
        value["sha256"] = digest(value)
        write_json(context.work / "change-impact.json", value)
        return Result(value)
