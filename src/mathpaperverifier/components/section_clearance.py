"""Check which source windows can enter local Lean review before the full graph."""
from collections import defaultdict
from pathlib import Path
import re

from ..core.batches import paper_layout
from ..core.traversal import reachable
from ..core.contracts import digest, receipt_pointer, require
from ..core.files import receipt_json
from ..core.obligations import PASSAGE_REVIEW, mandatory_goals, source_premises
from ..core.pdf_anchors import requested_ranges
from ..core.policy import data, graph_match_binding, review_requirements, unique, validate_graph_matches
from ..core.readiness import material_impacts
from ..core.review_reuse import sessions
from .graph_evidence import ReviewEvidence


INPUTS = ("intake", "inventory", "inventory_checks", "independent_inventory")
EDGES = ("statement_dependencies", "proof_dependencies", "context_dependencies")
SCHEMA = "mpv-section-source-clearance/1"
POSITIVE = {"consistent", "valid"}


def load_graph_wave(review, inputs):
    """Read a controller-published wave for exactly these four source inputs."""
    from .graph_review import OUTCOMES

    root, manifest = Path(review["artifact"]), review["manifest"]
    require(manifest["sha256"] == digest(manifest["files"]), "Graph review file manifest changed.")

    def checked(name):
        return receipt_json(review, name, "Graph review file changed: ")

    context = checked("controller-context.json")
    require(context["task"]["id"] == context["task"]["role"] == "graph_review"
            and context["inputs"] == {key: receipt_pointer(inputs[key]) for key in INPUTS},
            "Graph review belongs to different controller inputs.")
    result = checked("component-result.json")
    if OUTCOMES not in manifest["files"] and "adjudication.json" in manifest["files"]:
        from ..core.store import Store
        from .graph_continuity import validated_adjudication
        store = Store(root.parent.parent)
        local_hold = result["outcome"] == "blocked"
        saved = (store.held_graph(review["attempt"]) if local_hold
                 else store.revision_submission(review["attempt"], "graph_review"))
        require(saved and saved["manifest"] == manifest and Path(saved["artifact"]) == root
                and result == saved["result"] == review["result"], "Unbound local adjudication.")
        outcomes = validated_adjudication(store, review["attempt"], local_hold=local_hold)
        require(outcomes, "No admissible graph decisions.")
        return outcomes, {"attempt":review["attempt"],"artifact_sha256":manifest["sha256"]}
    require(result == review["result"] and not result["synthetic"] and result["outcome"] in {"complete", "needs_revision"},
            "Only a published independent graph review can provide section evidence.")
    outcomes = checked(OUTCOMES)
    observed = checked("usage-observation.json")
    fresh_sessions = {row["session"] for name, row in outcomes.items()
                      if name != "retained-by-item" and not row.get("retained_from")}
    require(observed["completed"] and not observed["synthetic"]
            and fresh_sessions <= set(observed["sessions"]) == sessions(result),
            "Early graph scopes need actual observed independent sessions.")
    provenance = {"attempt": review["attempt"], "artifact_sha256": manifest["sha256"]}
    return outcomes, provenance


class SectionEvidence:
    def __init__(self, inputs, matches=()):
        self.inputs = inputs
        self.review = ReviewEvidence(inputs)
        self.inventory, self.nodes, self.census = self.review.inventory, self.review.nodes, self.review.census
        self.sections = unique(self.inventory["sections"])
        self.layout = paper_layout(self.inventory)
        self.expected = review_requirements("graph_review", inputs)
        self.checked = data(inputs, "inventory_checks")
        require(self.checked.get("ok") and self.checked.get("nodes") == len(self.nodes),
                "Section review needs the mechanical checks for this complete inventory.")
        require(all(inputs[name]["result"]["outcome"] == "complete" for name in INPUTS),
                "Section review needs committed source prerequisites.")
        self.sections_by_file = defaultdict(list)
        for section in self.sections.values():
            span = section["source"]
            self.sections_by_file[span["file"]].append((span["start_line"], section["id"]))
        for boundaries in self.sections_by_file.values():
            boundaries.sort()
        self.node_spans = {nid: self.spans(node) for nid, node in self.nodes.items()}
        self.goals = defaultdict(list)
        for goal in mandatory_goals(self.inventory).values():
            self.goals[goal["node"]].append(goal)
        self.statement_spans = {
            nid: [node["source"], *(r["span"] for r in node["sources"] if r["role"] != "proof"),
                  *(r["source"] for r in node["clauses"]), *(goal["source"] for goal in self.goals[nid])]
            for nid, node in self.nodes.items()
        }
        self.observed = {iid: {"unit": unit, "item": self.review.observed_item(iid)}
                         for iid, unit in self.review.observations.items()}
        self.matches = {row["observed"]: {k: row[k] for k in ("observed", "node", "checks")} for row in matches}
        self.rows_by_node = {nid: {(nid, "inventory"), (nid, "dependencies")} for nid in self.nodes}
        self.statement_rows = {nid: set(rows) for nid, rows in self.rows_by_node.items()}
        self.rows_by_section = defaultdict(set)
        self.row_sources = {}
        self.record_source_rows()
        self.closures = {}
        self.fingerprints = {}
        self.validated_retained = set()
        self.unavailable = {row["node"] for row in material_impacts(self.inventory) if row["dimension"] == "statement"}
        self.goal_context = {nid: {goal["id"]: [row["id"] for row in source_premises(self.inventory, goal)]
                                   for goal in self.goals[nid]} for nid in self.nodes}
        self.required_premises = {nid: {pid for ids in self.goal_context[nid].values() for pid in ids}
                                  for nid in self.nodes}
        self.dependency_graph = {(nid, statement_only): self.prerequisites(nid, statement_only)
                                 for nid in self.nodes for statement_only in (False, True)}

    @staticmethod
    def spans(node):
        return [span for span in (node["source"], node["proof_source"], *(r["span"] for r in node["sources"]),
                                  *(r["source"] for r in node["proof_steps"])) if span]

    def section_at(self, span):
        if not span:
            return None
        boundaries = self.sections_by_file[span["file"]]
        found = [section for line, section in boundaries if line <= span["start_line"]]
        if not found:
            return None
        boundary = self.sections[found[-1]]["source"]["start_line"]
        same = [section for line, section in boundaries if line == boundary]
        return same[0] if len(same) == 1 else None

    def links(self, key, span, payload):
        if key not in self.expected:
            return
        self.row_sources[key] = payload
        bibliography_heading = key[0].startswith("census-section:") and re.fullmatch(
            r"\\begin\{thebibliography\}\{[^{}]+\}", span["excerpt"].strip())
        if not bibliography_heading and (section := self.section_at(span)):
            self.rows_by_section[section].add(key)
        for nid, sources in self.node_spans.items():
            if any(self.review.intersects(span, source) for source in sources):
                self.rows_by_node[nid].add(key)
            if any(self.review.intersects(span, source) for source in self.statement_spans[nid]):
                self.statement_rows[nid].add(key)

    def record_source_rows(self):
        for iid, observed in self.observed.items():
            self.links(("census:" + iid, "coverage"), observed["item"]["source"], observed)
        for item, observed in self.review.observed_references.items():
            key = (item, "dependency_role")
            candidates = self.review.reference_occurrences.get(item, [])
            self.links(key, observed["source"], {"observation": observed, "registrations": candidates})
            for entry in candidates:
                self.rows_by_node[entry["node"]].add(key)
                if entry["resolution"]["role"] != "proof":
                    self.statement_rows[entry["node"]].add(key)
        for iid, row in self.review.references.items():
            key = (iid, "dependency_role")
            self.row_sources[key] = row
            self.rows_by_node[row["node"]].add(key)
            nid = row["node"]
            if (row["resolution"]["role"] != "proof" or
                    any(self.review.intersects(row["candidate"]["source"], goal["source"]) for goal in self.goals[nid])):
                self.statement_rows[nid].add(key)
        for iid, passage in self.review.passages.items():
            key = (iid, PASSAGE_REVIEW)
            self.row_sources[key] = passage
            for use in passage["uses"]:
                nid = use["node"]
                self.rows_by_node[nid].add(key)
                if any(goal["step"] == use["step"] for goal in self.goals[nid]):
                    self.statement_rows[nid].add(key)
        for section in self.census["sections"]:
            self.links(("census-section:" + section["id"], "coverage"), section["source"], section)

    def prerequisites(self, nid, statement_only):
        node = self.nodes[nid]
        fields = ("statement_dependencies", "context_dependencies") if statement_only else EDGES
        linked = {key for field in fields for key in node[field]}
        linked.update(dep for row in self.goals[nid] for dep in row.get("allowed_dependencies", []))
        premise_ids = set(self.required_premises[nid])
        if not statement_only:
            premise_ids.update(pid for step in node["proof_steps"] for pid in step["premises"])
            premise_ids.update(pid for use in self.review.uses.values() if use["node"] == nid for pid in use["context"])
        for row in self.review.by_node[nid]:
            resolution = row["resolution"]
            if statement_only and resolution["role"] == "proof" and (nid + "/" + row["candidate"]["id"], "dependency_role") not in self.statement_rows[nid]:
                continue
            if resolution["role"] != "background" and resolution["resolved_node"]:
                linked.add(resolution["resolved_node"])
                if resolution.get("label_owner"):
                    linked.add(resolution["label_owner"])
            if premise := resolution.get("local_premise"):
                premise_ids.add(premise)
        for pid in premise_ids:
            premise = self.review.premises[pid]
            linked.update([premise["node"], *premise["dependencies"]])
        return linked - {nid}

    def closure(self, nid, *, statement_only=False):
        key = nid, statement_only
        if key not in self.closures:
            def parents(node):
                deps = self.dependency_graph[node, statement_only]
                require(deps <= self.nodes.keys(), "Section prerequisite is absent from the current inventory.")
                return deps

            self.closures[key] = reachable([nid], parents)
        return self.closures[key]

    def node_fingerprint(self, nid, *, statement_only=False):
        key = nid, statement_only
        if key not in self.fingerprints:
            closure = self.closure(nid, statement_only=statement_only)
            refs = [row for row in self.inventory["references"] if row["node"] in closure]
            uses = [row for row in self.inventory["citation_uses"] if row["node"] in closure]
            premises = set().union(*(self.required_premises[node] for node in closure))
            section_ids = {self.nodes[node]["section"] for node in closure}
            evidence_rows = self.statement_rows if statement_only else self.rows_by_node
            local_rows = set().union(*(evidence_rows[node] for node in closure))
            match_ids = {iid for iid, row in self.matches.items() if row["node"] in closure}
            match_ids.update(item.removeprefix("census:") for item, aspect in local_rows
                             if aspect == "coverage" and item.startswith("census:") and item.removeprefix("census:") in self.matches)
            local_rows.update(("census:" + iid, "coverage") for iid in match_ids)
            if statement_only:
                excluded = {"proof_dependencies", "proof_source", "proof_section", "proof_pdf_location", "proof_steps", "ordinal"}
                registry = [{**{field: value for field, value in self.nodes[node].items() if field not in excluded},
                             "sources": [row for row in self.nodes[node]["sources"] if row["role"] != "proof"]}
                            for node in sorted(closure)]
                refs = [row for row in refs if row["role"] != "proof" or row.get("local_premise") in premises or
                        any(self.review.intersects(row["source"], goal["source"]) for goal in self.goals[row["node"]])]
            else:
                registry = [{field: value for field, value in self.nodes[node].items() if field != "ordinal"} for node in sorted(closure)]
                section_ids.update(self.nodes[node]["proof_section"] for node in closure if self.nodes[node]["proof_section"])
                premises.update(pid for child in closure for step in self.nodes[child]["proof_steps"] for pid in step["premises"])
            external = {row["external"] for row in uses}
            premises.update(pid for use in uses for pid in use["context"])
            premises.update(row["local_premise"] for row in refs if row.get("local_premise"))
            anchors = {node: {part: row for part, row in self.review.pdf_anchors[node].items()
                              if not statement_only or part == "statement"}
                       for node in sorted(closure) if node in self.review.pdf_anchors}
            self.fingerprints[key] = digest({
                "schema": SCHEMA,
                "intake": self.inputs["intake"]["manifest"]["sha256"],
                "node": nid,
                "phase": "statement" if statement_only else "full_source",
                "registry": registry,
                "sections": [self.sections[section] for section in sorted(section_ids)],
                "layout": {section: self.layout[section] for section in section_ids},
                "local_goal_contexts": {node: self.goal_context[node] for node in sorted(closure)},
                "premises": [row for row in self.inventory["premises"] if row["id"] in premises or
                             not statement_only and row["node"] in closure],
                "premise_origins": [row for row in self.checked.get("premise_origin_bindings", []) if row["premise"] in premises],
                "references": refs,
                "uses": uses,
                "external_results": [row for row in self.inventory["external_results"] if row["id"] in external],
                "mandatory_materials": [row for row in self.inventory["materials"]
                                        if not row["nodes"] or closure.intersection(row["nodes"])],
                "pdf_anchors": anchors,
                "matches": [self.matches[iid] for iid in sorted(match_ids)],
                "rows": [{"key": row, "source": self.row_sources[row]} for row in sorted(local_rows) if row in self.row_sources],
            })
        return self.fingerprints[key]


def current_evidence(inputs):
    """Validate the correspondence once for all dimensions of a frozen source."""
    matches = data(inputs, "graph_review").get("matches", []) if "graph_review" in inputs else []
    if matches:
        validate_graph_matches(matches, graph_match_binding(inputs))
    return SectionEvidence(inputs, matches)


def scope_fingerprints(inputs, nodes, *, statement_only=False):
    """Recompute per-node source bindings without importing an earlier judgment."""
    evidence = current_evidence(inputs)
    return {nid: evidence.node_fingerprint(nid, statement_only=statement_only)
            for nid in sorted(set(nodes) & evidence.nodes.keys())}


def scope_pair(inputs, nodes):
    """Full and statement marks share one index, never a previous verdict."""
    evidence = current_evidence(inputs)
    keys = sorted(set(nodes) & evidence.nodes.keys())
    return tuple({n:evidence.node_fingerprint(n, statement_only=phase) for n in keys}
                 for phase in (False, True))


def wave_rows(evidence, outcomes, provenance, *, provisional=False):
    """Validate disjoint scoped checklists and retain actual identities per row."""
    forbidden = set().union(*(sessions(evidence.inputs[key]["result"]) for key in INPUTS))
    exact = digest({name: evidence.inputs[name]["manifest"]["sha256"] for name in INPUTS})
    available, matches, findings, used_sessions = {}, {}, [], set()
    for name, saved in outcomes.items():
        candidate = saved["candidate"]
        sid = saved["session"]
        assigned = {tuple(row) for row in saved["rows"]}
        checks = {(row["item"], row["aspect"]): row for row in candidate["checks"]}
        observed = unique(candidate["matches"], "observed")
        admissible = saved["outcome"] in {"complete", "needs_revision"} and candidate["verdict"] in {
            "passed", "needs_revision", "completed_with_findings"}
        require(admissible and sid and sid not in forbidden and sid not in used_sessions,
                "Graph review includes an unknown, conflicting or nonindependent scope.")
        used_sessions.add(sid)
        require(len(assigned) == len(saved["rows"]) == len(candidate["checks"])
                and assigned == checks.keys() and assigned <= evidence.expected and not assigned.intersection(available),
                "Section review must use the exact, disjoint graph assignments.")
        expected_observations = {item.removeprefix("census:") for item, aspect in assigned
                                 if aspect == "coverage" and item.startswith("census:")}
        require(observed.keys() == expected_observations and not matches.keys() & observed.keys(),
                "Independent census matches do not match their graph assignments.")
        matches.update(observed)
        found = candidate["findings"]
        require((saved["outcome"] == "needs_revision") == (candidate["verdict"] == "needs_revision")
                and (not found if candidate["verdict"] == "passed" else bool(found)),
                "Section review cannot use a scope with an inconsistent or unexplained decision.")
        require(all(row["node"] in evidence.nodes for row in found), "Graph finding has no known source owner.")
        for finding in found:
            if finding["source"]:
                evidence.review.exact_passage(finding["source"])
        findings.extend(found)
        retained = {tuple(row["key"]): row for row in saved.get("retained_checks", [])}
        require(len(retained) == len(saved.get("retained_checks", [])) and
                (name != "retained-by-item" or retained.keys() == assigned) and retained.keys() <= assigned,
                "A retained graph scope is missing its original per-item authorizations.")
        guarded = set(map(tuple, saved.get("guarded_rows", []))) | set(map(tuple, saved.get("owner_rows", [])))
        require(guarded <= retained.keys(), "Unbound section impact item.")
        for key, check in checks.items():
            if key in retained:
                record = retained[key]
                origin = record["reviewer"]
                item, aspect = key
                match = observed.get(item.removeprefix("census:")) if aspect == "coverage" else None
                # Across partial joins the same retained observations recur.
                # Cache only in this single frozen input projection. A formal
                # admission builds a new projection and rechecks every record.
                basis = (key, digest(match), record["binding"])
                if not provisional or basis not in evidence.validated_retained:
                    require(record["binding"] and (record["binding"] == exact
                            or record["binding"] == evidence.review.binding(key, match)
                            or record["binding"] == evidence.review.binding(key, match, census_prefix=True)),
                            "An inherited graph judgment is bound to different evidence.")
                    if provisional:
                        evidence.validated_retained.add(basis)
            else:
                origin = {**saved.get("retained_from", provenance), "session": sid}
            require(origin.get("session") and origin["session"] not in forbidden
                    and origin.get("attempt") and origin.get("artifact_sha256"),
                    "An independent graph review needs its original reviewer and artifact.")
            decision = check["decision"]
            if key in guarded:
                # Provisional or disputed scope must not confer early clearance.
                decision = "unresolved"
            available[key] = {"key": list(key), "decision": decision, "reviewer": origin}
    if not provisional:
        require(available.keys() == evidence.expected, "Section readiness requires a complete recorded graph-review wave.")
    validate_graph_matches(list(matches.values()), graph_match_binding(evidence.inputs, matches.keys()))
    return available, matches, findings


def local_requirements(evidence, matches):
    """All registered and independently assigned checks touching each node."""
    rows = {nid: set(evidence.statement_rows[nid]) for nid in evidence.nodes}
    for iid, match in matches.items():
        if match["node"]:
            rows[match["node"]].add(("census:" + iid, "coverage"))
    # A heading or section-level objection remains a veto across that section.
    for nid, node in evidence.nodes.items():
        rows[nid].update(key for key in evidence.rows_by_section[node["section"]]
                         if key[0].startswith("census-section:"))
    return rows


def row_positive(key, available):
    decision = available.get(key, {}).get("decision")
    return decision in POSITIVE or (key[1] == "dependency_role" and decision == "not_applicable")


def located_objections(evidence, findings):
    """Index once, retaining both the named owner and every overlapping item."""
    located = []
    for finding in findings:
        if proof_locator_only(finding, evidence):
            continue
        owners = {finding["node"]}
        if span := finding.get("source"):
            owners.update(nid for nid, spans in evidence.statement_spans.items()
                          if any(evidence.review.intersects(span, item) for item in spans))
        located.append((finding, owners))
    return located


def blocked_nodes(evidence, available, matches, findings):
    """Local readiness never treats a missing review or correspondence as positive."""
    required = local_requirements(evidence, matches)
    accounted = {row["node"] for row in matches.values() if row["node"]}
    objections = located_objections(evidence, findings)
    scope = ("task_scope", "coverage")
    global_objection = (scope in available and not row_positive(scope, available)
                        and (not findings or any(not row["source"] for row in findings)))
    denied = {nid for nid, rows in required.items()
              if nid not in accounted or not all(row_positive(key, available) for key in rows)}
    denied.update(nid for _, owners in objections for nid in owners)
    denied.update(evidence.unavailable)
    if global_objection or any(evidence.inputs[key]["result"]["synthetic"] for key in INPUTS):
        denied.update(evidence.nodes)
    return required, denied, accounted, objections, global_objection


def section_clearances(inputs, outcomes, provenance, *, sections=None, rolling=False, targets=None):
    """Only a complete controller wave can authorize normal Step 3 workers.

    The rolling scheduler packs eligible nodes in their own section. An old
    immutable group can be recomputed exactly even when additional siblings
    become eligible. No candidate can shrink its own prerequisite closure.
    """
    evidence = SectionEvidence(inputs)
    available, matches, findings = wave_rows(evidence, outcomes, provenance)
    evidence.matches = {iid: {k: row[k] for k in ("observed", "node", "checks")} for iid, row in matches.items()}
    selected = set(evidence.sections) if sections is None else set(sections)
    require(selected <= evidence.sections.keys(), "Unknown source section.")
    requested = set(evidence.nodes) if targets is None else set(targets)
    require(requested <= evidence.nodes.keys(), "Unknown source target.")
    synthetic = any(inputs[key]["result"]["synthetic"] for key in INPUTS)
    required, denied, accounted, objections, global_objection = blocked_nodes(evidence, available, matches, findings)
    ready = []
    for sid in sorted(selected, key=lambda key: evidence.sections[key]["ordinal"]):
        batch = sorted(nid for nid in requested if evidence.nodes[nid]["section"] == sid)
        if not batch:
            continue
        if rolling:
            # A rejected or unlocated item is never silently carried into a
            # sibling batch. It still participates in the whole-paper graph.
            batch = [nid for nid in batch if not denied.intersection(evidence.closure(nid, statement_only=True))]
            if not batch:
                continue
        closure = set().union(*(evidence.closure(nid, statement_only=True) for nid in batch))
        rows = set().union(*(required[nid] for nid in closure))
        if not rolling:
            rows.update(key for key in evidence.rows_by_section[sid] if
                        not (key[0].startswith("census:") and evidence.observed[key[0].removeprefix("census:")]["unit"]["kind"] == "step"))
        spanning = [f for f, owners in objections if owners.intersection(closure)
                    or (not rolling and f["source"] and evidence.section_at(f["source"]) == sid)]
        blockers = [{"kind": "open_finding", "finding": row["id"], "node": row["node"]} for row in spanning]
        for key in sorted(rows):
            if not row_positive(key, available):
                blockers.append({"kind": "open_review", "key": list(key), "decision": available[key]["decision"]})
        blockers.extend({"kind": "unaccounted_node", "node": nid} for nid in sorted(closure - accounted))
        blockers.extend({"kind": "missing_material", "node": nid} for nid in sorted(closure & evidence.unavailable))
        if global_objection:
            blockers.append({"kind": "unlocated_whole_scope_objection"})
        if synthetic:
            blockers.append({"kind": "synthetic_source"})
        node_fingerprints = {nid: evidence.node_fingerprint(nid) for nid in batch}
        statement_fingerprints = {nid: evidence.node_fingerprint(nid, statement_only=True) for nid in batch}
        judgments = [available[key] for key in sorted(rows)]
        semantic_rows = [{"key": key, "decision": available[key]["decision"], "source": evidence.row_sources.get(key),
                          "correspondence": evidence.matches.get(key[0].removeprefix("census:")) if key[0].startswith("census:") else None}
                         for key in sorted(rows)]
        ready.append({"schema": SCHEMA, "section": sid, "targets": batch, "closure": sorted(closure),
                      "ready": not blockers, "blockers": blockers, "review_rows": judgments,
                      "fingerprint": digest({"section": sid, "nodes": statement_fingerprints, "judgments": semantic_rows}),
                      "review_sha256": digest({"wave": provenance, "judgments": judgments}),
                      "node_fingerprints": node_fingerprints, "statement_fingerprints": statement_fingerprints})
    return ready


def proof_locator_only(finding, evidence):
    ranges = requested_ranges(finding)
    if not ranges or {row[0] for row in ranges} != {"proof"}:
        return False
    span = evidence.nodes[finding["node"]]["proof_source"]
    return span is not None and evidence.review.exact_passage(span) == evidence.review.exact_passage(finding["source"])
