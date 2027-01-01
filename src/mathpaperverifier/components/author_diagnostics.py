"""Classify located compiler messages without inferring mathematical causes."""
from collections import defaultdict
import re

HEADER = re.compile(r"^(.+?\.lean):(\d+):(\d+): error(?:\([^)]+\))?:[ \t]*(.*)")
LIMIT = re.compile(r"(?:\(deterministic\) timeout|maximum number of heartbeats|deterministic timeout)", re.I)
RULES = (
    ("limit", r"deterministic timeout|\(deterministic\) timeout|maximum number of heartbeats",
     "Isolate the expensive reduction or tactic in a small lemma. Check its inputs and simp set."),
    ("module", r"object file .* of module .* does not exist|unknown module prefix|unknown module |missing (?:olean|module)|invalid import",
     "Check the exact module in the pinned sources and compiled module directory. A tactic name is not necessarily a module. Test it in the current imports first."),
    ("tactic", r"unknown tactic|tactic .* has not been implemented",
     "Check the tactic name and its import in a minimal example before editing any downstream calculation."),
    ("syntax", r"unexpected |parse error|invalid .*notation|invalid .*syntax",
     "Fix the earliest parser or binder error before changing downstream lemmas."),
    ("name", r"unknown |invalid field|invalid dotted|invalid projection|not a field|function expected",
     "Check scope, namespace, import and receiver type against the shared declaration."),
    ("instance", r"failed to synthesize|synthesi[sz]e instance|noncomputable|depends on.*noncomputable",
     "Test the exact typeclass and computability assumptions on a small term."),
    ("cases", r"free variables|too many variables|failed to infer|don't know how to synthesize implicit|unsolved implicit",
     "Check one case with explicit binders and indices before expanding the remaining cases."),
    ("type", r"type mismatch|argument .* type|invalid constructor|invalid .*argument|invalid .*application|expected type",
     "Compare expected and inferred types, binder order and coercions at the first application."),
    ("rewrite", r"rewrite|simp|rfl|change|did not find instance of the pattern",
     "Inspect the actual goal and orientation. Test a named local rewrite before broad simplification."),
    ("goals", r"unsolved goals|omega|tactic|failed to prove|no goals",
     "Isolate the remaining case and its hypotheses. Preserve the source proof step."),
)
HINTS = {k: hint for k, _, hint in RULES}


def located(lines):
    current = None
    for line in lines:
        if m := HEADER.match(line):
            if current is not None:
                yield current
            current = {"file": m[1], "line": int(m[2]), "column": int(m[3]), "message": m[4][:300],
                       "family": next((k for k, rule, _ in RULES if re.search(rule, m[4], re.I)), "other")}
        elif re.match(r"^.+?\.lean:\d+:\d+: (?:warning|info)", line):
            if current is not None:
                yield current
            current = None
        elif current is not None and LIMIT.search(line):
            current["family"] = "limit"
    if current is not None:
        yield current


def groups(lines):
    families = defaultdict(list)
    for entry in located(lines):
        families[entry["family"]].append(entry)
    return [{"family": key, "count": len(items), "first": items[0],
             "sample_lines": list(dict.fromkeys(item["line"] for item in items))[:6],
             "hint": HINTS.get(key, "Check the full Lean diagnostic.")}
            for key, items in families.items()]
