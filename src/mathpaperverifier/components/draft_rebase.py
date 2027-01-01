"""Offer old draft selections for *explicit* re-selection after graph edits.

This module does not change impact, a template, an approved source, a machine
check or a review. Only the active writer can put these names into a proposal.
"""

from .worker_tools import stage_tool
from ..core.contracts import digest, write_json
from ..core.obligations import mandatory_goals, source_premises
from ..core.policy import unique
from . import author_index


def identity(node):
    return {**{k: node.get(k) for k in ("kind", "scope_role", "section", "source", "printed_number", "tex_label")},
            "clauses": [{k: v for k, v in c.items() if k != "check"} for c in node["clauses"]],
            "additional": [s for s in node.get("sources", []) if s["role"] != "proof"]}


def proof_text(node):
    return {"proof": node.get("proof_source"), "section": node.get("proof_section"),
            "additional": [s for s in node.get("sources", []) if s["role"] == "proof"],
            "steps": [{k: s[k] for k in ("id", "claim", "source")} for s in node["proof_steps"]]}


def suggestions(previous, current, affected, candidate, project, unchanged, *, fragments=None):
    """Only names in unchanged Lean files with the same import closure.

    Requiring matching text is necessary but not sufficient for semantic
    agreement. Surface the impact path and leave every choice to the writer.
    """
    before, after = unique(previous["nodes"]), unique(current["nodes"])
    catalogue = author_index.catalogue(project)
    old_goals = mandatory_goals(previous)
    new_goals = mandatory_goals(current)
    proposals = author_index.continued_index(candidate)
    old_steps = {nid:unique(n["proof_steps"]) for nid,n in before.items()}
    new_steps = {nid:unique(n["proof_steps"]) for nid,n in after.items()}
    old_facts,new_facts = unique(previous["premises"]),unique(current["premises"])
    def present(name):
        matches = catalogue.get(name, ())
        return len(matches) == 1 and unchanged(matches[0]["file"])

    def same_step(nid, sid):
        old = old_steps[nid].get(sid)
        now = new_steps[nid].get(sid)
        return old is not None and old == now and all(
            pid in old_facts and old_facts[pid] == new_facts.get(pid) for pid in old["premises"])

    def same_goal(iid):
        goal = new_goals.get(iid)
        return (goal and goal == old_goals.get(iid)
                and (not goal.get("step") or same_step(goal["node"], goal["step"]))
                and unique(source_premises(previous, goal)) == unique(source_premises(current, goal)))

    observations = []
    for mapping in candidate["mappings"]:
        nid = mapping["node"]
        if (nid not in affected or nid not in before or nid not in after or
                identity(before[nid]) != identity(after[nid]) or
                not all(present(mapping[f]) for f in ("statement", "construction") if mapping.get(f))):
            continue
        safe_span = proof_text(before[nid]) == proof_text(after[nid])
        proof = mapping.get("proof")
        keep_proof = bool(safe_span and proof and present(proof))
        record = {"nodes": {nid: author_index.selection({**mapping, "proof": proof if keep_proof else None})},
                  "goals": {}, "premises": [], "steps": []}
        if safe_span:
            for iid, entry in proposals["goals"].items():
                if old_goals[iid]["node"] != nid or not same_goal(iid):
                    continue
                if all(present(name) for name in author_index._selection(entry) if name):
                    record["goals"][iid] = entry
            for step in proposals["steps"]:
                if (keep_proof and step["node"] == nid and same_step(nid, step["step"]) and unchanged(step["file"])
                        and all(present(name) for name in step["declarations"])):
                    record["steps"].append(step)
            for row in proposals["premises"]:
                goals = [gid for gid in row["goals"] if gid in record["goals"]]
                if goals and present(row["proof"]) and present(row["proposition"]):
                    record["premises"].append({**row, "goals": goals})
        changes = {k: {"before": before[nid].get(k), "now": after[nid].get(k)}
                   for k in ("statement_dependencies", "proof_dependencies", "context_dependencies")
                   if before[nid].get(k) != after[nid].get(k)}
        observations.append({"id": len(observations) + 1, "node": nid, "proposed": record,
            "impact": affected[nid], "changed_dependencies": changes, "same_proof_text": safe_span,
            "still_missing": sorted(i for i, g in new_goals.items() if g["node"] == nid and i not in record["goals"])})
    if fragments is not None:
        # A changed clause can exclude the whole owner from the ordinary
        # menu even when a different inference and its inputs are identical.
        # Keep these individual choices separate. Never suggest an enclosing
        # statement, theorem proof or a new premise through this route.
        offered_goals = {key for row in observations for key in row["proposed"]["goals"]}
        offered_steps = {(s["node"],s["step"]) for row in observations for s in row["proposed"]["steps"]}
        keys = ("kind","scope_role","section","source","printed_number","tex_label","proof_section",
                "proof_source","parent_item","origin","supplement_number")
        for nid in sorted(before.keys() & after.keys() & affected.keys() & proposals["nodes"].keys()):
            first,last = before[nid],after[nid]
            if any(first.get(k) != last.get(k) for k in keys):
                continue
            selected = {iid:entry for iid,entry in proposals["goals"].items()
                        if iid not in offered_goals and old_goals[iid]["node"] == nid and same_goal(iid)
                        and all(present(n) for n in author_index._selection(entry) if n)}
            steps = [s for s in proposals["steps"] if s["node"] == nid and (nid,s["step"]) not in offered_steps
                     and same_step(nid,s["step"]) and unchanged(s["file"])
                     and s.get("declarations") and all(present(name) for name in s["declarations"])]
            if selected or steps:
                # Use sites are pairs, never a whole premise. Re-opening one
                # goal must not offer the certificate to a new use of it.
                uses = []
                for row in proposals["premises"]:
                    pid = row["premise"]
                    if (pid not in old_facts or old_facts[pid] != new_facts.get(pid)
                            or not present(row["proposition"]) or not present(row["proof"])):
                        continue
                    for iid in row["goals"]:
                        if iid in selected and pid in unique(source_premises(current, new_goals[iid])):
                            uses.append({**row, "goals":[iid]})
                fragments.append({"node":nid,"impact":affected[nid],"goals":selected,"steps":steps,
                                  "uses":uses,
                                  "owner_changes":sorted(k for k in first.keys()|last.keys()
                                                         if first.get(k)!=last.get(k))})
    return observations


def offer(work, previous, current, impacts, candidate, project, unchanged, targets):
    affected = {p["node"]: p for part in ("proof", "statement") for p in impacts[part] if p["node"] in targets}
    if not affected:
        return
    fragments = []
    hints = suggestions(previous,current,affected,candidate,project,unchanged,fragments=fragments)
    if fragments:
        write_json(work / "reopened-locals.json", {"previous":digest(previous),"current":digest(current),
                   "explicit_selection_required":True,"acceptance_inherited":False,"rows":fragments})
    if not hints:
        return
    write_json(work / "reopened-bindings.json", {"previous": digest(previous), "current": digest(current),
               "explicit_selection_required": True, "acceptance_inherited": False, "rows": hints})
    stage_tool(work, "resume")
