"""Author-only history handoff. No previous opinion in the independent reader's input."""
from ..core.contracts import digest, require
from ..core.review_findings import POSITIVES
from .repair_reading import compact


def packet(scope, feedback):
    """One source and one objection body even if a dispute touches multiple works."""
    findings = feedback["findings"]
    names = {r["id"] for r in findings}
    require(len(names) == len(findings), "Repeated finding in the history handoff.")
    targets = scope["targets"]
    linked = {key for r in targets.values() for key in r["findings"]}
    require(linked <= names, "Historical objection missing from its original review.")
    adverse = [r for r in feedback["checks"] if r["decision"] not in POSITIVES]
    return {**scope, "findings":findings,"adverse_checks":adverse,
            "also_read":sorted(names-linked),"verdict":feedback["verdict"],"reason":feedback["reason"]}


def author_view(scope, feedback):
    raw = packet(scope, feedback)
    book = compact(raw)
    return book or raw, book is not None


def compare(base, current, scope):
    """Report unchanged and changed pieces, not a semantic assessment."""
    def index(candidate):
        records = {c["id"]+"/"+p["id"]: p for c in candidate["claims"] for p in c["priors"]}
        records.update({v["id"]:v for v in candidate["comparisons"]})
        return records
    before, after = index(base), index(current)
    def changed(a,b):
        return sorted(k for k in set(a)|set(b) if k not in a or k not in b or digest(a[k])!=digest(b[k]))
    result = {}
    for k in sorted(scope["targets"]):
        result[k] = (changed(before[k],after[k]) if k in before and k in after else ["missing_or_rekeyed"])
    return {"changes":{k:v for k,v in result.items() if v},
            "unchanged":sorted(k for k,v in result.items() if not v),
            "new_or_changed_outside":sorted(k for k in before.keys()|after.keys()
               if k not in result and (k not in before or k not in after or changed(before[k],after[k]))),
            "note":"Record fields only. Address all objections including unchanged records. Document bytes, "
                   "claim-level explanations and mathematical impact require separate checks. No decision inherited."}
