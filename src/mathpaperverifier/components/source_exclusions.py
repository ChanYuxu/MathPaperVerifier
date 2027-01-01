"""Author-selected subtraction of one exact, already registered statement.

Only the frozen source supplies the two boundaries and remaining text.
Neither overlap nor a successful split approves an exclusion.
"""
from bisect import bisect_right

from ..core.contracts import require
from ..core.files import inside
from ..core.source import passage_identity


def piece(file, text, starts, a, b):
    while a < b and text[a].isspace():
        a += 1
    while b > a and text[b-1].isspace():
        b -= 1
    if a == b:
        return None
    first = bisect_right(starts, a)
    last = bisect_right(starts, b - 1)
    origin = starts[first-1]
    return {"file": file, "start_line": first, "end_line": last,
            "offsets": {"start": a - origin, "end": b - origin}, "excerpt": text[a:b]}


def options(inventory, pending, view):
    """Only explicitly located objections sharing the statement's exact span."""
    if not inventory.get("excluded") or not view:
        return {}
    nodes = {n["id"]: n for n in inventory["nodes"]}
    choices, texts = {}, {}
    for item in pending:
        finding = item["finding"]
        owner = finding.get("node")
        if (owner not in nodes or finding.get("kind") != "inventory" or not finding.get("source")
                or finding.get("pdf_locator_parts")):
            continue
        statement = nodes[owner]["source"]
        position = passage_identity(statement, view)
        if passage_identity(finding["source"], view) != position:
            continue
        file, a, b = position
        for k, record in enumerate(inventory["excluded"], 1):
            span = record["source"]
            if span["file"] != file or span["start_line"] > statement["end_line"] or span["end_line"] < statement["start_line"]:
                continue
            _, left, right = passage_identity(span, view)
            if not left <= a < b <= right:
                continue
            if file not in texts:
                text = inside(view, file).read_text(encoding="utf-8")
                texts[file] = (text, [0, *(i+1 for i, c in enumerate(text) if c == "\n")])
            parts = [p for i,j in ((left,a),(b,right)) if (p := piece(file, *texts[file], i, j))]
            if not parts:
                continue  # Erasing an entire exclusion needs an unrestricted scope decision.
            choices.setdefault(finding["id"], {})[str(k)] = dict(previous=record, statement=statement, parts=parts)
    return choices


def select(job, base, owner, key, value, view):
    require(isinstance(value, dict) and value.keys() == {"finding", "reasons"} and
            isinstance(value["finding"], str) and isinstance(value["reasons"], list),
            "Select one exclusion finding and provide each remaining reason.")
    fid = value["finding"]
    eligible = options(base, job["pending"], view).get(fid, {}).get(key)
    require(eligible and eligible == job.get("exclusions", {}).get(fid, {}).get(key)
            and any(r["finding"]["id"] == fid and r["finding"]["node"] == owner for r in job["pending"]),
            "An exclusion must cover the exact assigned statement in the unchanged source.")
    reasons = value["reasons"]
    require(len(reasons) == len(eligible["parts"]) and all(isinstance(r, str) and r.strip() for r in reasons),
            "Explain every remaining excluded passage in order.")
    return [{"source": p, "reason": r} for p,r in zip(eligible["parts"], reasons, strict=True)]
