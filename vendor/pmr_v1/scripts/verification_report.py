"""Portable Verifier presentation; this module does not verify mathematics.

Only the host assessment can supply positive evidence/completion decisions.
Source-provided paths/URLs remain text. All generated links are in-document
anchors; the document has no network dependencies or external executable data.
"""

from collections import Counter, defaultdict
from html import escape
import json


def _array(value):
    return value if isinstance(value, list) else []


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _text(value, default="Not recorded"):
    if value is None or value == "":
        return default
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
    return str(value)


def _html(value, default="Not recorded"):
    return escape(_text(value, default), quote=True)


def _json(value):
    # HTML script parsing does not respect JSON string quoting. Escape '<'
    # even inside application/json, preventing a literal closing script tag.
    return (json.dumps(value, ensure_ascii=True, sort_keys=True)
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))


def review_view(artifact, value):
    """Project a saved native review into the shared reader contract."""
    correspondence = []
    for node in _array(value.get("node_verdicts")):
        if not isinstance(node, dict):
            continue
        correspondence.append({
            "id": node.get("id"), "source_sha256": node.get("source_sha256"),
            "source_excerpt_sha256": node.get("source_excerpt_sha256"),
            "status": node.get("lean_proof_correspondence"),
            "reason": node.get("lean_proof_correspondence_reason"),
            "declarations": [{key: row.get(key) for key in
                              ("lean_name", "source_file", "source_sha256", "expanded_type_fingerprint")}
                             for row in _array(node.get("mapped_declarations")) if isinstance(row, dict)],
        })
    return {
        "id": artifact["id"], "created_at": artifact["created_at"],
        "reviewer": artifact.get("producer_session_id"),
        "subject_id": artifact.get("metadata", {}).get("subject_id"),
        "verdict": value.get("verdict", "unresolved"), "summary": value.get("summary", ""),
        **{field: value.get(field, []) for field in ("issues", "checked_items", "notes", "remarks", "limitations")},
        "human_review": value.get("human_review"), "proof_correspondence": correspondence,
    }


def _identifier(value):
    if isinstance(value, dict):
        return _text(value.get("id") or value.get("source_id"), "")
    return _text(value, "") if isinstance(value, (str, int)) else ""


def _nodes(report):
    return [node for node in _array(report.get("nodes")) if isinstance(node, dict)]


def _source_refs(node):
    for key in ("source_item_ids", "source_items", "source_ids"):
        if isinstance(node.get(key), list):
            return [_identifier(item) for item in node[key] if _identifier(item)]
    for key in ("source_item_id", "source_id"):
        if node.get(key):
            return [_identifier(node[key])]
    return [_identifier(node)] if _identifier(node) else []


def _declarations(node):
    for key in ("lean_declarations", "declarations"):
        if isinstance(node.get(key), list):
            return node[key].copy()
    for key in ("lean_name", "declaration"):
        if node.get(key):
            return [node[key]]
    return []


def source_order(record, identifier):
    """Use a recorded source position, with a stable ID fallback."""
    path = record.get("source_file") or record.get("source_path")
    positions = (_mapping(record.get("source_byte_span")).get("start"),
                 _mapping(record.get("source_line_span")).get("start"),
                 record.get("pdf_page"))
    position = next(((scale, value) for scale, value in enumerate(positions)
                     if type(value) is int and value >= 0), (len(positions), 0))
    return (path if isinstance(path, str) else "", *position, identifier)


def correspondence_index(report: dict) -> dict:
    """Index every declared source item, including missing/unmapped targets.

    ``inventory`` contains stable source IDs; optional top-level ``source_items``
    supplies richer source text. Nodes map by explicit source_item_ids/source_ids
    (or singular counterparts), otherwise by their own ID. No evidence status is
    inferred: this index has no access to the host's assessment or process log.
    """
    report = _mapping(report)
    nodes = sorted(_nodes(report), key=lambda node: source_order(node, _identifier(node)))
    inventory = _array(report.get("inventory"))
    sources = _array(report.get("source_items"))
    items, diagnostics, known = [], [], set()
    for collection, label in ((sources, "source_items"), (inventory, "inventory")):
        seen = set()
        for position, source in enumerate(collection):
            sid = _identifier(source)
            if not sid:
                sid = f"unidentified-{label}-{position + 1}"
                diagnostics.append(f"{label} item {position + 1} has no stable source ID.")
            if sid in seen:
                diagnostics.append(f"Duplicate source ID in {label}: {sid}.")
            seen.add(sid)
            if sid not in known:
                items.append({"id": sid, "source": source.copy() if isinstance(source, dict) else {"id": sid}})
                known.add(sid)
    if not inventory and not sources:
        diagnostics.append("No source inventory was supplied; node count cannot establish source coverage.")
    node_ids = [_identifier(node) for node in nodes]
    for nid, count in Counter(node_ids).items():
        if not nid:
            diagnostics.append("A formalization node has no stable ID.")
        elif count > 1:
            diagnostics.append(f"Duplicate formalization node ID: {nid}.")
    unmapped_nodes = []
    for position, node in enumerate(nodes):
        refs = _source_refs(node)
        absent = [sid for sid in refs if sid not in known]
        if not refs or absent:
            unmapped_nodes.append({"id": _identifier(node) or f"unidentified-node-{position + 1}",
                                   "source_ids": refs, "missing_source_ids": absent})
    positions = {}
    for item in items:
        source = item["source"]
        matching = [node for node in nodes if item["id"] in _source_refs(node)]
        fallback = matching[0] if matching else {}
        # A one-to-one source record and node are two views of the same current
        # binding. Do not silently prefer a new node over a stale source index.
        # Many-to-many mappings retain their separate scopes and declarations.
        if len(matching) == 1 and _source_refs(fallback) == [item["id"]]:
            shared = ("source_artifact", "source_sha256", "source_locator",
                      "source_byte_span", "source_excerpt_sha256", "kind",
                      "numbered", "owning_declaration")
            for field in shared:
                if field in source and field in fallback and source[field] != fallback[field]:
                    diagnostics.append(f"Conflicting current {field} for source item {item['id']}.")
            if (isinstance(source.get("lean_declarations"), list)
                    and Counter(_json(x) for x in source["lean_declarations"])
                    != Counter(_json(x) for x in _declarations(fallback))):
                diagnostics.append(f"Conflicting current lean_declarations for source item {item['id']}.")
            if (source.get("expected_lean_file") and fallback.get("proof_file")
                    and source["expected_lean_file"] != fallback["proof_file"]):
                diagnostics.append(f"Conflicting current proof_file for source item {item['id']}.")
        item.update(
            statement=source.get("statement") or source.get("exact_statement")
                      or fallback.get("source_statement") or fallback.get("statement") or "",
            source_locator=source.get("source_locator") or source.get("locator") or fallback.get("source_locator") or "",
            source_sha256=source.get("source_sha256") or fallback.get("source_sha256") or "",
            node_ids=[_identifier(node) for node in matching],
            declarations=[declaration for node in matching for declaration in _declarations(node)],
            node_records=[node.copy() for node in matching],
            evidence_status="not_assessed_by_correspondence_index",
        )
        positions[item["id"]] = source_order({**fallback, **source}, item["id"])
    return {"schema_version": "pmr-correspondence/1", "items": sorted(items, key=lambda item: positions[item["id"]]),
            "source_count": len(items), "node_count": len(nodes),
            "mapped_source_count": sum(bool(item["node_ids"]) for item in items),
            "unmapped_source_ids": sorted(item["id"] for item in items if not item["node_ids"]),
            "unmapped_nodes": unmapped_nodes, "diagnostics": diagnostics,
            "coverage_claim": _mapping(report.get("coverage")).copy(),
            "note": "Correspondence records mapping, not mathematical or kernel acceptance."}


def _list_html(values, empty="None recorded"):
    values = _array(values)
    return ("<ul>" + "".join(f"<li>{_html(value)}</li>" for value in values) + "</ul>"
            if values else f'<p class="muted">{escape(empty)}</p>')


def _raw_details(title, value):
    return f"<details><summary>{escape(title)}</summary><pre>{_html(value)}</pre></details>"


def _proof_defects(nodes):
    return [node for node in nodes
            if node.get("original_proof") in {"major_gap", "invalid", "refuted", "refuted_as_printed"}]


IMPACT_REASONS = {
    "statement_evidence_changed": "Statement or definition evidence changed",
    "proof_evidence_changed": "Proof or citation evidence changed",
    "node_added": "Added source node", "node_removed": "Removed source node",
    "source_binding_changed": "Source or its binding changed",
    "declaration_mapping_changed": "Lean correspondence changed",
    "source_prerequisites_changed": "Source prerequisites changed",
    "source_dependent": "Depends on a changed source node",
    "lean_declaration_changed": "Compiled declaration or dependency changed",
    "lean_source_file_changed": "Depends on an edited Lean file",
    "unmapped_lean_source_changed": "A changed Lean module has no declaration-level scope",
    "external_premises_changed": "External premises changed",
    "frozen_source_changed": "Frozen manuscript changed",
    "project_pins_changed": "Lean project pins or settings changed",
    "lean_environment_changed": "Lean toolchain or extractor changed",
    "imported_modules_changed": "Imported compiled modules changed",
    "incomplete_comparison_evidence": "Comparison evidence is incomplete",
}


def _change_impact_section(impact, review, nodes):
    parts = ['<section id="change-impact" class="panel"><h2>Revision impact</h2>']
    summary = impact["summary"]
    parts.append(f'<p><strong>{summary["needs_review"]}</strong> nodes require review. '
                 f'{summary["compiled_impact"]} have a changed compiled declaration in their mapped dependencies.</p>')
    split = impact.get("review_queues")
    if split is not None:
        parts.append(f'<p>Statements <strong>{len(split["statement"])}</strong> · Proofs <strong>{len(split["proof"])}</strong></p>')
        if impact["status"] == "no_baseline":
            parts.append('<p class="hint">No revision baseline.</p>')
        else:
            parts.append('<label for="impact-filter">Review scope</label> <select id="impact-filter">'
                         '<option value="">All revisions</option><option value="statement">Statement only</option>'
                         '<option value="proof">Proof only</option><option value="both">Both</option>'
                         '<option value="uncertain">Incomplete evidence</option></select>')
    if impact["status"] == "conservative":
        parts.append('<p class="hint">The program expanded review because the source, environment or available evidence changed.</p>')
    if impact["diagnostics"]:
        parts.append(_raw_details("Comparison evidence limits", impact["diagnostics"]))
    decision_labels = {"no_change_needed": "No change needed", "revision_verified": "Revision verified",
                       "needs_revision": "Needs revision", "unresolved": "Unresolved"}
    positions = {_identifier(node): position for position, node in enumerate(nodes)}
    for row in impact["nodes"]:
        if not row["needs_review"]:
            continue
        nid = row["id"]
        label = _html(nid)
        if nid in positions:
            label = f'<a href="#node-{positions[nid]}">{label}</a>'
        decision = _mapping(review.get("decisions")).get(nid, {})
        if split is not None:
            dimensions = row["dimensions"]
            scope = ("uncertain" if impact["status"] == "conservative" else
                     "both" if len(dimensions) > 1 else next(iter(dimensions)))
            change = (" · Added" if not row["present_before"] else
                      " · Removed" if not row["present_after"] else "")
            parts.append(f'<details data-impact-scope="{scope}"><summary>{label}{change}</summary>')
            for role, scope_evidence in dimensions.items():
                judgement = decision.get(role, {})
                parts.append(f'<h3>{role.title()} · {decision_labels.get(judgement.get("decision"), "Awaiting independent decision")}</h3>')
                parts.append(_list_html([IMPACT_REASONS.get(code, code) for code in scope_evidence["reasons"]]))
                for path in scope_evidence["paths"]:
                    chain = " → ".join(vertex["id"] for vertex in path["path"])
                    parts.append(f'<p class="hint">{_html(path["edition"].title())} <code>{_html(chain)}</code></p>')
                    if path.get("evidence"):
                        parts.append(_raw_details("Before / after evidence", path["evidence"]))
                if judgement.get("reason"):
                    parts.append(f'<p>{_html(judgement["reason"])}</p>')
            parts.append('</details>')
            continue
        reasons = [IMPACT_REASONS.get(code, code) for code in row["reasons"]]
        parts.append('<details><summary>' + label + ' · ' +
                     decision_labels.get(decision.get("decision"), "Awaiting independent decision") + '</summary>')
        parts.append(_list_html(reasons))
        for key, title in (("lean_path", "Compiled Lean dependency"),
                           ("lean_file_path", "Dependency on edited Lean source"),
                           ("source_path", "Manuscript dependency")):
            if row[key]:
                parts.append(f'<p class="hint">{title} <code>{_html(" → ".join(row[key]))}</code></p>')
        if decision.get("reason"):
            parts.append('<p>' + _html(decision["reason"]) + '</p>')
        parts.append('</details>')
    parts.append('</section>')
    return ''.join(parts)


def _span_html(span):
    location = f'page {span["page"]}' if span.get("page") else f'line {span.get("line", "?")}'
    return f'<p class="hint">{_html(span["file"])} · {location}</p><pre>{_html(span["text"])}</pre>'


def _contract_section(contract, review):
    coverage = review.get("coverage") or contract.get("coverage", {})
    rows = []
    edition = contract.get("edition")
    if edition:
        status = review.get("edition", {}).get(edition["artifact"], {}).get("decision")
        rows.append(f'<p>TeX–PDF edition · {_html(edition["tex"]["file"])} / {_html(edition["pdf"]["file"])} · '
                    f'{len(edition["pages"])} / {edition["page_count"]} rendered pages · {_html(status, "pending")}</p>')
    for field, label in (("parts", "Compound statement parts"), ("required_checks", "Required local checks")):
        if (row := coverage.get(field, {})).get("total"):
            rows.append(f'<p>{label} · {row["proved"]} proved, {row["refuted"]} refuted, '
                        f'{row["pending"]} pending / {row["total"]}</p>')
    for mid, issue in contract.get("missing", {}).items():
        paths = (" → ".join(f'{item["node"]} / {item["dimension"]}' for item in row["path"]) for row in issue["paths"])
        rows.append(f'<details><summary>{_html(mid)} · {_html(issue["what"])}</summary>'
                    f'<p>{_html(issue["where"])}</p>{_list_html(paths)}</details>')
    return '<section class="panel"><h2>Edition, local checks and material impact</h2>' + ''.join(rows) + '</section>' if rows else ''


def _citation_section(source, review):
    results = source["results"]
    if not results:
        return ""
    status_labels = {"proved": "Audited Lean proof", "conditional": "Conditional", "registered": "Registered",
                     "different_route": "Alternate Lean argument", "context": "Context", "unresolved": "Pending",
                     "unverified": "Evidence incomplete"}
    parts = ['<section id="citations" class="panel"><h2>External references</h2>']
    for rid, record in results.items():
        parts.append(f'<details><summary>{_html(record["bib_key"])} · {_html(record["locator"])}</summary>'
                     f'<p>{_html(record["version"])} · <code>{_html(record["url"])}</code></p>')
        parts.append(_span_html(record["source"]) if record["source"] else '<p>Source statement unavailable</p>')
        if record.get("correction"):
            parts.append(f'<p>{_html(record["correction"])}</p>')
        for uid, use in source["uses"].items():
            if use["result"] != rid:
                continue
            judgement = review.get("uses", {}).get(uid, {})
            parts.append(f'<h3>{_html(use["node"])} · {status_labels.get(use["status"], "Pending")}</h3>'
                         f'<p>{_html(use["application"])}</p>' + _span_html(use["source"]))
            parts.append(f'<p>Applicability review · {_html(judgement.get("decision"), "pending")} '
                         f'{_html(judgement.get("reason"), "")}</p>')
            matching = use.get("applicability", {}).get("premises", {})
            if judgement.get("attribution"):
                parts.append(f'<p>Attribution · {_html(judgement["attribution"])}</p>')
            for premise in use.get("premises", []):
                proof = premise["evidence"]
                parts.append(f'<p>{_html(premise["hypothesis"])}</p>')
                if "node" in proof:
                    parts.append(f'<p>Source item {_html(proof["node"])}</p>')
                elif "missing" in proof:
                    parts.append(f'<p>{_html(proof["missing"])}</p>')
                else:
                    parts.append(_span_html(proof))
                matched = matching.get(premise.get("id"))
                if matched:
                    parts.append(f'<p>{_html(matched["state"])} · {_html(matched["reason"])}</p>')
            if use.get("declaration"):
                parts.append(f'<p><code>{_html(use["declaration"])}</code> · {_html(use["coverage"])}</p>')
            if use.get("lean_type"):
                parts.append(f'<pre>{_html(use["lean_type"])}</pre>')
            if use.get("parameter"):
                parts.append(f'<p>Explicit premise <code>{_html(use["parameter"])}</code> · '
                             f'<code>{_html(use["declaration"])}</code></p>')
                for name, target_type in use.get("conditional_targets", {}).items():
                    parts.append(f'<p><code>{_html(name)}</code></p><pre>{_html(target_type)}</pre>')
            if use.get("downstream"):
                parts.append(_raw_details("Downstream condition or discharge to check", use["downstream"]))
        parts.append('</details>')
    return ''.join(parts) + '</section>'


def _registered_node(source, review, nid):
    definition = source["definitions"].get(nid)
    parts = []
    if definition:
        verdict = _mapping(review.get("definitions")).get(nid, {})
        parts.append(f'<details><summary>Body-text definition {definition["number"]:02d} · '
                     f'{_html(verdict.get("decision"), "Awaiting semantic review")}</summary>')
        parts.extend(_span_html(span) for span in definition["spans"])
        parts.append(f'<p>{_html(definition["definition"])}</p><p>Scope · {_html(definition["scope"])}</p>')
        for name, fragment in definition["code"].items():
            parts.append(f'<p><code>{_html(name)}</code></p><pre>{_html(fragment["text"])}</pre>')
        parts.append(f'<p>Used by · {_html(", ".join(definition["used_by"]), "None listed")}</p>'
                     f'<p>{_html(verdict.get("reason"), "")}</p></details>')
    proof = source["proofs"].get(nid)
    if proof:
        verdict = _mapping(review.get("proofs")).get(nid, {})
        route_labels = {"faithful": "Reviewed correspondence", "different_valid_route": "Different valid route",
                        "failed": "Substantive difference", "not_in_manuscript": "Proof unexpanded",
                        "unresolved": "Awaiting comparison"}
        parts.append(f'<details><summary>Original proof route · {route_labels.get(verdict.get("decision"), "Awaiting independent review")}</summary>'
                     f'<p>{_html(verdict.get("reason"), "")}</p>')
        for sid, step in proof["steps"].items():
            parts.append(f'<h3>{_html(step["claim"])}</h3>' + _span_html(step["source"]))
            parts.extend(_span_html(entry["source"]) for entry in step["lean"])
            for target, dependency in step.get("dependencies", {}).items():
                path = " → ".join(dependency["path"])
                parts.append(f'<p>{_html(target)} · {_html(dependency["status"].replace("_", " "))} '
                             f'<code>{_html(path, "")}</code></p>')
            if sid in verdict.get("steps", {}):
                parts.append(f'<p>{_html(verdict["steps"][sid]["reason"])}</p>')
        for key, difference in proof.get("differences", {}).items():
            judgement = verdict.get("differences", {}).get(key, {})
            path = " → ".join(difference["path"])
            parts.append(f'<p><strong>{_html(difference["status"].replace("_", " ").title())}</strong> · '
                         f'{_html(difference["target"])} <code>{_html(path, "")}</code> '
                         f'{_html(judgement.get("reason"), "")}</p>')
        if proof.get("type_only"):
            parts.append(_raw_details("Type-only references", sorted(proof["type_only"])))
        if proof.get("dependency_boundary"):
            parts.append(_raw_details("Declarations outside the traced boundary", proof["dependency_boundary"]))
        parts.append('</details>')
    return ''.join(parts)


def _evidence(node, assessment, synthetic):
    check = _mapping(_mapping(assessment.get("node_checks")).get(_identifier(node)))
    supported = check.get("evidence_complete") is True and not check.get("blockers") and not synthetic
    label = "Test-only evidence" if synthetic else ("Formal evidence gates satisfied" if supported else "Formal evidence incomplete")
    return supported, label, check


def _dependency_graph(nodes):
    """Draw only actual recorded dependency edges; never infer proof relations."""
    ids = [_identifier(node) for node in nodes]
    positions = {nid: position for position, nid in enumerate(ids) if nid}
    edges, missing = [], []
    for position, node in enumerate(nodes):
        for field, kind in (("dependencies", "proof"), ("context_dependencies", "context")):
            for raw in _array(node.get(field)):
                dep = _identifier(raw)
                if dep in positions:
                    edges.append((positions[dep], position, kind))
                elif dep:
                    missing.append(f"{ids[position] or '?'}: {kind} dependency {dep} is not an indexed node.")
    parents = defaultdict(list)
    for source, target, kind in edges:
        if kind == "proof":
            parents[target].append(source)
    levels, cyclic = {}, set()
    # Avoid recursive traversal for huge source graphs: a bounded relaxation
    # preserves all nodes/edges while identifying cycles without recursion.
    pending = set(range(len(nodes)))
    while pending:
        ready = [number for number in sorted(pending) if all(parent in levels for parent in parents[number])]
        if not ready:
            cyclic.update(pending)
            for number in sorted(pending):
                levels[number] = 0
            break
        for number in ready:
            levels[number] = max((levels[parent] + 1 for parent in parents[number]), default=0)
            pending.remove(number)
    rows, coords = defaultdict(int), {}
    for position in range(len(nodes)):
        column = levels.get(position, 0)
        coords[position] = (20 + column * 260, 24 + rows[column] * 74)
        rows[column] += 1
    width = max(780, (max(levels.values(), default=0) + 1) * 260)
    height = max(130, max(rows.values(), default=1) * 74 + 28)
    parts = [f'<svg role="img" aria-labelledby="graph-title graph-desc" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
             '<title id="graph-title">Recorded proof dependency graph</title>',
             '<desc id="graph-desc">Arrows run from prerequisite to dependent claim. Dashed arrows show context only. Graph structure is a report, not a verification result.</desc>',
             '<defs><marker id="proof-arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0 0 L8 4 L0 8 Z" fill="#7e929d"/></marker></defs>']
    for source, target, kind in edges:
        sx, sy = coords[source]
        tx, ty = coords[target]
        dashed = ' stroke-dasharray="5 4"' if kind == "context" else ""
        parts.append(f'<path d="M {sx + 212} {sy + 24} C {sx + 244} {sy + 24}, {tx - 30} {ty + 24}, {tx} {ty + 24}" fill="none" stroke="#7e929d" stroke-width="1.3"{dashed} marker-end="url(#proof-arrow)"><title>{_html(ids[source])} → {_html(ids[target])} ({kind})</title></path>')
    for position, node in enumerate(nodes):
        x, y = coords[position]
        name = ids[position] or f"Unnamed node {position + 1}"
        short = name if len(name) <= 27 else name[:24] + "…"
        parts.append(f'<a href="#node-{position}" aria-label="Inspect {_html(name)}"><g transform="translate({x} {y})"><title>{_html(name)}: {_html(node.get("statement"))}</title><rect width="212" height="48" rx="8" fill="#fff" stroke="#b9c9cf"/><text x="12" y="20" fill="#173642" font-size="12" font-weight="600">{_html(short)}</text><text x="12" y="36" fill="#657883" font-size="10">{_html(node.get("kind"), "unspecified kind")}</text></g></a>')
    parts.append("</svg>")
    notes = _list_html(missing, "No missing dependency targets recorded.")
    if cyclic:
        notes += '<p class="notice">The proof graph contains cyclic or cycle-dependent entries; their layout does not establish a valid dependency order.</p>'
    return "".join(parts), notes


_STYLE = """
:root{color-scheme:light;--ink:#20333d;--muted:#627883;--line:#dbe4e8;--paper:#fff;--teal:#146d65;--amber:#956311;--red:#9e4545}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:#f1f5f7;color:var(--ink);font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}.visually-hidden{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
a{color:#146d65;text-underline-offset:3px}a:focus-visible,button:focus-visible,summary:focus-visible{outline:3px solid #69bdb1;outline-offset:3px}
header{background:#153540;color:#fff;padding:40px max(28px,calc((100vw - 1216px)/2)) 34px}header h1{font-size:clamp(27px,3vw,39px);line-height:1.2;margin:8px 0 12px;letter-spacing:-1px}header p{color:#cbdee4;max-width:900px;margin:0 0 14px}.eyebrow{text-transform:uppercase;letter-spacing:2.2px;font-size:11px;font-weight:700}.meta{display:flex;gap:22px;flex-wrap:wrap;font-size:12px}header code{color:#e0f3ef;overflow-wrap:anywhere}.run{max-width:1180px;margin:auto;padding:28px 24px 60px}nav{display:flex;flex-wrap:wrap;gap:22px;font-size:13px;padding:0 0 24px}
h2{font-size:21px;margin:0 0 8px;letter-spacing:-.3px}h3{font-size:16px;margin:0 0 8px}p{margin:8px 0}.muted,.hint{color:var(--muted)}.hint{font-size:13px}.panel{background:var(--paper);border:1px solid var(--line);border-radius:14px;margin-bottom:22px;padding:24px}.gates{display:grid;grid-template-columns:1fr 1fr;gap:18px;margin:0 0 18px}.gate{background:#fff;border:1px solid var(--line);border-top:4px solid #b99a60;border-radius:12px;padding:20px}.gate.supported{border-top-color:var(--teal)}.gate h2{font-size:16px}.verdict{font-size:23px;font-weight:650;line-height:1.4;margin:9px 0}.gate.supported .verdict{color:var(--teal)}.gate.incomplete .verdict{color:var(--amber)}.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-bottom:22px}.stat{background:#e8eff2;border-radius:10px;padding:16px 18px}.stat strong{font-size:27px;display:block;line-height:1.3}.stat span{font-size:12px;color:#4c6570}.notice{background:#fff1d9;border:1px solid #ead2a8;border-radius:10px;padding:14px 18px;color:#715018;margin:0 0 20px}.test-banner{background:#fff1d9;color:#715018;padding:14px 22px;border-radius:10px;font-weight:600;margin-bottom:22px}.hash{overflow-wrap:anywhere;font:12px/1.7 ui-monospace,SFMono-Regular,Menlo,monospace}.tag{display:inline-block;padding:3px 9px;border-radius:6px;font-size:11px;line-height:1.6;background:#eaf0f3;color:#4d6671}.tag.supported{background:#e4f4ef;color:#126455}.tag.pending{background:#fff0d8;color:#855a19}.tag.defect{background:#f9e8e6;color:#99473e}.table-wrap,.graph{overflow:auto}table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;vertical-align:top;padding:12px;border-bottom:1px solid var(--line)}th{color:#526b76;background:#f3f7f8;font-size:11px;text-transform:uppercase;letter-spacing:.7px}td.statement{min-width:260px;max-width:550px;white-space:pre-wrap}code,pre{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}code{font-size:12px;overflow-wrap:anywhere}pre{font-size:12px;background:#f4f7f9;padding:14px;border-radius:8px;white-space:pre-wrap;overflow-wrap:anywhere;margin:10px 0}details{border-top:1px solid var(--line);margin-top:10px;padding-top:10px}summary{cursor:pointer;font-size:13px;color:#325968}ul{margin:10px 0;padding-left:22px}li{overflow-wrap:anywhere;margin:5px 0}.filters{display:flex;flex-wrap:wrap;gap:12px;margin:20px 0}input,select{font:inherit;border:1px solid #bfd0d7;border-radius:8px;padding:10px 12px;background:white;color:var(--ink)}input{flex:1;min-width:220px}label{font-size:12px;color:#526b76}.node{border:1px solid var(--line);border-radius:10px;padding:20px;margin-top:14px;scroll-margin-top:16px}.node-head{display:flex;flex-wrap:wrap;justify-content:space-between;gap:10px;align-items:flex-start}.node h3{overflow-wrap:anywhere}.facts{display:grid;grid-template-columns:160px 1fr;gap:5px 16px;font-size:13px;margin:16px 0}.facts dt{color:#627883}.facts dd{margin:0;white-space:pre-wrap;overflow-wrap:anywhere}.statement-box{border-left:3px solid #b7d6d1;background:#f4f8f8;padding:12px 15px;white-space:pre-wrap;font-family:Georgia,"Times New Roman",serif;font-size:15px}.graph{border:1px solid var(--line);background:#f5f8f9;border-radius:10px;margin:16px 0}.graph svg{display:block}.footer{font-size:12px;color:#6b7e87;text-align:center;padding-top:10px}button{font:inherit;font-size:12px;border:1px solid #bfd0d7;border-radius:8px;padding:8px 12px;background:#f5f8f9;color:#2e5664;cursor:pointer}[hidden]{display:none!important}.coverage-heading{display:flex;gap:15px;align-items:center;justify-content:space-between}.nowrap{white-space:nowrap}@media(max-width:760px){header{padding:28px 22px}.run{padding:22px 14px}.panel{padding:18px}.gates{grid-template-columns:1fr}.stats{grid-template-columns:1fr 1fr}.facts{grid-template-columns:1fr}.facts dt{font-weight:600}.facts dd{margin-bottom:8px}nav{gap:14px}.meta{gap:10px}}@media print{body{background:white}.run{padding:15px}header{padding:20px}.filters,button,nav{display:none}.panel,.node{break-inside:avoid}details>pre{display:block}.graph{overflow:visible}a{color:inherit}.gate,.panel{box-shadow:none}}
"""


_SCRIPT = """
(() => {
  "use strict";
  const payload = JSON.parse(document.getElementById("pmr-report-data").textContent);
  const input = document.getElementById("node-search");
  const filter = document.getElementById("node-filter");
  const cards = Array.from(document.querySelectorAll("article.node"));
  const nodes = Array.isArray(payload.report.nodes) ? payload.report.nodes.filter(n => n && typeof n === "object" && !Array.isArray(n)) : [];
  const indexed = nodes.map(n => JSON.stringify(n).toLocaleLowerCase());
  function update() {
    const term = input.value.trim().toLocaleLowerCase();
    let visible = 0;
    cards.forEach((card, i) => {
      const state = filter.value;
      const match = (!term || (indexed[i] || "").includes(term)) &&
        (state === "all" || (state === "supported" && card.dataset.evidence === "supported") ||
        (state === "pending" && card.dataset.evidence !== "supported") ||
        (state === "defects" && card.dataset.proofDefect === "true"));
      card.hidden = !match;
      if (match) visible += 1;
    });
    document.getElementById("filter-count").textContent = `${visible} of ${cards.length} node records shown`;
  }
  input.addEventListener("input", update);
  filter.addEventListener("change", update);
  const impactFilter = document.getElementById("impact-filter");
  impactFilter?.addEventListener("change", () => {
    document.querySelectorAll("[data-impact-scope]").forEach(row => {
      row.hidden = !!impactFilter.value && row.dataset.impactScope !== impactFilter.value;
    });
  });
  document.getElementById("expand-nodes").addEventListener("click", () => {
    const visible = cards.filter(card => !card.hidden);
    const open = visible.some(card => Array.from(card.querySelectorAll("details")).some(d => !d.open));
    visible.forEach(card => card.querySelectorAll("details").forEach(d => { d.open = open; }));
  });
  document.querySelectorAll('a[href^="#node-"]').forEach(link => link.addEventListener("click", () => {
    const target = document.getElementById(link.getAttribute("href").slice(1));
    if (target && target.hidden) { input.value = ""; filter.value = "all"; update(); }
  }));
  update();
})();
"""


def render_verification_report(report: dict, assessment: dict, *, run_id: str,
                               input_sha256: str, synthetic: bool = False, impact: dict | None = None,
                               source_evidence: dict | None = None) -> str:
    """Render a complete offline page without promoting subject claims to facts.

    Missing host flags/checks are incomplete. A synthetic export never receives
    a positive completion badge, even if fixture assessment flags are true.
    """
    report, assessment = _mapping(report), _mapping(assessment)
    synthetic = synthetic is True or assessment.get("synthetic") is True
    nodes = sorted(_nodes(report), key=lambda node: source_order(node, _identifier(node)))
    index = correspondence_index(report)
    formal_nodes = [node for node in nodes if node.get("kind") not in {"background", "open_problem"}]
    evidence_count = sum(_evidence(node, assessment, synthetic)[0] for node in formal_nodes)
    mapping_ready = (index["source_count"] > 0 and not index["unmapped_source_ids"]
                     and not index["unmapped_nodes"] and not index["diagnostics"]
                     and _mapping(report.get("coverage")).get("complete") is True)
    evidence_ready = bool(formal_nodes) and evidence_count == len(formal_nodes) and mapping_ready
    formal_blockers = _array(assessment.get("formalization_blockers"))
    paper_blockers = _array(assessment.get("paper_proof_blockers"))
    blockers = _array(assessment.get("blockers"))
    strict = (assessment.get("strict_formalization_complete") is True
              and not synthetic and evidence_ready and not formal_blockers)
    paper = (assessment.get("machine_paper_correctness_supported") is True
             and not synthetic and evidence_ready and not paper_blockers and not blockers)
    task = _mapping(assessment.get("verification_task"))
    scoped = task.get("scope") == "scoped"
    defects = _proof_defects(nodes)
    title = report.get("title") or _mapping(report.get("source")).get("title") or "Current paper"
    parts = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width, initial-scale=1">',
             '<meta name="referrer" content="no-referrer">',
             '<title>Paper formalization evidence · PersonalMathResearch</title>',
             '<style>' + _STYLE + '</style></head><body>',
             '<header><div class="eyebrow">PersonalMathResearch · Verifier</div>',
             '<h1>Paper formalization evidence</h1>', f'<p>{_html(title)}</p>',
             '<div class="meta"><span>Run <code>' + _html(run_id) + '</code></span>',
             '<span>Human review: <strong>' + _html(assessment.get("human_review"), "pending") + '</strong></span></div>',
             '<div class="hash">Frozen input SHA-256: <code>' + _html(input_sha256) + '</code></div>']
    if task:
        scope = "Scoped verification" if scoped else "Whole-paper verification"
        route = "Original proof route required" if task["proof_route"] == "required" else "Alternative proof permitted"
        parts.append(f'<div class="meta"><span>{scope}</span><span>{route}</span></div>')
        if task.get("target"):
            parts.append('<p>' + _html(task["target"]) + '</p>')
        if task.get("required_proof_ids"):
            parts.append('<p>Required proof-route items · ' + _html(", ".join(task["required_proof_ids"])) + '</p>')
    parts.extend(['</header>',
             '<main class="run"><nav aria-label="Report sections"><a href="#coverage">Source coverage</a><a href="#dependencies">Dependencies</a><a href="#nodes">Node evidence</a><a href="#issues">Proofs &amp; corrections</a><a href="#infrastructure">Infrastructure</a>' +
             ('<a href="#change-impact">Revision impact</a>' if impact and (impact["review_queue"] or source_evidence) else '') +
             ('<a href="#citations">External references</a>' if source_evidence and source_evidence["results"] else '') + '</nav>'])
    if synthetic:
        parts.append('<div class="test-banner" role="note">SYNTHETIC / TEST ONLY — this fixture cannot establish mathematical completion or paper correctness.</div>')
    parts.append('<div class="gates">')
    formal_label = "Strict formalization of the selected scope" if scoped else "Strict formalization of the source"
    paper_label = "Machine support for proofs in the selected scope" if scoped else "Machine support for paper correctness"
    for identifier, label, positive, flag, reasons in (
            ("strict-formalization", formal_label, strict, "strict_formalization_complete", formal_blockers),
            ("paper-correctness", paper_label, paper, "machine_paper_correctness_supported", paper_blockers)):
        state = "supported" if positive else "incomplete"
        raw_flag = "true" if assessment.get(flag) is True else ("false" if assessment.get(flag) is False else "not supplied")
        parts.append(f'<section id="{identifier}" class="gate {state}" data-state="{state}"><h2>{label}</h2><div class="verdict">{"Supported by recorded gates" if positive else "Not established"}</div><p class="hint">Host assessment flag: {raw_flag}. Display also requires complete source mapping and per-node formal evidence.</p>')
        if reasons:
            parts.append(_list_html(reasons))
        parts.append('</section>')
    parts.append('</div><p class="hint">These are evidence-gate outcomes, not a new mathematical review. Recorded “proved” labels alone never establish completion. Original prose-proof quality and human approval remain separate.</p>')
    parts.append('<div class="stats">')
    for number, label in ((index["source_count"], "declared source items"),
                          (index["mapped_source_count"], "source items with node mappings"),
                          (f'{evidence_count}/{len(formal_nodes)}', "nodes with formal evidence gates"),
                          (len(defects), "recorded original-proof defects")):
        parts.append(f'<div class="stat"><strong>{number}</strong><span>{label}</span></div>')
    parts.append('</div>')
    if not evidence_ready:
        parts.append('<p class="notice">Full evidence coverage is not established. Unmapped items, missing source coverage, absent node checks or unresolved recorded gates remain visible below.</p>')
    if impact and (impact["status"] != "no_baseline" or source_evidence):
        parts.append(_change_impact_section(impact, _mapping(assessment.get("change_impact_review")), nodes))
    source_review = _mapping(assessment.get("source_evidence_review"))
    if source_evidence:
        if source_evidence["proof_route_required"]:
            ready = assessment.get("original_proof_route_complete") is True and not synthetic
            parts.append('<p class="notice">Required original proof route · ' +
                         ('reproduced' if ready else 'reproduction remains incomplete') + '</p>')
        problems = source_evidence["diagnostics"] + source_evidence["route_diagnostics"]
        if problems:
            parts.append('<section class="panel"><h2>Open source evidence</h2>' + _list_html(problems) + '</section>')
        if source_evidence.get("contract"):
            parts.append(_contract_section(source_evidence["contract"], source_review.get("contract", {})))
        parts.append(_citation_section(source_evidence, source_review))
        outcome = assessment.get("manuscript_review")
        if outcome:
            label = {"passed": "Scope verified", "interim": "Interim assessment",
                     "completed_with_findings": "Scope resolved with confirmed manuscript findings"}[outcome["status"]]
            parts.append(f'<section class="panel"><h2>{label}</h2>')
            for cid, claim in source_evidence.get("contributions", {}).items():
                verdict = source_review.get("contributions", {}).get(cid, {})
                parts.append(f'<p><strong>{_html(cid)}</strong> · {_html(verdict.get("decision"), "pending")} '
                             f'{_html(verdict.get("reason"), "")} · {_html(claim["search"]["limits"])}</p>')
            for fid, finding in outcome["confirmed_findings"].items():
                parts.append(f'<p><strong>{_html(finding["node"])} · {_html(fid)}</strong> · {_html(finding["reason"])}</p>')
            if outcome["pending"]:
                parts.append(_list_html(row["reason"] for row in outcome["pending"]))
            parts.append('</section>')
    parts.append('<section id="coverage" class="panel"><h2>Source coverage &amp; correspondence</h2><p class="hint">Mapping a source item to a declaration does not establish statement fidelity or proof verification. Full source statements are preserved below.</p>')
    parts.append('<p>Recorded source-coverage claim: <strong>' + ('complete' if _mapping(report.get("coverage")).get("complete") is True else 'incomplete / not supplied') + '</strong></p>')
    parts.append(_list_html(index["diagnostics"], 'No structural inventory diagnostics.'))
    if index["unmapped_nodes"]:
        parts.append(_raw_details('Node records without a declared source mapping', index["unmapped_nodes"]))
    parts.append('<div class="table-wrap"><table><thead><tr><th>Source item</th><th>Exact source statement</th><th>Lean declarations &amp; mapping</th></tr></thead><tbody>')
    for item in index["items"]:
        links = []
        for position, node in enumerate(nodes):
            if item["id"] in _source_refs(node):
                links.append(f'<a href="#node-{position}">{_html(_identifier(node))}</a>')
        parts.append('<tr><td><strong>' + _html(item["id"]) + '</strong><br><span class="hint">' + _html(item["source_locator"]) + '</span></td><td class="statement">' + _html(item["statement"], 'Source statement not recorded') + '</td><td>' + (', '.join(links) if links else '<span class="tag pending">Unmapped source item</span>') + '<pre>' + _html(item["declarations"], 'No declaration recorded') + '</pre></td></tr>')
    if not index["items"]:
        parts.append('<tr><td colspan="3">No source inventory was supplied.</td></tr>')
    parts.append('</tbody></table></div>' + _raw_details('Recorded coverage evidence', report.get("coverage", {})) + '</section>')
    graph, graph_notes = _dependency_graph(nodes)
    parts.append('<section id="dependencies" class="panel"><h2>Recorded dependencies</h2><p class="hint">Arrows run from prerequisite to dependent claim. Solid: proof dependency. Dashed: context only. Node colors do not certify proofs.</p><div class="graph">' + graph + '</div>' + graph_notes + '</section>')
    parts.append('<section id="nodes" class="panel"><div class="coverage-heading"><h2>Node evidence</h2><button id="expand-nodes" type="button">Expand / collapse details</button></div><p class="hint">Recorded source labels are shown separately from host evidence checks. Search includes complete node records.</p><div class="filters"><label for="node-search" class="visually-hidden">Search nodes</label><input type="search" id="node-search" placeholder="Search statements, declarations, source locations…" aria-label="Search node records"><label for="node-filter" class="visually-hidden">Filter nodes</label><select id="node-filter" aria-label="Filter node records"><option value="all">All node records</option><option value="pending">Incomplete evidence</option><option value="supported">Formal evidence gates satisfied</option><option value="defects">Original-proof defects</option></select></div><p id="filter-count" class="hint" aria-live="polite">' + str(len(nodes)) + ' node records</p>')
    for position, node in enumerate(nodes):
        supported, label, check = _evidence(node, assessment, synthetic)
        defect = node in defects
        state = 'supported' if supported else 'pending'
        nid = _identifier(node)
        definition = source_evidence["definitions"].get(nid) if source_evidence else None
        heading = f'Body-text definition {definition["number"]:02d} · {nid}' if definition else nid
        parts.append(f'<article class="node" id="node-{position}" data-evidence="{state}" data-proof-defect="{str(defect).lower()}"><div class="node-head"><div><h3>{_html(heading, "Unnamed node")}</h3><span class="tag">{_html(node.get("kind"), "unspecified kind")}{" · main conclusion" if node.get("is_main") is True else ""}</span></div><span class="tag {state}">{label}</span></div>')
        parts.append('<p class="hint">Recorded source statement</p><div class="statement-box">' + _html(node.get("source_statement") or node.get("statement"), 'Exact statement not recorded') + '</div>')
        if source_evidence:
            parts.append(_registered_node(source_evidence, source_review, nid))
        fields = [
            ('Recorded formal status', node.get('formal_status')),
            ('Original prose proof', node.get('original_proof')),
            ('Source location', node.get('source_locator')),
            ('Source SHA-256', node.get('source_sha256')),
            ('Source excerpt hash', node.get('source_excerpt_sha256')),
            ('Lean declarations', _declarations(node)),
            ('Expanded type fingerprint', node.get('expanded_type_fingerprint')),
            ('Statement fidelity', node.get('statement_fidelity')),
            ('Model fidelity', node.get('model_fidelity')),
            ('Assumptions relation', node.get('assumptions_relation')),
            ('Conclusion relation', node.get('conclusion_relation')),
            ('Model relation', node.get('model_relation')),
            ('Coverage status', node.get('coverage_status')),
            ('Implementation provenance', node.get('implementation_provenance')),
            ('Origin', node.get('implementation_origin', node.get('origin'))),
        ]
        parts.append('<details><summary>Statement, model &amp; implementation details</summary><dl class="facts">' + ''.join(f'<dt>{field}</dt><dd>{_html(value)}</dd>' for field, value in fields) + '</dl></details>')
        parts.append(_raw_details('Host formal evidence checks', check or {'evidence_complete': False, 'note': 'No host node check supplied.'}))
        parts.append(_raw_details('Proof dependencies, axioms & external premises', {key: node.get(key, []) for key in ('dependencies', 'context_dependencies', 'axioms', 'external_dependencies')}))
        parts.append(_raw_details('Recorded command and review bindings', {key: node.get(key) for key in ('proof_sha256', 'packet_id', 'review_id', 'commands')}))
        if node.get('original_proof'):
            parts.append('<p class="hint">Original prose proof: <span class="tag ' + ('defect' if defect else '') + '">' + _html(node['original_proof']) + '</span>. This record is not upgraded by an alternate Lean proof.</p>')
        parts.append(_raw_details('Complete recorded node', node) + '</article>')
    if not nodes:
        parts.append('<p class="muted">No formalization nodes recorded.</p>')
    parts.append('</section><section id="issues" class="panel"><h2>Original proofs, corrections &amp; blockers</h2><h3>Host blockers</h3>' + _list_html(blockers, 'No union blockers supplied; absent assessment flags still remain incomplete.'))
    parts.append('<h3>Original prose-proof blockers</h3>' + _list_html(paper_blockers, 'No prose-proof blocker list supplied.'))
    parts.append(_raw_details('Original-proof defects by source item', [{'id': _identifier(node), 'original_proof': node.get('original_proof'), 'statement': node.get('source_statement') or node.get('statement')} for node in defects]))
    parts.append(_raw_details('Source corrections (distinct from the original statements)', report.get('source_corrections', [])))
    parts.append(_raw_details('Findings', report.get('findings', [])))
    parts.append(_raw_details('Conditional dependencies', assessment.get('conditional_dependencies', [])) + '</section>')
    infrastructure = report.get('infrastructure', report.get('reusable_infrastructure', []))
    provenance = [{'id': _identifier(node), 'implementation_provenance': node.get('implementation_provenance'), 'origin': node.get('implementation_origin', node.get('origin'))} for node in nodes if node.get('implementation_provenance') or node.get('implementation_origin') or node.get('origin')]
    parts.append('<section id="infrastructure" class="panel"><h2>Reusable infrastructure &amp; delivery</h2><p class="hint">New, adapted and reused components retain their recorded origins. Library reuse does not transfer another project’s acceptance.</p>' + _raw_details('Infrastructure records', infrastructure) + _raw_details('Node implementation provenance', provenance) + _raw_details('Runtime / pinned environment', report.get('runtime', {})) + _raw_details('Delivery / project artifact', {'delivery': report.get('delivery', {}), 'project_artifact': report.get('project_artifact')}) + '</section>')
    parts.append('<section class="panel"><h2>Assessment provenance</h2><p class="hint">This page renders the supplied report and host assessment. It does not execute Lean, validate receipts, award author acceptance or replace independent mathematical review.</p>' + _raw_details('Complete host assessment', assessment) + '</section>')
    parts.append('<footer class="footer">Portable offline report · data, styles and interaction are embedded · source paths are displayed as text</footer></main>')
    payload = {'report': report, 'assessment': assessment, 'run_id': run_id,
               'input_sha256': input_sha256, 'synthetic': synthetic}
    parts.append('<script type="application/json" id="pmr-report-data">' + _json(payload) + '</script><script>' + _SCRIPT + '</script></body></html>')
    return ''.join(parts)
