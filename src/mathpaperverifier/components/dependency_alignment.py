"""Compare source edges with compiler references without amending the manuscript.

An unrestricted transitive path preserves the earlier audit evidence. A second
walk stops at manuscript declarations and retains the role of the first edge.
Neither reachability nor an empty difference list certifies mathematical fidelity.
"""

from collections import Counter, defaultdict, deque

from ..core.fidelity import INTERFACE as _INTERFACE
_NAMES = ("statement", "construction", "proof", "conditional_goal", "conditional_proof")


class _Evidence:
    def __init__(self, inventory, mappings, rows):
        self.rows, self.mappings = rows, mappings
        self.kinds = {node["id"]: node["kind"] for node in inventory["nodes"]}
        self.owners = defaultdict(set)
        for nid, mapping in mappings.items():
            for field in _NAMES:
                if name := mapping.get(field):
                    self.owners[name].add(nid)

    def transitive(self, root, field):
        """Original body/all DFS, indexing every target in a single pass per root."""
        paths = {}
        seen = set()
        stack = [[root]]
        while stack:
            path = stack.pop()
            name = path[-1]
            if name in seen:
                continue
            seen.add(name)
            for dep in self.owners.get(name, ()):
                target = self.mappings[dep]
                if name in (target["statement"], target.get("proof")):
                    paths.setdefault(dep, path)
            for child in self.rows.get(name, {}).get(field, ()):
                if child not in seen and (child in self.owners or child in self.rows):
                    stack.append(path + [child])
        return paths

    def _terminal(self, dep, name, role):
        """Mentioning a proposition as an argument need not consume its proof."""
        if role != "proof":
            return role
        target = self.mappings[dep]
        if name in (target.get("proof"), target.get("conditional_proof")):
            return "proof" if self.rows.get(name, {}).get("is_proof") else "unclassified"
        if (name == target.get("construction") or self.kinds.get(dep) == "definition"
                or target.get("status") == "defined" or self.rows.get(name, {}).get("is_proof")):
            return "proof"
        return "proof_statement_only"

    def observe(self, nid, roots, owner_paths=None):
        """One shortest witness per role, traversing unnamed helpers up to the first paper item."""
        queue = deque((name, role, [name]) for name, role in roots if name)
        paths = defaultdict(dict)
        seen = set()
        while queue:
            name, role, path = queue.popleft()
            if (name, role) in seen:
                continue
            seen.add((name, role))
            if len(path) > 1 and name in self.owners:
                for dep in sorted(self.owners[name] - {nid}):
                    paths[dep].setdefault(self._terminal(dep, name, role), path)
                # In particular proof : ownStatement does not prove use of
                # anything that occurs only in the statement's definition.
                continue
            if owner_paths is not None and role == "proof":
                owner_paths[name] = path
            row = self.rows.get(name, {})
            types = set(row.get("type_dependencies", ()))
            terms = set(row.get("body_dependencies", ()))
            annotations = set(row.get("body_type_dependencies", ()))
            other = set(row.get("dependencies", ())) - types - terms - annotations
            if role in {"definition", "statement"}:
                type_role, body_role = role + "_type", role + "_body"
                annotation_role = body_role
            elif role == "proof":
                type_role = "proof_type" if len(path) == 1 else "proof_annotation"
                body_role, annotation_role = role, "proof_annotation"
            else:
                type_role = body_role = annotation_role = role
            # A helper theorem's internal proof is not part of a proposition's type.
            if row.get("is_proof") and role not in ("proof", "unclassified"):
                terms, annotations = (), ()
            for names, next_role in ((types, type_role), (terms, body_role),
                                     (annotations, annotation_role), (other, "unclassified")):
                for child in sorted(names):
                    if child in self.owners or child in self.rows:
                        queue.append((child, next_role, path + [child]))
        return paths

    def scoped(self, deps, assigned):
        """A shared library theorem alone cannot select another node's citation occurrence."""
        for dep in deps:
            if dep.startswith("external:") and dep not in assigned and dep in self.mappings:
                name = self.mappings[dep]["statement"]
                if self.owners[name] & assigned:
                    continue
            yield dep

    def compare(self, dep, expected, paths, record, *, shared=False):
        observed = set(paths)
        issues = []
        if "statement" in expected and not observed & _INTERFACE:
            issues.append("missing_statement")
        if "proof" in expected and "proof" not in observed:
            issues.append("missing_proof")
        if "statement" not in expected and observed & _INTERFACE:
            issues.append("extra_statement")
        if "proof" not in expected and "proof" in observed:
            issues.append("extra_proof")
        if "unclassified" in observed:
            issues.append("incomplete_evidence")
        if "proof_statement_only" in observed:
            issues.append("proposition_as_data")
        if expected == ["context"] and (paths or record.get("path")):
            issues.append("context_used")
        if not expected and paths:
            issues.append("unregistered_reference")
        if record.get("path") and not paths:
            issues.append("transitive_only")
        if (record["status"] != "context_only"
                and (dep not in self.mappings or any(path[-1] not in self.rows for path in paths.values()))):
            issues.append("missing_declaration")
        if any(len(self.owners[path[-1]]) > 1 for path in paths.values()):
            issues.append("ambiguous_owner")
        if shared:
            issues.append("shared_declaration")
        if "owner_path" in record and not record["owner_path"]:
            issues.append("owner_outside_proof_body")
        status = record["status"]
        # Never upgrade an earlier unresolved use. An outside-branch edge
        # must be recomputed in the integrated project.
        if issues and status == "traced":
            status = "review_required"
        alignment = {"expected": expected, "observed": sorted(observed), "paths": paths, "issues": issues}
        return {**record, "status": status, "alignment": alignment}


def align_dependencies(inventory, mappings, rows, previous=None, external_uses=()):
    """Report both missing and unexpected source, proof and context uses."""
    evidence = _Evidence(inventory, mappings, rows)
    external = defaultdict(lambda: defaultdict(set))
    for use in external_uses:
        role = "proof" if use["role"] == "proof" else "context"
        external[use["node"]][role].add("external:" + use["id"])
    result = {}
    for node in inventory["nodes"]:
        nid = node["id"]
        mapping = mappings[nid]
        statement = mapping["statement"]
        proof = mapping.get("proof") or mapping.get("conditional_proof")
        roots = [(statement, "definition" if node["kind"] == "definition" else "statement"),
                 (mapping.get("construction"), "definition")]
        if proof:
            roots.append((proof, "proof" if rows.get(proof, {}).get("is_proof") else "unclassified"))
        actual = evidence.observe(nid, roots)
        roles = {role: set(node.get(role + "_dependencies", ())) | external[nid][role]
                 for role in ("statement", "proof", "context")}
        required = roles["statement"] | roles["proof"]
        old = (previous or {}).get(nid, {})
        body = evidence.transitive(proof or statement, "body_dependencies")
        combined = evidence.transitive(proof or statement, "dependencies") if required else {}
        compared = result[nid] = {}
        assigned = external[nid]["proof"] | external[nid]["context"]
        observed = set(evidence.scoped(actual.keys() | (body.keys() - {nid}), assigned))
        for dep in sorted(required | roles["context"] | observed | old.keys()):
            expected = [role for role, deps in roles.items() if dep in deps]
            path, combined_path = body.get(dep), combined.get(dep)
            record = {"roles": expected, "path": path}
            if dep in required:
                if dep not in mappings:
                    record["status"] = "outside_branch" if not dep.startswith("external:") else "review_required"
                else:
                    record["type_or_combined_path"] = combined_path
                    record["status"] = "traced" if path else "type_only" if combined_path else "review_required"
            elif not path and dep not in actual:
                record["status"] = "context_only"
            else:
                record["status"] = "lean_new_use"
            compared[dep] = evidence.compare(dep, expected, actual.get(dep, {}), old.get(dep, record))
    return result


def align_steps(inventory, mappings, rows, step_bindings, previous=None, *, external_uses=None):
    """Step ranges locate a declaration, not a particular subexpression of its proof."""
    evidence = _Evidence(inventory, mappings, rows)
    premises = {row["id"]: row["dependencies"] for row in inventory["premises"]}
    expected = {(node["id"], step["id"]): {dep for pid in step["premises"] for dep in premises[pid]}
                for node in inventory["nodes"] for step in node["proof_steps"]}
    for use in (inventory.get("citation_uses", ()) if external_uses is None else external_uses):
        if (use["role"] == "proof" and (use["node"], use.get("step")) in expected
                and (external_uses is not None or "external:" + use["id"] in mappings)):
            expected[use["node"], use["step"]].add("external:" + use["id"])
    counts = Counter(binding["owner"] for binding in step_bindings)
    bodies, observed, owners, result = {}, {}, {}, {}
    for binding in step_bindings:
        step, owner = binding["mapping"], binding["owner"]
        nid, sid = step["node"], step["step"]
        key = nid + "/" + sid
        targets = expected[nid, sid]
        old = (previous or {}).get(key, {})
        for name in step["declarations"]:
            if name not in bodies:
                bodies[name] = evidence.transitive(name, "body_dependencies")
        if nid not in owners:
            # The source-range owner must be reachable from the proof term.
            # A combined type/body path alone does not establish this.
            root = mappings[nid].get("proof") or mappings[nid].get("conditional_proof")
            owners[nid] = {}
            if root and rows.get(root, {}).get("is_proof"):
                observed[nid, root] = evidence.observe(nid, [(root, "proof")], owners[nid])
        if (nid, owner) not in observed:
            role = "proof" if rows.get(owner, {}).get("is_proof") else "unclassified"
            observed[nid, owner] = evidence.observe(nid, [(owner, role)])
        actual = observed[nid, owner]
        shared = counts[owner] > 1
        # Do not duplicate every reference across every step in a shared
        # declaration. The enclosing node still gets the full reverse audit.
        extra = set() if shared else {dep for dep, paths in actual.items()
                                     if paths.keys() - {"proof_type", "proof_annotation"}}
        compared = result[key] = {}
        assigned = {dep for dep in targets if dep.startswith("external:")}
        for dep in sorted(targets | set(evidence.scoped(extra, assigned)) | old.keys()):
            path = next((bodies[name][dep] for name in step["declarations"] if dep in bodies[name]), None)
            record = {"path": path, "status": "traced" if path else "review_required", "scope": "owning_declaration"}
            record = {**old.get(dep, record), "owner": owner, "owner_path": owners[nid].get(owner)}
            compared[dep] = evidence.compare(dep, ["proof"] if dep in targets else [],
                                             actual.get(dep, {}), record, shared=shared)
    return result
