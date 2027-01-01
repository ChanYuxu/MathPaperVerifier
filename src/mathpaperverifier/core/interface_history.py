"""Before/after compiler evidence for interface rework, without inventing repairs."""
from pathlib import Path
import json

from .contracts import digest, load_json, require, index_by_id
from .files import inside, verify_tree, file_sha256
from .policy import data
from .revision import node_fingerprints
from .store import Store, decode_result


def packet_field(packet, field, artifact=None):
    """Read one lossless compiler field, validating any detached expression.

    Old receipts embed the expression; compact receipts keep its exact JSON
    bytes under the compiler artifact. Neither absence nor corruption is an
    empty definition body or an assertion about mathematical equivalence.
    """
    reference = packet.get(field + "_ref")
    require((field in packet) != (reference is not None),
            f"Compiler packet needs exactly one {field} value or bound attachment.")
    if reference is None:
        return packet[field]
    require(artifact is not None, f"Compiler attachment for {field} has no frozen artifact root.")
    path = inside(Path(artifact), reference["file"])
    require(file_sha256(path) == reference["sha256"],
            f"Compiler attachment hash differs for {field}.")
    return load_json(path)


def evidence(saved, nid):
    value = saved["result"]["data"]
    packet = value.get("lean_packet", {}).get("nodes", {}).get(nid)
    binding = value.get("node_bindings", {}).get(nid)
    if not packet or not binding:
        return None
    return {"attempt": saved["attempt"], "manifest_sha256": saved["manifest"]["sha256"],
            "declaration": packet["statement"],
            "type": packet_field(packet, "type", saved.get("artifact")),
            "code": packet_field(packet, "lean", saved.get("artifact")),
            "definition_body": packet_field(packet, "body", saved.get("artifact")),
            "statement_binding": binding["statement"], "code_binding": binding["statement_code"]}


def local_goal_locations(saved, catalogues):
    attempt = saved["attempt"]
    if attempt in catalogues:
        return catalogues[attempt]
    relative = saved["result"]["data"].get("catalogue_file")
    recorded = saved["manifest"]["files"].get(relative)
    locations = {}
    if recorded and saved.get("artifact"):
        path = inside(Path(saved["artifact"]), relative)
        if path.is_file():
            require(file_sha256(path) == recorded["sha256"],
                    "Historical local-goal catalogue changed.")
            for row in load_json(path)["declarations"]:
                span = row.get("source_range")
                if row.get("source_file") and span:
                    locations[row["lean_name"]] = {"file": row["source_file"], "start_line": span[0],
                                                   "end_line": span[2] - (span[3] == 0)}
    catalogues[attempt] = locations
    return locations


def local_goal_snapshot(saved, iid, binding, catalogues):
    if binding is None:
        return None
    packet = saved["result"]["data"]["lean_packet"]["local_goals"].get(iid)
    require(packet and packet["goal"] == binding["goal"], f"Historical Lean target binding differs for {iid}.")
    artifact = saved.get("artifact")
    return {"attempt": saved["attempt"], "declaration": packet["goal"],
            "type": packet_field(packet, "type", artifact), "code": packet_field(packet, "lean", artifact),
            "definition_body": packet_field(packet, "body", artifact), "signature": binding["signature"],
            "location": local_goal_locations(saved, catalogues).get(packet["goal"])}


def build_history(run, inventory):
    store = Store(run)
    current_jobs = store.jobs(with_results=False)
    current = store.completed(only={row["id"] for row in current_jobs if "/statement_check:" in row["id"]})
    after = {nid: current[row["id"]] for row in current_jobs if row["id"] in current
             for nid in current[row["id"]]["result"]["data"].get("node_bindings", {})}
    # Read only interface attempts, never all full-project compiler catalogues.
    with store.transaction() as db:
        records = [dict(row) for row in db.execute("SELECT id,job,result,artifact,artifact_manifest FROM attempts WHERE artifact IS NOT NULL AND state='done' AND job LIKE 'node/%/statement_check:%' ORDER BY started,id")]
        reviews = [dict(row) for row in db.execute("SELECT id,result,artifact,artifact_manifest FROM attempts WHERE artifact IS NOT NULL AND job LIKE 'node/%/statement_review:%' AND state IN ('done','needs_revision') ORDER BY started,id")]
    old = []
    for row in records:
        saved = {"result": decode_result(row["result"]), "artifact": str(run / row["artifact"]),
                 "manifest": json.loads(row["artifact_manifest"]), "attempt": row["id"]}
        for nid in saved["result"]["data"].get("node_bindings", {}):
            old.append((nid, saved, False, "current_run"))
    from ..components.revision import baseline
    prior = baseline(run)
    if prior and prior["policy"] == "mpv-paper/2":
        old_nodes = index_by_id(prior["inventory"]["nodes"])
        new_nodes = index_by_id(inventory["nodes"])
        # Select the latest integrated old interface, avoiding repeated aliases.
        previous = next((prior["records"][key] for key in ("citation_checks", "proof_checks", "interface_checks") if key in prior["records"]), None)
        if previous:
            compiler = prior.get("compiler_evidence")
            if compiler and prior["records"][compiler["record"]]["attempt"] == previous["attempt"]:
                previous = {**previous, "artifact": str(inside(run / "inputs/baseline", compiler["artifact"]))}
            for nid in previous["result"]["data"].get("node_bindings", {}):
                if nid in old_nodes and nid in new_nodes:
                    changed = node_fingerprints(old_nodes[nid], prior["inventory"])["statement"] != node_fingerprints(new_nodes[nid], inventory)["statement"]
                    old.append((nid, previous, changed, "baseline"))
    result, catalogues = [], {}
    for nid, saved, source_changed, origin in old:
        if nid not in after or saved["attempt"] == after[nid]["attempt"]:
            continue
        before_binding = saved["result"]["data"]["node_bindings"][nid]
        after_binding = after[nid]["result"]["data"]["node_bindings"][nid]
        previous_goals = before_binding.get("local_goals", {})
        current_goals = after_binding.get("local_goals", {})
        changed_goals = sorted(iid for iid in previous_goals.keys() | current_goals.keys()
                               if previous_goals.get(iid) != current_goals.get(iid))
        if not changed_goals and all(before_binding[key] == after_binding[key] for key in ("statement", "statement_code")):
            continue
        before, actual = evidence(saved, nid), evidence(after[nid], nid)
        if not before or not actual:
            continue
        if origin == "current_run":
            verify_tree(Path(saved["artifact"]), saved["manifest"])
        goals = [{"id": iid, "before": local_goal_snapshot(saved, iid, previous_goals.get(iid), catalogues),
                  "after": local_goal_snapshot(after[nid], iid, current_goals.get(iid), catalogues)}
                 for iid in changed_goals]
        remarks = []
        for row in reviews if origin == "current_run" else []:
            path = run / row["artifact"]
            context = load_json(path / "controller-context.json")
            if any(item["attempt"] == saved["attempt"] for item in context["inputs"].values()):
                manifest = json.loads(row["artifact_manifest"]); verify_tree(path, manifest)
                review = decode_result(row["result"])
                remarks.append({"attempt": row["id"], "session_id": review["session_id"], "verdict": review["data"].get("verdict"),
                                "checks": review["data"].get("checks", []), "manifest_sha256": manifest["sha256"]})
        result.append({"id": digest([nid, before["attempt"], actual["attempt"]])[:24], "node": nid,
                       "part": "definition" if next(node for node in inventory["nodes"] if node["id"] == nid)["kind"] == "definition" else "statement",
                       "origin": origin, "source_changed": source_changed, "before": before, "after": actual, "local_goals": goals,
                       "previous_reviews": remarks, "mathematical_classification": "requires_independent_review",
                       "original_manuscript_error_inferred": False})
    return result
