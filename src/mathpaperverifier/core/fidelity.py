"""Join the source graph and compiler evidence without rewriting either input."""
from collections import Counter, defaultdict

from .contracts import digest
from .obligations import proof_targets

INTERFACE = frozenset({"definition_type", "definition_body", "statement_type", "statement_body"})
DIFFERENCES = frozenset({"statement_dependency_difference", "dependency_difference", "step_dependency_difference",
                         "final_dependency_difference", "final_step_dependency_difference"})


def needs_review(edge):
    return edge.get("status") != "outside_branch" and (
        edge.get("status") not in {"traced", "context_only"} or bool(edge.get("alignment", {}).get("issues")))


def interface_edges(checked, nid):
    """A proof edit alone cannot change the judgment on a type or definition."""
    result = {}
    for dep, edge in checked.get("source_dependency_comparison", {}).get(nid, {}).items():
        detail = edge.get("alignment")
        if not detail:
            continue
        paths = {role: path for role, path in detail["paths"].items() if role in INTERFACE}
        expected = "statement" in detail["expected"]
        if expected or paths:
            issues = sorted(set(detail["issues"]) & {"missing_statement", "extra_statement", "ambiguous_owner",
                                                     "missing_declaration", "incomplete_evidence"})
            result[dep] = {"expected": expected, "paths": paths, "issues": issues,
                           "deferred": edge["status"] == "outside_branch"}
    return result


def review_slice(checked, nid, role):
    if role == "statement_review":
        return interface_edges(checked, nid)
    if role == "proof_review":
        steps = {row["node"] + "/" + row["step"] for row in checked.get("proof_step_bindings", [])
                 if row["node"] == nid}
        return [checked.get("source_dependency_comparison", {}).get(nid, {}),
                {step: checked.get("step_dependency_comparison", {}).get(step) for step in steps}]
    return None


def dependency_receipt(inventory, nodes, steps, bindings, mappings):
    edges = [edge for table in (nodes, steps) for group in table.values() for edge in group.values()]
    return {"schema": "source-lean-dependencies/1",
            "source": digest({name: inventory.get(name, []) for name in ("nodes", "premises", "citation_uses")}),
            "lean": digest([mappings, bindings]), "observations": digest([nodes, steps]),
            "counts": {"nodes": len(nodes), "steps": len(steps), "edges": len(edges),
                       "review": sum(needs_review(edge) for edge in edges),
                       "deferred": sum(edge.get("status") == "outside_branch" for edge in edges)}}


def unresolved_coverage(inventory, checked, stage):
    """Independently derive obligations from the manuscript, including premises and citations."""
    nodes = checked.get("source_dependency_comparison", {})
    steps = checked.get("step_dependency_comparison", {})
    bindings, mappings = checked.get("proof_step_bindings", []), checked.get("mappings", [])
    if checked.get("dependency_receipt") != dependency_receipt(inventory, nodes, steps, bindings, mappings):
        yield ("snapshot", "missing_or_stale")
    ids = {node["id"] for node in inventory["nodes"]}
    if nodes.keys() != ids or Counter(row["node"] for row in mappings) != Counter(ids):
        yield ("node_set", "incomplete_or_duplicate")
    premises = {row["id"]: row["dependencies"] for row in inventory["premises"]}
    sources, expected_steps = {}, {}
    for node in inventory["nodes"]:
        nid = node["id"]
        sources[nid] = defaultdict(set)
        for role in ("statement", "proof", "context"):
            for dep in node[role + "_dependencies"]:
                sources[nid][dep].add(role)
        if stage >= 4 and node["scope_role"] == "target":
            for step in node["proof_steps"]:
                key = nid + "/" + step["id"]
                if key in expected_steps:
                    yield (key, "ambiguous_step")
                expected_steps[key] = {dep for pid in step["premises"] for dep in premises[pid]}
    if stage == 5:
        for use in inventory["citation_uses"]:
            dep = "external:" + use["id"]
            sources[use["node"]][dep].add("proof" if use["role"] == "proof" else "context")
            key = use["node"] + "/" + (use.get("step") or "")
            if key in expected_steps and use["role"] == "proof":
                expected_steps[key].add(dep)
    if stage >= 4:
        if (steps.keys() != expected_steps.keys()
                or Counter(row["node"] + "/" + row["step"] for row in bindings) != Counter(expected_steps.keys())):
            yield ("step_set", "incomplete_or_duplicate")
    for table, expected in ((nodes, sources),
                            (steps, {s: {dep: {"proof"} for dep in deps} for s, deps in expected_steps.items()})):
        for owner, roles in expected.items():
            observed = table.get(owner, {})
            for dep in sorted(roles.keys() | observed.keys()):
                edge = observed.get(dep, {})
                detail = edge.get("alignment", {})
                key = owner + "/" + dep
                observed_roles = set(detail.get("observed", []))
                expected_roles = roles.get(dep, set())
                if (not detail or set(detail.get("expected", [])) != expected_roles
                        or observed_roles != detail.get("paths", {}).keys()
                        or any(not isinstance(path, list) or len(path) < 2 or not all(path)
                               for path in detail.get("paths", {}).values())):
                    yield (key, "source_roles_or_evidence_missing")
                elif edge.get("status") == "traced" and (
                        (("statement" in expected_roles) != bool(observed_roles & INTERFACE))
                        or (("proof" in expected_roles) != ("proof" in observed_roles))
                        or not expected_roles or detail.get("issues")):
                    yield (key, "unsupported_trace")
                elif edge.get("status") == "outside_branch":
                    yield (key, "outside_branch")
                elif edge.get("status") == "context_only" and (
                        roles.get(dep) != {"context"} or observed_roles or edge.get("path") or edge.get("type_or_combined_path")):
                    yield (key, "incorrect_context")


def fidelity_status(inventory, audits, reviews, assessment):
    """Separate a documented deviation from current source-faithful verification."""
    issues, exceptions = [], []
    judged = {node["node"]: node for node in assessment["nodes"]}
    rows = defaultdict(list)
    for role, review in reviews.items():
        for row in review.get("checks", []):
            rows[role, row["item"], row["aspect"]].append(row)

    def missing(job, item, reason):
        issues.append({"job": job, "item": item, "reason": reason})

    citations = {use["id"]: use for use in inventory.get("citation_uses", [])}

    citation_dependencies = {"external:" + uid for uid in citations}

    def check(role, nid, item, aspect, *, step=None, dependency=None):
        candidates = rows[role, item, aspect]
        if len(candidates) != 1 or not candidates[0].get("reason", "").strip():
            missing(role, item, aspect + "_missing_or_ambiguous")
            return
        decision = candidates[0]["decision"]
        if decision in {"consistent", "valid"}:
            return
        node = judged[nid]
        repairs = {row["kind"] for row in node["repairs"] if row["verified"]
                   and (step is None or step in row.get("steps", ()))}
        # An adverse judgment about one step cannot borrow a confirmed error
        # from another step of the same theorem. Match structured IDs directly.
        def matches(finding):
            if finding["node"] != nid or finding["id"] not in node["confirmed_findings"]:
                return False
            if finding["scope"] == "citation":
                use = citations.get(finding.get("use"))
                return bool(use and use["node"] == nid and (step is None or use.get("step") == step)
                            and (dependency is None or dependency == "external:" + use["id"]))
            if dependency is not None and dependency in citation_dependencies:
                return False
            if step is not None:
                return finding["scope"] == "proof_step" and finding.get("step") == step
            return finding["scope"] in {"statement", "component", "proof_step"}

        findings = [row["id"] for row in reviews[role].get("findings", []) if matches(row)]
        if node["closed"] and ((decision in {"different", "gap", "invalid"} and findings)
                or (decision == "alternative" and "alternative_proof" in repairs)
                or (decision == "minor_completion" and "routine_completion" in repairs)):
            exceptions.append({"job": role, "node": nid, "item": item, "aspect": aspect, "decision": decision})
        else:
            missing(role, item, aspect + "_unresolved")

    for stage, checked in audits.items():
        job = {3: "interface_checks", 4: "proof_checks", 5: "citation_checks"}[stage]
        for item, reason in unresolved_coverage(inventory, checked, stage):
            missing(job, item, reason)
    final = audits[5]
    counts = Counter()
    proof_nodes = proof_targets(inventory["nodes"])
    for node in inventory["nodes"]:
        nid = node["id"]
        check("graph_review", nid, nid, "dependencies")
        check("statement_review", nid, nid, "direct")
        check("final_review", nid, nid, "final")
        for dep, edge in interface_edges(audits[3], nid).items():
            if edge["issues"]:
                check("statement_review", nid, nid + "/" + dep, "statement_dependency_difference")
        for owner, field, aspect, step_id in [(nid, "source_dependency_comparison", "dependency_difference", None)] + [
                (nid + "/" + step["id"], "step_dependency_comparison", "step_dependency_difference", step["id"])
                for step in node["proof_steps"]]:
            if nid in proof_nodes:
                for dep, edge in audits[4].get(field, {}).get(owner, {}).items():
                    if needs_review(edge):
                        check("proof_review", nid, owner + "/" + dep, aspect, step=step_id, dependency=dep)
            for dep, edge in final.get(field, {}).get(owner, {}).items():
                counts["edges"] += 1
                if needs_review(edge):
                    counts["differences"] += 1
                    check("final_review", nid, owner + "/" + dep, "final_" + aspect, step=step_id, dependency=dep)
    changed = []
    for nid, row in judged.items():
        if row["original_proof"] in {"outside_scope", "not_applicable"}:
            continue
        if row["lean_route"] in {"unresolved", "unavailable"} and not row["closed"]:
            missing("proof_review", nid, "route_unresolved")
        if not row["original_route_formalized"]:
            changed.append(nid)
    state = ("open" if issues else "different" if changed or exceptions else
             "explained" if counts["differences"] else "reviewed")
    return {"status": state, "counts": {"edges": counts["edges"], "differences": counts["differences"],
            "open": len(issues)}, "issues": issues, "exceptions": exceptions, "different_routes": changed,
            "receipts": {str(stage): checked.get("dependency_receipt") for stage, checked in audits.items()}}
