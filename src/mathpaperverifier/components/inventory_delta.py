"""Apply a source inventory edit to an exact, run-local, published candidate."""
import json

from ..core.contracts import ContractError, digest, index_by_id, load_json, require, receipt_pointer
from ..core.files import inside, verify_tree
from ..core.schemas import SCHEMAS, arr, obj, validate
from ..core.store import Store


def assembly_binding(candidate):
    """Identify one complete but unaccepted first-join draft. No earlier run."""
    if not candidate or not candidate.get("nodes"):
        return None
    try:
        validate(candidate, SCHEMAS["inventory"])
    except ContractError:
        return None
    return digest(candidate)


def assembly_basis(work, expected):
    path = inside(work, "inventory-assembly-recovery.json")
    record = load_json(path)
    candidate = record["combined_candidate"]
    require(expected and expected == record.get("draft_sha256") == assembly_binding(candidate),
            "The unapproved source assembly changed. Use the controller's exact first-join draft.")
    return {"path":path.name, "field":"combined_candidate", "sha256":expected,
            "approval":False, "assembly_draft":True, "data":candidate}


def previous_inventory(run, intake):
    from ..core.review_reuse import sessions

    for attempt in reversed(Store(run).attempts(only="inventory")):
        if attempt["state"] != "done" or not attempt["artifact"]:
            continue
        base = inside(run, attempt["artifact"])
        verify_tree(base, json.loads(attempt["artifact_manifest"]))
        context = load_json(base / "controller-context.json")["inputs"]["intake"]
        if context != receipt_pointer(intake):
            continue
        record = load_json(base / "component-result.json")
        require(record == attempt["result"], "Prior inventory bytes or session no longer match the committed artifact.")
        return {"path": str(base / "component-result.json"), "sha256": digest(record["data"]),
                "attempt": attempt["id"], "data": record["data"], "producer_sessions": sorted(sessions(record))}
    return None


def schema(branches, sha256):
    fields = branches["properties"]
    options = [
        obj({"field": {"const": name}, "row": {"type": ["integer", "null"], "minimum": 1},
             "record": {"anyOf": [{"type": "null"}, spec["items"]]}})
        for name, spec in fields.items()
    ]
    return {"anyOf": [branches, obj({"base_sha256": {"const": sha256}, "edits": arr({"anyOf": options})})]}


def check_locator_scope(candidate, locks, view):
    """Both full and sparse editor submissions retain the reviewed mathematical passage."""
    if not locks:
        return candidate
    from ..core.source import passage_identity
    nodes = index_by_id(candidate["nodes"])
    for owner, fields in locks.items():
        for field, previous in fields.items():
            proposed = nodes.get(owner, {}).get(field)
            require(proposed and passage_identity(proposed, view) == passage_identity(previous, view),
                    f"PDF-only revision cannot change {owner}.{field} at {previous['file']}:{previous['start_line']}"
                    f"–{previous['end_line']}. Request independent review of the mathematical boundary.")
    return candidate


def check_proof_tail(candidate, base, view):
    """Reject a newly truncated contiguous proof that still claims its omitted inferences."""
    import re
    from ..core.source import passage_identity
    from ..core.tex_proofs import require_named_proofs
    require_named_proofs(candidate, view)
    prior = index_by_id(base.get("nodes",[]))
    errors = []
    for node in candidate.get("nodes",[]):
        old = prior.get(node["id"],{}).get("proof_source")
        new = node.get("proof_source")
        if (not old or not new or new == old or not old["file"].endswith(".tex")
                or new["file"] != old["file"] or not node.get("proof_steps")):
            continue
        # One literal, non-nested proof on the same frozen source.
        raw = old["excerpt"].strip()
        if (not raw.startswith(r"\begin{proof}") or not raw.endswith(r"\end{proof}")
                or re.findall(r"\\(begin|end)\s*\{proof\*?\}",raw) != ["begin","end"]
                or re.search(r"\\(?:input|include|verb|begin\{(?:comment|verbatim|lstlisting)\})",raw)):
            continue
        try:
            path,start,end = passage_identity(old,view)
            _,left,right = passage_identity(new,view)
            tail = left == start and right < end
            interior = start < left < end and right <= end
            if not (tail or interior):
                continue
            other = [passage_identity(p["span"],view) for p in node.get("sources",[])
                     if p["role"] == "proof"] if interior else []
            lost = []
            for step in node["proof_steps"]:
                filename,a,b = passage_identity(step["source"],view)
                if (filename == path and start <= a < b <= end and (left > a or right < b)
                        and not any(f == path and l <= a < b <= r for f,l,r in other)):
                    lost.append(step["id"])
        except (ContractError,FileNotFoundError):
            continue  # The normal source binder handles missing and ambiguous spans.
        if lost and tail:
            errors.append(f"{node['id']}: {path}:{old['start_line']}-{old['end_line']} now ends at "
                          f"{new['end_line']} before the end of {', '.join(lost)}")
        elif lost:
            errors.append(f"{node['id']}: {path}:{old['start_line']}-{old['end_line']} narrowed to "
                          f"{new['start_line']}-{new['end_line']} without covering {', '.join(lost)}")
    require(not errors,"A revision cut a primary TeX proof short while retaining steps outside the new span. "
            "Check the whole proof through the closing environment and all reference uses. "
            "Bind all separate proof passages explicitly. " + " | ".join(errors))
    return candidate


def decode(value, contract, base, pointers, targets):
    from ..core.source_transport import decode as decode_source

    locks = (base or {}).get("locator_only_scope", {})
    def check(value):
        check_locator_scope(value, locks, pointers.source)
        return check_proof_tail(value,(base or {}).get("data",{}),pointers.source)
    if "base_sha256" not in value:
        return check(decode_source(value, contract, pointers, targets))
    validate(value, contract)
    require(base and value["base_sha256"] == base["sha256"] == digest(base["data"]),
            "Inventory changes are bound to a different candidate.")
    edits, appended = {}, {}
    for change in value["edits"]:
        field, index, record = change["field"], change["row"], pointers.expand(change["record"])
        require(field in base["data"], "Unknown inventory collection.")
        if index is None:
            require(record is not None, "An insertion needs an explicit inventory record.")
            appended.setdefault(field, []).append(record)
            continue
        key = field, index
        require(1 <= index <= len(base["data"][field]) and key not in edits,
                "A source inventory edit has an unknown or repeated original row.")
        edits[key] = record
    output = {}
    for field, rows in base["data"].items():
        changed = [edits.get((field, index), original) for index, original in enumerate(rows, 1)]
        output[field] = [row for row in changed if row is not None] + appended.get(field, [])
    validate(output, SCHEMAS["inventory"])
    return check(output)
