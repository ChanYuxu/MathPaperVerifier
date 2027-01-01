"""Freeze the scope and proof-route policy of an authorized Verifier task."""
from hashlib import sha256
import json
from pathlib import Path


TASK_FILE = "verification-task.json"
TASK_SCHEMA = "pmr-verifier-task/1"
SCOPES = ("whole-paper", "scoped")
PROOF_ROUTES = ("required", "allow-alternative")


def task_options(scope=None, proof_route=None, target=None, required_source_ids=(), required_proof_ids=(),
                 require_reproduction=False):
    if scope not in SCOPES or proof_route not in PROOF_ROUTES:
        raise ValueError("A Verifier task needs both a verification scope and a proof-route policy.")
    if target is not None and (not isinstance(target, str) or not target.strip()):
        raise ValueError("The Verifier target must describe the authorized scope.")
    if scope == "scoped" and target is None:
        raise ValueError("Scoped verification needs an exact target description.")
    def identifiers(values, label):
        if (not isinstance(values, (list, tuple))
                or any(not isinstance(item, str) or not item.strip() for item in values)):
            raise ValueError(f"{label} must be nonempty strings.")
        ids = [item.strip() for item in values]
        if len(ids) != len(set(ids)):
            raise ValueError(f"{label} must be unique.")
        return ids

    ids = identifiers(required_source_ids, "Required source IDs")
    proofs = identifiers(required_proof_ids, "Required proof-route IDs")
    if proofs and (scope != "scoped" or proof_route != "required"):
        raise ValueError("Explicit proof-route IDs apply to scoped tasks requiring the original route.")
    if type(require_reproduction) is not bool:
        raise ValueError("The reproduction requirement must be boolean.")
    return {"scope": scope, "proof_route": proof_route, "target": target,
            "required_source_ids": ids, "required_proof_ids": proofs} | (
                {"require_reproduction": True} if require_reproduction else {})


def read_task(run, state, read=None):
    """Load verified rules bytes. Older tasks may have no separate intake record."""
    record = state.get("rules", {}).get("files", {}).get(TASK_FILE)
    events = state.get("events", [])
    first = events[0] if events else {}
    creation = first.get("details") if first.get("action") == "created" else None
    creation = creation if isinstance(creation, dict) else {}
    bound = creation.get("verification_task_sha256")
    if record is None and bound is None:
        return None
    if (not isinstance(record, dict) or not isinstance(bound, str) or record.get("sha256") != bound
            or creation.get("input_sha256") != state["input"]["sha256"]):
        raise ValueError("The frozen Verifier task does not match its creation record.")
    path = Path(run) / "rules" / TASK_FILE
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError("The frozen Verifier task must be an ordinary recorded file.")
    if read is None:
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != bound:
            raise ValueError("The frozen Verifier task hash does not match.")
        value = json.loads(raw)
    else:
        value = read(path, bound)
    if (not isinstance(value, dict) or value.get("schema_version") != TASK_SCHEMA
            or value.get("input_sha256") != state["input"]["sha256"]):
        raise ValueError("The frozen Verifier task does not match the original input.")
    options = task_options(value.get("scope"), value.get("proof_route"), value.get("target"),
                           value.get("required_source_ids"), value.get("required_proof_ids", []),
                           value.get("require_reproduction", False))
    return {"schema_version": TASK_SCHEMA, "input_sha256": value["input_sha256"],
            **options, "sha256": bound}


def is_report(value):
    return isinstance(value, dict) and {"nodes", "inventory", "coverage"} <= value.keys()


def resume_prompt(run, state, subject=None, task=None):
    """Point both entrypoints at the same recorded rule and report versions."""
    run = Path(run)
    rules = run / "rules"
    skill = rules / ".agents/skills/pmr-verifier/SKILL.md"
    lines = [
        f"Continue this exact Verifier run: {run}",
        f"Read its frozen Verifier skill at {skill} first.",
        f"Read the frozen workspace and project instructions at {rules / 'AGENTS.md'} and {rules / 'PROJECT.md'}.",
        f"Use the exact frozen input at {run / 'input'} and the saved history and limits in {run / 'run.json'}.",
        f"Use the active repository's record tool at {Path(__file__).resolve().with_name('research.py')}.",
    ]
    if task:
        lines.append(f"Read the frozen scope and proof-route policy at {rules / TASK_FILE}.")
    if subject:
        record = state["artifacts"][subject]
        path = run / record["path"] / next(iter(record["files"]))
        lines.append(f"Current frozen report: {subject} at {path}.")
        lines.append(f"Report manifest SHA-256: {record['sha256']}.")
        edits = [aid for aid, item in state["artifacts"].items() if item["kind"] == "source-edit"
                 and item.get("metadata", {}).get("graph") == subject]
        if edits:
            lines.append("Read the source edit records for this report and their recheck plans: " + ", ".join(edits) + ".")
            lines.append("Use source-edit-draft to prepare the proposed dispositions and continue through the normal Lean and independent review gates.")
    if "verification_workflow.py" in state["rules"]["files"]:
        lines.append("Call workflow-status for the next evidence-ready jobs. See the frozen skill's workflow tools.")
    lines.append("Resume the remaining authorized work from the recorded evidence and respect the saved budget.")
    return "\n".join(lines)
