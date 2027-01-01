"""Machine-only fixes and the narrow boundary between transport and mathematics."""
import json
import re

from ...core.contracts import digest, parse_json, require, write_json
from ...core.files import inside, read_json_at

# Only structured addresses, never a free-text instruction from a manuscript or a worker.
LOCATIONS = ("unbound_graph_judgments", "missing_ids", "repeated_ids", "unexpected_ids",
             "missing", "repeated", "unexpected", "unbound_source_findings", "unknown_finding_owners",
             "finding_errors", "adverse_checks", "unbound_locator_findings", "locator_passage_errors")
READERS = {"graph_review", "statement_review", "proof_review", "final_review", "written_proof_review", "backtranslation"}
AUTHORS = {"statements", "proofs", "citations"}


def local_file(work, name):
    path = inside(work, name)
    require(path == work.resolve() / name and path.is_file() and path.stat().st_nlink == 1,
            "A repair requires an ordinary, private work file.")
    return path


def unwrap(context, name):
    """Remove only an unambiguous outer JSON fence. No guessing or duplicate keys."""
    path = local_file(context.work, name)
    with path.open("rb") as stream:
        if not stream.read(128).lstrip().startswith(b"```"):
            return
    text = path.read_text(encoding="utf-8")
    match = re.fullmatch(r"\s*```(?:json)?[ \t]*\r?\n(.*)\r?\n```\s*", text, re.S)
    if not match:
        return
    value = parse_json(match[1])
    require(isinstance(value, dict), "Expected a single JSON object.")
    original = path.with_suffix(".fenced.txt")
    with original.open("xb") as saved:
        saved.write(path.read_bytes())
    write_json(path, value)
    context.emit("recovery", {"action": "unwrap_json", "file": name, "sha256": digest(value)})


def issues(work, request, candidate):
    """Run the assigned Python preflight only. Never execute commands supplied in JSON."""
    from ...components import review_transport as wire
    if request.get("graph_review_preflight"):
        check = wire.preflight_graph_candidate
    elif request.get("review_preflight"):
        check = wire.preflight_review_candidate
    elif request.get("translation_preflight"):
        from ...components.compact_judgments import preview_translations
        check = preview_translations
    elif request.get("lean_candidate_preflight"):
        # Full-format author metadata only. Compact deltas and compilation have their own gates.
        from ...core.lean_bindings import invalid_declaration_names
        from ...core.schemas import validate
        def check(work, name):
            obj = read_json_at(work, name)
            if not isinstance(obj, dict) or not {"mappings","local_goals","local_checks","local_contexts",
                                                 "proof_steps","repairs"} <= obj.keys():
                return {"ok":True}
            validate(obj, read_json_at(work,"candidate-schema.json"))
            errors = invalid_declaration_names(obj)
            return {"ok":not errors, "finding_errors":errors}
    else:
        return {}
    try:
        report = check(work, candidate)
    except wire.ChecklistError as error:
        report = error.diagnostics
    except json.JSONDecodeError as error:
        if error.doc == local_file(work, candidate).read_text(encoding="utf-8"):
            return {"invalid_json": [error.lineno, error.colno]}
        raise
    if report.get("ok") or report.get("rework_category") or report.get("stale_checklist"):
        return {}
    return {key: report[key] for key in LOCATIONS if report.get(key)}


def addresses(problems):
    # Reordering rows or rephrasing the explanation is not new progress.
    def identity(value):
        if isinstance(value, dict):
            keys = ("id", "item", "aspect", "owner", "file", "lines", "node", "step", "use", "target", "field")
            return {key: value[key] for key in keys if key in value}
        return value
    return {digest([k, identity(v)]) for k, rows in problems.items() for v in rows}


def fingerprint(problems):
    return digest(sorted(addresses(problems)))


def assignment_files(work):
    """Pin control files before the first worker turn. Keep worker-owned answers editable."""
    from ...core.files import file_sha256
    names = ("request.json", "response-schema.json", "candidate-schema.json", "review-index.json",
             "census-matching.json", "review-template.json", "dispute-request.json", "dispute-brief.json",
             "graph-adjudication.json", "argument-review.json", "source-round.json", "translation-index.json",
             "lean-only-packet.json", "lean-signature-full.json", "author-continuation.json")
    return {name: file_sha256(local_file(work, name)) for name in names if (work / name).exists()}


def preserve_objections(previous, current):
    """A transport retry cannot silently erase an existing objection or flip it to passed."""
    if previous.get("verdict") == "completed_with_findings":
        require(current.get("verdict") != "passed", "A transport repair cannot clear an adverse review.")
    def findings(obj):
        return {r.get("id") for r in obj.get("findings", []) if isinstance(r, dict)}
    require(findings(previous) <= findings(current), "An existing objection disappeared during local repair.")
