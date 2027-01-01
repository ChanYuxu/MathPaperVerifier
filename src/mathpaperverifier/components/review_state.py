"""A sealed, per-wave index of the old mathematical evidence.

No cache hit is a disposition. Only a previous, controller-published wave
can populate the old side. The new side, reviewer conflicts, objections,
impact and coverage are independently checked by graph_review every time.
"""
from hashlib import sha256

from ..core.contracts import canonical, digest, load_json, require, write_json, digest_without
from ..core.files import inside, file_sha256
from ..core.policy import source_offsets
from . import argument_state
from .graph_evidence import ReviewEvidence

FILE = "checks/argument-state.json"
FORMAT = "mpv-argument-state/1"


class Snapshot(ReviewEvidence):
    """Only for one immutable comparison or publication. Never shared across jobs."""

    def __init__(self, inputs):
        self.stamp = inputs_binding(inputs)
        self._files = {}
        self._statements = {}
        self._contexts = {}
        self._normalized = {}
        self._computed = {}
        self._published = {}
        self.hits = set()
        super().__init__(inputs)

    def exact_passage(self, span):
        if self.view is None:
            return super().exact_passage(span)
        f, a, b = span["file"], span["start_line"], span["end_line"]
        if f not in self._files:
            text = inside(self.view,f).read_text(encoding="utf-8")
            offsets = [0]
            for line in text.splitlines(keepends=True):
                offsets.append(offsets[-1]+len(line))
            self._files[f] = (text.splitlines(),offsets)
        lines, offsets = self._files[f]
        require(1 <= a <= b <= len(lines), "Source line range is invalid.")
        value = span["excerpt"]
        pos = span.get("offsets")
        key = (f,a,b,value,(pos["start"],pos["end"]) if pos else None)
        if key not in self.positions:
            start = offsets[a-1]+source_offsets(span,lines)["start"]
            self.positions[key] = (f,start,start+len(value))
        return self.positions[key]

    def statement(self, node):
        key = node["id"]
        if key not in self._statements:
            self._statements[key] = super().statement(node)
        return self._statements[key]

    def context(self, roots, *, additional=()):
        key = frozenset(roots).union(additional)
        if key not in self._contexts:
            self._contexts[key] = super().context(key)
        return self._contexts[key]

    def exact_evidence(self, value):
        # Memoize only the long-lived context objects. Holding the identity
        # also prevents an ephemeral Python ID from aliasing an earlier row.
        if isinstance(value,dict) and (("statements" in value and "scope" in value)
                                     or ("clauses" in value and "statement_dependencies" in value)):
            k = id(value)
            if k not in self._normalized:
                self._normalized[k] = (value,super().exact_evidence(value))
            return self._normalized[k][1]
        return super().exact_evidence(value)

    def binding(self, key, match=None, *, census_prefix=False):
        identity = (key,digest(match))
        if identity in self._published:
            self.hits.add(identity)
            return self._published[identity][int(census_prefix)]
        if identity not in self._computed:
            evidence = self.evidence_for(key,match)
            if evidence is None:
                self._computed[identity] = [None,None]
            else:
                # Exact canonical bytes for both existing edition scopes.
                # Serialize the possibly very large mathematical body once.
                start = b'{"check":'+canonical(key)+b',"edition":'
                end = b',"evidence":'+canonical(self.exact_evidence(evidence))+b'}'
                self._computed[identity] = [sha256(start+canonical(ed)+end).hexdigest()
                    for ed in (self.edition,{"intake":self.edition["intake"]})]
        return self._computed[identity][int(census_prefix)]


def inputs_binding(inputs):
    # Standalone comparisons can use unsealed projections. They are never
    # a source of persisted data, even if a caller supplies a signed parent.
    if any(not r.get("manifest",{}).get("sha256") for r in inputs.values()):
        return None
    return {k:[r.get("attempt"),r["manifest"]["sha256"]] for k,r in inputs.items()}


def observations(outcomes):
    """Index the actual session and exact match, including selected order and explanation."""
    for scope,packet in sorted(outcomes.items()):
        response = packet["candidate"]
        matches = {m["observed"]:m for m in response["matches"]}
        require(len(matches)==len(response["matches"]),"Ambiguous observation in review evidence.")
        signed = {tuple(row["key"]):row["reviewer"] for row in packet.get("retained_checks",[])}
        for check in response["checks"]:
            item,aspect = key = (check["item"],check["aspect"])
            match = matches.get(item[7:]) if aspect=="coverage" and item.startswith("census:") else None
            origin = signed.get(key,{"session":packet["session"],**packet.get("retained_from",{})})
            yield key,match,check,dict(scope=scope,reviewer=origin,decision=check["decision"],
                                      check_sha256=digest(check),match_sha256=digest(match))


def publish(work, attempt, inputs, outcomes, *, snapshot=None, parent=None, previous_facts=None):
    ev = snapshot or Snapshot(inputs)
    require(ev.stamp is not None and ev.stamp==inputs_binding(inputs) and not ev._published,
            "Only fresh evidence for the current input can be published.")
    index = argument_state.facts(ev.inventory)
    rows = []
    for key,match,check,record in observations(outcomes):
        if check["decision"] in {"valid","consistent"}:
            record["basis"] = [ev.binding(key,match,census_prefix=p) for p in (False,True)]
        rows.append([list(key),record])
    body = dict(schema=FORMAT,attempt=attempt,inputs=inputs_binding(inputs),outcomes=digest(outcomes),
                facts=argument_state.encode(index), records=rows)
    if parent:
        body["parent"] = dict(attempt=parent["attempt"], sha256=parent["sha256"])
        body["changes"] = argument_state.diff(argument_state.decode(parent["facts"]),index)
    elif previous_facts:
        # An adjudication can have a different reviewer and no ordinary index.
        # Keep source continuity only. Never import a signature over that gap.
        body["source_parent"] = previous_facts["attempt"]
        body["changes"] = argument_state.diff(previous_facts["facts"],index)
    result = {**body,"sha256":digest(body)}
    write_json(work/FILE,result)
    return result


def load(previous, inputs, snapshot):
    """Legacy or adjudication-only receipts follow the original reconstruction."""
    attempt,root,manifest,outcomes = previous
    files = manifest["files"]
    if FILE not in files:
        return None
    require(snapshot.stamp is not None and snapshot.stamp==inputs_binding(inputs)
            and not snapshot._computed and not snapshot._published,
            "Use a fresh comparison bound to the prior inputs.")
    path = inside(root,FILE)
    require(manifest["sha256"]==digest(files) and files[FILE]=={
                "sha256":file_sha256(path),"bytes":path.stat().st_size},
            "Changed graph evidence index.")
    state = load_json(path)
    require(state["schema"]==FORMAT and state["attempt"]==attempt["id"]
            and state["inputs"]==inputs_binding(inputs) and state["outcomes"]==digest(outcomes)
            and state["sha256"]==digest_without(state, "sha256"),
            "Evidence index belongs to a different wave, assignment or edition.")
    expected = list(observations(outcomes))
    require(len(state["records"])==len(expected),"Incomplete evidence index.")
    seen = set()
    signed = {}
    for (item,r),(key,match,check,record) in zip(state["records"],expected,strict=True):
        require(key not in seen and tuple(item)==key and {k:v for k,v in r.items() if k!="basis"}==record,
                "Different reviewer, judgment or witness.")
        seen.add(key)
        if check["decision"] in {"valid","consistent"}:
            require(len(r["basis"])==2 and all(x is None or isinstance(x,str) and len(x)==64 for x in r["basis"]),
                    "Invalid old evidence fingerprint.")
            signed[key,record["match_sha256"]] = r["basis"]
        else:
            require("basis" not in r,"A disputed claim cannot supply an approval.")
    # This side is only a lookup into the authenticated parent. Neither
    # author drafts nor a reader's attachments can supply cached evidence.
    snapshot._published = signed
    return state
