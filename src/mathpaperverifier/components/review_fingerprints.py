"""Per-item mathematical evidence computed from an accepted compiler extraction."""
from collections import defaultdict

from ..core.contracts import digest
from ..core.files import file_sha256


def _compiled_terms(project, catalogue):
    """Use the same closure algorithm before dispatch, during review and after integration."""
    local = {row["lean_name"]: row for row in catalogue["declarations"]}
    imported = {row["lean_name"] for row in catalogue.get("inspected_declarations", [])}
    configs = {name: file_sha256(project / name)
               for name in ("lean-toolchain", "lakefile.toml", "lakefile.lean", "lake-manifest.json")
               if (project / name).is_file()}
    config = digest(configs)
    # Compile each constant's evidence once, even when many manuscript items use it.
    constants = {}
    complete_build = (digest([catalogue["scanned_files"], catalogue["imported_module_fingerprints"],
                              catalogue["toolchain_executables"], catalogue["lean_toolchain"], config])
                      if all(catalogue.get(key) for key in ("scanned_files", "imported_module_fingerprints",
                                                            "toolchain_executables", "lean_toolchain")) else None)
    # Older receipts did not extract the constructor order or recursor reduction
    # rules. They cannot certify reuse across a changed build using types alone.
    legacy_kernel_context = complete_build
    sources = {}
    from .lean import declaration_source

    def closure(roots, proof):
        if any(name not in local and name not in imported for name in roots):
            return None
        selected = {}
        pending = [name for name in roots if name in local]
        while pending:
            name = pending.pop()
            if name in selected:
                continue
            row = local[name]
            use_body = proof or not row["is_proof"]
            key = name, use_body
            if key not in constants:
                if not row.get("type_expr_repr") or "type_dependencies" not in row:
                    return None
                fields = ("module", "kind", "is_proof", "unsafe", "partial", "level_parameters",
                          "type_expr_repr", "expanded_type_expr_repr", "type_dependencies")
                deps = set(row["type_dependencies"])
                if use_body:
                    fields += ("body_expr_repr", "body_expr_archive", "dependencies",
                               "body_type_dependencies", "body_dependencies", "axioms")
                    deps.update(row["dependencies"])
                    deps.update(row["body_type_dependencies"])
                    deps.update(row["body_dependencies"])
                bound = {field: row.get(field) for field in fields}
                if row["kind"] in {"inductive", "constructor", "recursor", "quotient"}:
                    if row.get("kernel_review_info") is None:
                        if not legacy_kernel_context:
                            return None
                        bound["legacy_kernel_context"] = legacy_kernel_context
                    else:
                        bound["kernel_review_info"] = row["kernel_review_info"]
                        refs = row["kernel_review_refs"]
                        bound["kernel_review_refs"] = refs
                        deps.update(refs)
                if use_body and row.get("source_file") and row.get("source_range"):
                    # A reviewer may have relied on a printed helper proof, even
                    # when the replacement script elaborates to the same term.
                    bound["lean_source"] = declaration_source(project, row, sources)
                constants[key] = digest(bound), deps.intersection(local)
            selected[name], children = constants[key]
            pending.extend(children - selected.keys())
        return digest([sorted(roots), selected])

    return config, complete_build, closure


def _interface_roots(mapping, binding):
    roots = {row["goal"] for row in binding["local_goals"].values()} | {mapping["statement"]}
    if mapping["construction"]:
        roots.add(mapping["construction"])
    return roots


def reviewed_interface_changes(project, catalogue, previous):
    """Detect displaced helpers even outside a branch's selected nodes.

    Replay *previous* roots against the full new catalogue. Missing legacy slices
    still require the integration gate and never authorize any review reuse.
    """
    old = previous.get("review_inputs") or {}
    if (old.get("schema") != "compiled-review-inputs/1" or not old.get("build_config")
            or not all(catalogue.get(key) for key in ("complete", "includes_private", "includes_unused"))):
        return []
    config, _, closure = _compiled_terms(project, catalogue)
    changes = []
    for mapping in previous["mappings"]:
        nid = mapping["node"]
        before = old["nodes"][nid]["interface"]
        if not before:
            continue
        roots = _interface_roots(mapping, previous["node_bindings"][nid])
        current = closure(roots, False)
        if current != before or config != old["build_config"]:
            changes.append({"node": nid, "roots": sorted(roots), "previous": before, "current": current,
                            "build_configuration_changed": config != old["build_config"]})
    return changes


def compiled_review_fingerprints(project, catalogue, candidate, bindings):
    """Bind reachable local constant terms; external constants stay guarded by the import map."""
    if not catalogue.get("complete") or not catalogue.get("includes_private") or not catalogue.get("includes_unused"):
        return {}
    config, complete_build, closure = _compiled_terms(project, catalogue)
    goals = {iid: nid for nid, binding in bindings.items() for iid in binding["local_goals"]}
    certificates = defaultdict(list)
    for check in candidate["local_checks"]:
        if check["id"] in goals:
            certificates[goals[check["id"]]].append(check)
    contexts = defaultdict(list)
    for context in candidate["local_contexts"]:
        if context["id"] in goals:
            nid = goals[context["id"]]
            contexts[nid].append(context)
            certificates[nid].extend(p["certificate"] for p in context["premises"] if p["certificate"])
    steps = defaultdict(list)
    for step in candidate["proof_steps"]:
        steps[step["node"]].extend(step["declarations"])
    repairs = defaultdict(dict)
    for repair in candidate["repairs"]:
        names = [repair["original_goal"], repair["revised_goal"], repair["revised_proof"],
                 *repair["added_lemmas"], *repair["allowed_dependencies"]]
        if repair["original_certificate"]:
            names.append(repair["original_certificate"])
        witness = closure(set(names), True)
        repairs[repair["node"]][repair["id"]] = digest([repair, witness]) if witness else None

    output = {}
    for mapping in candidate["mappings"]:
        nid = mapping["node"]
        if nid not in bindings:
            continue
        roots = _interface_roots(mapping, bindings[nid])
        pair_rows = certificates[nid]
        context = sorted(contexts[nid], key=lambda c: c["id"])
        evidence = closure({name for row in pair_rows for name in (row["goal"], row["proof"])}, True)
        proof_roots = roots | set(steps[nid]) | set(mapping["conditional_parameters"])
        proof_roots.update(mapping[field] for field in ("proof", "conditional_goal", "conditional_proof") if mapping[field])
        proof = closure(proof_roots, True)
        proof_roles = {key: mapping[key] for key in ("proof", "conditional_goal", "conditional_proof", "conditional_parameters")}
        output[nid] = {
            "interface": closure(roots, False),
            "proof": digest([proof_roles, proof]) if proof else None,
            "context": digest([context, sorted(pair_rows, key=lambda row: (row["id"], row["goal"], row["proof"])), evidence]) if evidence else None,
            "status": mapping["status"],
            "repairs": repairs[nid],
            "exact_fallback": digest([complete_build, mapping, context, pair_rows, steps[nid],
                                      [row for row in candidate["repairs"] if row["node"] == nid]])
                              if complete_build else None,
        }
    record = {"schema": "compiled-review-inputs/1", "build_config": config, "nodes": output}
    if candidate.get("uses"):
        # Application certificates need their own reachable proof terms, even
        # when they are absent from the printed theorem's local-goal list.
        def application(use):
            names = {row[k] for row in candidate["local_checks"]
                     if row["id"].startswith("use:" + use["id"] + ":") for k in ("goal", "proof")}
            if use.get("result_declaration"):
                names.add(use["result_declaration"])
            return closure(names, True) if names else None
        record["citation_uses"] = {use["id"]:application(use) for use in candidate["uses"]}
    return record
