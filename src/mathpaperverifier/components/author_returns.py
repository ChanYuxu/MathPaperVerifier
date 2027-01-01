"""Index new returns against the author's frozen draft. No control-flow or verdict changes."""
from pathlib import Path
import re
import sqlite3

from ..core.contracts import digest, load_json, write_json, receipt_pointer
from ..core.files import inside, verify_tree
from ..core.repair_positions import checked_catalogue, declaration_span
from ..core.store import Store
from ..runtime.branch_reviews import revision_assignments
from . import proof_delta
from .route_focus import dependencies


def verified_findings(context, change):
    """Use a published, rejected final review on the very same mathematical inventory."""
    review = change.get("review") or {}
    job = review.get("task", "")
    if not (job == "final_review" or job.startswith("final_review/")) or review.get("peer_reviews"):
        return []
    aid = Path(review["artifact"]).name
    record = Store(context.run).revision_submission(aid, job)
    if not record or record["manifest"]["sha256"] != review.get("manifest_sha256"):
        return []
    root = Path(record["artifact"])
    verify_tree(root, record["manifest"])
    submitted = record["result"]
    provenance = load_json(root / "controller-context.json")
    current = context.inputs["inventory"]
    if (submitted.get("outcome") != "needs_revision" or submitted.get("retry_self")
            or submitted.get("synthetic") or submitted != load_json(root / "component-result.json")
            or provenance["task"]["id"] != job or provenance["task"]["role"] != "final_review"
            or provenance["context"].get("request_sha256") !=
                load_json(context.work / "controller-context.json")["context"]["request_sha256"]
            or provenance["inputs"]["inventory"] !=
                receipt_pointer(current)):
        return []
    return submitted["data"].get("findings", [])


def locator_packet(findings, inventory, template, checked, project, basis):
    """Pair exact source spans with reachable, explicitly named compiler declarations.

    Possible references are evidence for a decision. A mention, even unique,
    never selects a declaration or silently edits the returned Lean mapping.
    """
    if (not findings or basis["base_sha256"] != digest(template)
            or basis["interface_receipt_sha256"] != checked["manifest"]["sha256"]
            or any(f.get("scope") != "proof_step" or f.get("kind") != "proof" for f in findings)):
        return None
    old = {(s["node"],s["step"]):s for s in template["proof_steps"]}
    if len(old) != len(template["proof_steps"]):
        return None
    source = {(n["id"],s["id"]):s for n in inventory["nodes"] for s in n.get("proof_steps", [])}
    owner = {m["node"]:m["proof"] for m in template["mappings"] if m.get("status") == "proved"}
    rows = checked_catalogue(checked)
    packet, reached, focused = [], {}, set()
    for finding in findings:
        node, step = key = finding["node"], finding["step"]
        if (key not in old or key not in source or node not in owner or not finding.get("source")
                or finding["source"] != source[key]["source"]):
            return None
        if node not in reached:
            reached[node] = dependencies(rows,owner[node])
        tokens = set(re.findall(r"[\w'][\w'.]*", finding["claim"]))
        tokens = {t.rstrip(".") for t in tokens}
        choices = []
        for name in sorted(reached[node]):
            if name not in tokens and name.rsplit(".", 1)[-1] not in tokens:
                continue
            row = rows[name]
            if row.get("is_proof") is not True or not row.get("source_file"):
                continue
            span = declaration_span(project, row)
            choices.append({"name":name, **{k:span[k] for k in ("file","start_line","end_line")}})
        if not choices:
            return None
        packet.append({"finding":finding["id"], "manuscript":source[key]["source"], "claim":source[key]["claim"],
                       "objection":finding["claim"], "previous":old[key], "mentioned":choices})
        focused.add(key)
    return {"advisory_only":True, "findings":packet, "affected_steps":len(focused),
            "delta_format":{"schema":proof_delta.FORMAT, "base_sha256":basis["base_sha256"],
                            "updates":{"proof_steps":[]}}}


def prepare_feedback(task, context, request, resumed, basis, template):
    history = request["previous_attempts"]
    seen = (resumed or {}).get("previous_feedback", 0)
    fresh = history[seen:]
    if seen:
        request["changes_since_draft"] = {"history_count":seen,"draft":resumed["attempt"],
                                          "events":[row["event"] for row in fresh]}
        request["instructions"] += (
            "\nStart with the events in changes_since_draft. Older feedback was already presented to this draft. "
            "Keep prior repairs and check any outstanding objections. No issue is cleared by this history index.")
    if any((change.get("review") or {}).get("peer_reviews") for change in fresh):
        request["instructions"] += (
            "\nRead all peer_reviews in the current returns. Address combined findings and preserve unrelated declarations.")
    assignments = list(fresh)
    if len(fresh) == 1 and task.role in {"statements","proofs"} and fresh[0].get("target") == task.id:
        change = fresh[0]
        try:
            findings = verified_findings(context,change)
            category = "statement" if task.role == "statements" else "proof"
            nodes = {f["node"] for f in findings if f["kind"] == category}
            if nodes and nodes <= set(task.options.get("target_nodes") or nodes):
                review = change["review"]
                if not review.get("mathematical_rework_nodes_by_category"):
                    assignments = [{**change,"review":{**review,"mathematical_rework_nodes_by_category":
                                                      {category:sorted(nodes)}}}]
                if basis and task.role == "proofs":
                    packet = locator_packet(findings, context.inputs["inventory"]["result"]["data"], template,
                                            context.inputs["interface_checks"], inside(context.work,template["project"]), basis)
                    if packet:
                        name = "proof-step-return.json"
                        write_json(context.work / name, packet)
                        request["step_return"] = {"file":name, "sha256":digest(packet),
                                                  "steps":packet["affected_steps"]}
                        request["instructions"] += (
                            " Read step_return first. Compare each original inference and context with the actual Lean "
                            "code. Mentioned declarations are search results. Choose the correct owners yourself. "
                            "For a locator-only correction, fill delta_format.updates.proof_steps with the complete "
                            "changed rows and your explanations. Run the normal preflight. If the proof itself needs "
                            "revision or you disagree, address the real issue without forcing a locator change.")
        except (OSError, KeyError, TypeError, IndexError, ValueError, sqlite3.Error):
            # Only the optional shortcut is lost. The original request and all checks remain in force.
            request["instructions"] += " Consult the complete original return and inspect the full candidate."
    if actions := revision_assignments(assignments):
        request["revision_assignments"] = actions
        request["instructions"] += (
            " Use revision_assignments to separate work on the same node. Never edit Lean just to match "
            "a disputed blind reading. Preserve other independently diagnosed issues and all proof repairs.")
