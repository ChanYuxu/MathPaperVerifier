"""Mechanical blocking paths from registered unavailable mathematical material."""
from collections import deque


def material_impacts(inventory):
    reverse = {}
    def edge(parent, child):
        reverse.setdefault(parent, []).append(child)
    for node in inventory["nodes"]:
        nid = node["id"]
        edge((nid, "statement"), (nid, "proof"))
        for dep in node["statement_dependencies"] + node["context_dependencies"]:
            edge((dep, "statement"), (nid, "statement"))
        for dep in node["proof_dependencies"]:
            edge((dep, "statement"), (nid, "proof"))
            edge((dep, "proof"), (nid, "proof"))
    result = []
    for item in inventory["materials"]:
        if item["status"] == "available":
            continue
        queue = deque([(nid, dimension, [{"node": nid, "dimension": dimension}]) for nid in item["nodes"] for dimension in item["dimensions"]])
        seen = set()
        while queue:
            nid, dimension, path = queue.popleft()
            if (nid, dimension) in seen:
                continue
            seen.add((nid, dimension))
            result.append({"material": item["id"], "node": nid, "dimension": dimension, "path": path, "reason": item["reason"]})
            for child, part in reverse.get((nid, dimension), []):
                queue.append((child, part, path + [{"node": child, "dimension": part}]))
    return result
