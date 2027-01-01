"""Bound secondary judgments to their actual statement and proof interfaces.

A confirmed impact decision concerns the *current objection*. It never
replaces the earlier independent reader of the underlying mathematical fact.
"""
from collections import defaultdict

from ..core.contracts import digest, require
from .graph_delta import split_context
from .graph_author import impact_evidence

INTERFACES = ("inventory", "dependencies")


def _support(ev, key, match):
    context = split_context(ev,key,match)
    return set().union(*(set(group) for group in context[1])) if context else set()


def _local_sources(ev, key, match, node):
    """Only a unique use, or a bound census occurrence with its real goals."""
    item, aspect = key
    if aspect == "coverage" and match and match["node"] == node:
        observed = ev.observed_item(match["observed"])
        goals = [r for r in ev.nodes[node]["required_checks"] if r["id"] in match["checks"]]
        steps = {r.get("step") for r in goals}
        return [observed["source"], *(r["source"] for r in goals),
                *(r["source"] for r in ev.nodes[node]["proof_steps"] if r["id"] in steps)]
    if aspect != "dependency_role":
        return []
    refs = [ev.references[item]] if item in ev.references else ev.reference_occurrences.get(item,[])
    if len(refs)!=1 or refs[0]["node"]!=node:
        return []
    ref = refs[0]
    spans = [ref["candidate"].get("source"), ref["resolution"].get("source")]
    if item in ev.observed_references:
        spans.append(ev.observed_references[item].get("source"))
    return spans


def link(items, old, current, closure, disputed, findings, request):
    """Derive a closed parent pair from the signed prefix, before seeing answers."""
    if closure is None or not current.view or any(not f.get("source") for f in findings):
        return []
    by_key = {tuple(row["key"]):row for row in items}
    dependencies = defaultdict(list)
    owners = {}
    for row in items:
        node = row["node"]
        key = tuple(row["key"])
        if (row["mode"]!="impact" or key[1] not in {"coverage","dependency_role"}
                or row.get("research_notes") or node in disputed or node not in current.nodes
                or row.get("match") and not row.get("witness_basis")):
            continue
        if node not in owners:
            pair = [by_key.get((node,aspect)) for aspect in INTERFACES]
            # Both previously signed interfaces must still have identical
            # complete evidence. No missing, negative, disputed or edited owner.
            owners[node] = None
            if all(p and p["node"]==node and p["check"]["decision"] in {"consistent","valid"}
                   and p["binding"] and not p.get("match") for p in pair):
                covered = set().union(*(_support(current,tuple(p["key"]),None) for p in pair))
                if node in covered:
                    owners[node] = pair, covered
        if not owners[node]:
            continue
        pair, covered = owners[node]
        sources = _local_sources(current,key,row["match"],node)
        if (not sources or not all(sources)
                or any(current.intersects(span,f["source"]) for span in sources for f in findings)):
            continue
        support = _support(current,key,row["match"])
        if (node not in support or not support <= covered or support != _support(old,key,row["match"])):
            continue
        # No reader may release a deferred row through an unrelated signature.
        # An inherited open guard was already vetoed by wave_rows.
        anchors = [p["id"] for p in pair if p["mode"]=="impact"]
        if not anchors and (key in closure or support & disputed or row.get("coverage_guard")):
            continue
        row.update(mode="linked", parents=[p["id"] for p in pair], support=sorted(support),
                   compare_after_repair=not (row.get("coverage_guard") or row.get("owner_guard")))
        dependencies[node].append(row)

    scopes = []
    for node, group in sorted(dependencies.items()):
        pair, support = owners[node]
        anchors = [p["id"] for p in pair if p["mode"]=="impact"]
        scope = {"node":node, "parents":[p["id"] for p in pair], "anchors":anchors,
                 "members":[r["id"] for r in group], "challenges":sorted(support & disputed),
                 "support":sorted(set().union(*(set(r["support"]) for r in group))-{node})}
        scope["sha256"] = digest([digest(request),scope,[(r["id"],r["binding"],r["reviewer"],r["check"],
                                  r["match"],r["support"]) for r in [*pair,*group]]])
        for row in pair:
            if row["id"] in anchors:
                row["impact_scope"] = scope["sha256"]
        scopes.append(scope)
    return scopes


def scope_votes(packet,answer):
    """One affirmative signed reading per live interface, bound to its membership."""
    scopes = {n:s for s in packet.get("interfaces",[]) for n in s["anchors"]}
    votes = {}
    for vote in answer.get("covers",[]):
        require(isinstance(vote,dict) and set(vote)=={"id","sha256","reason","upstream","evidence_sha256"}
                and isinstance(vote["evidence_sha256"],str)
                and isinstance(vote["upstream"],list)
                and all(isinstance(s,str) and s.strip() for s in vote["upstream"])
                and vote["upstream"]==sorted(set(vote["upstream"]))
                and type(vote["id"]) is int and vote["id"] in scopes and vote["id"] not in votes
                and isinstance(vote["reason"],str) and vote["reason"].strip()
                and vote["sha256"]==scopes[vote["id"]]["sha256"],
                "Repeated, foreign, blank or stale interface impact vote.")
        votes[vote["id"]] = vote["reason"]
    return votes


def required_rechecks(packet, partial, replacements, votes, inputs):
    """Reconstruct current exposures. A parent signature never clears new local evidence."""
    from .graph_evidence import ReviewEvidence
    if not packet.get("interfaces"):
        require(not votes and not any(r["mode"]=="linked" for r in packet["items"]),
                "No signed interface assignment.")
        return set()
    links = [(m["observed"],m["node"]) for m in partial["matches"]]
    actual = impact_evidence(packet,partial["findings"],links,replacements)
    for vote in votes:
        require(all(vote[k]==v for k,v in actual[vote["id"]].items()),
                f"Stale effect for {vote['id']}. Check the latest findings and ownership changes.")
    prior = packet["owners"]
    ev = ReviewEvidence(inputs)
    touched = {f["node"] for f in partial["findings"]}
    owners = {**prior, **dict(links)}
    for vote in replacements:
        if vote["decision"] not in {"consistent","valid"}:
            touched.add(packet["items"][vote["id"]-1]["node"])
        if m := vote["match"]:
            owners[m["observed"]] = m["node"]
    changed = {name for k,v in owners.items() if prior.get(k)!=v for name in (prior.get(k),v) if name}
    # Additional negative readings without a corresponding declared change
    # cannot be inferred from the author's exposure list.
    unknown = set()
    for c in partial["checks"]:
        if c["decision"] in {"consistent","valid"}:
            continue
        item = c["item"]
        if item in ev.nodes:
            unknown.add(item)
        elif item.startswith("census:"):
            unknown.add(owners.get(item[7:]))
        elif item in ev.references:
            unknown.add(ev.references[item]["node"])
        elif item in ev.reference_occurrences:
            unknown.update(x["node"] for x in ev.reference_occurrences[item])
        elif item in ev.passages:
            unknown.update(u["node"] for u in ev.passages[item]["uses"])
    unknown -= touched | changed | {None}
    reopen = exceptions(packet,touched|changed,changed,{r["id"] for r in replacements},votes)
    locations = [f.get("source") for f in partial["findings"]]
    for r in packet["items"]:
        if r["mode"] not in {"linked","retain"}:
            continue
        if ({r["node"]}|set(r["support"])) & unknown:
            reopen.add(r["id"])
        if r["mode"]=="linked":
            local = _local_sources(ev,tuple(r["key"]),r["match"],r["node"])
            if not local or any(not f or any(ev.intersects(span,f) for span in local) for f in locations):
                reopen.add(r["id"])
    return reopen


def exceptions(packet, promoted, changed_owners, changed_ids, votes):
    """Only an explicit current assessment can settle an upstream impact.

    The question is about the same signed consumer, never about whether
    the newly challenged upstream assertion is itself true.
    """
    covered = {vote["id"]:vote["upstream"] for vote in votes}
    items = {r["id"]:r for r in packet["items"]}
    reopen = set()
    for scope in packet.get("interfaces",[]):
        node = scope["node"]
        parents = [items[n] for n in scope["parents"]]
        required = {r["id"] for r in parents if r["mode"]=="impact"}
        require([r["key"] for r in parents]==[[node,a] for a in INTERFACES]
                and required==set(scope["anchors"])
                and all(items[i].get("impact_scope")==scope["sha256"] for i in required),
                "An interface vote is missing its two parent bindings.")
        actual = sorted(set(scope["support"]) & (promoted | changed_owners))
        for anchor in required & covered.keys():
            require(covered[anchor]==actual,
                    f"Impact {anchor} needs a new reading against precisely these upstream nodes: {actual}")
        for n in scope["members"]:
            r = items[n]
            require(r["mode"]=="linked" and r["node"]==node and r["parents"]==scope["parents"]
                    and node in r["support"], "Mismatched dependent judgment.")
            # Any local change requires a separate answer. Upstream changes
            # require the current owner's explicit impact assessment. Even an
            # unchanged pair cannot silently absorb a new upstream objection.
            if (not required <= covered.keys() or set(scope["parents"]) & changed_ids
                    or node in promoted or (not required and set(r["support"]) & (promoted | changed_owners))):
                reopen.add(n)
    assigned = [n for s in packet.get("interfaces",[]) for n in s["members"]]
    require(len(assigned)==len(set(assigned)) and set(assigned)=={n for n,r in items.items() if r["mode"]=="linked"},
            "Incomplete or overlapping interface membership.")
    return reopen
