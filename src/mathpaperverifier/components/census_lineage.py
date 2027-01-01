"""Authenticated append-only paths between source-first readings."""
from pathlib import Path

from ..core.contracts import ContractError, digest, load_json, require
from ..core.files import inside, verify_tree
from ..core.review_reuse import sessions
from ..core.store import Store
from .census_recheck import scope_digest, validate_supplement


def _checked(store, attempt):
    record = store.committed_attempt(attempt)
    require(record and record["artifact"] == str(inside(store.run, "artifacts/"+attempt)),
            "Missing committed census link.")
    root = Path(record["artifact"])
    verify_tree(root, record["manifest"])
    context = load_json(root/"controller-context.json")
    result = record["result"]
    require(context["task"]["id"] == "independent_inventory" and
            result == load_json(root/"component-result.json") and result["outcome"] == "complete"
            and not result["synthetic"] and result["session_id"]
            and result["data"]["census_kind"] == "source-first/1", "Invalid census producer.")
    return record, context


def append_path(previous, current):
    """Validate each supplement, including intermediate readers and all origin receipts.

    A changed reference takes the separate verified_reading path. In particular
    two opposite reference edits must never look like an unchanged prefix.
    """
    try:
        store = Store(Path(current["artifact"]).parents[1])
        if not store.path.is_file():
            return ()
        child, context = _checked(store, current["attempt"])
        require(child == current, "Unexpected current census record.")
        seen, path = set(), []
        while child["attempt"] != previous["attempt"]:
            require(child["attempt"] not in seen, "Circular census provenance.")
            seen.add(child["attempt"])
            packet = load_json(Path(child["artifact"])/"census-recheck.json")
            parent, prior = _checked(store, packet["prior_attempt"])
            intake = context["inputs"]["intake"]
            assignments = [q for entry in context["context"]["rework"]
                           if (q := (entry.get("review") or {}).get("source_census_recheck"))
                           and q["previous_attempt"] == parent["attempt"]
                           and q["scope_sha256"] == packet["scope_sha256"]]
            require(assignments and all(q == assignments[0] for q in assignments),
                    "Missing or ambiguous supplement assignment.")
            scope = assignments[0]
            old, new = parent["result"], child["result"]
            require(not scope.get("reference_targets") and not packet.get("reference_targets")
                    and scope["scope_sha256"] == scope_digest(scope)
                    and packet["prior_census"] == old["data"]
                    and scope["previous_manifest"] == parent["manifest"]["sha256"]
                    and intake == prior["inputs"]["intake"] and scope["intake_sha256"] == intake["manifest_sha256"]
                    and sessions(old) <= sessions(new) and new["session_id"] not in sessions(old),
                    "Unbound or non-independent supplement.")
            validate_supplement(new["data"], scope, old)
            inherited = {r["node"]:r for r in old.get("reused_items", [])}
            expected = [inherited.get(node["id"], {
                "role":"independent_inventory", "node":node["id"], "attempt":parent["attempt"],
                "artifact_sha256":parent["manifest"]["sha256"], "session_id":old["session_id"],
                "synthetic":False, "current_binding":digest(node)}) for node in old["data"]["nodes"]]
            require(new["reused_items"] == expected, "Incomplete census origin chain.")
            path.append(child["attempt"])
            child, context = parent, prior
        require(child == previous, "Unexpected initial census record.")
        return tuple(reversed(path))
    except (ContractError, KeyError, IndexError, TypeError, OSError, ValueError):
        return ()
