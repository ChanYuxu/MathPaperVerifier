"""Source-only provisional graph. Never a replacement for inventory_checks or graph_review."""
from collections import defaultdict

from ..core.traversal import reachable
from ..core.contracts import digest, index_by_id, load_json, require, write_json
from ..core.files import read_json_at
from .tex_backbone import scan


def extract(root, manifest, entry=None):
    nodes, unresolved = scan(root, manifest, entry)
    return graph(nodes, "extracted", manifest["sha256"], unresolved)


def graph(nodes, state, source_hash, unresolved=()):
    from graphlib import CycleError, TopologicalSorter
    index = index_by_id(nodes)
    require(len(index) == len(nodes), "Duplicate graph identity.")
    edges = []
    sorter = TopologicalSorter()
    for key, n in index.items():
        sorter.add(key)
        for role in ("statement", "proof", "context"):
            for dep in n.get(role+"_dependencies", []):
                edges.append([dep,key,role])
                if dep in index:
                    sorter.add(key,dep)
    order, cycle = [], []
    try:
        order = list(sorter.static_order())
    except CycleError as e:
        cycle = e.args[1]
    return {"schema":"mpv-backbone/1", "source":source_hash, "state":state,
            "version":digest([source_hash, nodes]), "nodes":nodes, "edges":edges,
            "unresolved":list(unresolved), "order":order, "cycle":cycle, "approval":False}


def delta(old, new):
    """UI history only. Actual reuse requires the finer, independently checked review bindings."""
    before, after = (index_by_id(g["nodes"]) for g in (old,new))
    changed = {k for k in before.keys() & after.keys() if before[k] != after[k]}
    users = defaultdict(set)
    for a,b,_ in old["edges"]+new["edges"]:
        users[a].add(b)
    affected = reachable(set(before) ^ set(after) | changed, users.__getitem__)
    edges = [set(map(tuple,g["edges"])) for g in (old,new)]
    return {"before":old["version"], "after":new["version"], "added":sorted(after.keys()-before.keys()),
            "removed":sorted(before.keys()-after.keys()), "changed":sorted(changed),
            "added_edges":sorted(edges[1]-edges[0]), "removed_edges":sorted(edges[0]-edges[1]),
            "possibly_affected":sorted(affected)}


def save_view(run, store, completed, backbone):
    """Keep the last submitted graph visible during rework, never mark it cleared."""
    path = run / "graphs/current.json"
    if "inventory" not in completed:
        if path.is_file():
            old = load_json(path)
            return old["nodes"], {"state":"revising", "version":old["version"]}
        return backbone["nodes"], {"state":"extracted", "version":backbone["version"]}
    receipt = completed["inventory"]
    nodes = receipt["result"]["data"]["nodes"]
    return nodes, {"state":"submitted" if "graph_review" not in completed else "reviewed",
                   "attempt":receipt["attempt"], "version":digest([backbone["source"],nodes])}


def record(run, aid, nodes):
    root = run / "graphs"
    prior = load_json(root / "current.json" if (root / "current.json").exists() else root / "initial.json")
    current = graph(nodes, "submitted", prior["source"])
    current["attempt"] = aid
    current["delta"] = delta(prior,current)
    write_json(root / (aid+".json"), current)
    write_json(root / "current.json", current)
    return current["delta"]


def confirm(initial, response):
    """Structural check only. The author records a compact patch to the reference hints."""
    from copy import deepcopy
    require(isinstance(response,dict) and set(response)=={"version","main","add","remove","notes"}
            and response["version"]==initial["version"] and isinstance(response["notes"],str)
            and response["notes"].strip(), "Review the current backbone and record unresolved scope in notes.")
    rows = deepcopy(initial["nodes"])
    by_id = index_by_id(rows)
    for key in ("main","add","remove"):
        require(isinstance(response[key],list), "Expected a list of "+key)
    for key in response["main"]:
        require(isinstance(key,str) and key in by_id, "Unknown main result.")
        by_id[key]["main_result"] = True
    for change in ("remove","add"):
        for row in response[change]:
            require(isinstance(row,list) and len(row)==3 and all(isinstance(s,str) for s in row),
                    "Use [prerequisite, consumer, role].")
            a,b,role=row
            require(a in by_id and b in by_id and a!=b and role in ("statement","proof","context"),
                    "Unresolved working dependency.")
            deps=by_id[b][role+"_dependencies"]
            require((a in deps)==(change=="remove"), "Stale or duplicate working dependency.")
            (deps.remove if change=="remove" else deps.append)(a)
    result=graph(rows, "working", initial["source"], initial["unresolved"])
    result.update(notes=response["notes"], parent=initial["version"])
    return result


def author_packet(context):
    initial=load_json(context.run/"graphs/initial.json")
    require(digest(initial)==load_json(context.run/"bindings.json")["backbone"], "Working graph changed.")
    packet={k:v for k,v in initial.items() if k!="nodes"}
    packet["nodes"]=[[r["id"],r["kind"],r["label"],r["source"]["file"],r["source"]["start_line"],
                      r["printed_number"], (r["proof_source"] or {}).get("file"),
                      (r["proof_source"] or {}).get("start_line")]
                     for r in initial["nodes"]]
    packet["columns"] = ["id","kind","label","file","line","number_hint","proof_file","proof_line"]
    write_json(context.work/"backbone.json",packet)
    authority = ("Use the frozen TeX. The reading PDF is optional. "
                 if context.config.get("source_mode")=="tex" else "")
    return (authority+"Read the paper once. Before writing Lean inspect backbone.json, a provisional reference graph. "
            "Save backbone-review.json with version from the packet, main (list of main node IDs), add and remove "
            "(lists of [prerequisite ID,consumer ID,statement|proof|context]), and notes (short plan including "
            "missing definitions, cycles and uncertainty). Resolve implicit shared foundations first. "
            "Complete all substantive proofs, including unnumbered results, in this turn. "
            "Use incremental_lean_check on the entry module. The controller extracts each unambiguous "
            "-- mpv:node @label:LABEL and -- mpv:proof @label:LABEL from your Lean files. "
            "Only for unmapped items write candidate-map.json mapping each remaining backbone ID "
            "to a qualified Lean declaration or name list. Use [] to record explicitly unfinished work. "
            "Do not claim manuscript acceptance. ")


def working(run, work):
    initial=load_json(run/"graphs/initial.json")
    require(digest(initial)==load_json(run/"bindings.json")["backbone"], "Frozen backbone changed.")
    return confirm(initial,read_json_at(work, "backbone-review.json"))
