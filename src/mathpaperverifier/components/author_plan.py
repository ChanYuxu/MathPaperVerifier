"""Draft scheduling hints. No compilation, review, or completion claims."""
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter

from ..core.contracts import digest
from ..core.files import inside


def shared_index(project, manifest):
    from .author_index import _declarations
    result = []
    for file in sorted(manifest):
        if file != "PaperOrder/Support.lean" and not (
                file.startswith("PaperOrder/Support/") and file.endswith(".lean")):
            continue
        declarations = _declarations(inside(project, file).read_text(encoding="utf-8"))
        result.append({"file": file, "binding": manifest[file], "entries": [
            {"name": name, "kind": row["kind"], "line": row["start_line"],
             "end": row["end_line"], "preview": (row.get("statement") or "")[:200]}
            for name, rows in declarations.items() for row in rows]})
    return result


def schedule(rows):
    """Separate the statement from its proof. Never infer new source edges."""
    index = {row["id"]: row for row in rows}
    users = defaultdict(set)
    graph = TopologicalSorter()
    tasks = {}
    missing = set()

    def add(row, phase, needs, file):
        key = phase + "/" + row["id"]
        tasks[key] = {"file": file, "requires": list(dict.fromkeys(needs))}
        graph.add(key, *tasks[key]["requires"])

    for row in rows:
        nid = row["id"]
        deps = row["dependencies"]
        needs = []
        for role in ("statement", "context", "proof"):
            for dep in deps[role]:
                if dep not in index:
                    missing.add(dep)
                if dep != nid:
                    users[dep].add(nid)
                if role != "proof":
                    needs.append("stem/" + dep)
        add(row, "stem", needs, row["file"])
        if row["kind"] != "definition" or row["steps"] or row["goals"]:
            needs = ["stem/" + nid]
            for dep in deps["proof"]:
                needs.append(("stem/" if index.get(dep, {}).get("kind") == "definition"
                              else "proof/") + dep)
            add(row, "proof", needs, row["proof_file"] or row["file"])

    shared = sorted((nid for nid in users if nid in index and
                     any(index[c]["file"] != index[nid]["file"] for c in users[nid])),
                    key=lambda nid: (-len(users[nid]), nid))
    cycle = []
    try:
        graph.prepare()
    except CycleError as error:
        cycle = error.args[1]
    waves, placed = [], set()
    while graph.is_active():
        ready = [key for key in graph.get_ready() if key in tasks]
        if not ready:
            break
        # Tasks in a file form ONE lane even when independent on paper.
        lanes = defaultdict(list)
        for key in sorted(ready, key=lambda k: (-len(users[k.split("/", 1)[1]]), k)):
            lanes[tasks[key]["file"]].append(key)
        waves.append(dict(lanes))
        graph.done(*ready)
        placed.update(ready)
    return {"shared": [{"id": nid, "owner": index[nid]["file"], "consumers": sorted(users[nid])}
                       for nid in shared],
            "waves": waves, "tasks": tasks, "cycle_example": cycle,
            "missing": sorted(missing), "blocked": sorted(tasks.keys() - placed)}


def projection(project, manifest, source, rows):
    return {"state": "candidate", "advisory_only": True, "inventory": source["attempt"],
            "inventory_sha256": source["manifest_sha256"], "project_sha256": digest(manifest),
            "support": shared_index(project, manifest), **schedule(rows)}
