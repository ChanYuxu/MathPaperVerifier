"""Compare physical coverage of independently identified risks and inferences.

These are author navigation hints. A registered certificate at the same
position can have a different claim. A check at a different position can
already establish exactly the needed fact.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from itertools import accumulate

from ..core.obligations import RISK_CHECK_KINDS
from ..core.source import passage_identity


def passage_index(view):
    """Share exact coordinates for one immutable preflight, including repeated excerpts."""
    positions = {}

    def interval(span):
        offsets = span.get("offsets") or {}
        key = (span["file"], span["start_line"], span["end_line"], span["excerpt"],
               offsets.get("start"), offsets.get("end"))
        if key not in positions:
            positions[key] = passage_identity(span, view)
        return positions[key]

    return interval


def coverage_questions(inventory, census, view, *, interval=None):
    """Index actual intervals, never whole lines. Avoid a Cartesian packet."""
    interval = interval or passage_index(view)
    records = defaultdict(list)
    for node in inventory["nodes"]:
        for field in ("proof_steps", "required_checks"):
            for local in node.get(field, []):
                file, start, end = interval(local["source"])
                records[file].append((start, end, node["id"], local["id"],
                                      "step" if field == "proof_steps" else local["kind"], local.get("step")))
    index = {}
    for file, entries in records.items():
        entries.sort(key=lambda r: r[:5])
        index[file] = [e[0] for e in entries], list(accumulate((e[1] for e in entries), max)), entries
    rows = []
    for observed in census["nodes"]:
        for group in ("risks", "proof_steps"):
            for item in observed.get(group, []):
                span = item["source"]
                file, start, end = interval(span)
                starts, ends, entries = index.get(file, ([], [], []))
                kind = RISK_CHECK_KINDS.get(item.get("kind")) if group == "risks" else "proof_step"
                steps, goals, exact = [], [], []
                for i in range(bisect_right(ends, start), bisect_left(starts, end)):
                    a, b, owner, local, category, step = entries[i]
                    if b <= start:
                        continue
                    if category == "step":
                        steps.append([owner, local])
                    elif category == kind:
                        goals.append([owner, local])
                        if (a, b) == (start, end):
                            exact.append([owner, step])
                owners = {r[0] for r in steps}
                unpaired = [s for s in steps if s not in exact]
                if exact and (group == "risks" or not unpaired):
                    continue
                rows.append({"item": observed["id"], "observation": item["id"],
                             "file": file, "lines": [span["start_line"], span["end_line"]],
                             "interval": [start, end], "kind": item.get("kind", "inference"),
                             "claim": item["claim"], "compare_kind": kind, "nearby_checks": goals,
                             "unpaired_steps": unpaired, "multiple_owners": len(owners) > 1})
    # Show the author the likely gaps before long inventories of overlapping
    # clauses. Only order the questions. Never classify equivalence from IDs.
    rows.sort(key=lambda row: (row["kind"] == "inference" and bool(row["nearby_checks"]),
                               not row["multiple_owners"], row["file"], row["interval"]))
    return {"advisory_only": True, "compare": rows}
