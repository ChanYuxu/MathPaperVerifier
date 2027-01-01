"""Small readable packets backed by lossless compiler-expression attachments."""
from hashlib import sha256
import gzip
import shutil
from pathlib import Path

from ..core.contracts import canonical, digest, load_json, require, write_json
from ..core.files import file_binding, inside, snapshot_copy, file_sha256

INLINE_BYTES = 4_096
PACKED_TYPE_BYTES = 256 * 1024


def dependency_focus(role, assigned, inputs):
    """Index the assigned paths once. Back-translation and source-only workers never receive this join."""
    from ..core.fidelity import DIFFERENCES, interface_edges
    from ..core.policy import data
    key = {"proof_review": "proof_checks", "statement_review": "interface_checks"}.get(role)
    if not key or key not in inputs or not any(aspect in DIFFERENCES for _, aspect in assigned):
        return None
    inventory = data(inputs, "inventory")
    checked = data(inputs, key)
    targets, paths, passages = {}, {}, {}
    locations = {}
    numbers = {row: index for index, row in enumerate(sorted(assigned), 1)}

    def passage(source):
        name = digest(source)
        if name not in passages:
            passages[name] = len(passages) + 1, source
        return passages[name][0]

    def path_index(path):
        return paths.setdefault(tuple(path), len(paths) + 1)

    def brief(edge):
        detail = edge.get("alignment", edge)
        witnesses = {k: path_index(path) for k, path in detail.get("paths", {}).items()}
        for k in ("path", "type_or_combined_path", "owner_path"):
            if edge.get(k):
                witnesses[k] = path_index(edge[k])
        return [detail.get("expected", edge.get("roles")), edge.get("status"), detail.get("issues", []),
                witnesses, edge.get("owner")]

    for node in inventory["nodes"]:
        nid = node["id"]
        locations[nid] = node["source"]
        if role == "statement_review":
            groups = [(nid, "statement_dependency_difference", interface_edges(checked, nid), node["source"])]
        else:
            groups = [(nid, "dependency_difference", checked.get("source_dependency_comparison", {}).get(nid, {}),
                       node.get("proof_source") or node["source"])]
            for step in node["proof_steps"]:
                step_id = nid + "/" + step["id"]
                groups.append((step_id, "step_dependency_difference",
                               checked.get("step_dependency_comparison", {}).get(step_id, {}), step["source"]))
        for owner, aspect, edges, source in groups:
            for dep, edge in edges.items():
                item = owner + "/" + dep
                if (item, aspect) in assigned:
                    group = targets.setdefault((owner, aspect), {"owner": nid, "aspect": aspect,
                                                                 "source": passage(source), "edges": {}})
                    group["edges"][dep] = [numbers[item, aspect], *brief(edge)]
    used = {key for target in targets.values() for key in (*target["edges"], target["owner"])}
    return {"snapshot": checked.get("dependency_receipt"),
            "edge_columns": ["check_id", "expected", "status", "issues", "path_ids", "step_owner"],
            "groups": [
                {"item_prefix": owner, **group} for (owner, _), group in targets.items()],
            "statements": {nid: passage(source) for nid, source in locations.items() if nid in used},
            "passages": {str(i): text for i, text in passages.values()},
            "paths": {str(i): list(path) for path, i in paths.items()}}


def _attachment(directory, item, encoded, packets, *, pack=False):
    """Current compiler bytes are authoritative. Share blocks only for byte-identical files."""
    packed = gzip.compress(encoded + b"\n", compresslevel=1, mtime=0) if pack else None
    relative = "lean-bodies/" + sha256(encoded).hexdigest() + (".json.gz" if packed else ".json")
    path = directory / relative
    checksum = sha256(encoded)
    checksum.update(b"\n")
    expected = sha256(packed).hexdigest() if packed else checksum.hexdigest()
    if not path.exists():
        for packet in packets:
            entry = packet.get("manifest",{}).get("files",{}).get(relative)
            if not entry or entry["sha256"] != expected:
                continue
            origin = inside(Path(packet["artifact"]),relative)
            require(file_sha256(origin) == expected, "Changed compiler attachment.")
            path.parent.mkdir(parents=True, exist_ok=True)
            snapshot_copy(origin, path)
            break
        else:
            if packed:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as stream:
                    stream.write(packed)
            else:
                write_json(path, item)
    require(file_sha256(inside(directory,relative)) == expected,
            "Compiler attachment differs from the current extraction.")
    return {"file":relative,"sha256":expected}


def compact(value, directory, *, threshold=INLINE_BYTES, packets=()):
    if isinstance(value, list):
        return [compact(row, directory, threshold=threshold,packets=packets) for row in value]
    if not isinstance(value, dict):
        return value
    output = {}
    for key, item in value.items():
        # Keep ordinary source, types and small bodies directly readable. Large
        # elaborated trees are still available verbatim, individually addressable.
        if ((isinstance(item, (str, list)) or key in {"body_archive", "body_expr_archive"})
                and len(encoded := canonical(item)) > threshold):
            output[key + "_ref"] = _attachment(directory,item,encoded,packets,
                pack=key == "type" and isinstance(item, str) and len(encoded) >= PACKED_TYPE_BYTES)
            del encoded
        else:
            output[key] = compact(item, directory, threshold=threshold,packets=packets)
    return output


def worker_view(result, targets=None):
    """Remove repeated fingerprint vectors from the default reading view.

    The caller supplies the full immutable result path beside this view. Actual
    typed Lean, mappings, obligations and review evidence remain in the view.
    """
    from copy import deepcopy
    value = deepcopy(result)
    data = value["data"]
    if not data.get("ok") or "catalogue_file" not in data:
        return value
    if targets is not None:
        from ..core.policy import selected_interface_packet

        data["lean_packet"] = selected_interface_packet(data, targets)
        selected = set(targets)
        data["node_bindings"] = {nid: row for nid, row in data["node_bindings"].items() if nid in selected}
        data["mappings"] = [row for row in data["mappings"] if row["node"] in selected]
        for field in ("proof_steps", "proof_step_bindings"):
            data[field] = [row for row in data[field] if row["node"] in selected]
        steps = {row["node"] + "/" + row["step"] for row in data["proof_steps"]}
        for field, keys in (("source_dependency_comparison", selected), ("step_dependency_comparison", steps),
                            ("local_bindings", data["lean_packet"]["local_goals"])):
            data[field] = {iid: row for iid, row in data[field].items() if iid in keys}
        goals = set(data["lean_packet"]["local_goals"])
        data["open_contexts"] = [row for row in data.get("open_contexts", []) if row["goal"] in goals]
    for container in (data, data.get("lean_packet", {})):
        signature = container.get("signature")
        if signature:
            container["signature"] = signature_view(signature)
    proof = data.get("proof_binding")
    if proof and "declarations" in proof:
        proof["declaration_count"] = len(proof.pop("declarations"))
    if "proof_environment" in data:
        data["proof_environment"] = {"sha256": digest(data["proof_environment"]), "import_count": len(data["proof_environment"])}
    return value


def source_review_view(result, targets):
    """Keep assigned source records and explicit pointers to their prerequisites."""
    inventory = result["data"]
    wanted = set(targets)
    selected = [node for node in inventory["nodes"] if node["id"] in wanted]
    prerequisites = {dep for node in selected for dep in
                     node["statement_dependencies"] + node["proof_dependencies"] + node["context_dependencies"]} - wanted
    uses = [row for row in inventory["citation_uses"] if row["node"] in wanted]
    external = {row["external"] for row in uses}
    premises = {pid for node in selected for step in node["proof_steps"] for pid in step["premises"]}
    premises.update(pid for row in uses for pid in row["context"])
    view = {**inventory, "nodes": selected,
            "prerequisite_index": [{key: node[key] for key in ("id", "label", "kind", "source")}
                                   for node in inventory["nodes"] if node["id"] in prerequisites],
            "citation_uses": uses,
            "external_results": [row for row in inventory["external_results"] if row["id"] in external],
            "premises": [row for row in inventory["premises"] if row["node"] in wanted or row["id"] in premises],
            "references": [row for row in inventory["references"] if row["node"] in wanted],
            "contributions": [row for row in inventory["contributions"] if wanted.intersection(row["nodes"])],
            "materials": [row for row in inventory["materials"] if wanted.intersection(row["nodes"])]}
    return {**result, "data": view}


def signature_view(signature):
    output = {key: item for key, item in signature.items() if key not in {"declarations", "environment"}}
    if "declarations" in signature:
        output["declaration_count"] = len(signature["declarations"])
    if "environment" in signature:
        environment = signature["environment"]
        output["environment_sha256"] = digest(environment)
        output["import_count"] = len(environment.get("imports", {}))
    return output


def blind_view(packet):
    from copy import deepcopy
    output = deepcopy(packet)
    if "signature" in output:
        output["signature"] = signature_view(output["signature"])
    return output


def reachable_lean_support(packet, support, artifact):
    """Choose exact compiler dependency records for the default blind reading view."""
    pending = {row["statement"] for row in packet["nodes"].values()}
    pending.update(row["construction"]["name"] for row in packet["nodes"].values() if row.get("construction"))
    pending.update(row["goal"] for row in packet["local_goals"].values())
    selected = {}
    while pending:
        name = pending.pop()
        if name in selected or name not in support:
            continue
        item = support[name]
        selected[name] = item
        for key in ("type_dependencies", "body_dependencies"):
            roots = item.get(key)
            if key + "_ref" in item:
                reference = item[key + "_ref"]
                path = inside(artifact, reference["file"])
                require(file_sha256(path) == reference["sha256"], "The Lean-only dependency vector changed.")
                roots = load_json(path)
            pending.update(roots or ())
    return {name: selected[name] for name in sorted(selected)}


def blind_index(work, support):
    """A navigation table only. Leave every compiler field and its attachments intact."""
    raw = work / "lean-support.json"
    receipt = file_binding(raw)
    require(receipt["sha256"] == sha256(canonical(support) + b"\n").hexdigest(),
            "Blind support changed before indexing.")
    path = work / "lean-definitions.jsonl"
    # Write one literal snippet per line to support exact, batched lookups.
    # Never copy a source ID, path, review, translation or author annotation.
    with path.open("wb") as out:
        for name, item in sorted(support.items()):
            snippet = item.get("lean")
            out.write(canonical([name, item.get("kind"), snippet or None]) + b"\n")
    return {"file": path.name, "sha256": file_sha256(path),
            "bytes": path.stat().st_size, "count": len(support),
            "support_sha256": receipt["sha256"], "support_bytes": raw.stat().st_size}


def blind_inputs(task, context, synthetic):
    """Expose only compiler evidence to the independent back-translator."""
    from ..core.policy import data, payload_path, selected_interface_packet

    packet = selected_interface_packet(data(context.inputs, "interface_checks"),
                                       task.options["target_nodes"] if task.options.get("review_partition") else None)
    write_json(context.work / "lean-only-packet.json", blind_view(packet))
    write_json(context.work / "lean-signature-full.json", packet["signature"])
    support = payload_path(context.inputs, "interface_checks", "lean-support.json")
    artifact = Path(context.inputs["interface_checks"]["artifact"])
    full = load_json(support)
    focused = reachable_lean_support(packet, full, artifact)
    write_json(context.work / "lean-support.json", focused)
    lookup = blind_index(context.work, focused) if not synthetic else None
    snapshot_copy(support, context.work / "lean-support-full.json")
    context.emit("blind_review_support", {"default_declarations": len(focused), "complete_declarations": len(full),
                                          "support_sha256": file_sha256(support),
                                          "definition_index": lookup})
    bodies = artifact / "lean-bodies"
    if bodies.is_dir():
        shutil.copytree(bodies, context.work / "lean-bodies", copy_function=snapshot_copy)
    dependencies = {"interface_checks": {"packet_file": "lean-only-packet.json", "support_file": "lean-support.json",
                                           "full_signature_file": "lean-signature-full.json",
                                           "complete_support_file": "lean-support-full.json"}}
    return dependencies, lookup, packet
