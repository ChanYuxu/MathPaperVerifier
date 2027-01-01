"""Trace a returned section to a named consumer. No decision is retained here.

Previous findings can name a premise, while the owner's only negative record
is a checklist answer. Supply both. Use all registered paths in both editions,
never just the first path to a convenient explanation.
"""
from collections import defaultdict

from ..core.contracts import ContractError, digest, require
from .graph_local import Impact, footprint

EDGES = ("statement_dependencies", "proof_dependencies", "context_dependencies")


def routes(nodes, owner, contested):
    """Finite induced graph of every path to a challenge, including cycles."""
    todo, seen, reverse = [owner], set(), defaultdict(list)
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        if n not in nodes:
            return None
        seen.add(n)
        for field in EDGES:
            for parent in nodes[n][field]:
                reverse[parent].append((n, field.removesuffix("_dependencies")))
                todo.append(parent)
    roots = seen & contested
    todo, seen, edges = sorted(roots), set(), set()
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        for child, kind in reverse[n]:
            edges.add((child, kind, n))
            todo.append(child)
    return {"roots": sorted(roots), "edges": [list(e) for e in sorted(edges)]}


class Challenges:
    def __init__(self, old, new, checks, owners, origins, findings, veto, special, *, matches, forbidden, roots):
        self.old, self.new = old, new
        self.findings, self.special, self.veto = findings, special, veto
        self.cache = {}
        self.matches, self.forbidden, self.audits = matches, forbidden, None
        self.disputed = [k for k,c in checks.items() if c["decision"] not in {"consistent","valid"}]
        self.adverse = defaultdict(list)
        for k, check in sorted(checks.items()):
            if check["decision"] in {"consistent", "valid", "not_applicable"}:
                continue
            targets = {owners[k]} if owners.get(k) else {
                x["node"] for x in old.reference_occurrences.get(k[0], ())}
            for n in targets or {None}:
                self.adverse[n].append({"check": check, "origin": origins.get(k)})
        # Only a veto present before transitive propagation can be a cause.
        # Other, separately assigned findings stay in the section brief.
        self.contested = roots & set(self.adverse).union(f["node"] for f in findings)

    def trace(self, owner):
        before, after = [routes(ev.nodes, owner, self.contested) for ev in (self.old, self.new)]
        if not before or not after or not before["roots"] or not after["roots"]:
            return None
        roots = sorted(set(before["roots"]) | set(after["roots"]))
        # An unlocated adverse judgment must travel as its own signed
        # criticism. The reviewer still gets the entire section mandate.
        # Global and ownerless questions have dedicated full readings.
        unresolved = [v for n in roots for v in self.adverse.get(n, [])]
        if any(not (v["check"].get("reason") or "").strip() or
               not all((v["origin"] or {}).get(k) for k in ("attempt","artifact_sha256","session"))
               for v in unresolved):
            return None
        # If the judge is now an editor, point to the reopened question
        # only. Neither the editor's verdict nor their witness is supplied.
        unresolved = [{"item":r["check"]["item"], "aspect":r["check"]["aspect"],
                       "independent_read":digest(r)} if r["origin"]["session"] in self.forbidden else r
                      for r in unresolved]
        return dict(owner=owner, roots=roots, before=before, after=after, unresolved=unresolved)

    def separate(self, owner, item, match):
        try:
            if self.audits is None:
                names = {i:m["node"] for i,m in self.matches.items()}
                self.audits = [(ev, Impact(ev, self.findings, self.disputed, names, self.matches))
                               for ev in (self.old, self.new)]
            paths = []
            for ev, audit in self.audits:
                path = footprint(ev, owner, item, match)
                if not path or audit.collision(owner, path):
                    return None
                paths.append(path)
            return paths[0] if paths[0] == paths[1] else None
        except (KeyError, ValueError, TypeError, OSError, ContractError):
            return None

    def exact_pair(self, item, owner):
        # Pair the two registry keys only for a unique identical physical
        # citation, resolved target and role in both source inventories.
        pairs = []
        for ev in (self.old,self.new):
            links = ev.reference_occurrences.get(item, ())
            if len(links)!=1 or ev.view is None:
                return False
            ref = links[0]
            candidate, binding = ref["candidate"], ref["resolution"]
            obs = ev.observed_references[item]
            if (ref["node"]!=owner or binding.get("node")!=owner or not binding.get("source")
                    or sum(v["candidate"]["id"]==candidate["id"] for values in ev.reference_occurrences.values()
                           for v in values)!=1 or not binding.get("role") or obs.get("role")!=binding["role"]
                    or not candidate.get("target") or candidate["target"]!=obs.get("target")
                    or candidate["target"]!=binding.get("target")
                    or candidate.get("command")!=binding.get("command")
                    or not ev.exact_passage(obs["source"])==ev.exact_passage(candidate["source"])
                           ==ev.exact_passage(binding["source"])):
                return False
            pairs.append([candidate["id"],binding["target"],binding["role"],ev.exact_passage(binding["source"])])
        return pairs[0]==pairs[1]

    def propose(self, row, match, key, difference):
        if key in self.special or any(x.get("kind") for x in difference):
            return None
        targets = set(row.get("reference_owners", []))
        if row["owner"]:
            targets.add(row["owner"])
        if len(targets) != 1:
            return None
        owner, = targets
        if owner not in self.veto:
            return None
        item, aspect = key
        if aspect == "coverage" and match and match["node"] == owner:
            obs = self.old.observations[match["observed"]]
            if obs["kind"] not in {"node", "clause", "step"}:
                return None
            family = ["observation", obs["node"]]
        elif aspect in {"inventory", "dependencies"} and item == owner:
            family = ["registry", owner]
        elif aspect == "dependency_role":
            # A twin may have a different independent reading. Keep distinct
            # sites separate, including repeated citations of one theorem.
            records = self.old.reference_occurrences.get(item) or [self.old.references.get(item)]
            if len(records)!=1 or not records[0] or records[0]["node"]!=owner:
                return None
            if item in self.old.reference_occurrences and not self.exact_pair(item,owner):
                family = ["occurrence",item]
            else:
                family = ["reference", records[0]["candidate"]["id"]]
        else:
            return None
        if owner not in self.cache:
            self.cache[owner] = self.trace(owner)
        trace = self.cache[owner]
        if not trace:
            return None
        # A direct, unresolved finding on this very consumer cannot be
        # discharged by a common argument about an upstream change.
        direct = [f for f in self.findings if f["node"] == owner]
        if direct:
            if (difference or not match or not match["checks"]
                    or not all(f.get("scope")=="proof_step" and f.get("step") for f in direct)):
                return None
            support = self.separate(owner, item, match)
            if not support:
                return None
            return {**trace, "family":family, "support":support}
        return {**trace, "family": family}


def pack(groups, traces):
    """Intern shared challenges once per reader. IDs stay local to the packet."""
    negative, paths = {}, {}
    for group in groups:
        if not (trace := traces.get(group["group"])):
            continue
        refs = []
        for row in trace["unresolved"]:
            i = digest(row)
            negative.setdefault(i, {"number":len(negative)+1, **row})
            refs.append(negative[i]["number"])
        record = {k: trace[k] for k in ("owner","roots","before","after")}
        record["adverse"] = refs
        path = paths.setdefault(digest(record), {"number":len(paths)+1, **record})
        group["consequence"] = {"path":path["number"], "family":trace["family"]}
    return {"paths":list(paths.values()), "adverse":list(negative.values())} if paths else {}


def validate_answer(review, group, packet):
    answer = review.get("consequence")
    if "consequence" not in group:
        require(answer is None, "Unexpected consequence assessment.")
        return
    number = group["consequence"]["path"]
    trace = packet["paths"][number-1]
    ids = [v["id"] for v in group["items"]]
    require(answer and trace["number"] == number == answer["path"]
            and answer["owner"] == trace["owner"] and answer["roots"] == trace["roots"]
            and answer["adverse"] == trace["adverse"]
            and answer["objections"] == [f["id"] for f in group["objections"]]
            and [r["id"] for r in review["rows"]] == ids and len(ids) == len(set(ids))
            and len({r["decision"] for r in review["rows"]}) == 1
            and all(set(r)=={"id","decision"} for r in review["rows"]),
            "Reassess the exact consumer, both paths, every adverse result, objection and named ID, or use full rows.")
