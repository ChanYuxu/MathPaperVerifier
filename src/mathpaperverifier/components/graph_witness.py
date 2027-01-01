"""Identity of a Step 2 judgment, its local support and the submitted order.

Only local check lists in a census correspondence are set-like. Never apply
the comparison to inference sequences, citations, premises or original files.
"""
from ..core.contracts import digest, index_by_id, load_json, require
from ..core.policy import validate_graph_matches


def reading_reason(judgment, match):
    """Display an exactly repeated rationale once, only within its own row."""
    if judgment["reason"] == match["reason"]:
        return {"same_as":"decision reason"}
    return match["reason"]


def selection(match):
    """Identity within one already-bound graph. Reasons remain in the signed records."""
    if not isinstance(match, dict) or set(match) != {"observed", "node", "checks", "reason"}:
        return None
    ids = match["checks"]
    if (not all(isinstance(match[k], str) and match[k].strip() for k in ("observed", "node", "reason"))
            or not isinstance(ids, list) or not all(isinstance(i, str) and i.strip() for i in ids)
            or len(set(ids)) != len(ids)):
        return None
    return match["observed"], match["node"], tuple(sorted(ids))


def same_selection(before, after):
    left = selection(before)
    return left is not None and left == selection(after)


def basis(ev, match):
    """Bind the claim independently of the witness list, on an authorized census lineage.

    Keep all selected steps, uses, premises, risks, clause links, dependency
    context and the complete local obligation catalogue. Changing a selected
    check can change this context even if the owner ID stays the same.
    """
    if not (identity := selection(match)):
        return None
    iid, owner, ids = identity
    if owner not in ev.nodes or iid not in ev.observations:
        return None
    registered = ev.nodes[owner]["required_checks"]
    goals = index_by_id(registered)
    if (len(goals) != len(registered) or not set(ids) <= goals.keys()
            or ev.observations[iid]["mandatory"] and not ids):
        return None
    raw = ev.evidence_for(("census:"+iid,"coverage"), match)
    if not raw:
        return None
    local, proof, context = raw
    subject = {k:v for k,v in local.items() if k not in ("checks","match")}
    # Use the immutable intake plus the exact observation. The caller
    # independently authenticates any census extension or reference edit.
    # Bind even premise definitions and uses outside the narrow observation.
    # A selection can point to other local goals but never to a different
    # version of the owner's actual argument.
    dependencies = ev.node_evidence(ev.nodes[owner], "dependencies")
    if not dependencies[-1]:
        return None
    claim = digest([ev.edition["intake"], iid, owner, ev.observations[iid],
                    ev.exact_evidence([subject,proof,context,ev.nodes[owner],dependencies])])
    return {"claim":claim, "selection":digest([claim,ids]),
            "order":digest(match["checks"]), "original":digest(match)}


def authorize(old, current, match):
    """No new right to use a positive judgment. Only narrow an eligible comparison."""
    if not match or not match.get("node"):
        return None
    previous = basis(old, match)
    if previous and previous == basis(current, match):
        return previous
    return None


def assess(ev, original, frozen, proposal):
    """Check an explicitly signed selection under an unchanged positive judgment."""
    require(isinstance(proposal,dict) and set(proposal)=={"checks","reason"}
            and isinstance(proposal["reason"],str) and proposal["reason"].strip(),
            "Supply the local check IDs and a separate explanation for this correspondence.")
    require(frozen and frozen==basis(ev,original), "No unchanged source judgment for this witness.")
    current = {**original,**proposal}
    require(selection(current), "Invalid or repeated local check in witness selection.")
    iid, owner = original["observed"], original["node"]
    unit = ev.observations[iid]
    validate_graph_matches([current], {"observations":{iid:unit},"whole":False,
        "checks_by_node":{owner:[row["id"] for row in ev.nodes[owner]["required_checks"]]}})
    new = basis(ev,current)
    require(new and new["claim"]==frozen["claim"],
            "The proof context or premise set changed. Reassess the individual item.")
    if new["selection"] == frozen["selection"]:
        mode = "permutation" if new["order"] != frozen["order"] else "same"
    else:
        # A node observation may point directly at its registered statement.
        # This never removes the owner's mandatory local proof obligations.
        require(current["checks"] or (unit["kind"]=="node" and not unit["mandatory"]),
                "Dropping support for a subclaim requires an individual reassessment.")
        mode = "selection"
    return current, {"observed":iid, "owner":owner, "mode":mode, "before":frozen, "after":new,
                     "previous_checks":original["checks"], "current_checks":current["checks"]}


def compare_readers(old, middle, revised, first, second):
    """Keep two signed alternatives visible on repair, never award either a vote."""
    if not (selection(first) and selection(second) and first["observed"] == second["observed"]
            and first["node"] == second["node"]):
        return None
    frozen = authorize(old, middle, first)
    if not frozen or frozen != authorize(middle, revised, first):
        return None
    later = authorize(middle, revised, second)
    if later and later["claim"] == frozen["claim"]:
        return "permutation" if later["selection"] == frozen["selection"] else "selection"
    return None


def comparison_after_context(old, middle, revised, first, second):
    """Index two earlier readings for a NEW decision, never an approval.

    Matching the two ends is insufficient. Both ways of selecting support
    must still refer to the same local claim at each step. Compare the entire
    upstream change, including occurrence positions, for both selections.
    """
    from .graph_delta import compare_item
    if (not selection(first) or not selection(second) or first["node"]!=second["node"]
            or first["observed"]!=second["observed"]):
        return None
    key = "census:"+first["observed"], "coverage"
    original = authorize(old,middle,first)
    other = basis(middle,second)
    if not original or not other or original["claim"]!=other["claim"]:
        return None
    reason, changes = compare_item(middle,revised,key,first)
    if (reason!="context" or not changes or any(x.get("kind")=="exclusions" for x in changes)
            or (reason,changes)!=compare_item(middle,revised,key,second)):
        return None
    current, alternate = basis(revised,first), basis(revised,second)
    if not current or not alternate or current["claim"]!=alternate["claim"]:
        return None
    return dict(original=original,other=other,current=current,alternate=alternate,
                change_sha256=digest(changes))


def evidence_inputs(request, manifests):
    """Preflight reads the actual frozen evidence. Publication uses in-memory inputs."""
    from pathlib import Path
    from ..core.files import inside

    inputs = {}
    for name in ("intake","inventory","inventory_checks","independent_inventory"):
        ref = request.get("inputs",{}).get(name)
        require(isinstance(ref,dict) and isinstance(ref.get("artifact"),str) and name in manifests,
                "Missing frozen graph input: "+name)
        root = Path(ref["artifact"])
        inputs[name] = {"artifact":str(root), "manifest":{"sha256":manifests[name]},
                        "result":load_json(inside(root,"component-result.json"))}
    return inputs

def anchor_cues(census, inventory, matches):
    """Assist a reader after selection. A different location is not a mathematical finding."""
    steps = {n["id"] + "/step:" + p["id"]: p["source"] for n in census.get("nodes", [])
             for p in n.get("proof_steps", [])}
    registry = index_by_id(inventory.get("nodes", []))
    cues = []
    for item in matches:
        observed, owner, selected = item["observed"], item["node"], item["checks"]
        site = steps.get(observed)
        if not selected or not site or owner not in registry:
            continue
        node = registry[owner]
        sources = {p["id"]: p["source"] for p in node["proof_steps"]}
        checks = index_by_id(node["required_checks"])
        if not set(selected) <= checks.keys():
            continue  # Ordinary transport validation rejects missing IDs.

        def intersects(loc):
            return (loc["file"] == site["file"] and loc["start_line"] <= site["end_line"]
                    and site["start_line"] <= loc["end_line"])

        if any(intersects(c["source"]) or (c.get("step") in sources and intersects(sources[c["step"]]))
               for c in (checks[name] for name in selected)):
            continue
        neighbors = [c for c in checks.values() if c.get("step") and intersects(c["source"])]
        if not neighbors:
            continue

        def describe(row):
            src = row["source"]
            return [row["id"], src["file"], src["start_line"], src["end_line"]]

        cues.append({"observed": observed, "node": owner,
                     "at": [site["file"], site["start_line"], site["end_line"]],
                     "selected_elsewhere": [describe(checks[k]) for k in selected],
                     "same_lines": [describe(row) for row in neighbors],
                     "also_selected_by": [m["observed"] for m in matches if m["observed"] != observed
                                          and m["node"] == owner and set(selected).intersection(m["checks"])]})
    return cues

