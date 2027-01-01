"""Exact occurrence bindings for changed source passages. No judgment inheritance."""
from copy import deepcopy

from ..core.contracts import ContractError, digest, require
from ..core.policy import unique
from ..core.source import reference_coverage, reference_occurrences, span_binding, tex_references


def extend_risk(node, risk_id, edit, findings, view):
    """Add same-owner check links, preserving the risk and all old obligations."""
    risk = unique(node["risks"]).get(risk_id)
    require(risk and isinstance(edit, dict) and edit.keys() == {"finding","add"}
            and isinstance(edit["finding"], str) and (finding := findings.get(edit["finding"]))
            and finding["node"] == node["id"] and finding.get("source") and finding.get("kind") == "inventory",
            "Select a registered risk on the exact owner and a source-located finding.")
    at, issue = [span_binding(row["source"], view) for row in (risk, finding)]
    require(at["file"] == issue["file"] and max(at["start_offset"], issue["start_offset"])
            < min(at["end_offset"], issue["end_offset"]), "The finding must touch this risk's source.")
    checks, add = unique(node["required_checks"]), edit["add"]
    require(isinstance(add, list) and add and all(isinstance(i, str) for i in add)
            and len(set(add)) == len(add) and set(add) <= checks.keys() and not set(add).intersection(risk["checks"]),
            "Use distinct additional check IDs owned by this mathematical item.")
    risk["checks"].extend(add)


def background_options(base, view, findings):
    """Map a source-located objection to already printed, purely background sites."""
    if view is None or not any(u.get("role") == "background" for u in base.get("citation_uses", [])):
        return []
    sites = {(c["command"],c["target"],c["source"]["file"],c["start_offset"],c["end_offset"]):c
             for c in tex_references(view) if c["command"].startswith("cite")}
    uses = unique(base["citation_uses"])
    externals = unique(base.get("external_results", []))
    options = []
    for r in base["references"]:
        if not r["command"].startswith("cite") or r["role"] != "background":
            continue
        use = uses.get(r["use"])
        if (not use or use["node"] != r["node"] or use["role"] != "background" or use["context"]
                or use["premises"] or use["transition"] != "direct"
                or externals.get(use["external"], {}).get("bibliographic_key") != r["target"]):
            continue
        old, source = [span_binding(t["source"],view) for t in (r,use)]
        key = r["command"],r["target"],old["file"],old["start_offset"],old["end_offset"]
        if key not in sites or any(source[k] != old[k] for k in ("file","start_offset","end_offset")):
            continue
        site = sites[key]
        for issue in findings:
            if r["node"] == issue.get("node") or not issue.get("source") or issue.get("kind") != "inventory":
                continue
            bound = span_binding(issue["source"],view)
            if (bound["file"] == old["file"] and bound["start_offset"] <= old["start_offset"]
                    and old["end_offset"] <= bound["end_offset"]):
                options.append({"finding":issue["id"],"node":issue["node"],"occurrence":site["id"],
                                "original_use":use["id"],"original_node":r["node"],
                                "target":r["target"],"line":r["source"]["start_line"]})
    return options


def bind_background(base, candidate, node, frozen, choice, findings, view):
    """Create a separate, unreviewed application for the new enclosing item."""
    require(isinstance(choice,dict) and choice.keys() == {"finding","original_use","direction","reason"}
            and all(isinstance(x,str) and x.strip() for x in choice.values()),
            "A bibliographic occurrence needs its own citation application. For an exact shared attribution "
            "select Patch.background with its original use and explain the new role.")
    owner, site = node["id"], frozen["id"]
    options = background_options(base,view,findings.values())
    require(any(r["node"] == owner and r["occurrence"] == site and
                all(choice[k] == r[k] for k in ("finding","original_use")) for r in options),
            "A shared attribution needs a finding enclosing this exact existing background use.")
    require(node.get("scope_role") == "target" and node.get("proof_source"),
            "Select the proof whose bounds were corrected.")
    proof = span_binding(node["proof_source"],view)
    require(proof["file"] == frozen["source"]["file"] and
            proof["start_offset"] <= frozen["start_offset"] < frozen["end_offset"] <= proof["end_offset"],
            "The corrected primary proof must contain the complete attribution.")
    original = unique(base["citation_uses"])[choice["original_use"]]
    current = unique(candidate["citation_uses"])
    for snapshot in (base, candidate):
        uses = unique(snapshot["citation_uses"])
        for _,_,_,rows in reference_occurrences(snapshot,view,[frozen]):
            for r in rows:
                require(r["role"] == "background" and uses.get(r["use"],{}).get("role") == "background",
                        "An operative occurrence needs a separate application and wider review.")
    require(current.get(original["id"]) == original and
            [r for r in candidate["references"] if r["use"] == original["id"]] ==
            [r for r in base["references"] if r["use"] == original["id"]],
            "The original background application changed. Reconcile both readings.")
    key = "shared-" + digest([owner,site])[:24]
    require(key not in current, "A fresh application needs an unused ID.")
    candidate["citation_uses"].append({**deepcopy(original),"id":key,"node":owner,"step":None,
                                      "source":deepcopy(frozen["source"]),"direction":choice["direction"]})
    candidate["references"].append({"node":owner,"use":key,"reason":choice["reason"],
                                    "role":"background","resolved_node":None,
                                    **{k:deepcopy(frozen[k]) for k in ("command","target","source")}})


def bind_added_references(base, candidate, edits, view):
    """Attach a new *owner* to a frozen command only when its passage grew."""
    if not edits:
        return
    refs = tex_references(view)
    before = {(n,c["id"]) for n,_,c,_ in reference_occurrences(base, view, refs)}
    after = {(n,c["id"]):(node,c,registered)
             for n,node,c,registered in reference_occurrences(candidate, view, refs)}
    for owner,key,choice,findings in edits:
        site = owner,key
        require(site not in before and site in after and not after[site][2],
                "A new reference must be newly encompassed by the assigned passage and unregistered.")
        node, frozen, _ = after[site]
        if frozen["command"].startswith("cite"):
            bind_background(base,candidate,node,frozen,choice,findings,view)
            continue
        ranges = [node["source"], *(row["span"] for row in node["sources"]
                  if row["role"] != "proof" or node["scope_role"] == "target")]
        if node["scope_role"] == "target" and node.get("proof_source"):
            ranges.append(node["proof_source"])
        require(any(loc["file"] == frozen["source"]["file"] and
                    loc["start_offset"] <= frozen["start_offset"] < frozen["end_offset"] <= loc["end_offset"]
                    for loc in (span_binding(s,view) for s in ranges)),
                "The edited span must contain the complete reference command.")
        require(isinstance(choice,dict) and {"role","reason","resolved_node"} <= choice.keys()
                <= {"role","reason","resolved_node","local_step","local_premise","label_owner"}
                and isinstance(choice["reason"],str) and choice["reason"].strip(),
                "Specify the role, reason and resolved_node. The controller supplies the printed reference.")
        candidate["references"].append({"node":owner,"use":None, **deepcopy(choice),
            **{k:deepcopy(frozen[k]) for k in ("command","target","source")}})


def rebind_citations(base, candidate, edits, view):
    """Allow explicit application corrections, retaining each printed source and its identity."""
    if not edits:
        return
    uses = unique(candidate["citation_uses"])
    nodes = unique(candidate["nodes"])
    facts = unique(candidate["premises"])
    for owner,key,change,issues in edits:
        use = uses.get(key)
        required = {"finding","role","step","premises","context","transition","direction","reason"}
        require(use and use["node"] == owner and isinstance(change,dict)
                and required <= change.keys() <= required | {"result","locator","correction","retire"}
                and isinstance(change["finding"],str) and isinstance(change["role"],str)
                and (change["step"] is None or isinstance(change["step"],str)),
                "A local citation correction must identify a current use and its complete application.")
        issue = issues.get(change["finding"])
        require(issue and issue["node"] == owner and (issue.get("use") == key or
                issue.get("step") and issue["step"] in {use["step"],change["step"]}),
                "A citation correction needs a finding on this use or its exact proof step.")
        # Re-scoping a printed background attribution to its entire
        # registered item does not promote or demote any proof input.
        # Accept this narrow operation only on the exact challenged use.
        broader = (change["role"] == use["role"] == "background" and issue.get("use") == key
                   and use["step"] and change["step"] is None and not use["premises"] and not use["context"]
                   and use["transition"] == "direct" and set(change) == required)
        require(change["role"] in {"proof","background"} and (change["role"] != use["role"] or broader)
                and all(isinstance(change[k],str) and change[k].strip() for k in ("reason","direction"))
                and all(isinstance(change[k],list) and all(isinstance(i,str) for i in change[k])
                        and len(set(change[k])) == len(change[k]) for k in ("premises","context")),
                "Give a distinct citation role or broaden the exact challenged background use to its whole node. "
                "Supply the application and a mathematical reason.")
        indices = [i for i,r in enumerate(base["references"]) if r["use"] == key]
        require(len(indices) == 1, "A local correction needs exactly one original citation occurrence.")
        index = indices[0]
        site = candidate["references"][index]
        require(site == base["references"][index] and site["command"].startswith("cite")
                and site["node"] == owner and site["role"] == use["role"],
                "Preserve the original attribution. Do not edit its reference separately.")
        node = nodes[owner]
        retired = change.get("retire",[])
        require(isinstance(retired,list) and all(isinstance(i,str) for i in retired)
                and len(retired) == len(set(retired)) and (not retired or change["role"] == "background"),
                "Only an unused external premise of a reclassified citation can be retired.")
        if "result" in change:
            require(isinstance(change["result"],str) and change["result"].strip(), "Identify what is attributed.")
            use["result"] = change["result"]
        if {"locator","correction"} & change.keys():
            # Bibliographic identity and primary source bytes are outside
            # the local contract. A shared entry needs all its owners.
            external = unique(candidate["external_results"])[use["external"]]
            require(change["role"] == "proof" and "locator" in change
                    and sum(row["external"] == external["id"] for row in uses.values()) == 1
                    and all(isinstance(change[k],str) and change[k].strip()
                            for k in {"locator","correction"} & change.keys())
                    and ("correction" not in change or not external.get("correction")),
                    "Keep shared external entries and existing corrections for whole-registry reconciliation.")
            external.update({k:change[k] for k in {"locator","correction"} & change.keys()})
        if change["role"] == "background":
            require(change["step"] is None and not change["premises"] and not change["context"]
                    and change["transition"] == "direct", "An attribution may not retain proof inputs.")
            if broader:
                # This was never an operative use. Preserve every original
                # local obligation, including any model bridge, at that step.
                from ..core.obligations import node_local_checks
                original_node = unique(base["nodes"])[owner]
                existing = [c for c in node_local_checks(original_node) if c.get("step") == use["step"]]
                inference = unique(original_node["proof_steps"]).get(use["step"])
                require(inference and existing and all(c in node_local_checks(node) for c in existing)
                        and inference == unique(node["proof_steps"]).get(use["step"]),
                        "Keep the original inference and all of its local Lean checks exactly.")
            else:
                # Reclassifying an operative use still requires a dedicated proof-step check.
                require(use["step"] and any(c["kind"] == "proof_step" and c.get("step") == use["step"]
                                              for c in node["required_checks"]),
                        "Keep a dedicated local Lean check at the affected inference.")
            prior = unique(base["premises"])
            external = {i for i in use["premises"] if any(i in group and group[i]["kind"] == "external"
                                                        for group in (facts, prior))}
            require(not any(external.intersection(s["premises"]) for s in node["proof_steps"]),
                    "The external result is still consumed by a proof step.")
            for pid in retired:
                from .registry_edits import contains_passage
                fact = facts.get(pid)
                require(pid in external and fact == prior.get(pid) and fact and fact["node"] == owner
                        and not fact["dependencies"] and fact["step"] is None
                        and all(node.get("proof_source") and contains_passage(node["proof_source"],s["source"],view)
                                for s in fact.get("supporting_sources",[]))
                        and site["target"] == unique(base["external_results"])[use["external"]]["bibliographic_key"]
                        and same_position(fact,site,use,view),
                        "Retire only this use's unchanged external premise at the exact citation.")
                candidate["premises"].remove(fact)
        else:
            step = unique(node["proof_steps"]).get(change["step"])
            require(step and change["direction"].strip() and change["premises"]
                    and all(i in facts and facts[i]["node"] == owner for i in change["premises"])
                    and any(facts[i]["kind"] == "external" and i in step["premises"] for i in change["premises"]),
                    "Link the cited input to its exact consuming step and premises.")
        use.update({k:deepcopy(change[k]) for k in ("role","step","transition","direction","premises","context")})
        site.update(role=change["role"], reason=change["reason"])
        if retired:
            def mentioned(value):
                if isinstance(value,list):
                    return any(map(mentioned,value))
                if isinstance(value,dict):
                    return any(map(mentioned,value.values()))
                return isinstance(value,str) and value in retired
            require(not mentioned(candidate), "Another registered record still requires the retired premise.")


def same_position(fact,site,use,view):
    def position(row):
        span = span_binding(row["source"],view)
        return span["file"],span["start_offset"],span["end_offset"]
    return position(fact) == position(site) == position(use)


def checked_external_origin(candidate, fact, owner, step, authorized, view):
    """A scoped new external premise requires an explicit, singly bound operative citation."""
    uses = [u for u in candidate["citation_uses"] if u["node"] == owner and u["role"] == "proof"
            and u["step"] == step and fact["id"] in u["premises"] and u["id"] in authorized]
    require(len(uses) == 1 and fact["node"] == owner and fact["step"] is None and not fact["dependencies"],
            "An external premise needs its own reclassified operative citation at the consuming step.")
    use = uses[0]
    external = unique(candidate["external_results"])[use["external"]]
    refs = [r for r in candidate["references"] if r["use"] == use["id"]]
    require(len(refs) == 1 and refs[0]["role"] == "proof" and refs[0]["node"] == owner
            and refs[0]["command"].startswith("cite") and refs[0]["target"] == external["bibliographic_key"],
            "The proof premise must identify the same registered bibliographic key.")
    require(same_position(fact,refs[0],use,view),
            "Bind this external premise to the exact printed citation passage.")


def require_coverage(candidate, view, references):
    problems = reference_coverage(candidate,view,references)
    if problems:
        rows = [f"{p['node']} line {p['source']['start_line']} {p['id']} {p['command']} {p['target']} "
                + (f"bound={len(p['occurrences'])} {p['error']}" if "occurrences" in p
                   else f"registered={p['registrations']}") for p in problems[:24]]
        raise ContractError(f"Resolve {len(problems)} reference occurrence(s). For a newly enclosed non-citation "
                            "use Patch.reference with its exact ID, role and reason. " + " | ".join(rows))
