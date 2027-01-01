"""Ownership and append-only theorem contracts for provisional proof authors."""
from collections import defaultdict
import re

from ..core.batches import paper_layout
from ..core.spine import layout_rows
from ..core.traversal import reachable, source_parents, walk
from ..core.contracts import digest, require, index_by_id
from ..core.files import inside, tree_manifest
from .author_compiler import CONTROLS
from .author_index import _declarations
from .author_requests import exact_imports, scope
from .working_layout import source_files

SLUG = re.compile(r"[a-z][a-z0-9-]{0,47}")
THEOREM = re.compile(r"theorem ([A-Za-z_][\w']*(?:\.[A-Za-z_][\w']*)*)\s")
UNSAFE = re.compile(r"\b(?:axiom|sorry|admit|sorryAx|native_decide|unsafe|implemented_by|run_tac|"
                    r"set_option|decreasing_by|macro|elab|postulate|opaque|import|initialize)\b|#(?:eval|check|print)")


def source_scope(inventory, ids):
    """Bind source and transitive prerequisites without pinning unrelated prose."""
    nodes = index_by_id(layout_rows(inventory))
    require(ids and len(ids) == len(set(ids)) and set(ids) <= nodes.keys(), "Unknown or duplicate owner.")
    layout = paper_layout(inventory)
    roots = [nodes[k] for k in ids]
    require(all(n["scope_role"] == "target" and n["kind"] != "definition" and n.get("proof_source")
                for n in roots), "Keep definitions, context and claims without proof spans with the lead.")
    files = {source_files(n, layout)[1] for n in roots}
    require(len(files)==1 and None not in files, "Assign exactly one actual proof section per group.")
    selected = {}
    for key in walk(ids, lambda k: source_parents(nodes[k])):
        require(key in nodes, "Unknown source prerequisite.")
        selected[key] = nodes[key]
    uses = [u for u in inventory.get("citation_uses",[]) if u["node"] in selected]
    premises = index_by_id(inventory.get("premises",[]))
    needed = [p for n in selected.values() for s in n["proof_steps"] for p in s["premises"]]
    needed.extend(key for key,p in premises.items() if p.get("node") in selected)
    needed.extend(p for u in uses for p in u["premises"])
    bound = {}
    while needed:
        ref = needed.pop()
        if ref in premises and ref not in bound:
            bound[ref] = premises[ref]
            needed.extend(bound[ref].get("dependencies",[]))
    external = {u.get("external") for u in uses}
    projection = {"nodes":selected, "files":{k:source_files(n,layout) for k,n in selected.items()},
                  "uses":uses, "premises":bound,
                  "references":[r for r in inventory.get("references",[]) if r["node"] in selected],
                  "external":[r for r in inventory.get("external_results",[]) if r["id"] in external]}
    return {"file":files.pop(), "targets":list(ids), "requires":sorted(selected.keys()-set(ids)),
            "spans":[n["proof_source"] for n in roots], "source_sha256":digest(projection),
            "items":roots, "locations":{k:source_files(nodes[k],layout) for k in ids}}


def overlap(left, right):
    for a in left:
        for b in right:
            if a["file"] != b["file"]:
                continue
            def extent(span):
                offsets = span.get("offsets") or {}
                return ((span["start_line"], offsets.get("start",0)),
                        (span["end_line"], offsets.get("end",float("inf"))))
            x,y = extent(a)
            u,v = extent(b)
            if x < v and u < y:
                return True
    return False


def conflict(a,b):
    """Read/read sharing is safe. Never authorize simultaneous read/write."""
    if (set(a["targets"]) & set(b["targets"]) or set(a["names"]) & set(b["names"])
            or overlap(a["spans"],b["spans"])):
        return "same item, proof passage or Lean name"
    if a["file"] == b["file"]:
        return "same output module"
    if (a["file"] in b["inputs"] or b["file"] in a["inputs"] or
            set(a["targets"]) & set(b["requires"]) or set(b["targets"]) & set(a["requires"])):
        return "dependent source or imported module"
    return None


def joint_file(a,b):
    """Permit disjoint, explicitly selected inference ranges in isolated copies of ONE base."""
    return bool(a.get("exact_range") and b.get("exact_range") and a["file"] == b["file"]
                and a["inputs"] == b["inputs"] and a["intake_sha256"] == b["intake_sha256"]
                and conflict(a,b) == "same output module"
                and set(a["targets"]).isdisjoint(b["requires"])
                and set(b["targets"]).isdisjoint(a["requires"]))


def inputs(project, file):
    """Take the entire local closure on uncertain imports. Pin controls too."""
    tree = tree_manifest(project)
    modules = {k[:-5].replace("/","."):k for k in tree if k.endswith(".lean") and not k.startswith("source/")}
    require(file in modules.values(), "The lead must create the proof file and its imports first.")
    needed = scope(project, modules, [file[:-5].replace("/",".")])
    return {f:tree[f] for f in sorted(set(needed.values()) | set(CONTROLS))}


def names_in(project):
    names = defaultdict(list)
    for file in tree_manifest(project):
        if file.endswith(".lean") and not file.startswith("source/"):
            for name, records in _declarations(inside(project,file).read_text()).items():
                names[name].extend([file]*len(records))
    return names


def live_imports(project,manifest):
    """Parse each file once for scheduling. Admission independently rechecks the closure."""
    from .lean import source_display_tool
    reader = source_display_tool()
    files = {p[:-5].replace("/","."):p for p in manifest
             if p.endswith(".lean") and not p.startswith("source/")}
    direct = {}
    for file in files.values():
        names = exact_imports(reader,inside(project,file).read_text())
        direct[file] = set(files.values()) if names is None else {files[n] for n in names if n in files}
    return {file: reachable([file], direct.__getitem__) for file in direct}



def proposals(inventory, *, closures=None, assigned=()):
    """Offer independent paper proofs, without guessing Lean types or readiness."""
    layout = paper_layout(inventory)
    groups = defaultdict(list)
    for n in layout_rows(inventory):
        if (n["scope_role"]=="target" and n["id"] not in assigned and n.get("proof_source")
                and n["kind"]!="definition" and (n.get("main_result") or
                n["kind"] in {"theorem","proposition","lemma","corollary"})):
            groups[source_files(n,layout)[1]].append(n["id"])
    candidates = []
    for file,ids in groups.items():
        spec = source_scope(inventory,ids)
        spec.update(names=[],inputs=(closures or {}).get(file,[file]))
        candidates.append(spec)
    suggestions = []
    for spec in sorted(candidates,key=lambda r:(len(r["requires"]),r["file"])):
        peers = [s["file"] for s in candidates if s is not spec and conflict(spec,s)]
        row = {k:spec[k] for k in ("file","targets","requires")}
        row["do_not_overlap"]=peers
        suggestions.append(row)
    # Minimizing prerequisite count alone selects common foundations that
    # exclude every other writer. Suggest a compatible set with few conflicts.
    placed = []
    for row in sorted(suggestions,key=lambda s:(len(s["do_not_overlap"]),len(s["requires"]),s["file"])):
        if not set(placed).intersection(row["do_not_overlap"]):
            placed.append(row["file"])
    return {"sections":suggestions, "independent_example":placed,
            "includes_imports":closures is not None, "advisory_only":True}


def resolve_prepared(order, source):
    """Resolve once against checked same-intake evidence, never fuzzy-match a title."""
    require(set(order) == {"file","pins","anchors","base_sha256","route"}
            and isinstance(order["anchors"],list) and order["anchors"] and isinstance(order["pins"],dict),
            "Invalid advance proof order.")
    goals = {}
    for item in order["anchors"]:
        anchor = item["anchor"]
        by_label = isinstance(anchor,str) and anchor.strip() and anchor.strip()==anchor
        require(by_label or (isinstance(anchor,list) and len(anchor) in (2,3) and isinstance(anchor[0],str)
                             and type(anchor[1]) is int and anchor[1]>0
                             and (len(anchor)==2 or type(anchor[2]) is int and anchor[2]>=anchor[1])), "Malformed proof anchor.")
        hits = []
        for n in source["result"]["data"]["nodes"]:
            span = n.get("proof_source") or {}
            location = [span.get("file"),span.get("start_line"),span.get("end_line")]
            if (n.get("tex_label")==anchor if by_label else location[:len(anchor)]==anchor):
                hits.append(n["id"])
        require(len(hits)==1 and hits[0] not in goals, "Missing, ambiguous or duplicate proof anchor.")
        goals[hits[0]] = item["header"]
    return {**order, "inventory":source["manifest"]["sha256"],"goals":goals}


def plan(project, inventory, order, intake, *, controls):
    goals, route = order["goals"], order["route"]
    require(isinstance(goals,dict) and isinstance(route,str) and route.strip(), "Missing proof headers or route.")
    spec = source_scope(inventory,list(goals))
    return seal(project, spec, order, intake, controls)


def seal(project, spec, order, intake, controls):
    goals, route = order["goals"], order["route"]
    require(isinstance(goals,dict) and isinstance(route,str) and route.strip(), "Missing proof headers or route.")
    require(spec["file"] == order["file"], "The registered proof section moved.")
    paths = inputs(project,spec["file"])
    if "anchors" in order:
        require(all(order["pins"].get(k)==r["sha256"] for k,r in paths.items() if k not in CONTROLS),
                "A prepared proof import changed. Recheck interfaces before resubmitting.")
    require(all(paths[f]==controls[f] for f in CONTROLS) and not (project/"lakefile.lean").exists(),
            "The lead's build controls changed.")
    require(paths[spec["file"]]["sha256"]==order["base_sha256"], "Edited target, prepare a fresh assignment.")
    headers, names = [], []
    for i,(key,header) in enumerate(goals.items(),1):
        require(isinstance(header,str) and header.strip()==header and ":=" not in header
                and ":" in header and "\n" not in header and "\r" not in header
                and "--" not in header and "/-" not in header and not UNSAFE.search(header),
                "Give a single theorem header without a proof, comments or commands.")
        m = THEOREM.match(header)
        require(m and re.fullmatch(r"[\w./:-]+",key), "Expected a named theorem and a safe node ID.")
        names.append(m[1])
        role = "node" if spec["locations"][key][0]==spec["file"] else "proof"
        # A subargument may have no formal node at all. Never emit a fictitious owner.
        marker = f"mpv-draft {key}" if spec.get("candidate_only") else f"mpv:{role} {key}"
        headers.append(f"\n\n-- {marker}\n{header} := by\n")
    require(len(names)==len(set(names)) and not set(names).intersection(names_in(project)),
            "A requested declaration already exists. Use or correct it instead of duplicating the proof.")
    # An unambiguous owner marker can reveal duplicated work even under a new name.
    for file in paths:
        if file.endswith(".lean"):
            text = inside(project,file).read_text()
            for key in goals:
                kinds = "proof" if spec["locations"][key][0]!=spec["file"] else "(?:node|proof)"
                require(not re.search(r"^[ \t]*--[ \t]*mpv:"+kinds+r"[ \t]+"+re.escape(key)+r"[ \t]*$",text,re.M),
                        "A Lean marker already claims this item. Verify the existing binding first.")
    if len(order.get("anchors", []))==1:
        anchor = order["anchors"][0]["anchor"]
        if isinstance(anchor,list) and len(anchor)==3:
            spec["exact_range"] = True
    spec.update(names=names, headers=headers, route=route, inputs=paths, intake_sha256=intake)
    return {**spec,"basis_sha256":digest(spec)}


def skeleton(spec):
    return "".join(header + "  -- MPV_FILL\n-- MPV_END\n" for header in spec["headers"])


def validate_suffix(base, text, spec):
    """The only writable ranges are indented tactic blocks after exact headers."""
    require(text.startswith(base), "Proof worker changed the module prefix.")
    suffix = rest = text[len(base):]
    for header in spec["headers"]:
        require(rest.startswith(header), "A frozen Lean statement or source owner changed.")
        body, end, rest = rest[len(header):].partition("\n-- MPV_END\n")
        require(end and body.strip() and "MPV_FILL" not in body and not UNSAFE.search(body)
                and all(not line.strip() or line.startswith("  ") for line in body.splitlines()),
                "Expected only an indented proof. Keep the end marker and avoid placeholders.")
    require(not rest, "Unassigned text following a proof block.")
    before, after = _declarations(base), _declarations(text)
    require(set(after) == set(before) | set(spec["names"]) and
            all(len(after[name])==len(before[name]) for name in before), "Unexpected declaration in proof.")
    for name, header in zip(spec["names"],spec["headers"],strict=True):
        found = after.get(name,[])
        require(len(found)==1 and found[0]["kind"]=="theorem" and not found[0]["placeholders"]
                and found[0]["statement"].strip()==header.splitlines()[-1].removesuffix(" := by"),
                "Unmatched or incomplete frozen theorem: "+name)
    return suffix
