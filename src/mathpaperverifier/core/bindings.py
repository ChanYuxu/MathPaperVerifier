"""Acceptance invariants stay outside replaceable merge/check implementations."""
from pathlib import Path

from .contracts import RevisionRequired, require, digest, load_json
from .files import inside, tree_manifest, verify_tree, file_sha256
from .store import Store
from .environment import checked_environment, integrated_review_matches


POLICY_FILES = tuple("src/mathpaperverifier/core/" + name + ".py" for name in
                     ("policy", "schemas", "manuscript", "dispositions", "repair_positions",
                      "obligations", "fidelity", "disputes", "registry_disputes", "repair_progress", "proof_impact",
                      "review_owners", "review_findings", "source_access")) + ("docs/VERIFIER-SPEC.md",)


def checked_policy_files(root):
    return {name: file_sha256(inside(root, name)) for name in POLICY_FILES}


def differences(first, second):
    keys = first.keys() | second.keys()
    return {key: {"first": first.get(key), "second": second.get(key)}
            for key in sorted(keys) if first.get(key) != second.get(key)}


def compare_runs(first, second):
    def read(run):
        request, binding = load_json(run / "request.json"), load_json(run / "bindings.json")
        require(binding["request_sha256"] == digest(request), "The compared run's request no longer matches its lock.")
        require(binding["controller"]["sha256"] == digest(binding["controller"]["files"]),
                "The compared controller's version record changed.")
        require(binding["components"]["sha256"] == digest(binding["components"]["components"]),
                "The compared component manifest changed.")
        verify_tree(run / "inputs/manuscript", binding["source"])
        return request, binding

    request_a, left = read(first)
    request_b, right = read(second)
    names = ("scope", "revision_scope", "targets", "required_nodes", "proof_route", "proof_route_nodes", "check_novelty", "source_mode", "novelty_mode")
    source_a, source_b = (bound["source"]["files"] for bound in (left, right))
    files_a, files_b = (bound["controller"]["files"] for bound in (left, right))
    policy = differences({key: files_a.get(key) for key in POLICY_FILES}, {key: files_b.get(key) for key in POLICY_FILES})
    return {"schema": "mpv-binding-comparison/1", "first": {"run": str(first), "controller": left["controller"]["sha256"]},
            "second": {"run": str(second), "controller": right["controller"]["sha256"]},
            "scope_changes": differences({key: request_a.get(key) for key in names}, {key: request_b.get(key) for key in names}),
            "source_changes": differences(source_a, source_b),
            "controller_changes": sorted(differences(files_a, files_b)), "policy_files_changed": policy,
            "component_changes": differences(left["components"]["components"], right["components"]["components"]),
            "policy_reuse_gate": left["controller"]["policy"] == right["controller"]["policy"] and not policy}


def validate_source_contract(task, result, context):
    """A replaceable reader cannot weaken the frozen edition or novelty checks."""
    if task.id != "intake":
        return
    for field in ("source_mode", "novelty_mode"):
        if field in context.config:
            require(result.data.get(field) == context.config[field], "Source adapter changed " + field)
    if context.config.get("source_mode") == "edition":
        source = context.config.get("pdf") or context.config["entrypoint"]
        attached = result.data.get("pdfs", [])
        require(len(attached) == 1 and attached[0].get("source") == source and attached[0].get("pages", 0) > 0
                and len(attached[0].get("images", [])) == attached[0]["pages"],
                "The selected edition needs a rendering of every page.")
    elif context.config.get("source_mode") == "tex":
        require(result.data.get("pdfs") == [], "Reading copies cannot silently become source editions.")


def validate_integrated_interfaces(task, result, context):
    if "inventory" in context.inputs and task.id in {"interface_checks", "proof_checks", "citation_checks"}:
        from .fidelity import unresolved_coverage
        stage = {"interface_checks": 3, "proof_checks": 4, "citation_checks": 5}[task.id]
        failures = list(unresolved_coverage(context.inputs["inventory"]["result"]["data"], result.data, stage))
        require(not failures, "Incomplete integrated dependency evidence: " + repr(failures[:10]))
    if task.id in {"proof_checks", "citation_checks"}:
        # Proof authors may add proofs to approved statements. A citation author
        # may add application certificates, but cannot replace the reviewed proof.
        prior_key = "interface_checks" if task.id == "proof_checks" else "proof_checks"
        role = "backtranslation" if task.id == "proof_checks" else "proof_review"
        prior = context.inputs[prior_key]["result"]["data"]
        from .review_reuse import bound_proof_steps
        changes = []
        for nid in prior["node_bindings"]:
            if nid not in result.data["node_bindings"] or not integrated_review_matches(prior, result.data, nid, role):
                changes.append({"node": nid, "changed": f"reviewed mathematical inputs from {prior_key}"})
            if role == "proof_review" and bound_proof_steps(prior, nid) != bound_proof_steps(result.data, nid):
                changes.append({"node": nid, "changed": "original-to-Lean proof-step evidence"})
        if changes:
            owner = "citation" if task.id == "citation_checks" else "proof"
            raise RevisionRequired(owner, "Restore the reviewed evidence or request mathematical rework: " +
                                   ", ".join(row["node"] for row in changes), details={"findings": changes})
    if task.id not in {"interface_checks", "proof_checks"}:
        return
    phase = "statement_check" if task.id == "interface_checks" else "proof_check"
    selected = [row for row in Store(context.run).jobs(with_results=False)
                if row["state"] == "done" and row["id"].startswith("node/") and ("/" + phase + ":") in row["id"]]
    expected = Store(context.run).completed(only={row["id"] for row in selected})
    for row in selected:
        options = row["spec"]["options"]
        for nid in options.get("target_nodes", [options["node"]]):
            original = expected[row["id"]]["result"]["data"]["node_bindings"][nid]
            actual = result.data["node_bindings"].get(nid)
            require(actual, "The integrated check omitted an individually reviewed node.")
            fields = ("statement", "statement_code", "local_goals") + (("proof", "proof_code") if phase == "proof_check" else ())
            require(all(original[field] == actual[field] for field in fields), f"{nid}: integration no longer matches the frozen node review.")
            role = "statement_review" if phase == "statement_check" else "proof_review"
            require(integrated_review_matches(expected[row["id"]]["result"]["data"], result.data, nid, role),
                    f"{nid}: merged mathematical review inputs changed since independent review.")
            earlier_imports = checked_environment(original, expected[row["id"]]["result"]["data"])["imports"]
            actual_imports = checked_environment(actual, result.data)["imports"]
            for module, binding in earlier_imports.items():
                require(actual_imports.get(module) == binding, f"{nid}: an existing reviewed import changed during integration.")


def validate_review_aggregation(task, result, context):
    kind = task.options.get("aggregate")
    if kind not in {"backtranslation", "statement_review", "proof_review"}:
        return
    children = [value for key, value in context.inputs.items() if key.startswith("node/") and ("/" + kind + ":") in key]
    fields = ("translations", "local_translations") if kind == "backtranslation" else ("checks", "matches", "findings", "proof_assessments", "repair_decisions")
    for field in fields:
        expected = [row for child in children for row in child["result"]["data"][field]]
        require(result.data[field] == expected, "A replaceable aggregator altered or omitted independent review evidence.")
    if kind != "backtranslation":
        verdicts = {child["result"]["data"]["verdict"] for child in children}
        require(result.data["verdict"] == ("completed_with_findings" if "completed_with_findings" in verdicts else "passed"), "Aggregation changed the mathematical review outcome.")


def historical_logs(record):
    """Identify the two isolated builds for each comparison, including older flat layouts."""
    files = record["manifest"]["files"]
    selected = {}
    used = set()
    for cid, comparison in record["result"]["data"]["comparisons"].items():
        declared = comparison.get("execution_roots")
        require(declared is None or set(declared) == {"baseline", "comparison"}, "Incomplete historical execution roots.")
        for step in ("baseline", "comparison"):
            local = f"{cid}-{step}-checks/"
            roots = (declared[step] + "/",) if declared is not None else (f"comparisons/{digest(cid)}/{local}", local)
            root = next((name for name in roots if name + "replay/receipt.json" in files), None)
            require(root and not root.startswith("/") and ".." not in Path(root).parts and root not in used,
                    "Missing or shared isolated historical replay for " + cid + "/" + step)
            used.add(root)
            for required in ("isolated-build/receipt.json", "audit/stdout.jsonl", "replay.json"):
                require(root + required in files, "Incomplete historical check evidence: " + root + required)
            selected.update({name: info["sha256"] for name, info in files.items()
                             if name.startswith(root) and name.endswith((".json", ".jsonl", ".txt", ".lean"))})
    return selected


def validate_delivery(task, result, context):
    """A replacement renderer must still satisfy the same artifact contract."""
    if task.id != "delivery":
        return
    from .policy import data, payload_path
    import base64
    import json
    import hashlib
    from html.parser import HTMLParser
    import zipfile
    root = context.work
    required = ("report.html", "reader-data.json", "lean-project.zip", "REPRODUCE.md", "correspondence.json", "source-evidence.json",
                "assessment.json", "change-impact.json", "phase-metrics.json", "review-records.json", "reproduction.json", "manifest.json", "interface-revisions.json",
                "lean-project/REPRODUCE.py", "lean-project/portable-dependencies.json", "verification.zip", "release.json",
                "report-display.json", "graphs/source.json", "graphs/backbone.json", "graphs/alignment.json")
    require(all((root / name).is_file() for name in required) and (root / "lean-project").is_dir(), "Delivery omitted a required standardized artifact.")
    require(result.data.get("report") == "report.html" and result.data.get("lean_zip") == "lean-project.zip" and result.data.get("index") == "correspondence.json", "Delivery changed the fixed reader/archive/index entrypoints.")
    from ..pipeline.bundles import verify_bundle, safe_names
    verify_bundle(root, digest(load_json(context.run / "request.json")))
    safe_names(tree_manifest(root / "lean-project"))
    require(result.data.get("verification_zip") == "verification.zip" and
            result.data.get("display") == load_json(root / "report-display.json")["status"],
            "Unbound public archive or display status.")
    require(result.data["display"] == "passed" or any(v["result"].get("synthetic") for v in Store(context.run).completed().values()),
            "An actual release requires an offline browser observation.")
    current = data(context.inputs, "acceptance")
    require(result.data.get("acceptance") == current["status"] and load_json(root / "assessment.json") == current, "Delivery altered the actual acceptance result.")
    checked_lean = data(context.inputs, "citation_checks")
    expected = checked_lean["mappings"]
    index = load_json(root / "correspondence.json")
    require(index["mappings"] == expected, "Delivery changed or omitted a checked source/Lean mapping.")
    require(index.get("dependencies") == checked_lean.get("source_dependency_comparison")
            and index.get("local_steps") == checked_lean.get("step_dependency_comparison")
            and index.get("dependency_fidelity") == current.get("dependency_fidelity"),
            "Delivery omitted or changed the manuscript/Lean dependency evidence.")
    original = payload_path(context.inputs, "citations", data(context.inputs, "citations")["project"])
    delivered = tree_manifest(root / "lean-project")
    for name, entry in tree_manifest(original).items():
        target = "workspace/original-delivery-files/" + name if name in {"REPRODUCE.md", "REPRODUCE.py", "portable-dependencies.json"} else name
        require(delivered.get(target) == entry, "Delivery changed checked project source: " + name)
    with zipfile.ZipFile(root / "lean-project.zip") as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)) and set(names) == set(delivered), "ZIP source coverage differs from the delivered directory.")
        for name in names:
            require(archive.read(name) == inside(root / "lean-project", name).read_bytes(), "Delivered ZIP bytes changed: " + name)
    manifest = load_json(root / "manifest.json")
    actual = tree_manifest(root); actual.pop("manifest.json")
    require(manifest["files"] == actual and manifest["input_binding"] == digest(load_json(context.run / "bindings.json")), "Delivery manifest or input version is inconsistent.")
    reproduction = load_json(root / "reproduction.json")
    require(reproduction.get("ok") is True and reproduction.get("clean_extraction") is True and reproduction.get("kernel_replay"), "No successful extracted-source rebuild/replay receipt.")
    from ..components.portable import checked_archive
    archive_sha = file_sha256(root / "lean-project.zip")
    require(reproduction.get("archive_sha256") == archive_sha and reproduction.get("extracted_sha256") == digest(delivered),
            "Reproduction receipt does not describe the delivered ZIP bytes.")
    checked = checked_archive(context, original)
    if checked:
        require(reproduction == checked[1], "Delivery did not publish the actual archive verification receipt.")
        producer = "archive_reproduction" if "archive_reproduction" in context.inputs else "citation_checks"
        for name, expected_sha in reproduction["checks"].items():
            require(file_sha256(inside(root, "checks/" + producer + "/checks/" + name)) == expected_sha,
                    "Delivery changed or omitted archive verification evidence: " + name)
    for name, expected_sha in historical_logs(context.inputs["historical_checks"]).items():
        require(file_sha256(inside(root, "checks/historical_checks/" + name)) == expected_sha,
                "Delivery changed or omitted historical comparison evidence: " + name)
    class EvidenceHTML(HTMLParser):
        def __init__(self):
            super().__init__(); self.reading = False; self.parts = []; self.payloads = 0
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            self.reading = tag == "script" and attrs.get("id") == "initial" and attrs.get("type") == "application/json"
            self.payloads += self.reading
            address = attrs.get("src") if tag in {"script", "img", "iframe"} else attrs.get("href") if tag == "link" else None
            require(not address or address.startswith(("data:", "#")), "The standalone report needs a neighboring or online resource.")
        def handle_data(self, text):
            if self.reading:
                self.parts.append(text)
        def handle_endtag(self, tag):
            if tag == "script":
                self.reading = False
    parsed = EvidenceHTML(); parsed.feed((root / "report.html").read_text())
    require(parsed.payloads == 1 and parsed.parts, "The standalone reader omitted or duplicated its standardized evidence payload.")
    snapshot = json.loads("".join(parsed.parts))
    require(snapshot["request_sha256"] == digest(load_json(context.run / "request.json")) and snapshot["acceptance"] == current and snapshot["mappings"] == expected,
            "The standalone reader displays another version or an altered judgment.")
    from ..readmodel import integrated_checks
    machine = integrated_checks(context.inputs)
    published = snapshot.get("machine_checks", {})
    require(all(published.get(key) == value for key, value in machine.items()),
            "The standalone reader omitted or changed bound machine and reproduction receipts.")
    reader = load_json(root / "reader-data.json")
    for rendered in (reader, snapshot):
        require(rendered.get("dependency_comparison") == index["dependencies"]
                and rendered.get("step_dependency_comparison") == index["local_steps"],
                "The reader differs from the verified dependency index.")
    require(snapshot.get("lean_zip") == reader.get("lean_zip") and snapshot.get("lean_zip"),
            "The reader's archive payload differs from the offline report.")
    require(hashlib.sha256(base64.b64decode(snapshot["lean_zip"], validate=True)).hexdigest() == archive_sha,
            "The report download does not contain the exact checked ZIP.")
