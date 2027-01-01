"""Evidence consulted by individual Step 2 judgments."""
from collections import defaultdict

from ..core.traversal import walk
from ..core.contracts import digest, index_by_id
from ..core.obligations import PASSAGE_REVIEW, passage_review_rows
from ..core.policy import census_units, data, payload_path
from ..core.source import passage_identity
from .source import census_location_candidates


DISPLAY_FIELDS = {"ordinal", "pdf_location", "proof_pdf_location"}
STATEMENT_FIELDS = ("id", "kind", "label", "origin", "printed_number", "tex_label", "supplement_number",
                    "parent_item", "scope_role", "source", "clauses", "statement_dependencies", "context_dependencies")
SOURCE_FIELDS = {"file", "start_line", "end_line", "excerpt"}


def overlaps(left, right):
    return (left["file"] == right["file"] and left["start_line"] <= right["end_line"]
            and right["start_line"] <= left["end_line"])


def proof_steps_at(node, spans, ids=(), intersects=overlaps):
    """Keep explicitly linked inferences and all possible overlaps."""
    return [step for step in node["proof_steps"] if step["id"] in ids or any(
        span and intersects(span, step["source"]) for span in spans)]


def reference_step_checks(node, steps):
    """Only checks linked to the exact consumption steps in this reference scope."""
    steps = {r["id"] for r in steps}
    return [g for g in node.get("required_checks", ()) if g.get("step") in steps]


class ReviewEvidence:
    def __init__(self, inputs):
        self.inventory = data(inputs, "inventory")
        self.census = data(inputs, "independent_inventory")
        checked = data(inputs, "inventory_checks")
        self.inference_plan = defaultdict(list)
        for entry in checked.get("inference_plan", {}).get("entries", []):
            self.inference_plan[entry["node"]].append(entry)
        self.nodes = index_by_id(self.inventory["nodes"])
        self.premises = index_by_id(self.inventory["premises"])
        self.uses = index_by_id(self.inventory["citation_uses"])
        self.externals = index_by_id(self.inventory["external_results"])
        self.references = {}
        self.by_node = defaultdict(list)
        for row in checked["cross_references"]:
            self.references[row["node"] + "/" + row["candidate"]["id"]] = row
            self.by_node[row["node"]].append(row)
        self.premise_origins = defaultdict(list)
        for row in checked.get("premise_origin_bindings", []):
            self.premise_origins[row["premise"]].append(row)
        self.observations = census_units(self.census)
        self.observation_nodes = index_by_id(self.census["nodes"])
        self.passages = passage_review_rows(checked)
        self.pdf_anchors = checked.get("pdf_anchors", {})
        self.observed_references = {f"census-reference:{index}": row for index, row in
                                    enumerate(self.census.get("references", []), 1)}
        self.view = payload_path(inputs, "intake", data(inputs, "intake")["view"]) if "artifact" in inputs["intake"] else None
        self.positions = {}
        self.reference_occurrences = self.bind_reference_occurrences()
        self.edition = {key: inputs[key]["manifest"]["sha256"] for key in ("intake", "independent_inventory")}

    def exact_passage(self, span):
        if self.view is None:
            return digest(span)
        # The source view is immutable for one review. Index the exact fields
        # used by source_span, including disambiguation of repeated excerpts.
        # Re-serializing and hashing every pair dominates large overlap joins.
        offsets = span.get("offsets")
        key = (span["file"], span["start_line"], span["end_line"], span["excerpt"],
               (offsets["start"], offsets["end"]) if offsets else None)
        if key not in self.positions:
            self.positions[key] = passage_identity(span, self.view)
        return self.positions[key]

    def exact_evidence(self, value):
        if isinstance(value, dict):
            if SOURCE_FIELDS <= value.keys():
                return self.exact_passage(value)
            return {key: self.exact_evidence(row) for key, row in value.items()}
        if isinstance(value, (tuple, list)):
            return [self.exact_evidence(row) for row in value]
        return value

    def intersects(self, left, right):
        if self.view is None:
            return overlaps(left, right)
        file, start, end = self.exact_passage(left)
        other_file, other_start, other_end = self.exact_passage(right)
        return file == other_file and start < other_end and other_start < end

    def location_basis(self, owner, item, *, statement=False):
        # When the subject already matches an exact registered statement,
        # another theorem's proof enclosure is navigation context, not a
        # competing statement. Preserve any competing statement positions.
        bound = self.exact_passage(item["source"]) if statement else None
        pieces = [owner["source"], *(row["source"] for row in owner["clauses"])]
        nid = owner["id"] if statement and any(self.exact_passage(span) == bound for span in pieces) else None
        return census_location_candidates(self.inventory["nodes"], [item], statement_owner=nid).get(item["id"], [])

    def bind_reference_occurrences(self):
        """Bind each independent reference only when its exact occurrence is unique."""
        if not self.observed_references or self.view is None:
            return {}
        bound = {}
        for iid, observed in self.observed_references.items():
            file, lo, hi = self.exact_passage(observed["source"])
            matches = [row for row in self.references.values()
                       if row["candidate"]["target"] == observed["target"]
                       and row["candidate"]["source"]["file"] == file
                       and lo <= row["candidate"]["start_offset"]
                       < row["candidate"]["end_offset"] <= hi]
            if len({row["candidate"]["id"] for row in matches}) == 1:
                bound[iid] = sorted(matches, key=lambda row: row["node"])
        return bound

    def statement(self, node):
        view = {key: node[key] for key in STATEMENT_FIELDS}
        view["clauses"] = [{key: value for key, value in row.items() if key != "check"} for row in node["clauses"]]
        for c in view["clauses"]:
            if "roles" in c:
                c["roles"]={k:v for k,v in c["roles"].items() if k!="check_only"}
        view["sources"] = [row for row in node["sources"] if row["role"] != "proof"]
        return view

    def context(self, roots, *, additional=()):
        def parents(key):
            row = self.nodes[key]
            return row["statement_dependencies"] + row["context_dependencies"]

        nodes = set()
        for key in walk(set(roots) | set(additional), parents):
            if self.nodes.get(key) is None:
                return None
            nodes.add(key)
        inventory = self.inventory
        contributions = [row for row in inventory["contributions"] if nodes.intersection(row["nodes"])]
        problem_ids = {key for row in contributions for key in row["problems"]}
        return {
            "statements": [self.statement(self.nodes[key]) for key in sorted(nodes)],
            "scope": {key: inventory[key] for key in ("sections", "excluded", "scope_resolution")},
            "materials": [row for row in inventory["materials"] if not row["nodes"] or nodes.intersection(row["nodes"])],
            "contributions": contributions,
            "problems": [row for row in inventory["problems"] if row["id"] in problem_ids or
                         any(nodes.intersection(part["nodes"]) for part in row["parts"])],
        }

    def proof_context(self, steps, *, references=(), uses=(), premises=()):
        premise_ids = {pid for step in steps for pid in step["premises"]} | set(premises)
        premise_ids.update(pid for use in uses for pid in use["context"])
        premise_ids.update(row["resolution"]["local_premise"] for row in references if row["resolution"].get("local_premise"))
        registered = [self.premises[pid] for pid in sorted(premise_ids)]
        origin_nodes = {row["node"] for row in registered}
        dependencies = {nid for row in registered for nid in row["dependencies"]}
        record = {"steps": steps, "references": list(references), "uses": list(uses), "premises": registered,
                  "premise_origins": {pid: self.premise_origins[pid] for pid in sorted(premise_ids)},
                  "external_results": [self.externals[key] for key in sorted({use["external"] for use in uses})]}
        # Bind the chosen producer, including local inputs, even if two
        # constructions occupy the same printed passage. Legacy support
        # without an explicit selection keeps its original evidence basis.
        selected = {(p["node"],p["step"]) for row in registered for s in row.get("supporting_sources",[])
                    if (p := s.get("producer"))}
        if selected:
            record["producers"] = []
            for owner, sid in sorted(selected):
                n = self.nodes[owner]
                step = next(s for s in n["proof_steps"] if s["id"] == sid)
                record["producers"].append(dict(node=owner, step=step,
                    premises=[self.premises[k] for k in step["premises"]],
                    goals=[c for c in n["required_checks"] if c["step"] == sid]))
        return record, origin_nodes | dependencies

    def node_evidence(self, node, aspect):
        nid = node["id"]
        if aspect == "inventory":
            # This judgment covers the registered source items and goals. The
            # particular use of each premise is checked under dependencies.
            local = {key: value for key, value in node.items()
                     if key not in {"proof_dependencies", "proof_steps", "ordinal"}}
            locations = self.pdf_anchors.get(nid, {})
            for part, field in (("statement", "pdf_location"), ("proof", "proof_pdf_location")):
                if locations.get(part, {}).get("status") == "verified":
                    local.pop(field, None)
            local["proof_steps"] = [{key: value for key, value in row.items() if key != "premises"}
                                    for row in node["proof_steps"]]
            return local, {"locations": self.location_basis(node, node, statement=True),
                           "pdf_anchors": locations}, self.context({nid})
        uses = [row for row in self.uses.values() if row["node"] == nid]
        premises = [row["id"] for row in self.premises.values() if row["node"] == nid]
        proof, linked = self.proof_context(node["proof_steps"], references=self.by_node[nid], uses=uses, premises=premises)
        local = {key: value for key, value in node.items() if key not in DISPLAY_FIELDS | {"required_checks", "clauses"}}
        # A changed allocation changes what the dependency reader must justify.
        if nid in self.inference_plan:
            local["inference_coverage"] = self.inference_plan[nid]
        if any("roles" in c for c in node["clauses"]):
            checks = index_by_id(node["required_checks"])
            local["clause_roles"] = [[c, checks[c["check"]]] for c in node["clauses"]]
            linked.update(dep for _,check in local["clause_roles"] for dep in check["allowed_dependencies"])
        return local, proof, self.context({nid}, additional=set(node["proof_dependencies"]) | linked)

    def reference_evidence(self, row):
        node = self.nodes[row["node"]]
        resolution = row["resolution"]
        resolved = resolution.get("resolved_node")
        use = self.uses.get(resolution.get("use"))
        source = row["candidate"].get("source")
        steps = proof_steps_at(node, [source], {resolution.get("local_step"), use.get("step") if use else None},
                               self.intersects)
        proof, linked = self.proof_context(steps, references=[row], uses=[use] if use else [])
        if checks := reference_step_checks(node, steps):
            proof["local_checks"] = checks
            linked.update(dep for check in checks for dep in check.get("allowed_dependencies", []))
        if resolved:
            linked.update([resolved])
        if printed := resolution.get("label_owner"):
            linked.add(printed)
        context = self.context({node["id"]}, additional=linked)
        # Leave an unlocated proof reference on the full local proof basis.
        unlocated = resolution.get("role") == "proof" and not steps
        owner = {"proof_source": node["proof_source"] if resolution.get("role") == "proof" else None,
                 "is_proof_dependency": resolved in node["proof_dependencies"],
                 "is_statement_dependency": resolved in node["statement_dependencies"],
                 "is_context_dependency": resolved in node["context_dependencies"],
                 "unlocated_proof": self.node_evidence(node, "dependencies") if unlocated else None}
        if unlocated and owner["unlocated_proof"][2] is None:
            return None
        return owner, proof, context

    def observed_item(self, iid):
        observation = self.observations[iid]
        observed = self.observation_nodes[observation["node"]]
        kind = observation["kind"]
        field = {"clause": "clauses", "risk": "risks", "step": "proof_steps"}.get(kind)
        return observed if field is None else next(
            row for row in observed[field] if iid == observed["id"] + "/" + kind + ":" + row["id"])

    def coverage_evidence(self, iid, match):
        owner = self.nodes.get(match["node"])
        if owner is None:
            return None
        kind = self.observations[iid]["kind"]
        item = self.observed_item(iid)
        checks = [row for row in owner["required_checks"] if row["id"] in match["checks"]]
        locations = self.location_basis(owner, item, statement=kind in {"node", "clause"})
        selected_steps = (proof_steps_at(owner, [item["source"]], {row["step"] for row in checks}, self.intersects)
                          if kind == "step" else [])
        if kind == "step" and not selected_steps:
            selected_steps = owner["proof_steps"]
        step_ids = {step["id"] for step in selected_steps}
        references = [row for row in self.by_node[owner["id"]] if
                      row["resolution"].get("local_step") in step_ids]
        uses = [use for use in self.uses.values() if use["node"] == owner["id"] and
                use["step"] in step_ids]
        proof, linked = self.proof_context(selected_steps, references=references, uses=uses)
        if kind == "step":
            linked.update(owner["proof_dependencies"])
        if kind == "risk":
            checks = owner["required_checks"]
        linked.update(dep for row in checks for dep in row["allowed_dependencies"])
        local = {"match": match, "observed": item, "locations": locations, "checks": checks,
                 "proof_source": owner["proof_source"] if kind in {"node", "step"} else None,
                 "risks": owner["risks"] if kind == "risk" else []}
        return local, proof, self.context({owner["id"]}, additional=linked)

    def passage_evidence(self, passage):
        uses = passage["uses"]
        owners = {use["node"] for use in uses}
        step_ids = {(use["node"], use["step"]) for use in uses}
        steps = [row for nid in sorted(owners) for row in self.nodes[nid]["proof_steps"] if (nid, row["id"]) in step_ids]
        proof, linked = self.proof_context(steps)
        dependencies = {dep for nid in owners for dep in self.nodes[nid]["proof_dependencies"]}
        return passage, proof, self.context(owners, additional=linked | dependencies)

    def evidence_for(self, key, match=None):
        item, aspect = key
        if aspect in {"inventory", "dependencies"}:
            evidence = self.node_evidence(self.nodes[item], aspect)
        elif aspect == "dependency_role" and item in self.references:
            evidence = self.reference_evidence(self.references[item])
        elif aspect == "dependency_role" and item in self.reference_occurrences:
            linked = [self.reference_evidence(row) for row in self.reference_occurrences[item]]
            if any(proof is None or proof[-1] is None for proof in linked):
                return None
            evidence = (self.observed_references[item], linked)
        elif aspect == "coverage" and match and match["node"]:
            evidence = self.coverage_evidence(match["observed"], match)
        elif aspect == PASSAGE_REVIEW:
            evidence = self.passage_evidence(self.passages[item])
        else:
            # Whole-paper coverage, exclusions and observations with no exact
            # registry owner keep their independent coverage pass.
            return None
        if evidence is None or evidence[-1] is None:
            return None
        return evidence

    def binding(self, key, match=None, *, census_prefix=False):
        evidence = self.evidence_for(key, match)
        if evidence is None:
            return None
        # This narrower binding is used only after the controller has verified
        # the census is an append-only supplement of the same frozen edition.
        edition = {"intake": self.edition["intake"]} if census_prefix else self.edition
        return digest({"edition": edition, "check": key, "evidence": self.exact_evidence(evidence)})

    def has_local_finding(self, key, node, match, findings):
        """A located finding reopens affected uses or goals, even before repair."""
        item, aspect = key
        if aspect == PASSAGE_REVIEW:
            passage = self.passages[item]
            return any("proof" in finding["facets"] and self.intersects(finding["source"], passage["source"])
                       for use in passage["uses"] for finding in findings.get(use["node"], []))
        if aspect == "dependency_role" and item in self.reference_occurrences:
            return any(self.has_local_finding((row["node"] + "/" + row["candidate"]["id"], aspect),
                                              row["node"], None, findings)
                       for row in self.reference_occurrences[item])
        local = findings.get(node, [])
        if not local:
            return False
        if aspect == "inventory":
            return any(finding["facets"] & {"goal", "locator"} for finding in local)
        proof = [finding for finding in local if "proof" in finding["facets"]]
        if aspect == "dependencies":
            return bool(proof)
        if aspect == "dependency_role" and item in self.references:
            span = self.references[item]["candidate"].get("source")
            return bool(proof) and (not span or any(self.intersects(finding["source"], span) for finding in proof))
        if aspect == "coverage" and match:
            if any(finding.get("reopened_check") in match["checks"] for finding in local):
                return True
            kind = self.observations[match["observed"]]["kind"]
            span = self.observed_item(match["observed"])["source"]
            for finding in local:
                if not self.intersects(finding["source"], span):
                    continue
                # A page correction without a verified range can still
                # change which written inference the reviewer must inspect.
                if kind == "step" and finding["facets"] & {"proof", "locator"}:
                    return True
                if "goal" not in finding["facets"]:
                    continue
                # A separate new goal is reviewed under owner inventory. Keep
                # the independently matched node or sibling certificate only
                # when its complete evidence (checked by the caller) survives.
                if (kind in {"node", "clause"} and finding.get("separate_goal")
                        and finding["separate_goal"] not in match["checks"]
                        and (kind == "node" or match["checks"])):
                    continue
                return True
            return False
        return False
