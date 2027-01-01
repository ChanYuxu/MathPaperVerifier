"""A round-trip reading can survive late discharge of its open local premises.

Only the reading is eligible. A direct review checks the actual premise
evidence, and proof review and integration retain their full context checks.
"""
from .contracts import digest
from .environment import review_inputs_match


def closed_premises(previous, current, nid):
    """Require the same checked proposition and proof, plus explicit new discharges."""
    if any(check.get("ok") is not True for check in (previous, current)):
        return None
    node = previous["node_bindings"].get(nid)
    if not node or node != current["node_bindings"].get(nid) or not node.get("proof"):
        return None
    goals = set(node["local_goals"])
    if not goals or not review_inputs_match(previous, current, nid, "backtranslation"):
        return None
    before, after = ((check.get("review_inputs") or {}).get("nodes", {}).get(nid, {})
                     for check in (previous, current))
    if (not before.get("context") or not after.get("context") or before["context"] == after["context"]
            or before.get("status") != "proved" or after.get("status") != "proved"
            or not before.get("proof") or before["proof"] != after.get("proof")
            or before.get("repairs") != {} or after.get("repairs") != {}):
        return None
    if any(not isinstance(c.get(k), list) for c in (previous, current)
           for k in ("open_contexts", "checked_certificates")):
        return None
    old = [row for row in previous["open_contexts"] if row["goal"] in goals]
    if not old or any(row["goal"] in goals for row in current["open_contexts"]):
        return None
    expected = {"context:" + r["goal"] + ":" + r["premise"] for r in old}
    if len(expected) != len(old):
        return None
    # Step 3 carries the author's principal proof fingerprint. Step 4 is
    # responsible for checking the separate node certificate against the goal.
    owned = goals | {"node:" + nid}
    prefixes = tuple("context:" + g + ":" for g in goals)

    def pairs(check):
        rows = [row for row in check["checked_certificates"]
                if row["id"] in owned or row["id"].startswith(prefixes)]
        result = {row["id"]:row for row in rows}
        if (len(result) != len(rows) or not goals <= result.keys()
                or any(row.get("outcome") != "proved" or not row.get("goal") or not row.get("proof")
                       for row in rows)):
            return {}
        return result

    original, latest = pairs(previous), pairs(current)
    if (not original or latest.keys() - original.keys() != expected
            or any(latest.get(key) != row for key, row in original.items())):
        return None
    return {"closed_uses":len(old), "discharges_sha256":digest([latest[k] for k in sorted(expected)]),
            "prior_context":before["context"], "current_context":after["context"]}


def reading_only(previous, current, nid, prior_review):
    """The caller must still compare both actual translations and their exact source."""
    if prior_review.get("verdict") != "passed" or prior_review.get("findings"):
        return None
    if any(row.get("node") == nid for row in prior_review.get("proof_assessments", [])):
        return None
    rows = [r for r in prior_review["checks"] if r["item"] == nid]
    if len(rows) != 1 or rows[0]["aspect"] != "round_trip" or rows[0]["decision"] != "consistent":
        return None
    return closed_premises(previous, current, nid)
