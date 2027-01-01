"""Separate phase execution checkpoints from mathematical and release decisions."""
from dataclasses import dataclass

from ..core.contracts import digest, require
from ..core.files import tree_manifest


@dataclass(frozen=True)
class Boundary:
    milestone: str
    result: str
    inputs: tuple[str,...]
    outputs: tuple[str,...]

    def summary(self):
        return {"milestone":self.milestone,"result":self.result,"inputs":list(self.inputs),"outputs":list(self.outputs)}


AUTHOR = Boundary("formalization","candidate_snapshot",("frozen_source","blank_project"),
                  ("candidate.zip","declarations.json","working-graph.json","candidate-map.json"))
VERIFY = Boundary("verification","acceptance",("source","candidate_or_external_project","independent_reviews"),
                  ("assessment","per_item_evidence","machine_checks"))
PUBLISH = Boundary("delivery","delivery",("verified_snapshot","examined_report_draft"),
                   ("report.html","lean-project.zip","verification.zip","release.json"))
BOUNDARIES={b.milestone:b for b in (AUTHOR,VERIFY,PUBLISH)}


def describe(completed, milestone):
    field=BOUNDARIES[milestone].result
    if field not in completed:
        return None
    entry=completed[field]
    value=entry["result"]["data"]
    result={"until":milestone,"attempt":entry["attempt"],"evidence":entry["manifest"]["sha256"]}
    if milestone=="formalization":
        # The phase can stop on a partial result, but can never award clearance.
        result.update(status=value["status"], ready=value["status"]=="candidate_complete",
                      review_inherited=False, uncovered=value.get("coverage",{}).get("unmatched",[]))
    elif milestone=="verification":
        result.update(status=value["status"],ready=True, human_review=value.get("human_review","pending"))
    else:
        result.update(status=value["acceptance"],ready=value.get("display")=="passed")
    return result


def transition(completed,mode):
    """Outline what has been reached. A partial handoff remains visible even after later repair."""
    return {milestone:row for milestone in BOUNDARIES
            if not (milestone=="formalization" and mode=="external") and (row:=describe(completed,milestone))}


def source_changes(first, last):
    select=lambda files:{k:v["sha256"] for k,v in files.items() if k.endswith(".lean")}
    a,b=select(first),select(last)
    return {"new":sorted(b.keys()-a.keys()),"deleted":sorted(a.keys()-b.keys()),
            "changed":sorted(k for k in a.keys()&b.keys() if a[k]!=b[k]),
            "original":digest(a),"current":digest(b),"lean_sources_unchanged":a==b}


def compare_candidates(saved, current):
    if "candidate_snapshot" not in saved or current is None:
        return {}
    from ..core.policy import data, payload_path
    initial=data(saved,"candidate_snapshot")
    if not initial.get("project"):
        return {"candidate_status":initial["status"],"comparison":"unavailable"}
    first=tree_manifest(payload_path(saved,"candidate_snapshot",initial["project"]))
    require(digest(first)==initial["manifest"],"The submitted Lean candidate has changed.")
    return {"external":initial["external"],"candidate_status":initial["status"],
            "candidate_manifest":initial["manifest"],"acceptance_inherited":False,
            **source_changes(first,tree_manifest(current))}
