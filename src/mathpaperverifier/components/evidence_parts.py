"""Balance expensive certificate assignments without changing paper modules.

Only the controller owns the joined file. A proposed suffix and all local
source choices belong to one contiguous range of whole inventory items.
The ranges are scheduling units, never evidence that the mathematics passes.
"""
from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re

from ..core.batches import paper_layout
from ..core.contracts import ContractError, digest, require, write_json, digest_without, index_by_id
from ..core.files import inside


def cost(node):
    return 2 + len(node["proof_steps"]) + 2 * len(node["required_checks"])


def spread(inventory, assignments, width):
    """Use spare workers only for substantial, separable parts of a long section."""
    if len(assignments) < 2 or len(assignments) >= width:
        return assignments
    nodes = index_by_id(inventory["nodes"])
    weights = {key: cost(n) for key,n in nodes.items()}
    def size(ids):
        return sum(weights[i] for i in ids)
    def split(ids):
        total = size(ids)
        if total < 140 or len(ids) < 2:
            return None
        # Never cut a node, or the same literal statement into two assignments.
        # Prefer boundaries between independent passages when costs are close.
        spans = [digest(nodes[x]["source"]) for x in ids]
        options = []
        left = 0
        for i in range(1,len(ids)):
            left += weights[ids[i-1]]
            right = total-left
            if min(left,right) < max(48,total*.28) or set(spans[:i]) & set(spans[i:]):
                continue
            a,b = nodes[ids[i-1]],nodes[ids[i]]
            shared = a.get("proof_source") and a.get("proof_source") == b.get("proof_source")
            options.append((max(left,right)+(12 if shared else 0), i))
        return min(options)[1] if options else None

    groups = list(assignments)
    while len(groups) < width:
        for j in sorted(range(len(groups)),key=lambda k:-size(groups[k][1])):
            files, ids = groups[j]
            if len(files)==1 and (point := split(ids)):
                groups[j:j+1] = [(files,ids[:point]),(files,ids[point:])]
                break
        else:
            break
    return sorted(groups,key=lambda g:-size(g[1]))


def block(inventory, files, owners, layout):
    """Name one complete, ordered piece of a split file in the sealed plan."""
    if len(files) != 1:
        return None
    file = files[0]
    ordered = [n["id"] for n in inventory["nodes"] if layout[n["section"]]==file]
    if owners == ordered:
        return None
    require(owners and owners[0] in ordered, "Unknown section block.")
    offset = ordered.index(owners[0])
    require(ordered[offset:offset+len(owners)] == owners, "Expected a contiguous section block.")
    return {"file":file,"first":offset+1,"last":offset+len(owners),"total":len(ordered),
            "namespace":Path(file).stem+"Local"+str(offset+1).zfill(2)}


def verify_partition(inventory, plans):
    """Every original owner occurs once, even when a worker failed or abstained."""
    layout = paper_layout(inventory)
    owners = set()
    writers = defaultdict(list)
    for plan in plans:
        ids = [row["id"] for row in plan["nodes"]]
        require(len(set(ids))==len(ids) and not owners.intersection(ids)
                and digest_without(plan, "basis_sha256")==plan["basis_sha256"]
                and digest(inventory)==plan["basis"]["inventory_sha256"],
                "Overlapping or changed evidence assignment.")
        owners.update(ids)
        files = plan["editable"]
        require(set(files)=={layout[n["section"]] for n in inventory["nodes"] if n["id"] in ids}
                and len(set(files))==len(files) and block(inventory,files,ids,layout)==plan.get("block"),
                "Section block no longer matches the assigned source.")
        for file in files:
            writers[file].append(plan)
    require(owners=={n["id"] for n in inventory["nodes"]}, "Missing source owner in partition.")
    for parts in writers.values():
        if len(parts)>1:
            require(all(p.get("block") for p in parts),"Only explicit section blocks may share a module.")


class BlockConflict(ContractError):
    """A later block repeats a declaration from an earlier block of the same file."""
    def __init__(self, file, name, indices):
        super().__init__("Overlapping appended declaration: "+name+" in "+file)
        self.file, self.name, self.indices = file, name, indices


def check_separation(names, ranges):
    """Only a collision with uniquely identified origins may defer one side."""
    for name,definitions in names.items():
        if len(definitions)<2 or len({r["file"] for r in definitions})!=1:
            continue
        file = definitions[0]["file"]
        positions = ranges.get(file,[])
        if len(positions)<2:
            continue
        origins = [[i for first,last,i in positions if first<=d["start_line"]<=last] for d in definitions]
        if all(len(x)==1 for x in origins):
            owners = {x[0] for x in origins}
            ordered = [i for _,_,i in positions if i in owners]
            if len(ordered)>1 and len(owners)==len(definitions):
                raise BlockConflict(file,name,ordered[1:])


def append(project, inventory, plans, results, original, report):
    """Join independently checked extensions and translate explicit line offsets.

    A step quote still has to occur verbatim in *its own* named declaration.
    The ordinary expansion, source checks and combined build run afterwards.
    No compiled product from a worker is transferred.
    """
    verify_partition(inventory,plans)
    selected = {}
    by_file = defaultdict(list)
    for i,(plan,(worker,edits,err)) in enumerate(zip(plans,results,strict=True)):
        if err:
            continue
        require(worker.data["basis_sha256"]==plan["basis_sha256"] and set(edits)<=set(plan["editable"]),
                "Unassigned evidence proposal.")
        selected[i] = deepcopy(worker.data)
        for file,suffix in edits.items():
            require(re.fullmatch(r"PaperOrder/Section[0-9]+\.lean",file)
                    and suffix and b"\r" not in suffix.replace(b"\r\n",b""), "Invalid Lean extension.")
            suffix.decode("utf-8")
            by_file[file].append(((plan.get("block") or {}).get("first",1),i,suffix))
    moves = []
    shifts = []
    ranges = defaultdict(list)
    for file,blocks in sorted(by_file.items()):
        target = inside(project,file)
        base = target.read_bytes()
        require(sha256(base).hexdigest()==original["files"][file]["sha256"],"Changed lead text at block join.")
        lines = base.count(b"\n")
        last_line = lines + int(bool(base) and not base.endswith(b"\n"))
        offset = 0
        for order,i,suffix in sorted(blocks):
            require(base.endswith(b"\n") or suffix.startswith(b"\n"),"Append on a new complete line.")
            start = last_line + 1 + offset
            with target.open("ab") as stream:
                stream.write(suffix)
                # A fresh line between two blocks prevents command splicing.
                extra = int(len(blocks)>1 and not suffix.endswith(b"\n"))
                if extra:
                    stream.write(b"\n")
            count = suffix.count(b"\n")+extra
            stop = lines+offset+count+int(not extra and not suffix.endswith(b"\n"))
            if plans[i].get("block"):
                ranges[file].append((start,stop,i))
                moves.append(dict(file=file,assignment=plans[i]["basis_sha256"],order=order,
                                  start=start,end=stop,line_shift=offset,separator_lf=extra,
                                  sha256=sha256(suffix).hexdigest(),bytes=len(suffix)))
            if offset:
                shifts.append((i,file,last_line,offset,start,stop))
            offset += count
    if moves:
        write_json(report,{"blocks":moves,"acceptance_inherited":False})
    if shifts:
        from .author_index import _one, catalogue
        names = catalogue(project)
        check_separation(names,ranges)
        for i,file,last_line,offset,start,stop in shifts:
            for row in selected[i]["index"].get("steps",[]):
                if row.get("at_line",0)<=last_line:
                    continue
                owner = _one(names,row["owner"])
                if owner["file"] == file:
                    line = row["at_line"]+offset
                    require(start<=line<=stop and start<=owner["start_line"]<=line<=owner["end_line"],
                            "A proof anchor left its assigned block.")
                    row["at_line"] = line
    return set(by_file),[(plans[i],value) for i,value in selected.items()]


def owner_at(folder, file, line, plans, results):
    """Identify a failed block only from the actual, byte-matching full extension."""
    chunks = []
    for i,(plan,(_,edits,err)) in enumerate(zip(plans,results,strict=True)):
        if not err and file in edits:
            chunks.append(((plan.get("block") or {}).get("first",1), i, edits[file]))
    if not chunks:
        return None
    ordered = [(i,raw+(b"\n" if len(chunks)>1 and not raw.endswith(b"\n") else b""))
               for _,i,raw in sorted(chunks)]
    content = inside(folder/"project",file).read_bytes()
    suffix = b"".join(raw for _,raw in ordered)
    if not suffix or not content.endswith(suffix):
        return None
    base = content[:-len(suffix)]
    if (sha256(base).hexdigest()!=sha256(inside(folder.parent/"base",file).read_bytes()).hexdigest()
            or line<=len(base.splitlines())):
        return None
    offset = base.count(b"\n")
    for i,raw in ordered:
        offset += raw.count(b"\n")
        if line <= offset:
            return i
    if line<=len(content.splitlines())+1:
        return ordered[-1][0]
    return None
