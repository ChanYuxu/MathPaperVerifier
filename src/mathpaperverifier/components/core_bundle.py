"""Serial integration of independently authored inference ranges from a shared immutable base."""
from hashlib import sha256
from itertools import combinations

from ..core.contracts import require, write_json
from ..core.files import inside, read_json_at
from . import core_contract as contract


def integrate(team, members):
    if any(job.state!="ready" or not (team.orders/(job.key+".adopt.json")).is_file()
           or (team.orders/(job.key+".reclaim.json")).is_file() for job in members):
        return
    require(all(contract.joint_file(a.spec,b.spec) for a,b in combinations(members,2)),
            "Dependent or conflicting inference subproofs.")
    source = team.integration_source(members)
    members = sorted(members,key=lambda j:(j.spec["spans"][0]["file"],j.spec["spans"][0]["start_line"],j.key))
    first = members[0].spec
    file = first["file"]
    path = inside(team.project,file)
    require(path == team.project.resolve()/file,"Unexpected joint output.")
    prefix = path.read_bytes()
    require(sha256(prefix).hexdigest()==first["inputs"][file]["sha256"],"Changed shared proof base.")
    base = prefix.decode()
    receipts = []
    for job in members:
        team.verify_current(job,source)
        decision = read_json_at(team.orders, job.key+".adopt.json")
        suffix = job.suffix.encode()
        require(decision["basis_sha256"]==job.spec["basis_sha256"]
                and decision["proposal_sha256"]==sha256(suffix).hexdigest()
                and inside(job.root,"proposal.lean").read_bytes()==suffix,
                "An individually reviewed subproof changed.")
        contract.validate_suffix(base,base+job.suffix,job.spec)
        receipts.append(dict(group=job.key,targets=job.spec["targets"],**{
            name:decision[name] for name in ("basis_sha256","proposal_sha256")}))
    joined = {field:[v for j in members for v in j.spec[field]] for field in ("headers","names")}
    addition = "".join(j.suffix for j in members)
    contract.validate_suffix(base, base+addition, joined)
    expected = prefix+addition.encode()
    with path.open("a+b") as stream:
        stream.seek(0)
        require(stream.read()==prefix and not team.stop.is_set() and not team.ctx.cancelled(),
                "Joint handoff changed or cancelled.")
        stream.write(addition.encode())
        stream.flush()
        require(path.read_bytes()==expected,"Concurrent joint edit. Inspect the output.")
    write_json(members[0].root/"combined.json",dict(members=receipts,file=file,
               base_sha256=sha256(prefix).hexdigest(),combined_sha256=sha256(expected).hexdigest(),approval=False))
    for job in members:
        job.state="integrated"
    for row in receipts:
        team.ctx.emit("core_proof_integrated",{**row,"joint_file":file,"acceptance_inherited":False})
