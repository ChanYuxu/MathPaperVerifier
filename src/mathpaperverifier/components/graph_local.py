"""Within-theorem evidence for an independent graph adjudication.

Only signed secondary readings are candidates. A cut in the registered
argument is necessary, never sufficient: the judge must still rule out
unregistered mathematical links for this exact dispute.
"""
from collections import defaultdict

from ..core.contracts import ContractError, digest, require, index_by_id
from ..core.pdf_anchors import requested_ranges
from .graph_evidence import ReviewEvidence, proof_steps_at
from . import graph_witness

POSITIVE = {"consistent", "valid"}
PARENTS = ("inventory", "dependencies")


def _owners(ev, item, owners):
    if item in ev.nodes:
        return {item}
    if item.startswith("census:"):
        return {owners[item[7:]]} if owners.get(item[7:]) else set()
    if item in ev.references:
        return {ev.references[item]["node"]}
    if item in ev.passages:
        return {u["node"] for u in ev.passages[item]["uses"]}
    return {r["node"] for r in ev.reference_occurrences.get(item, [])}


def _sites(ev, item):
    if item in ev.references:
        return [ev.references[item]["candidate"]["source"]]
    if item in ev.reference_occurrences:
        return [r["candidate"]["source"] for r in ev.reference_occurrences[item]]
    if item.startswith("census:") and item[7:] in ev.observations:
        return [ev.observed_item(item[7:])["source"]]
    if item in ev.passages:
        return [ev.passages[item]["source"]]
    return []


def footprint(ev, node, item, match):
    """Walk backwards from this occurrence to the inputs it actually reads.

    The walk follows *producers* of premise IDs, not the order of the proof
    or the other consumers of an input. Keep every possible step at a site.
    """
    n = ev.nodes[node]
    steps = index_by_id(n["proof_steps"])
    goals = index_by_id(n["required_checks"])
    refs = ev.by_node[node]
    positions, selected, reads, upstream, uses, ref_ids = set(), set(), set(), set(), set(), set()
    pending, parents, seen = [], [], set()
    kind = "reference"
    def include(span):
        if not span:
            raise KeyError("unlocated source")
        positions.add(ev.exact_passage(span))

    def use_ref(ref):
        candidate, resolution = ref["candidate"], ref["resolution"]
        if candidate["id"] in ref_ids:
            return
        ref_ids.add(candidate["id"])
        include(candidate["source"])
        include(resolution["source"])
        upstream.update(t for t in (resolution.get("resolved_node"),resolution.get("label_owner")) if t)
        if step := resolution.get("local_step"):
            pending.append(step)
        if premise := resolution.get("local_premise"):
            parents.append(premise)
        if uid := resolution.get("use"):
            cite = ev.uses[uid]
            if cite["node"] != node:
                raise KeyError("different citation owner")
            uses.add(uid)
            parents.extend(cite["context"])
            include(cite["source"])
            if cite.get("step"):
                pending.append(cite["step"])

    if match:
        iid = match["observed"]
        kind = ev.observations[iid]["kind"]
        if kind not in ("node","clause","step") or match["node"] != node:
            return None
        src = ev.observed_item(iid)["source"]
        include(src)
        selected.update(match["checks"])
        for key in selected:
            goal = goals[key]
            include(goal["source"])
            upstream.update(goal["allowed_dependencies"])
            if goal.get("step"):
                pending.append(goal["step"])
        pending.extend(s["id"] for s in proof_steps_at(n,[src],intersects=ev.intersects))
        if kind=="step" and not pending:
            return None
    else:
        ref = ev.references[item]
        use_ref(ref)
        src = ref["candidate"]["source"]
        pending.extend(s["id"] for s in proof_steps_at(n,[src],intersects=ev.intersects))
        if ref["resolution"]["role"]=="proof" and not pending:
            return None

    # An occurrence can use an earlier producer without owning that producer's
    # correspondence. Retain this distinction when a *positive* mapping moves.
    direct = sorted(g["id"] for g in goals.values() if g["id"] in selected or
                    (kind=="reference" and g.get("step") and g["step"] in pending))
    while pending or parents:
        if parents:
            pid = parents.pop()
            if pid in reads:
                continue
            reads.add(pid)
            premise = ev.premises[pid]
            include(premise["source"])
            upstream.update(premise["dependencies"])
            if premise["node"] != node:
                upstream.add(premise["node"])
            elif premise.get("step"):
                pending.append(premise["step"])
            for origin in ev.premise_origins[pid]:
                include(origin["origin_source"])
            continue
        sid = pending.pop()
        if sid in seen:
            continue
        seen.add(sid)
        step = steps[sid]
        include(step["source"])
        parents.extend(step["premises"])
        for goal in goals.values():
            if goal.get("step")==sid:
                selected.add(goal["id"])
                include(goal["source"])
                upstream.update(goal["allowed_dependencies"])
        for ref in refs:
            if (ref["resolution"].get("local_step")==sid
                    or ev.intersects(step["source"],ref["candidate"]["source"])):
                use_ref(ref)
        for uid,cite in ev.uses.items():
            if cite["node"]==node and cite.get("step")==sid:
                uses.add(uid)
                include(cite["source"])
                parents.extend(cite["context"])
    return dict(kind=kind, site=list(ev.exact_passage(src)), direct=direct, steps=sorted(seen),
                premises=sorted(reads), checks=sorted(selected),
                occurrences=sorted(ref_ids), uses=sorted(uses), upstream=sorted(upstream-{node}),
                positions=[list(p) for p in sorted(positions)])


class Impact:
    """Exact reported sites plus explicit graph edges. Missing scope fails closed."""
    def __init__(self, ev, findings, keys, owners, matches):
        self.sites, self.steps, self.checks, self.uses = set(), set(), set(), set()
        self.blocked, self.contested = set(), set()
        self.located = defaultdict(list)
        for f in findings:
            node = f["node"]
            self.contested.add(node)
            src = f.get("source")
            if (not src or node not in ev.nodes or f.get("registry_edits") or f.get("contribution")
                    or f.get("scope") not in {"proof_step","source","statement","component","citation"}):
                self.blocked.add(node)
                continue
            self.located[node].append(f)
            if requested_ranges(f):
                # The whole mapped TeX interval is a *page* challenge, not
                # a per-use question. The original locator stays mandatory.
                continue
            self.sites.add(ev.exact_passage(src))
            if f.get("scope")=="proof_step" and not f.get("step"):
                self.blocked.add(node)
            if sid := f.get("step"):
                if not any(r["id"]==sid for r in ev.nodes[node]["proof_steps"]):
                    self.blocked.add(node)
                self.steps.add((node,sid))
            if uid := f.get("use"):
                self.uses.add(uid)
            if goal := f.get("certificate"):
                self.checks.add((node,goal))
            if comp := f.get("component"):
                candidates=[r for r in ev.nodes[node]["clauses"] if r["id"]==comp]
                if not candidates:
                    self.blocked.add(node)
                for clause in candidates:
                    self.sites.add(ev.exact_passage(clause["source"]))
                    self.checks.add((node,clause.get("check")))
        for item,aspect in keys:
            if item=="task_scope" or item.startswith("census-section:"):
                continue  # The separate whole-scope and section gates remain mandatory.
            nodes = _owners(ev,item,owners)
            self.contested.update(nodes)
            if aspect in PARENTS:
                self.blocked.update(nodes - self.located.keys())
                continue
            sites = _sites(ev,item)
            if not sites or not all(sites):
                self.blocked.update(nodes)
            self.sites.update(ev.exact_passage(s) for s in sites if s)
            if item.startswith("census:") and (m := matches.get(item[7:])):
                self.checks.update((m["node"],g) for g in m["checks"])

    def collision(self, node, path):
        if node in self.blocked:
            return "unlocated"
        # A proof-only objection at another node need not challenge the
        # result it states. Keep these names for explicit impact review.
        if set(path["upstream"]) & self.blocked:
            return "upstream"
        if any((node,k) in self.steps for k in path["steps"]):
            return "step"
        if any((node,k) in self.checks for k in path["checks"]):
            return "goal"
        if self.uses.intersection(path["uses"]):
            return "citation"
        if any(a==b and i<l and k<j for a,i,j in path["positions"] for b,k,l in self.sites):
            return "source"
        return None


def candidates(old, current, findings, targets, owners, matches, existing, refreshed=()):
    """Return potential *comparisons*. Never use the new judge's answers here."""
    from .graph_sections import _intervals, _touches
    if (not old.view or not current.view or not findings or old.inventory != current.inventory
            or old.edition["intake"] != current.edition["intake"]
            or any(not f.get("source") for f in findings)):
        return {}
    # A newly added observation can change local ownership. Only authenticated
    # census continuations arrive here. Quarantine changed sites on both sides.
    front = _intervals(current, {}, precise=True)
    names = {iid:row["node"] for iid,row in matches.items()}
    impact = Impact(current, findings, [k for k in targets if len(k)==2], names, matches)
    for iid in current.observations.keys()-old.observations.keys():
        impact.sites.add(current.exact_passage(current.observed_item(iid)["source"]))
    for item in refreshed or ():
        for ev in (old,current):
            impact.sites.add(ev.exact_passage(ev.observed_references[item]["source"]))
    # Only a real finding with a corresponding signed dispute authorizes
    # narrowing. Unexplained or ambiguous parent complaints remain fresh.
    for f in findings:
        key = tuple(f.get(k) for k in ("kind","node","scope","component","step","use","contribution"))
        if key not in targets:
            impact.blocked.add(f["node"])
    out = {}
    for key in sorted(existing-targets):
        item,aspect = key
        nid = owners.get(key)
        if (nid not in impact.located or nid in impact.blocked or aspect not in {"dependency_role","coverage"}
                or not all((nid,a) in existing for a in PARENTS)):
            continue
        match = matches.get(item[7:]) if item.startswith("census:") else None
        if not match and item not in current.references:
            continue
        if match and (not match.get("checks") or not graph_witness.authorize(old,current,match)):
            continue
        try:
            route = footprint(current,nid,item,match)
            if (not route or impact.collision(nid,route) or route != footprint(old,nid,item,match)
                    or _touches(current,current.evidence_for(key,match),front,local=True)):
                continue
        except (KeyError, ContractError):
            continue  # An unlocated producer or use is never a cut.
        # The full evidence, including all indirect context, must still be identical.
        previous = old.binding(key,match,census_prefix=True)
        if not previous or previous != current.binding(key,match,census_prefix=True):
            continue
        out[key] = dict(node=nid, binding=current.binding(key,match), path=route,
                        contested=sorted(set(route["upstream"]) & impact.contested))
    return out


def scopes(items, request, findings):
    """Bind every secondary row to its readers and its exact comparison scope."""
    grouped = defaultdict(list)
    for row in items:
        if row["mode"]=="local":
            grouped[row["node"]].append(row)
    result = []
    for node,rows in sorted(grouped.items()):
        related = {node}.union(*(set(r["support"]) for r in rows))
        record = dict(node=node,members=[r["id"] for r in rows],support=sorted(related),
                      contested=sorted({n for r in rows for n in r["contested"]}),
                      objections=[f["id"] for f in findings if f["node"] in related])
        record["sha256"] = digest([digest(request),record,rows,findings])
        result.append(record)
    return result


def locator_register(ev, findings):
    """Only exact, uniquely located, previously *typed* page objections."""
    records = defaultdict(list)
    for f in findings:
        if f.get("scope")=="source":
            records[f["node"]].append(f)
    return {node:dict(position=list(ev.exact_passage(fs[0]["source"])), prior=fs[0])
            for node,fs in records.items() if len(fs)==1 and requested_ranges(fs[0])}


def page_candidates(packet,ev,findings):
    """Offer a page link for explicit judge review. Never infer it from prose."""
    result = {}
    for node,prior in packet.get("page_objections",{}).items():
        current = [f for f in findings if f["node"]==node and f.get("scope")=="source"]
        if len(current)!=1:
            continue
        f,old = current[0],prior["prior"]
        if (not f.get("source") or f.get("kind")!="inventory" or not f.get("id")
                or any(f.get(k) for k in ("component","certificate","use","contribution","step",
                                         "registry_edits","pdf_locator_ranges","pdf_locator_parts"))
                or list(ev.exact_passage(f["source"]))!=prior["position"]):
            continue
        result[node] = f
    return result


def page_votes(packet,ev,findings,votes):
    from .graph_author import page_stamp
    require(isinstance(votes,list),"Malformed locator confirmations.")
    options = page_candidates(packet,ev,findings)
    approved = set()
    for v in votes:
        require(isinstance(v,dict) and set(v)=={"node","id","stamp","reason"} and isinstance(v["node"],str)
                and v["node"] in options and v["node"] not in approved
                and v["id"]==options[v["node"]]["id"] and isinstance(v["reason"],str) and v["reason"].strip()
                and v["stamp"]==page_stamp(packet,options[v["node"]]),"Stale or ambiguous PDF-only scope.")
        approved.add(v["node"])
    return [f for f in findings if f["node"] not in approved or f!=options[f["node"]]]


def reopen(packet, partial, replaced, inputs, pages):
    """Find hard conflicts independently of any submitted boundary assessments."""
    if not packet.get("local_scopes"):
        return set()
    ev = ReviewEvidence(inputs)
    original = packet["owners"]
    matches = {m["observed"]:m for m in partial["matches"]}
    adverse = {(r["item"],r["aspect"]) for r in partial["checks"] if r["decision"] not in POSITIVE}
    for v in replaced:
        if v["decision"] not in POSITIVE:
            adverse.add(tuple(packet["items"][v["id"]-1]["key"]))
        if m := v["match"]:
            matches[m["observed"]] = m
    names = {**original, **{i:m["node"] for i,m in matches.items()}}
    live = page_votes(packet,ev,partial["findings"],pages)
    impact = Impact(ev,live,adverse,names,matches)
    # The whole primary inventory remains adverse for a confirmed PDF finding.
    # Clear only its locator veto, never an additional unlocatable finding.
    for v in pages:
        if not any(f["node"]==v["node"] for f in live) and (v["node"],"dependencies") not in adverse:
            impact.blocked.discard(v["node"])
    # Reallocating a *positive* observation moves a correspondence, not the
    # assertion of every prerequisite. Guard the old and new allocations and
    # the actual site. Negative findings still follow the full producer path.
    moved_goals, sites, siblings = set(), set(), set()
    for iid,match in matches.items():
        if original.get(iid)==names[iid]:
            continue
        require(iid in ev.observations,"Unknown observation in a local impact review.")
        sites.add(ev.exact_passage(ev.observed_item(iid)["source"]))
        unit = ev.observations[iid]
        if unit["kind"]=="clause" and unit["mandatory"]:
            siblings.add(unit["node"])
        for owner,ids in ((original.get(iid),packet["prior_goals"].get(iid,[])),(names[iid],match["checks"])):
            moved_goals.update((owner,g) for g in ids)
    result = set()
    for r in packet["items"]:
        if r["mode"]!="local":
            continue
        path, node = r["path"],r["node"]
        file,start,end = path["site"]
        if (impact.collision(node,path)
                or any((node,g) in moved_goals for g in path["direct"])
                or any(file==src and start<hi and lo<end for src,lo,hi in sites)
                or r["match"] and ev.observations[r["match"]["observed"]]["node"] in siblings
                or (set(path["upstream"]) & impact.contested) - set(r["contested"])):
            result.add(r["id"])
    return result


def verify(packet, answer, partial, inputs, kept):
    from .graph_author import local_evidence
    scopes = {r["node"]:r for r in packet.get("local_scopes",[])}
    votes = answer.get("boundaries",[])
    require(isinstance(votes,list), "Malformed local impact answers.")
    if not scopes:
        require(not votes and not answer.get("pages") and not any(r["mode"]=="local" for r in packet["items"]), "No local assignment.")
        return
    members = [i for scope in scopes.values() for i in scope["members"]]
    require(len(scopes)==len(packet["local_scopes"]) and len(members)==len(set(members))
            and set(members)=={r["id"] for r in packet["items"] if r["mode"]=="local"}
            and all(packet["items"][i-1]["node"]==node for node,s in scopes.items() for i in s["members"]),
            "Incomplete or foreign theorem-local membership.")
    pages = answer.get("pages",[])
    require(isinstance(pages,list),"Malformed locator confirmations.")
    hard = reopen(packet,partial,answer["replace"],inputs,pages)
    actual = local_evidence(packet,partial["findings"],answer["replace"],partial["matches"],pages)
    approved = set()
    for v in votes:
        require(isinstance(v,dict) and set(v)=={"node","reason","sha256","effects","upstream"}
                and isinstance(v["node"],str) and v["node"] in scopes and v["node"] not in approved
                and isinstance(v["reason"],str) and v["reason"].strip()
                and v["upstream"]==scopes[v["node"]]["contested"]
                and v["sha256"]==scopes[v["node"]]["sha256"] and v["effects"]==actual[v["node"]],
                "Missing, duplicated, foreign or stale theorem-local review.")
        approved.add(v["node"])
    missing = hard - {v["id"] for v in answer["replace"]}
    require(not missing,"Local evidence changed. Reassess IDs individually: "+str(sorted(missing)))
    missing = [r["id"] for r in kept if r["mode"]=="local" and r["node"] not in approved]
    require(not missing,"No signed local impact. Decide these IDs individually: "+str(missing))
