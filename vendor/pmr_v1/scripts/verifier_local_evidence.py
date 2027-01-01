"""Store checked local Lean evidence once and reference its exact bytes."""
import re

import research as records
from verification_evidence import declaration_offsets


PREFIX = "local-lean-evidence/"
BLOB_ID = "offline-lean-evidence-"
TAG = re.compile(r'<script type="application/octet-stream" id="' + BLOB_ID
                 + r'([a-f0-9]{64})">([A-Za-z0-9+/=]+)</script>')


def enabled(state):
    return "verifier_local_evidence.py" in state.get("rules", {}).get("files", {})


def write_blobs(root, project, report, rows):
    from verification_assurance import request_rows

    def put(raw):
        path = root / (PREFIX + records.sha(raw) + ".txt")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)

    snippets, files = set(), {}
    for request in request_rows(report.get("source_registry", {})):
        if proof := request.get("lean"):
            put(rows[proof["name"]]["type"].encode("utf-8"))
            snippets.add(proof["name"])
        snippets.add(request["goal"]["name"])
    for name in sorted(snippets):
        row = rows[name]
        file, location = row.get("source_file"), row.get("source_range")
        if file and location:
            if file not in files:
                files[file] = (project / file).read_bytes()
            raw = files[file]
            start, end = declaration_offsets(raw, location)
            put(raw[start:end])


def local_checks(evidence):
    yield from evidence.get("obligations", {}).values()
    for row in evidence.get("repairs", {}).values():
        for group in ("claims", "steps", "additions"):
            yield from row[group].values()


def reference_blobs(run, state, report, evidence, *, checks_id=None):
    check_id = checks_id or report.get("step5_checks_artifact")
    if not enabled(state) or not check_id:
        return
    active = []
    for row in local_checks(evidence):
        if (proof := row.get("lean")) and "type" in proof:
            active.append((proof, "type", proof["name"]))
            if "source" in proof:
                active.append((proof["source"], "text", proof["name"]))
        if "goal_source" in row:
            active.append((row["goal_source"], "text", row["goal"]["name"]))
    if not active:
        return
    try:
        record = records.artifact_json(run, state, check_id, unique_keys=True)
        aid = record["audit_evidence_artifact"]
        archive = state["artifacts"][aid]
        records.require(state["artifacts"][check_id]["kind"] == "lean-checks" and record["ok"]
                        and record["declaration_catalog_artifact"] == report["declaration_catalog_artifact"],
                        "The local evidence store does not use the current compiler catalogue.")
        replacements = []
        for row, field, declaration in active:
            raw = row[field].encode("utf-8")
            digest = records.sha(raw)
            name = PREFIX + digest + ".txt"
            records.require(archive["files"].get(name) == {"sha256": digest, "bytes": len(raw)},
                            f"Missing checked local Lean evidence bytes for {declaration}.")
            replacements.append((row, field, {"artifact": aid, "file": name, "path": archive["path"] + "/" + name,
                                              "file_sha256": digest}))
        for row, field, reference in replacements:
            row[field + "_ref"] = reference
            del row[field]
    except (OSError, ValueError, KeyError, TypeError) as error:
        evidence["diagnostics"].append(str(error))
