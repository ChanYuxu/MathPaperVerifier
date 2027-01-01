"""Partition one report's final checklist without changing the acceptance policy."""
from dataclasses import replace

from ..core.contracts import digest, load_json, require, write_json, manifest_hashes
from ..core.files import file_sha256
from ..core.policy import data, review_requirements
from ..runtime.process import run_independent


FOCUS = {
    "manuscript": "Audit the fixed HTML report as a whole. Check scope, evidence links, mathematical dispositions, and how it presents the original and current proofs. Adjudicate your assigned manuscript, dependency, and interface rows.",
    "citations": "Check the assigned citation occurrences against their source, scope, premises, consequences, and rendering in the current report.",
    "literature": "Check the assigned prior-work comparisons, contribution claims, and historical evidence as presented in the current report.",
    "references": "Check the assigned citation occurrences and prior-work comparisons, including their reported premises, consequences, and contribution boundaries.",
}


def partitions(checks, workers):
    scopes = {name: set() for name in ("manuscript", "citations", "literature")}
    for item, aspect in checks:
        if aspect.startswith("citation"):
            scope = "citations"
        elif aspect == "publication_date" or aspect.startswith(("prior_", "historical_")):
            scope = "literature"
        else:
            scope = "manuscript"
        scopes[scope].add((item, aspect))
    if workers == 2 and scopes["citations"] and scopes["literature"]:
        return {"manuscript": scopes["manuscript"], "references": scopes["citations"] | scopes["literature"]}
    return {name: rows for name, rows in scopes.items() if name == "manuscript" or rows}


def validate_slice(result, expected, interface_ids):
    if result.outcome != "complete":
        return
    checks = [(row["item"], row["aspect"]) for row in result.data["checks"]]
    revisions = [row["id"] for row in result.data["interface_revision_decisions"]]
    require(len(checks) == len(expected) and set(checks) == expected,
            "A final review worker omitted, duplicated, or changed its assigned checks.")
    require(len(revisions) == len(interface_ids) and set(revisions) == interface_ids,
            "A final review worker omitted, duplicated, or changed its assigned interface decisions.")


def merge_results(results):
    lead = results[0]
    for outcome in ("needs_revision", "blocked"):
        if item := next((item for item in results if item.outcome == outcome), None):
            return item
    order = ("passed", "completed_with_findings", "blocked", "needs_revision")
    payload = {**lead.data, "verdict": max((item.data["verdict"] for item in results), key=order.index)}
    for field in (key for key in ("checks", "matches", "proof_assessments", "repair_decisions", "interface_revision_decisions")
                  if key in lead.data):
        payload[field] = [row for item in results for row in item.data[field]]
    findings = {}
    for item in results:
        for row in item.data["findings"]:
            require(findings.setdefault(row["id"], row) == row, "Parallel reviewers supplied conflicting findings with the same ID.")
    payload["findings"] = list(findings.values())
    payload["reason"] = "\n".join(item.data["reason"] for item in results)
    return replace(lead, data=payload)


def run_workers(task, context, scopes, worker, ledger):
    basis = manifest_hashes(context.inputs)
    plan = {"inputs": basis, "workers": {name: sorted(rows) for name, rows in scopes.items()}}
    write_json(context.work / (ledger + "-plan.json"), plan)
    context.emit(ledger.replace("-", "_") + "_parallel", {"scopes": {name: len(rows) for name, rows in scopes.items()}})

    def run(scope, rows, cancelled):
        root = context.work / "review-workers" / scope
        root.mkdir(parents=True)
        return worker(task, replace(context, work=root, cancelled=cancelled), scope, rows)

    try:
        results = run_independent(tuple(
            lambda cancelled, name=name, rows=rows: run(name, rows, cancelled)
            for name, rows in scopes.items()), context.cancelled)
    finally:
        observations = []
        for name in scopes:
            root = context.work / "review-workers" / name
            path = root / "usage-observation.json"
            if path.is_file():
                observation = load_json(path)
                observations.append({"scope": name, **observation,
                                     "receipt_sha256": file_sha256(root / "execution/receipt.json")})
        sessions = [row["session_id"] for row in observations if row["session_id"]]
        from ..runtime.usage import partition_usage
        subtotal = partition_usage(observations, len(scopes))
        usage = subtotal["usage"]
        if subtotal["partial_native_usage"]:
            context.emit("partial_review_usage", {"observed":len(sessions), "expected":len(scopes), "partial_native_usage":True})
        complete = len(sessions) == len(scopes) and all(row["completed"] for row in observations)
        write_json(context.work / "usage-observation.json", {"sessions": sessions, "completed": complete,
                   "session_id": sessions[0] if sessions else None, "additional_sessions": sessions[1:],
                   **subtotal, "synthetic": False})
        write_json(context.work / "checks" / (ledger + "-partitions.json"),
                   {"plan_sha256": digest(plan), **plan, "observations": observations})

    require(complete and len(set(sessions)) == len(scopes) and [row.session_id for row in results] == sessions,
            "Each review partition needs its own completed, observed native session.")
    return results, sessions, usage


def execute(task, context, worker):
    expected = review_requirements("final_review", context.inputs)
    scopes = partitions(expected, context.config["workers"])
    if len(scopes) == 1:
        return worker(task, context)
    interface_ids = {row["id"] for row in data(context.inputs, "report_draft")["interface_revisions"]}
    require(set().union(*scopes.values()) == expected and sum(map(len, scopes.values())) == len(expected),
            "The final-review plan does not partition the complete checklist.")
    results, sessions, usage = run_workers(task, context, scopes,
        lambda task, context, name, rows: worker(task, context, final_scope=(name, rows)), "final-review")
    for (name, rows), result in zip(scopes.items(), results, strict=True):
        validate_slice(result, rows, interface_ids if name == "manuscript" else set())
    confirmations = context.work / "review-workers/manuscript/checks/final-dependency-confirmations.json"
    if confirmations.is_file():
        write_json(context.work / "checks/final-dependency-confirmations.json", load_json(confirmations))
    return replace(merge_results(results), session_id=sessions[0], additional_sessions=sessions[1:], usage=usage)
