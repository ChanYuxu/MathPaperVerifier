"""Place intact read-only arguments together when they need the same source.

All weights are scheduling hints. No spans, readers or decisions are shared
across sessions. A final measurement uses the actual evidence selector.
"""
from collections import Counter, defaultdict

from .graph_evidence import SOURCE_FIELDS
from .graph_locality import review_load


def spans(ev, value):
    if isinstance(value, dict):
        if SOURCE_FIELDS <= value.keys():
            yield ev.exact_passage(value)
        else:
            for item in value.values():
                yield from spans(ev, item)
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from spans(ev, item)


def extent(intervals):
    end, last, total = 0, None, 0
    for filename, a, b in sorted(set(intervals)):
        if filename != last:
            last, end = filename, 0
        total += max(0, b - max(a, end))
        end = max(end, b)
    return total


def footprint(ev, anchor, keys):
    """Cheap, local estimate. Keep the exact offsets of each dependency."""
    kind, owner = anchor
    if kind == "registry" and owner in ev.nodes:
        node = ev.nodes[owner]
        yield from spans(ev, node)
        for field in ("statement_dependencies", "proof_dependencies", "context_dependencies"):
            for dep in node[field]:
                if dep in ev.nodes:
                    yield from spans(ev, ev.nodes[dep]["source"])
        for step in node["proof_steps"]:
            for pid in step["premises"]:
                yield from spans(ev, ev.premises.get(pid))
    for oid in sorted({ev.observations[item[7:]]["node"] for item, aspect in keys
                       if item.startswith("census:") and aspect == "coverage"}):
        yield from spans(ev, ev.observation_nodes[oid])


def improve(inputs, ev, clusters, groups, ceiling, read_only):
    """Minimize replicated text with bounded, deterministic local moves."""
    if not ev.view or len(groups)<2:
        return groups
    where = {key:n for n,group in enumerate(groups) for key in group}
    sites = {anchor:where[min(keys)] for anchor,keys in clusters.items()}
    load = lambda keys: review_load(keys, ev.inventory, by_id=ev.nodes)
    weights = {a:load(keys) for a,keys in clusters.items()}
    text = {a:set(footprint(ev,a,keys)) for a,keys in clusters.items()}
    copies = [Counter() for _ in groups]
    for a,n in sites.items():
        copies[n].update(text[a])
    result = [set(group) for group in groups]
    loads = list(map(load, groups))
    limit = min(ceiling, max(loads)*1.05)
    # Never split a reading. No quadratic all-pairs packing search.
    for _ in range(3):
        moved = False
        for a in sorted(sites,key=lambda a:(-weights[a],a)):
            n, keys = sites[a], clusters[a]
            if len(result[n])==len(keys) or not text[a] or a[0] not in ("registry","observation"):
                continue
            removable = sum(b-s for f,s,b in text[a] if copies[n][f,s,b]==1)
            options = []
            for j, other in enumerate(copies):
                if n==j or loads[j]+weights[a]>limit:
                    continue
                saved = removable - sum(b-s for f,s,b in text[a] if not other[f,s,b])
                if saved>0:
                    options.append((-saved,loads[j],j))
            if not options or not read_only(result[n]-keys):
                continue
            j = min(options)[2]
            if not read_only(result[j]|keys):
                continue
            copies[n].subtract(text[a])
            copies[j].update(text[a])
            result[n].difference_update(keys)
            result[j].update(keys)
            loads[n] -= weights[a]
            loads[j] += weights[a]
            sites[a] = j
            moved = True
        if not moved:
            break
    if result==groups:
        return groups
    from .graph_review import reading_packet
    def measure(partition):
        return [extent(spans(ev, reading_packet(inputs,keys))) for keys in partition]
    before, after = measure(groups), measure(result)
    return result if sum(after)<sum(before) and max(after)<=max(before)*1.05 else groups


def on_return(arguments, assigned, positions, read_only, candidates, guarded):
    """Try a balanced partition without splitting one consumer across sessions.

    The ordinary line partition often splits a previously reviewed argument
    just to make its global reader large enough to stay read-only. Keep that
    role constraint during partitioning. No changes to the evidence selector.
    """
    effects = {k:c["consequence"]["owner"] for k,c in candidates.items() if c.get("consequence")}
    pool = {n:v for n,v in assigned.items() if n.startswith("source-") and read_only(v)}
    if not effects or len(pool)<2:
        return assigned
    ev = arguments.ev
    keys = set().union(*pool.values())
    clusters = defaultdict(set)
    for k in sorted(keys):
        clusters[arguments.anchor(k)].add(k)
    # Move an entire observation tree only when all its eligible hints agree.
    for anchor, group in list(clusters.items()):
        names = {effects[k] for k in group if k in effects}
        if anchor[0]=="observation" and len(names)==1:
            clusters["registry",next(iter(names))].update(clusters.pop(anchor))
    if not len(pool)<=len(clusters)<=400:
        return assigned
    load = lambda batch: review_load(batch, ev.inventory, by_id=ev.nodes)
    peak = max(map(load,pool.values()))
    # Match the existing intact-argument bound. The separate coverage
    # duty counts towards the peak too, before and after redistribution.
    scope = ("task_scope","coverage")
    weight = (guarded+1)//2
    def burden(rows):
        return load(rows)+(weight if scope in rows else 0)
    limit = max(map(burden,pool.values()))
    footprints = {a:set(footprint(ev,a,group)) for a,group in clusters.items()}
    order = sorted(clusters, key=lambda a:(min(positions.get(k,("",0)) for k in clusters[a]),a))
    # The impact reader already has a separate list of signed decisions.
    # Reserve capacity for it. Keep its read-only contract even when the
    # local checklist alone would no longer trigger the large-reader rule.
    def eligible(rows):
        return read_only(rows) or (guarded and scope in rows)
    order.sort(key=lambda a:(a!=("coverage","task_scope"),a[0]!="coverage"))
    # Search among bounded contiguous intervals. A strict minimum on the
    # row count alone would be wrong for dedicated reference readers.
    windows = defaultdict(list)
    for i in range(len(order)):
        rows, sites, cost = set(), set(), 0
        for j in range(i,len(order)):
            batch = clusters[order[j]]
            cost += load(batch)
            if cost > peak * 1.10:
                break
            rows.update(batch)
            sites.update(footprints[order[j]])
            adjusted = cost+weight if scope in rows else cost
            if adjusted>limit:
                break
            if eligible(rows):
                windows[i].append((j+1,extent(sites),adjusted))
    states = {0:(0,0,())}
    for _ in pool:
        nxt = {}
        for i,(largest,total,cuts) in states.items():
            for end,size,cost in windows[i]:
                rank = max(largest,cost), total+size, (*cuts,end)
                if end not in nxt or rank<nxt[end]:
                    nxt[end] = rank
        states = nxt
    if len(order) not in states:
        return assigned
    cuts = (0,*states[len(order)][2])
    groups = [set().union(*(clusters[a] for a in order[i:j])) for i,j in zip(cuts,cuts[1:])]
    from .graph_review import reading_packet
    def measure(partition):
        return [extent(spans(ev, reading_packet(arguments.inputs,rows))) for rows in partition]
    def visits(partition):
        return sum(len({effects[k] for k in rows if k in effects}) for rows in partition)
    before, after = measure(pool.values()), measure(groups)
    if (sum(after)>sum(before) or max(after)>max(before) or visits(groups)>=visits(pool.values())
            or not all(map(eligible,groups)) or max(map(load,groups))>peak*1.10
            or max(map(burden,groups))>limit):
        return assigned
    return {**assigned,**dict(zip(pool,groups,strict=True))}
