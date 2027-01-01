"""Reverse index from same-run Lean drafts to source-registry repair candidates.

Only registry authors see this advice. Never populate independent census
observations, dependencies, allowed inputs, or any review decision from Lean.
"""
from collections import defaultdict
from pathlib import Path
import re

from ..core.contracts import ContractError, digest, require, write_json
from ..core.files import inside, file_sha256
from ..core.policy import data, unique
from ..core.review_reuse import sessions
from ..core.store import Store
from .author_capture import _scan
from .section_statements import bound_json, reference

FILE = "lean-registry.json"
GUIDE = ("Inspect lean_registry before repairing the original passages. step_links give exact "
         "author selections, not certificates. Search hits are lexical leads only. Check the "
         "original text first. Supply missing local targets, their actual premises and allowed "
         "dependencies or explain existing coverage. Keep two uses of one fact distinct. "
         "Do not rewrite the source graph to match Lean. Do not credit any draft as a review. "
         "An unchecked step is only a candidate. In a scoped repair, use Patch.local_from_step "
         "only after confirming the exact source claim, its premises and allowed dependencies.")


def catalog(saved):
    """Index only uniquely declared, lexically usable names in the signed file list."""
    root = Path(saved["artifact"])
    candidates = defaultdict(list)
    for f in saved["result"]["data"]["files"]:
        path = f["file"]
        require(path.startswith("draft-sources/") and path.endswith(".lean"), "Unexpected Lean draft file.")
        source = inside(root,path)
        sha = file_sha256(source)
        require(sha == f["sha256"] == saved["manifest"]["files"][path]["sha256"],
                "Draft file no longer matches the published source.")
        _, starts, _, error = _scan(source.read_text(encoding="utf-8"))
        if error:
            continue
        for row in starts.values():
            candidates[row["declaration"]].append(dict(file=path.removeprefix("draft-sources/"), sha256=sha,
                start=row["start_line"], end=row["end_line"], kind=row["kind"],
                signature=row["statement"][:280]))
    return {name:rows[0] for name,rows in candidates.items() if len(rows)==1}


def search(decls, text, preferred=(), excerpt=""):
    """Advisory name search. Preserve case for single mathematical identifiers."""
    words = set(re.findall(r"[^\W\d_]+",text))
    rare = {s.lower() for s in words if len(s)>=4}
    source_words = set(re.findall(r"[^\W\d_]+",excerpt))
    symbols = {s for s in words if len(s)==1 and s not in {"a","I"}}
    head = re.match(r"\s*([A-Za-z]+)\s*\(", excerpt)
    ranked = []
    for name, decl in decls.items():
        leaf = name.split(".")[-1]
        terms = set(re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])",leaf))
        signature = decl["signature"]
        used = set(re.findall(r"[^\W\d_]+", signature))
        score = sum(min(len(s),6) for s in terms if s.lower() in rare)
        if leaf in words:
            score += 3 if len(leaf)==1 else 8
        score += 14 * sum(1 for t in terms if len(t)>=3 and t.lower() in source_words)
        if head and leaf == head[1]:
            score += 24
        if leaf in source_words and len(leaf)==1:
            score += 6
        if decl["file"] in preferred:
            score += 2
        score += 3 * min(len(used & symbols),4)
        if score > 2:
            ranked.append((-score, len(leaf), name))
    return [r[-1] for r in sorted(ranked)[:6]]


def candidates(inventory, previous, candidate, decls, findings, owners=None):
    nodes = unique(inventory["nodes"])
    old = unique(previous["nodes"])
    chosen = set(nodes) if owners is None else set(owners) & nodes.keys()
    old_premises, new_premises = (unique(i.get("premises", [])) for i in (previous,inventory))
    def citations(graph, nid, sid):
        return [r for r in graph.get("citation_uses", []) if r["node"] == nid and r.get("step") == sid]
    locations = {r["node"]:r["file"] for r in candidate["mappings"]}
    links = {(r["node"],r["step"]):r for r in candidate["proof_steps"]}
    index, missing = {}, []
    for nid in sorted(chosen & old.keys()):
        prior = unique(old[nid]["proof_steps"])
        for step in nodes[nid]["proof_steps"]:
            sid = step["id"]
            link = links.get((nid,sid))
            if (not link or prior.get(sid) != step
                    or any(pid not in new_premises or new_premises[pid] != old_premises.get(pid)
                           for pid in step["premises"])
                    or citations(previous,nid,sid) != citations(inventory,nid,sid)):
                continue
            # An inference may also cite earlier declarations outside this span.
            # Only attach the names actually located inside the reported code.
            names = [n for n in link["declarations"] if n in decls and decls[n]["file"]==link["file"]
                     and decls[n]["start"]<=link["end_line"] and decls[n]["end"]>=link["start_line"]]
            if not names:
                continue
            index[nid,sid] = names
            if not any(c.get("step")==sid for c in nodes[nid]["required_checks"]):
                missing.append(dict(node=nid,step=sid,source=step["source"],claim=step["claim"],
                                    step_links=names, premises=step["premises"]))
    groups = {}
    for f in findings:
        nid, sid = f["node"], f.get("step")
        if nid not in chosen or not f.get("source"):
            continue
        n = nodes[nid]
        target = groups.setdefault((nid,sid),dict(node=nid,step=sid,step_links=index.get((nid,sid),[]),sites=[]))
        src = f["source"]
        search_hits = []
        if not target["step_links"]:
            search_hits = search(decls, f["claim"]+" "+src["excerpt"]+" "+n["label"], [locations.get(nid)], src["excerpt"])
        target["sites"].append(dict(finding=f["id"],finding_sha256=digest(f),source=src,search_hits=search_hits,
            existing=[g["id"] for g in n["required_checks"] if (sid and g.get("step")==sid)
                      or (g["source"]["file"]==src["file"] and g["source"]["start_line"]<=src["end_line"]
                          and src["start_line"]<=g["source"]["end_line"])]))
    return dict(unchecked_steps=missing, groups=list(groups.values()))


def filtered(packet, owners):
    rows = {k:[r for r in packet[k] if r["node"] in owners] for k in ("groups","unchecked_steps")}
    names = {n for row in rows["groups"]+rows["unchecked_steps"] for n in row["step_links"]}
    names.update(n for g in rows["groups"] for site in g["sites"] for n in site["search_hits"])
    return {**packet,**rows,"declarations":{n:packet["declarations"][n] for n in sorted(names)}}


def packet(store, intake, inventory, findings, saved):
    result = saved["result"]
    require(saved == store.committed_attempt(saved["attempt"]), "Unknown Lean draft receipt.")
    draft = result["data"]
    mapping = draft.get("working_statements")
    continued = draft.get("open_continuation") or {}
    advisory = (continued.get("attempt") == saved["attempt"] and continued.get("acceptance_inherited") is False
                and draft.get("formal_author_required") and mapping and continued.get("source")==mapping["source_attempt"])
    if (not result.get("session_id") or result.get("synthetic") or result.get("origin")
            or not (draft.get("native_response_complete") or advisory) or not draft.get("available") or not mapping
            or draft.get("acceptance_inherited") is not False):
        return None
    require(bound_json(saved,"component-result.json") == result
            and draft["intake_sha256"] == intake["manifest"]["sha256"]
            and bound_json(saved,"controller-context.json")["inputs"]["intake"] == reference(intake),
            "Different source for Lean registration.")
    dispatch = bound_json(saved,"controller-context.json")
    require(dispatch["task"]["id"] in {"primary_draft","working_draft"} and draft.get("source_only"),
            "Unexpected draft author.")
    if continued:
        from .author_scope import same_author
        primary = store.committed_attempt(dispatch["inputs"]["primary_draft"]["attempt"])
        require(primary and reference(primary) == dispatch["inputs"]["primary_draft"]
                and dispatch["task"]["id"] == "working_draft"
                and dispatch["inputs"]["inventory"]["attempt"] == continued["source"]
                and dispatch["inputs"]["inventory_checks"]["attempt"] == continued["checks"]
                and same_author(primary, result.get("continuation") or {}, result["session_id"], draft["intake_sha256"]),
                "Different continuation or source scope.")
    source = store.committed_attempt(mapping["source_attempt"])
    require(source and source["manifest"]["sha256"] == mapping["source_manifest"]
            and bound_json(source,"component-result.json") == source["result"]
            and bound_json(source,"controller-context.json")["inputs"]["intake"] == reference(intake)
            and digest(source["result"]["data"]) == mapping["inventory"],"Stale source mapping.")
    candidate = bound_json(saved,mapping["candidate"])
    decls = catalog(saved)
    rows = candidates(inventory, source["result"]["data"], candidate, decls, findings)
    payload = dict(schema="mpv-lean-registration/1",advisory_only=True,acceptance_inherited=False,
        draft=reference(saved), intake=reference(intake),source=reference(source),inventory_sha256=digest(inventory),
        declarations=decls, **rows)
    return filtered(payload,{n["id"] for n in inventory["nodes"]})


def offer(context, inventory, findings, lineage):
    from .author_scope import joined_author
    store = Store(context.run)
    saved, _ = joined_author(store)
    if not saved:
        return
    # An older signed source may still guide a search when a later turn
    # yielded no files. It must never be submitted as the live checkpoint.
    if not saved["result"]["data"].get("available"):
        saved = store.completed(only={"primary_draft"}).get("primary_draft")
        if not saved:
            return
    try:
        proposal = packet(store, context.inputs["intake"], inventory, findings, saved)
    except (ContractError, KeyError, TypeError, ValueError, OSError) as error:
        context.emit("lean_registry_unavailable",{"reason":str(error)[:200]})
        return
    if proposal and (proposal["groups"] or proposal["unchecked_steps"]):
        write_json(context.work/FILE,proposal)
        lineage.update(sessions(saved["result"]))
        context.emit("lean_registry_offered",{"draft":saved["attempt"], "digest":digest(proposal),
                    "groups":len(proposal["groups"]), "unchecked_steps":len(proposal["unchecked_steps"]),
                    "acceptance_inherited":False})
