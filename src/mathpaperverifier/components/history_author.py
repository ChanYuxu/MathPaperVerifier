"""Standalone stdlib helper. It writes ordinary indexed JSON, never a verdict of its own."""
import hashlib
import json
from pathlib import Path
import subprocess

GUIDE = """
Use from mpv_history import Review and r=Review(). Give r.check(id,decision,reason) for EACH assigned ID.
For a finding about just one prior use r.find(id, node, finding_id, claim, reach="prior", source=...).
Use an assigned prior check ID and its actual registered node. Explicitly use reach="contribution" when
the impact crosses works or is uncertain. Give the source object when available. Keep exact step= and use=
IDs when a finding points to an inference or citation occurrence. Never narrow an objection
for reuse. Keep exact printed steps, consequences and any proposed repair distinct. For other types append
the full record to r.findings. Finish with r.save(verdict,reason) to write candidate.json and run review_preflight.
"""


class Review:
    def __init__(self):
        self.root = Path(__file__).resolve().parent
        def read(name):
            return json.loads((self.root/name).read_text(encoding="utf-8"))
        self.request = read("request.json")
        index = read("review-index.json")
        shape = json.dumps(index["rows"], sort_keys=True, ensure_ascii=False, separators=(",",":")).encode()
        if (self.request["task"]["role"] != "final_review"
                or self.request["task"]["options"].get("final_part") != "literature"
                or hashlib.sha256(shape).hexdigest()!=index["sha256"]):
            raise ValueError("Select the original literature checklist.")
        self.sha = index["sha256"]
        self.rows = {r["id"]: r for r in index["rows"]}
        self.owners = read("finding-owners.json")["priors"]
        self.checks, self.findings = {}, []

    def check(self, number, decision, reason):
        if type(number)!=int or number not in self.rows or number in self.checks or not reason.strip():
            raise ValueError("Each assigned ID needs one specific independent judgment.")
        self.checks[number] = [number,decision,reason]

    def find(self, number, node, finding_id, claim, *, reach, source=None, certificate=None,
             step=None, use=None):
        row = self.rows.get(number) if type(number)==int else None
        if not row or row["aspect"] not in ("prior_proof","prior_statement","prior_publication"):
            raise ValueError("Select a check on an assigned prior use.")
        key = row["item"]
        allowed = self.owners.get(key,{})
        if len(allowed)!=1 or node not in next(iter(allowed.values())) or reach not in ("prior","contribution"):
            raise ValueError("Choose an assigned owner and explicitly state the reach of this finding.")
        if any(v is not None and (not isinstance(v, str) or not v.strip()) for v in (step, use)):
            raise ValueError("Give an explicit step or citation-use ID, or omit it.")
        if not claim.strip() or not finding_id.strip() or any(r["id"]==finding_id for r in self.findings):
            raise ValueError("Each finding needs a distinct ID and its actual grounds.")
        self.findings.append(dict(id=finding_id, node=node, claim=claim, source=source, certificate=certificate,
            contribution=next(iter(allowed)), step=step, use=use, scope="contribution", kind="literature",
            component="prior:"+key if reach=="prior" else None))

    def save(self, verdict, reason):
        missing = self.rows.keys()-self.checks.keys()
        if missing:
            raise ValueError("Missing historical judgments: "+str(sorted(missing)))
        candidate = dict(verdict=verdict,reason=reason,checklist_sha256=self.sha,findings=self.findings,
                         checks=[self.checks[i] for i in sorted(self.checks)],matches=[],
                         interface_revision_decisions=[],proof_assessments=[],repair_decisions=[])
        name = "candidate.json"
        (self.root/name).write_text(json.dumps(candidate,ensure_ascii=False),encoding="utf-8")
        subprocess.run([*self.request["review_preflight"]["command"],name],cwd=self.root,check=True)
