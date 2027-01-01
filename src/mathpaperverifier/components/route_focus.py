"""Expose potentially implicit inferences and current route notices without deciding them."""
from pathlib import Path
import sqlite3
from . import route_choice
from ..core.contracts import digest, load_json, require, write_json
from ..core.dispositions import dependencies, missing_repair_records
from ..core.files import inside, tree_manifest, verify_tree, file_sha256
from ..core.repair_positions import checked_catalogue, derive_span
from ..core.store import Store


def implicit_arguments(inventory, targets):
    for node in inventory["nodes"]:
        steps = node.get("proof_steps", [])
        if (node["id"] not in targets or node.get("kind")=="definition"
                or node.get("scope_role")!="target" or len(steps)<2):
            continue
        source = node.get("source") or {}
        proof = node.get("proof_source")
        if not {"file","start_line","end_line"} <= source.keys():
            continue
        if proof and (proof.get("file")!=source["file"] or proof["end_line"]<source["start_line"]
                      or source["end_line"]<proof["start_line"]):
            continue
        yield {"node":node["id"],"source":[source["file"],source["start_line"],source["end_line"]],
               "steps":[s["id"] for s in steps],"overlapping_passage":bool(proof)}


def notices(context, targets, existing):
    """Use the last return only. Never read a path chosen in a model response."""
    history = context.config.get("rework") or []
    if not history or not (context.run/"state.sqlite3").is_file():
        return []
    last = history[-1].get("review") or {}
    seen, result = set(), []
    for peer in [last, *(last.get("peer_reviews") or [])]:
        aid = Path(peer.get("artifact") or "").name
        if not aid or not peer.get("task") or aid in seen:
            continue
        seen.add(aid)
        saved = Store(context.run).revision_submission(aid, peer["task"])
        if not saved or saved["manifest"]["sha256"] != peer.get("manifest_sha256"):
            continue
        root = Path(saved["artifact"])
        verify_tree(root, saved["manifest"])
        original = saved["result"]
        if (original.get("outcome")!="needs_revision" or original!=load_json(root/"component-result.json")
                or load_json(root/"controller-context.json")["task"].get("role")!="proof_review"):
            continue
        value = original["data"]
        for missing in missing_repair_records(value["proof_assessments"], existing):
            nid = missing["node"]
            if nid not in targets:
                continue
            result.append({**missing, "attempt":aid,
                           "steps":[f["step"] for f in value["findings"] if f.get("node")==nid and f.get("step")]})
    return result


def choices(issues, template, inventory, checked, project):
    """Give the writer checked names. Permission to depend on each is a separate choice."""
    if not issues or not checked:
        return {}
    rows = checked_catalogue(checked)
    cache = {"rows":rows}
    modules = {rows[m["statement"]]["module"] for m in template["mappings"]}
    targets = {i["node"] for i in issues}
    nodes = {n["id"]:n for n in inventory["nodes"]}
    result = {}
    for mapping in template["mappings"]:
        nid, name = mapping["node"], mapping.get("proof")
        if nid not in targets or mapping.get("status")!="proved" or not name:
            continue
        try:
            span = derive_span({"revised_proof":name},mapping,checked,project,cache)
        except (ValueError, OSError, KeyError, TypeError):
            continue  # changed or ambiguous declaration requires the full author transport
        reached = dependencies(rows, name) - {mapping["statement"]}
        local = sorted(n for n in reached if rows[n].get("module") in modules)
        result[nid] = {"proof":name,"statement":mapping["statement"],"revised_source":span,
                       "proof_location":[span["file"],span["start_line"],span["end_line"]],
                       "step_ids":[s["id"] for s in nodes[nid]["proof_steps"]],
                       "local":local, "other_project_names":sorted(reached-set(local))}
    return result


def prepare(task, context, request, template, *, prior_build=None):
    inventory = context.inputs["inventory"]["result"]["data"]
    assigned = set(task.options.get("target_nodes") or [n["id"] for n in inventory["nodes"]])
    implicit = list(implicit_arguments(inventory,assigned))
    packet = {"implicit_candidates":implicit, "advisory_only":True}
    if task.role=="proofs" and (implicit or context.config.get("rework")):
        try:
            issues = notices(context,assigned,template.get("repairs", []))
            if issues:
                packet["reader_requests"] = issues
            checked = prior_build or context.inputs.get("interface_checks")
            if checked and (issues or implicit):
                project = inside(context.work,template["project"])
                if tree_manifest(project) == checked["result"]["data"].get("source_manifest"):
                    packet["targets"] = choices(issues+implicit,template,inventory,checked,project)
                    packet["compiled_attempt"] = checked["attempt"]
        except (OSError, ValueError, KeyError, TypeError, IndexError, sqlite3.Error):
            packet["use_full_return"] = True
    if not implicit and not packet.get("reader_requests"):
        return
    if packet.get("targets"):
        path = context.work/"candidate-template.json"
        require(template == load_json(path), "Author template changed while preparing route feedback.")
        packet["base_sha256"] = file_sha256(path)
        (context.work/"mpv_route.py").write_bytes(Path(route_choice.__file__).read_bytes())
        request["instructions"] += " " + route_choice.GUIDE
    filename = "proof-route-focus.json"
    write_json(context.work/filename,packet)
    request["proof_route_attention"] = {"file":filename,"sha256":digest(packet),
                                         "possible_implicit":len(implicit),
                                         "reader_requests":len(packet.get("reader_requests",[]))}
    request["instructions"] += (
        " Check proof_route_attention before submitting. A compressed passage can conceal a "
        "mathematical bridge. If you supply one, distinguish routine_completion, local_repair, "
        "substantive_completion and alternative_proof in repairs. Explain original validity, "
        "changed steps, dependencies and effect. Do not label ordinary Lean elaboration as a repair. "
        "If the manuscript omits only routine algebra but the Lean argument supplies a new substantive "
        "method, identify both facts and locate the divergence. Give a source-route proof where possible. "
        "Otherwise leave fidelity open, even if the alternative compiles.")
