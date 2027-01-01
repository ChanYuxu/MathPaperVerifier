"""Route source repairs by independently disputed site, never by review prose."""
from .contracts import ContractError, digest
from .source import passage_identity
from .repair_progress import local_basis


def lane(finding):
    if finding.get("kind") == "citation":
        return "citation"
    if finding.get("scope") == "proof_step":
        return "inference"
    if finding.get("scope") == "citation":
        return "attribution"
    return "source" if finding.get("scope") == "source" else "statement"


def _locate(inputs, findings):
    """Retain each known site even if another finding needs manual localization."""
    from .policy import payload_path, data
    if not (inputs.get("intake") or {}).get("artifact") or not findings:
        return [], [digest(f) for f in findings]
    inventory = data(inputs, "inventory")
    owners = {n["id"]: n for n in inventory["nodes"]}
    uses = {u["id"]: u for u in inventory.get("citation_uses", [])}
    view = payload_path(inputs, "intake", data(inputs, "intake")["view"])
    refs = data(inputs, "inventory_checks").get("cross_references", []) if inputs.get("inventory_checks") else []
    result, unknown = [], []
    by_node = {}
    for row in refs:
        by_node.setdefault(row["node"], []).append(row)
    for f in findings:
        node = owners.get(f.get("node"))
        use = uses.get(f.get("use"))
        kind = f.get("kind")
        scope = f.get("scope")
        step = f.get("step")
        component = f.get("component")
        sha = digest(f)
        reference = None
        if kind == "inventory" and f.get("use") and not use:
            candidates = [row for row in by_node.get(f.get("node"), [])
                          if f["use"] in (row["candidate"]["id"], row["candidate"]["target"])]
            if len(candidates) == 1:
                reference = candidates[0]["resolution"]
        if (not node or not f.get("source") or f.get("contribution")
                or kind not in {"inventory", "citation"}
                or scope not in {"source","statement","component","proof_step","citation"}
                or ((kind == "citation" or f.get("use")) and not reference and (not use or use["node"] != f["node"]))
                or (step and step not in {s["id"] for s in node["proof_steps"]})
                or (component and component not in {c["id"] for c in node["clauses"]})):
            unknown.append(sha)
            continue
        try:
            file, start, end = passage_identity(f["source"], view)
        except (ContractError, OSError, UnicodeError, KeyError, TypeError):
            unknown.append(sha)
            continue
        if end <= start:
            unknown.append(sha)
            continue
        steps = {r["id"]:r for r in node["proof_steps"]}
        clauses = {r["id"]:r for r in node["clauses"]}
        evidence = local_basis(inventory, node, step=steps.get(step), component=clauses.get(component),
                               use=use, reference=reference)
        peers = []
        if component:
            peers = sorted(clauses)
        elif use:
            peers = sorted(k for k,u in uses.items() if u["node"] == f["node"])
        elif reference:
            peers = sorted(r["candidate"]["id"] for r in by_node[f["node"]])
        bound = (clauses.get(component) or use or reference or {}).get("source")
        try:
            exact = passage_identity(bound, view) if bound else None
        except (ContractError, OSError, UnicodeError, KeyError, TypeError):
            unknown.append(sha)
            continue
        result.append(dict(file=file, first=f["source"]["start_line"], last=f["source"]["end_line"],
                           start=start, end=end, owner=f["node"], step=step, component=component,
                           siblings=sorted(steps) if step else [], peers=peers, registered=list(exact) if exact else None,
                           use=f.get("use"), lane=lane(f), kind=kind, scope=scope, basis=evidence,
                           finding_sha256=sha))
    return result, unknown


def sites(inputs, findings):
    batch, unknown = _locate(inputs, findings)
    return [] if unknown else batch


def _same(old, new):
    # Treat legacy, ambiguous or renamed sites conservatively. Different named
    # steps on a common line are separate only when both have real bindings.
    overlap = old["file"] == new["file"] and old["first"] <= new["last"] and new["first"] <= old["last"]
    owner = old["owner"] == new["owner"]
    same_step = owner and old["step"] and old["step"] == new["step"]
    if not old.get("lane"):
        return overlap or same_step
    if old["kind"] != new["kind"]:
        return False
    if not owner:
        return overlap
    if (old.get("use") and old["use"] == new["use"]):
        return True
    if old.get("component") and old["component"] == new["component"]:
        return True
    if not overlap:
        return bool(same_step)
    for field in ("component", "use"):
        a, b = old.get("registered"), new.get("registered")
        if (a and b and old.get(field) and new.get(field) and old[field] != new[field]
                and old[field] in new.get("peers", []) and new[field] in old.get("peers", [])
                and (a[0] != b[0] or a[2] <= b[1] or b[2] <= a[1])):
            return False
    if (old["step"] and new["step"] and old["step"] != new["step"]
            and old["step"] in new["siblings"] and new["step"] in old.get("siblings", [])):
        return False
    return True


def _collision(site, history):
    prior = [old for group in history for old in group["sites"] if _same(old, site)]
    if not prior:
        return "new"
    if any(not old.get("basis") or old["basis"] == site["basis"]
           or any(old.get(k) != site[k] for k in ("owner","step","component","use","lane"))
           for old in prior):
        return "unchanged"
    return "changed"


def review_route(prior, inputs, findings, issues):
    """One frame per return. An unlocated objection cannot erase a known binding."""
    batch, unknown = _locate(inputs, findings)
    intake = (inputs.get("intake") or {}).get("manifest", {}).get("sha256")
    history = prior.get("review_sites", [])
    if not intake or any(frame["intake"] != intake or "sites" not in frame for frame in history):
        return {}
    # Bind review and adjudication to the very same local fields. A whole-node
    # digest can change even when only unrelated list order changed.
    counts = dict(new=0, changed=0, unchanged=0)
    repeated = limit = False
    repairs = prior.get("registry_repairs", [])
    for site in batch:
        # Ordinary review may split one coarse observation across distinct
        # owners and roles. Reserve the stricter alias check for adjudication.
        visits = [g for g in history if any(_same(old, site) for old in g["sites"])]
        matched = [old for g in visits for old in g["sites"]
                   if _same(old, site) and all(old.get(k) == site[k] for k in
                                               ("owner","scope","component","step","use","lane"))
                   and (site["step"] or site["component"] or site["use"] or
                        (old["start"], old["end"]) == (site["start"], site["end"]))]
        status = ("new" if not matched else "unchanged" if any(old["basis"] == site["basis"]
                                                               for old in matched) else "changed")
        counts[status] += 1
        if site["kind"] != "inventory":
            continue
        limit |= len(visits) >= 3
        repeated |= status == "unchanged" or _collision(site, repairs) != "new"
    # Unknown locations get no new repair credit from prose or renamed IDs.
    # Preserve the ordinary bounded fallback for exclusively unscoped returns.
    frame = dict(intake=intake, sites=batch, unlocated=unknown)
    result = dict(review_sites=[*history, frame], site_changes=counts, unlocated_findings=unknown)
    targets = {tuple(row["target"]) for row in issues if len(row["target"]) == 7}
    if (not any(site["kind"] == "inventory" for site in batch) or
            any(tuple(f.get(k) for k in ("kind","node","scope","component","step","use","contribution"))
                not in targets for f in findings)):
        return result
    if unknown:
        limit |= sum(bool(g.get("unlocated")) for g in history) >= 3
    return dict(result, action="adjudicate" if repeated or limit else "revise",
                trigger="review_checkpoint" if limit else "same_obligation" if repeated else "local_revision")


def registry_route(prior, inputs, findings):
    """Bound each confirmed defect separately. A split never retires an objection."""
    batch, unknown = _locate(inputs, findings)
    history = prior.get("registry_repairs", [])
    count = prior.get("adjudicated_repairs", 0)
    intake = (inputs.get("intake") or {}).get("manifest", {}).get("sha256")
    inventory = [s for s in batch if s["kind"] == "inventory"]
    trace = dict(registry_sites=batch, unlocated_findings=unknown)
    if (count != len(history) or any(g["intake"] != intake or not g["sites"] for g in history)
            or (intake and not inventory) or (count and not intake)):
        return dict(action="hold", trigger="unverified_scope", **trace,
                    reason="Cannot verify the current repair sites or the earlier repair history. Graph withheld.")
    conflict = []
    for site in inventory:
        status = _collision(site, history)
        if status == "unchanged" or (status == "changed" and
                sum(any(_same(old,site) for old in g["sites"]) for g in history) >= 2):
            conflict.append(site)
    safe = [s for s in inventory if s not in conflict]
    # A changed owner at the same passage cannot bypass an existing hold.
    ambiguous = any(old["owner"] != s["owner"] and _same(old, s)
                    for s in conflict for group in history for old in group["sites"])
    if conflict and (not safe or ambiguous):
        if unknown:
            return dict(action="hold", trigger="unverified_scope", **trace,
                        reason="Unlocated objection remains alongside a repeated registry defect.")
        return dict(action="hold", trigger="unresolved_site", **trace,
                    reason="An independently confirmed registry obligation remains open after bounded repair.",
                    local_registry_hold={"sites":batch, "repeated":conflict, "intake":intake})
    if conflict:
        trace["deferred_registry"] = [s["finding_sha256"] for s in conflict]
    result = dict(action="revise", category="inventory", adjudicated_repairs=count+1,
                  trigger="split_revision" if conflict else "unverified_scope" if unknown else "confirmed_revision", **trace)
    if intake:
        result["registry_repairs"] = [*history, dict(intake=intake, sites=batch, unlocated=unknown)]
    return result
