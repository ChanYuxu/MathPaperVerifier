"""Recover line positions in the statement writer's own editable draft.

No choices, coverage, declaration names or judgments are inferred here.
This transport is separate from the checked Step 4 proof handoff.
"""
from . import author_index
from ..core.contracts import digest, require
from ..core.files import inside, read_json_at


FILE = "draft-anchors.json"


def _rows(work, template):
    yield from template["proof_steps"]
    for name in ("reopened-bindings.json", "reopened-locals.json"):
        if (work/name).is_file():
            for record in read_json_at(work, name)["rows"]:
                yield from record.get("proposed",record)["steps"]


def capture(work, template):
    """Bind each old span to one actual enclosing declaration at dispatch."""
    project = inside(work,template["project"])
    names = author_index.catalogue(project)
    anchors = {}
    lines = {}
    for step in _rows(work,template):
        start, end, file = step["start_line"], step["end_line"], step["file"]
        owners = [name for name in dict.fromkeys(step["declarations"])
                  if len(found := names.get(name,())) == 1 and found[0]["file"] == file
                  and found[0]["start_line"] <= start <= end <= found[0]["end_line"]]
        if len(owners) != 1:
            continue
        owner = owners[0]
        original = names[owner][0]
        if file not in lines:
            lines[file] = inside(project,file).read_text(encoding="utf-8").splitlines()
        excerpt = lines[file][start-1:end]
        if len(excerpt) != end-start+1 or not any(line.strip() for line in excerpt):
            continue
        anchors[digest(step)] = {"owner": owner, "source": digest(original["code"]),
                                 "offset":start-original["start_line"], "lines":excerpt}
    return {"base_sha256":digest(template), "anchors":anchors}


def refresh(work, template, candidate, names, index, anchors):
    """Move only template ranges or exact re-selections. Leave explicit edits alone."""
    require(anchors["base_sha256"] == digest(template), "Stale draft location index.")
    shifted, updates = [], []
    project = inside(work,candidate["project"])
    for row in candidate["mappings"]:
        if row["node"] in index["nodes"]:
            continue
        rows = names.get(row["statement"],())
        if len(rows)!=1 or rows[0]["file"] != row["file"]:
            # An explicit physical move or overload needs a new selection.
            continue
        fresh = {key:rows[0][key] for key in ("start_line","end_line")}
        if any(row.get(k)!=v for k,v in fresh.items()):
            row.update(fresh)
            shifted.append(row["node"])
    explicit = {(r["node"],r["step"]) for r in index.get("steps",[]) if "owner" in r}
    lines = {}
    for step in candidate["proof_steps"]:
        if (step["node"],step["step"]) in explicit:
            continue
        entry = anchors["anchors"].get(digest(step))
        if not entry:
            continue
        owner, file = entry["owner"], step["file"]
        where = step["node"] + " / " + step["step"] + " in " + owner
        declarations = names.get(owner,())
        require(len(declarations)==1 and declarations[0]["file"]==file,
                "Owner missing, moved or ambiguous. Explicitly rebind " + where)
        current = declarations[0]
        if file not in lines:
            lines[file] = inside(project,file).read_text(encoding="utf-8").splitlines()
        source, old = lines[file], entry["lines"]
        if digest(current["code"]) == entry["source"]:
            # Exact same code, including any repeated lines and their order.
            candidates = [current["start_line"]+entry["offset"]]
        else:
            candidates = range(current["start_line"], current["end_line"]-len(old)+2)
        hits = [i for i in candidates if source[i-1:i-1+len(old)]==old]
        require(len(hits)==1, "Edited or ambiguous inference. Use an explicit step with a fresh anchor for " + where)
        if step["start_line"] != hits[0]:
            updates.append({"node":step["node"],"step":step["step"],"owner":owner,
                            "from":step["start_line"],"to":hits[0]})
            step.update(start_line=hits[0],end_line=hits[0]+len(old)-1)
    return {"relocated_draft_statements":shifted,"relocated_draft_steps":updates,
            "anchors_sha256":digest(anchors)}
