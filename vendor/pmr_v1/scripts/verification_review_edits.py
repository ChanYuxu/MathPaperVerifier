"""Version-bound researcher proposals and their independently checked dispositions."""
from copy import deepcopy
import json
from pathlib import Path
import re
import subprocess

import research as records
from source_display import lean_declarations
from verification_evidence import FrozenSources, contains, declaration_offsets, dictionary, need, text
from verification_graph import source_vertices
from verification_impact import NON_PROOF, reverse_paths
from verification_interface import save_record
from verification_task import is_report


KIND = "source-edit"
SCHEMA = "pmr-verifier-source-edit/1"
FIELD = "source_review_edits"
MAX_REQUEST = 64 * 1024
PRODUCER = "researcher-workbench"
SPAN_KEYS = ("file", "artifact", "file_sha256", "start", "end", "sha256", "page", "box")
EDIT_FIELDS = {
    "comment": set(), "mapping": {"pdf_sha256", "page", "file", "declaration", "start_line", "end_line"},
    "dependency": {"requires"}, "revision": {"replacement"},
}
JUDGMENTS = {
    "anchor": "Verify the original source excerpt, its location and the scope of the edit.",
    "statement": "Reassess the original statement and corresponding Lean interface.",
    "proof": "Reassess the original inference and its mapped Lean proof or proof fragment.",
    "mapping": "Confirm the identified original passage, corrected physical PDF page and exact Lean range correspond.",
    "dependency": "Check the proposed prerequisite, dependency role and the affected statement or proof paths.",
    "repair": "Check the disposition of the proposed revision against the actual repaired source and Lean certificates.",
    "lean": "Check the current Lean receipts and their coverage for the disposition.",
}


class StaleEdit(ValueError):
    pass


def request(value):
    fields = {"schema_version", "request_id", "run_id", "subject_id", "subject_sha256",
              "node", "part", "step", "kind", "reason", "change"}
    need(isinstance(value, dict) and set(value) == fields and value["schema_version"] == SCHEMA,
         "Invalid source edit request.")
    for key in ("request_id", "run_id", "subject_id", "node", "reason"):
        text(value[key], key)
    need(re.fullmatch(r"[A-Za-z0-9-]{16,80}", value["request_id"]), "Invalid source edit request ID.")
    need(isinstance(value["subject_sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", value["subject_sha256"]),
         "Invalid report hash.")
    need(value["part"] in ("statement", "proof"), "Choose a statement or proof anchor.")
    if value["step"] is not None:
        text(value["step"], "Proof step ID")
        need(value["part"] == "proof", "A proof step must belong to a proof anchor.")
    kind, change = value["kind"], dictionary(value["change"], "Proposed change")
    need(isinstance(kind, str) and kind in EDIT_FIELDS and set(change) == EDIT_FIELDS[kind],
         "Invalid fields for this source edit.")
    for field in EDIT_FIELDS[kind] - {"page", "start_line", "end_line"}:
        text(change[field], field)
    return value


def math_nodes(report):
    return {row["id"]: row for row in report["nodes"] if row.get("kind") not in NON_PROOF}


def proof_record(report, node):
    return report.get("source_registry", {}).get("proofs", {}).get(node, {})


def selector(span):
    return {key: span[key] for key in SPAN_KEYS if span.get(key) is not None}


def source_snapshots(sources, report, node):
    ids = (node.get("source_artifact"), report.get("source_presentation_artifact"), report.get("project_artifact"), None)
    return [(aid, sources.state["artifacts"][aid] if aid else sources.state["input"])
            for aid in dict.fromkeys(ids) if aid is None or aid in sources.state["artifacts"]]


def original_anchor(sources, report, value):
    node = math_nodes(report).get(value["node"])
    need(node, "Choose a mathematical item in this frozen report.")
    nid, part, sid = value["node"], value["part"], value["step"]
    proof = proof_record(report, nid)
    if sid is not None:
        step = proof.get("steps", {}).get(sid)
        need(step, "The selected proof step does not exist in this report.")
        anchor = sources.span(step["source"])
        need(any(contains(span, anchor) for span in map(sources.span, proof["spans"])),
             "The proof step is outside the registered original proof.")
        return anchor
    if part == "proof":
        need(node.get("kind") != "definition", "Definitions have a statement anchor.")
        if proof.get("spans") and proof.get("status") == "written":
            return sources.span(proof["spans"][0])
    else:
        registered = report.get("source_registry", {}).get("statements", {}).get(nid, [])
        for span in registered:
            if (span.get("file_sha256"), span.get("sha256")) == (node.get("source_sha256"), node.get("source_excerpt_sha256")):
                return sources.span(span)
    # The previous reader format also stored exact offsets into the frozen TeX.
    prefix = "source_proof" if part == "proof" else "source"
    offsets = node.get(prefix + "_byte_span")
    if isinstance(offsets, dict):
        for aid, snapshot in source_snapshots(sources, report, node):
            for filename, row in snapshot["files"].items():
                if filename.endswith((".tex", ".md", ".txt")) and row["sha256"] == node.get("source_sha256"):
                    bound = sources.generate(filename, artifact=aid, offsets=(offsets["start"], offsets["end"]))["span"]
                    expected = node.get(prefix + "_excerpt_sha256")
                    need((expected or bound["sha256"]) == bound["sha256"], "The recorded source range has changed.")
                    return sources.span(bound)
    raise ValueError("This item has no exact original span at the selected anchor.")


def mapping_target(sources, report, value, anchor):
    from verification_contract import FIELD as CONTRACT, edition_record, intake_pdf

    change = value["change"]
    page, start, end = (change[key] for key in ("page", "start_line", "end_line"))
    need(all(type(i) is int for i in (page, start, end)) and page > 0 and 0 < start <= end,
         "Use a physical PDF page and a positive inclusive Lean line range.")
    edition_id = report.get("source_registry", {}).get(CONTRACT, {}).get("edition")
    if edition_id:
        edition = edition_record(sources, edition_id)
        pdf = {key: edition["pdf"][key] for key in ("file", "artifact", "path", "sha256")}
        count = edition["page_count"]
    else:
        selected = intake_pdf(sources.state)
        node = math_nodes(report)[value["node"]]
        matches = {(aid, filename) for aid, snap in source_snapshots(sources, report, node)
                   for filename, row in snap["files"].items() if filename.endswith(".pdf")
                   and row["sha256"] == change["pdf_sha256"] and (not selected or aid is None and filename == selected)}
        if anchor.get("page") and anchor["file_sha256"] == change["pdf_sha256"]:
            matches = {(anchor["artifact"], anchor["file"])}
        need(len(matches) == 1, "Choose the PDF bound to this frozen source version.")
        aid, filename = next(iter(matches))
        raw, path, digest = sources.file(filename, aid)
        output = subprocess.run(["pdfinfo", "-"], input=raw, capture_output=True, timeout=15, check=True).stdout
        match = re.search(rb"^Pages:\s+(\d+)", output, re.M)
        need(match, "PDF page count is unavailable.")
        count = int(match[1])
        pdf = {"file": filename, "artifact": aid, "path": path, "sha256": digest}
    need(pdf["sha256"] == change["pdf_sha256"] and page <= count, "The physical page is outside the bound PDF.")
    project, filename = report.get("project_artifact"), change["file"]
    need(project and filename.endswith(".lean"), "Select a Lean file from the archived project.")
    raw, _, file_sha256 = sources.file(filename, project)
    found = lean_declarations(raw.decode("utf-8")).get(change["declaration"], [])
    need(len(found) == 1 and found[0]["start_line"] <= start <= end <= found[0]["end_line"],
         "The proposed lines must lie inside the named frozen Lean declaration.")
    lines = raw.splitlines(keepends=True)
    offset = sum(map(len, lines[:start - 1]))
    excerpt = b"".join(lines[start - 1:end])
    span = sources.generate(filename, artifact=project, offsets=(
        offset + len(excerpt) - len(excerpt.lstrip()), offset + len(excerpt.rstrip())))["span"]
    return {"pdf": {**pdf, "page": page}, "lean": {
        "file": filename, "file_sha256": file_sha256, "declaration": change["declaration"],
        "declaration_line": found[0]["start_line"], "identifier": found[0]["identifier"],
        "start_line": start, "end_line": end, "span": span}}


def source_plan(report, value):
    nid, part, kind = value["node"], value["part"], value["kind"]
    checks = ["anchor", {"comment": part, "mapping": "mapping", "dependency": "dependency", "revision": "repair"}[kind], "lean"]
    phase = {"comment": 3 if part == "statement" else 4, "mapping": 3 if part == "statement" else 4,
             "dependency": 2, "revision": 3 if part == "statement" else 4}[kind]
    seed = nid, part
    affected = {seed: [seed]}
    conservative = False
    if kind in ("dependency", "revision"):
        nodes = math_nodes(report)
        roles = {}
        for key, node in nodes.items():
            roles[key] = {}
            for role in ("statement", "proof"):
                deps = node.get(role + "_dependencies")
                if not isinstance(deps, list):
                    deps = node.get("dependencies", [])
                    conservative = True
                unknown = set(deps) - nodes.keys()
                conservative |= bool(unknown)
                roles[key][role] = set(deps) - unknown
        graph = source_vertices({"nodes": {key: {"statement": {"kind": row["kind"]}} for key, row in nodes.items()},
                                 "roles": roles})
        affected = reverse_paths(graph, {seed})
        if kind == "dependency":
            prerequisite = value["change"]["requires"]
            need(prerequisite in nodes and prerequisite != nid, "Select a different in-scope mathematical prerequisite.")
            role = "statement" if part == "statement" or nodes[prerequisite]["kind"] == "definition" else "proof"
            need((prerequisite, role) not in affected, "The proposed dependency would introduce a cycle.")
            need(prerequisite not in roles[nid][part] or part + "_dependencies" not in nodes[nid],
                 "The dependency is already registered for this role.")
        if conservative:
            affected = {vertex: affected.get(vertex, []) for vertex in graph}
    return {"return_to": phase, "judgments": {key: JUDGMENTS[key] for key in checks}, "conservative": conservative,
            "affected": [{"node": key, "dimension": part, "path": [list(pair) for pair in path]}
                         for (key, part), path in sorted(affected.items())]}


def submit(run, raw, *, current=None):
    value = request(raw)
    with records.locked(run):
        run, state = records.state_of(run)
        need(state["role"] == "verifier", "Source edits require a Verifier run.")
        sid = value["subject_id"]
        subject = state["artifacts"].get(sid, {})
        if (state["id"] != value["run_id"] or subject.get("sha256") != value["subject_sha256"]
                or current is not None and current(state) != sid):
            raise StaleEdit("This edit belongs to another report version. Reopen the matching report.")
        for aid, entry in state["artifacts"].items():
            if entry["kind"] == KIND and entry["metadata"].get("request_id") == value["request_id"]:
                earlier = records.artifact_json(run, state, aid, unique_keys=True)
                need(earlier["request"] == value, "This request ID already binds a different edit.")
                return {"id": aid, "sha256": entry["sha256"], **earlier}
        report = records.artifact_json(run, state, sid, unique_keys=True)
        need(is_report(report) and report.get("input_sha256") == state["input"]["sha256"],
             "Select a report bound to this frozen manuscript.")
        sources = FrozenSources(run, state)
        anchor = original_anchor(sources, report, value)
        plan = source_plan(report, value)
        result = {"schema_version": SCHEMA, "request": value, "input_sha256": state["input"]["sha256"],
                  "source": anchor, "review_plan": plan}
        if value["kind"] == "mapping":
            result["mapping"] = mapping_target(sources, report, value, anchor)
        return save_record(run, state, KIND, PRODUCER, result, {
            "graph": sid, "node": value["node"], "request_id": value["request_id"]})


def read_edit(run, state, aid):
    entry = state["artifacts"].get(aid, {})
    need(entry.get("kind") == KIND, f"{aid}: expected a saved source edit.")
    value = records.artifact_json(run, state, aid, unique_keys=True)
    sid = value["request"]["subject_id"]
    need(value["input_sha256"] == state["input"]["sha256"] and value["request"]["run_id"] == state["id"]
         and value["request"]["subject_sha256"] == state["artifacts"].get(sid, {}).get("sha256"),
         f"{aid}: source edit is stale or outside this manuscript.")
    return {"id": aid, "sha256": entry["sha256"], **value}


def linked_edits(run, state, report):
    result = {}
    for aid, row in dictionary(report.get(FIELD, {}), "Source edit dispositions").items():
        row = dictionary(row, "Source edit disposition")
        need(row.get("resolution") in ("applied", "dismissed") and set(row) <= {"resolution", "reason", "repair"},
             f"{aid}: record an applied or dismissed source edit.")
        if row["resolution"] == "dismissed":
            text(row.get("reason"), f"{aid} dismissal reason")
        if row.get("repair") is not None:
            text(row["repair"], f"{aid} repair ID")
        result[aid] = read_edit(run, state, aid) | {"disposition": row}
    return result


def evidence_ids(edits):
    return set(edits) | {row["request"]["subject_id"] for row in edits.values()}


def draft(run, state, identifiers, dismiss=None):
    need(identifiers and len(set(identifiers)) == len(identifiers), "Provide distinct source edits.")
    edits = [read_edit(run, state, aid) for aid in identifiers]
    base = edits[0]["request"]["subject_id"]
    need(all(row["request"]["subject_id"] == base for row in edits), "Draft one report version at a time.")
    report = deepcopy(records.artifact_json(run, state, base, unique_keys=True))
    for key in ("step5_checks_artifact", "step5_review_id"):
        report.pop(key, None)
    linked = report.setdefault(FIELD, {})
    if dismiss is None:
        slots = [(row["request"]["node"], row["request"]["part"], row["request"]["step"])
                 for row in edits if row["request"]["kind"] == "mapping"]
        need(len(slots) == len(set(slots)), "Choose one correction for each source location in a draft.")
        if slots:
            for aid, existing in linked_edits(run, state, report).items():
                value = existing["request"]
                if (value["kind"] == "mapping" and aid not in identifiers
                        and existing["disposition"]["resolution"] == "applied"
                        and (value["node"], value["part"], value["step"]) in slots):
                    del linked[aid]
    for row in edits:
        value = row["request"]
        need(row["id"] not in linked, "This edit already has a disposition in this report.")
        linked[row["id"]] = {"resolution": "dismissed", "reason": text(dismiss, "Dismissal reason")} if dismiss is not None else {
            "resolution": "applied", **({"repair": None} if value["kind"] == "revision" else {})}
        if dismiss is not None:
            continue
        nid, part, sid = value["node"], value["part"], value["step"]
        node = math_nodes(report)[nid]
        step = proof_record(report, nid).get("steps", {}).get(sid)
        if value["kind"] == "dependency":
            dep = value["change"]["requires"]
            for role in ("statement", "proof"):
                node.setdefault(role + "_dependencies", list(node.get("dependencies", [])))
            node[part + "_dependencies"] = sorted(set(node[part + "_dependencies"]) | {dep})
            node["dependencies"] = sorted(set(node["statement_dependencies"]) | set(node["proof_dependencies"]))
            if step is not None:
                step["uses"] = sorted(set(step.get("uses", [])) | {dep})
            definition = report.get("source_registry", {}).get("definitions", {}).get(dep)
            if definition is not None:
                definition["used_by"] = sorted(set(definition["used_by"]) | {nid})
                span = selector(row["source"])
                if not any(item["role"] == "use" and selector(item) == span for item in definition["spans"]):
                    definition["spans"].append(span | {"role": "use"})
        elif value["kind"] == "mapping" and step is not None:
            lean = row["mapping"]["lean"]
            name = lean["declaration"]
            earlier = step.get("lean", [])
            fingerprint = node.get("expanded_type_fingerprints", {}).get(name) or next(
                (item.get("type_sha256") for item in earlier if item["name"] == name), None)
            if fingerprint:  # A new declaration needs its actual compiler fingerprint in the draft.
                step["lean"] = [item for item in earlier if item["name"] != name] + [
                    {"name": name, "type_sha256": fingerprint, "source": lean["span"]}]
    return report


def checked_outcomes(run, state, subject, report, edits, evidence, context, semantic):
    sources = FrozenSources(run, state)
    outcomes, issues, active_mappings = {}, [], set()
    for aid, row in edits.items():
        value, disposition = row["request"], row["disposition"]
        nid, part, sid = value["node"], value["part"], value["step"]
        outcome = {"resolution": disposition["resolution"], "kind": value["kind"], "node": nid,
                   "part": part, "step": sid, "source": row["source"], "reason": disposition.get("reason")}
        try:
            need(subject != value["subject_id"] and context, "A new report and its actual Lean catalogue are required.")
            need(selector(original_anchor(sources, report, value)) == selector(row["source"]),
                 "The original anchor differs from the proposed edit.")
            if disposition["resolution"] == "applied":
                node = math_nodes(report)[nid]
                step = proof_record(report, nid).get("steps", {}).get(sid)
                if value["kind"] == "dependency":
                    dep = value["change"]["requires"]
                    need(dep in node.get(part + "_dependencies", []), "The proposed typed dependency is missing.")
                    need(step is None or dep in step.get("uses", []), "The step does not bind its proposed prerequisite.")
                    graph_id = report.get("source_graph_artifact")
                    if graph_id:
                        graph = records.artifact_json(run, state, graph_id, unique_keys=True)
                        need(dep in math_nodes(graph)[nid].get(part + "_dependencies", []),
                             "The new frozen source graph omits the proposed dependency.")
                elif value["kind"] == "mapping":
                    key = (nid, part, sid)
                    need(key not in active_mappings, "Two applied corrections address the same mapping.")
                    mapping = mapping_target(sources, report, value, row["source"])
                    lean = mapping["lean"]
                    need(mapping["pdf"] == row["mapping"]["pdf"] and lean["file_sha256"] == row["mapping"]["lean"]["file_sha256"],
                         "The corrected mapping refers to a different frozen PDF or Lean source.")
                    actual = context["rows"].get(lean["declaration"], {})
                    file, name = lean["file"], lean["declaration"]
                    declarations = set(node.get("lean_declarations", [])) | set(node.get("supporting_declarations", []))
                    if part == "statement":
                        interfaces = node.get("refutation_interfaces", {})
                        declarations.update(item["interface"] for item in context.get("statement_negations", [])
                                            if item["equal"] is True and interfaces.get(item["interface"]) == item["proof"]
                                            and item["proof"] in declarations)
                    need(name in declarations
                         and (actual.get("source_file"), actual.get("source_sha256")) == (file, lean["file_sha256"]),
                         "The corrected target must be a current audited declaration of this item.")
                    project = report["project_artifact"]
                    raw, _, _ = sources.file(file, project)
                    span = sources.span({**lean["span"], "artifact": project}, project=project)
                    lower, upper = declaration_offsets(raw, actual.get("source_range"))
                    need(lower <= span["start"] < span["end"] <= upper, "The new range is outside the audited declaration.")
                    if step is not None:
                        need(any(item["name"] == name and selector(sources.span(item["source"], project=project)) == selector(span)
                                 for item in step.get("lean", [])), "The proof-step ledger lacks the corrected Lean range.")
                    outcome["mapping"] = mapping
                    active_mappings.add(key)
                elif value["kind"] == "revision":
                    repair_id = disposition.get("repair")
                    repair = (evidence or {}).get("repairs", {}).get(repair_id, {})
                    verdict = semantic.get("repairs", {}).get(repair_id, {})
                    need(repair.get("node") == nid and (sid is None or repair.get("step") == sid)
                         and (repair.get("kind") == "statement_revision") == (part == "statement")
                         and repair.get("revised_source", {}).get("text", "").strip() == value["change"]["replacement"].strip()
                         and verdict.get("decision") == "verified", "A matching independently verified Lean repair is required.")
                    outcome["repair"] = repair_id
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
            outcome["issue"] = str(error)
            issues.append(f"{aid}: {error}")
        outcomes[aid] = outcome
    return outcomes, issues


def reviewed_mappings(assessment, status):
    if (status not in ("accepted", "completed_with_findings")
            or assessment.get("final_review", {}).get("status") != "passed"
            or assessment.get("source_review_edit_blockers")):
        return []
    return [{"id": aid, **row} for aid, row in assessment.get(FIELD, {}).items()
            if row.get("resolution") == "applied" and row.get("mapping")]


def list_edits(run, state, node=None):
    dispositions = {}
    for aid, record in reversed(list(state["artifacts"].items())):
        if record["kind"] != "verifier-acceptance" or not record["metadata"].get("source_edits"):
            continue
        value = records.artifact_json(run, state, aid, unique_keys=True)
        status, subject = value["status"], value["subject"]
        if (value["subject_sha256"] != state["artifacts"].get(subject, {}).get("sha256")
                or value["input_sha256"] != state["input"]["sha256"]):
            continue
        for key, row in value["assessment"].get(FIELD, {}).items():
            previous = dispositions.get(key, {})
            if not previous or (previous["status"] == "interim" and status in ("accepted", "completed_with_findings")):
                dispositions[key] = {"receipt": aid, "receipt_path": record["path"] + "/" + next(iter(record["files"])),
                                     "subject": subject, "status": status,
                                     "resolution": row["resolution"], "issue": row.get("issue")}
    return [read_edit(run, state, aid) | {"path": entry["path"] + "/source-edit.json",
                                        "outcome": dispositions.get(aid)}
            for aid, entry in reversed(list(state["artifacts"].items())) if entry["kind"] == KIND
            and (node is None or entry["metadata"]["node"] == node)]


def add_cli(sub):
    save = sub.add_parser("source-edit-submit", help="Save a version-bound source edit request")
    save.add_argument("run")
    save.add_argument("--file", required=True, type=Path)
    prepare = sub.add_parser("source-edit-draft", help="Write a proposed report JSON with exact edit dispositions")
    prepare.add_argument("run")
    prepare.add_argument("--edit", action="append", required=True)
    prepare.add_argument("--dismiss", help="Leave the original binding and submit a reason for independent review")


def run_cli(args):
    if args.action == "source-edit-submit":
        with args.file.open("rb") as stream:
            raw = stream.read(MAX_REQUEST + 1)
        need(len(raw) <= MAX_REQUEST, "Source edit request exceeds the input limit.")
        return submit(Path(args.run).expanduser(), json.loads(raw, object_pairs_hook=records.unique_json_object))
    run, state = records.state_of(args.run)
    return draft(run, state, args.edit, args.dismiss)
