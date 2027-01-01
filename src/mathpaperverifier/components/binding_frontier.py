"""A short list of unresolved source bindings in files the author has already started."""
from collections import defaultdict

from ..core.contracts import canonical, digest, write_json


def binding_frontier(rows,index,inventory):
    importers = defaultdict(set)
    for row in rows:
        for dependencies in row["dependencies"].values():
            for key in dependencies:
                importers[key].add(row["id"])
    files = defaultdict(list)
    batches, seen = defaultdict(dict), set()
    bound = {r["premise"] for r in index.get("premises",[]) if r.get("goals")=="all_assigned_uses"}
    inputs={n["id"]:{s["id"]:s.get("premises",[]) for s in n["proof_steps"]} for n in inventory["nodes"]}
    for row in rows:
        n=row["id"]
        for missing in row["unbound"]:
            role,key=missing["role"],missing["id"]
            step=role=="step"
            proof_step = key if step else missing.get("step")
            module = row["proof_file"] if proof_step else row["file"]
            span = (missing["file"], *missing["lines"])
            identity = (module, span, n, role, key)
            if identity in seen:
                continue
            seen.add(identity)
            # One plan per source passage, with distinct node and evidence IDs.
            # Claims and full source text remain on the board, never copied here.
            targets = batches[module].setdefault(span, {})
            targets.setdefault(n, {}).setdefault(role, []).append(key)
            if n not in index["nodes"]:
                continue
            hint = ("-- mpv:step "+n+" "+key+" <explain the inference>" if step
                    else "-- mpv:"+role+" "+key)
            files[module].append({
                "node":n,"consumers":len(importers[n]),"marker":hint,"source":[missing["file"],*missing["lines"]],
                "premises_to_check":[k for k in inputs[n].get(proof_step,[]) if k not in bound]})
    return {"advisory_only":True,"inventory_sha256":digest(inventory),
            "batches":{module:[{"source":list(span), "items":items} for span,items in sorted(groups.items())]
                       for module,groups in sorted(batches.items())},
            "files":{
        name:{"pending":len(entries),"next":sorted(entries,key=lambda e:-e["consumers"])[:5]}
        for name,entries in files.items()}}


def publish_batches(work, frontier):
    """Publish a short index and only the changed module packets."""
    def changed(path, value):
        if path.is_symlink() or not path.is_file() or path.read_bytes() != canonical(value) + b"\n":
            write_json(path, value)

    batches = {}
    for module, groups in frontier["batches"].items():
        # Never use an untrusted module name as part of an output path.
        key = "binding-" + digest(module) + ".json"
        packet = {"advisory_only": True, "module": module, "groups": groups,
                  "inventory_sha256": frontier.get("inventory_sha256")}
        changed(work / key, packet)
        batches[module] = {"file": key, "groups": len(groups), "sha256": digest(packet)}
    changed(work / "binding-frontier.json", {**frontier, "batches": batches})
