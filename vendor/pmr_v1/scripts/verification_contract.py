"""Freeze source decisions and turn registered risks into exact local check targets."""
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import research as records
from verification_evidence import (FrozenSources, array, bind_declaration, check_proved, contains,
                                   declaration_offsets, dictionary, need, text)
from verification_impact import names, reverse_paths
from verification_manuscript import impacted_paths

EDITION = "intake-edition"
FIELD = "verification_contract"
WHOLE_PROOF_CITATION_POLICY = "whole-paper-required/1"
FROZEN = ("edition", "missing", "parts", "risks", "interfaces")
PARTS = {"implication", "existence", "uniqueness", "construction", "bound", "case", "other"}
CLAUSES = {"binder", "assumption", "conclusion", "model"}
ISSUE_KINDS = {"source", "citation", "novelty", "translation", "environment", "evidence"}
RISK_FIELDS = {"domain_boundary": ("representative_instance", "source"),
               "model_conversion": ("model_bridge", "source"),
               "disputed_inference": ("proof_step", "step"),
               "citation_bridge": ("citation_conclusion", "use")}


def enabled(state):
    return "verification_contract.py" in state.get("rules", {}).get("files", {})


def intake_pdf(state):
    frozen = state["input"]
    if "edition_pdf" in frozen:
        selected = frozen["edition_pdf"]
        first = state["events"][0]
        need(first["action"] == "created" and selected == first["details"].get("input_edition_pdf")
             and selected == {"path": selected["path"], **frozen["files"][selected["path"]]},
             "The PDF edition selection does not match its intake record.")
        return selected["path"]
    tex = frozen.get("entrypoint", {}).get("path")
    if tex:
        sibling = Path(tex).with_suffix(".pdf").as_posix()
        if sibling in frozen["files"]:
            return sibling
    return None


def edition_record(sources, aid):
    entry = sources.state["artifacts"].get(aid, {})
    need(entry.get("kind") == EDITION, "Select a program-generated intake-edition receipt.")
    raw, _, _ = sources.file("edition.json", aid)
    item = json.loads(raw, object_pairs_hook=records.unique_json_object)
    need(item["input_sha256"] == sources.state["input"]["sha256"], "Stale edition receipt.")
    for kind in ("tex", "pdf"):
        row = item[kind]
        _, path, digest = sources.file(row["file"], row.get("artifact"))
        need(digest == row["sha256"] and path == row["path"], "Edition source changed.")
    required_pdf = intake_pdf(sources.state)
    need(not required_pdf or (item["pdf"]["file"] == required_pdf and item["pdf"].get("artifact") is None),
         "Use the PDF designated for this source snapshot.")
    main = sources.state["input"].get("entrypoint", {}).get("path")
    need(not main or item["tex"]["file"] == main, "Edition receipt uses a different TeX entrypoint.")
    pages = item["pages"]
    numbers = [page["page"] for page in pages]
    need(numbers and numbers == sorted(set(numbers)) and min(numbers) >= 1 and max(numbers) <= item["page_count"],
         "Invalid rendered page coverage.")
    need(set(entry["files"]) == {"edition.json", *(page["file"] for page in pages)},
         "The edition receipt must include exactly its rendered page evidence.")
    rendered = []
    for page in pages:
        raw, path, digest = sources.file(page["file"], aid)
        need(digest == page["sha256"] and raw.startswith(b"\x89PNG\r\n\x1a\n"), "Rendered PDF page changed.")
        rendered.append(page | {"path": path, "artifact": aid, "file_sha256": digest})
    return item | {"artifact": aid, "pages": rendered}


def create_edition(args):
    from source_display import render_pdf_pages

    run, state = records.state_of(args.run)
    need(state["role"] == "verifier" and enabled(state), "Use a Verifier run with frozen edition rules.")
    sources = FrozenSources(run, state)
    tex = args.tex or state["input"].get("entrypoint", {}).get("path")
    pdf = args.pdf or intake_pdf(state)
    need(tex and Path(tex).suffix.lower() == ".tex" and pdf and Path(pdf).suffix.lower() == ".pdf",
         "Select frozen TeX and PDF files.")
    need(not state["input"].get("entrypoint") or state["input"]["entrypoint"]["path"] == tex,
         "Use the designated TeX entrypoint.")
    binding = {}
    for key, filename, aid in (("tex", tex, None), ("pdf", pdf, args.pdf_artifact)):
        _, path, digest = sources.file(filename, aid)
        binding[key] = {"file": filename, "artifact": aid, "path": path, "sha256": digest, "file_sha256": digest}
    need(not intake_pdf(state) or (intake_pdf(state) == pdf and args.pdf_artifact is None),
         "Use the designated frozen PDF.")
    with TemporaryDirectory(prefix="pmr-intake-edition-") as directory:
        root = Path(directory)
        path = run / binding["pdf"]["path"]
        digest = binding["pdf"]["sha256"]
        if args.page:
            pages = args.page
        else:
            pages = range(1, render_pdf_pages(path, expected_sha256=digest)["page_count"] + 1)
        result = render_pdf_pages(path, pages, root / "pages", expected_sha256=digest)
        rendered = [{"page": row["page"], "file": "pages/" + Path(row["path"]).name, "sha256": row["sha256"]}
                    for row in result["pages"]]
        value = {"input_sha256": state["input"]["sha256"], **binding, "page_count": result["page_count"],
                 "pages": rendered}
        records.save(root / "edition.json", value)
        with records.locked(run):
            _, current = records.state_of(run)
            need(current["input"]["sha256"] == value["input_sha256"], "Intake changed during page rendering.")
            entry = records.add_artifact(run, current, root, records.session_id(args.session), EDITION)
            records.persist(run, current, "intake_edition_saved", {"artifact": entry["id"]})
    return {"ok": True, "id": entry["id"], **value}


def statement_span(value, nid, sources, evidence):
    span = sources.span(value)
    need(nid in evidence["statements"] and any(contains(parent, span) for parent in evidence["statements"][nid]),
         "Select a clause inside the frozen statement.")
    return span


def lean_excerpt(sources, declaration, project):
    file = declaration["source_file"]
    data, _, digest = sources.file(file, project)
    need(digest == declaration["source_sha256"], "Stale Lean declaration source.")
    bounds = declaration_offsets(data, declaration["source_range"])
    return sources.span(sources.generate(file, artifact=project, offsets=bounds)["span"])


def mapped_interfaces(node):
    return sorted(set(node.get("lean_declarations", [])) | node.get("refutation_interfaces", {}).keys())


def translation(row, nid, report, sources, rows):
    from verification_interface import CANDIDATE, actual_audit, artifact

    aid = text(row.get("baseline"), "Previous Step 3 candidate")
    run, state = sources.run, sources.state
    prior = artifact(run, state, aid, CANDIDATE)
    before_name = text(row.get("before"), "Previous declaration")
    after_name = bind_declaration(row.get("after"), rows)
    mapped = mapped_interfaces(next(node for node in report["nodes"] if node["id"] == nid))
    need(prior["node"] == nid and prior["input_sha256"] == state["input"]["sha256"]
         and before_name in prior["declarations"] and after_name in mapped,
         "Bind the translation change to the original source node and its actual Lean declarations.")
    need(prior["project"] != report.get("project_artifact"), "A translation revision needs two frozen Lean projects.")
    earlier = actual_audit(run, state, prior["audit"])["rows"][before_name]
    now = rows[after_name]
    need(not now.get("is_proof") or check_proved(now), "The current translation needs checked Lean evidence.")

    before = lean_excerpt(sources, earlier, prior["project"])
    after = lean_excerpt(sources, now, report["project_artifact"])
    need(before["sha256"] != after["sha256"]
         or earlier["expanded_type_fingerprint"] != now["expanded_type_fingerprint"],
         "The registered Lean declaration did not change.")
    return {"baseline": {"artifact": aid}, "before": before, "after": after,
            "before_type": earlier["type"], "after_type": now["type"], "declaration": after_name}


def material_blockers(registry):
    affected = {}
    for mid, row in registry.get(FIELD, {}).get("missing", {}).items():
        for nid in row["nodes"]:
            for dimension in ("statement", "proof") if row["dimension"] == "both" else (row["dimension"],):
                affected.setdefault((nid, dimension), []).append(mid)
    return affected


def material_scope(vertices, direct, dimension):
    seeds = {(nid, role) for nid, role in vertices if nid in direct and (dimension == "both" or role == dimension)}
    # Definitions are individual interfaces and have no separate proof phase.
    seeds.update((nid, "statement") for nid in direct if (nid, "proof") not in vertices)
    paths = reverse_paths(vertices, seeds)
    return [{"node": nid, "dimension": role,
             "path": [{"node": item, "dimension": kind} for item, kind in reversed(path)]}
            for (nid, role), path in sorted(paths.items())]


def collect(registry, sources, evidence, report, rows, *, final):
    from verification_interface import graph_vertices

    declared = dictionary(registry.get(FIELD, {}), "Verification contract")
    need(declared.keys() <= {*FROZEN, "issues"}, "Unknown verification contract field.")
    table = {field: {} for field in (*FROZEN[1:], "issues")}
    table["edition"] = None
    aid = declared.get("edition")
    if aid is not None:
        table["edition"] = edition_record(sources, aid)
        if evidence.get("verification_task", {}).get("scope") == "whole-paper":
            need(len(table["edition"]["pages"]) == table["edition"]["page_count"],
                 "Whole-paper TeX–PDF comparison requires every page of the designated edition.")
    elif intake_pdf(sources.state):
        need(False, "The designated TeX and PDF need an intake-edition receipt.")
    evidence["contract"] = table
    vertices = graph_vertices(report)
    for field in (*FROZEN[1:], "issues"):
        if field == "issues" and not final:
            continue
        for identifier, value in sorted(dictionary(declared.get(field, {}), field).items()):
            try:
                item = dictionary(value, field)
                nid = item.get("node")
                if field == "missing":
                    direct = names(item.get("nodes"), "Directly affected mathematical items")
                    need(direct and direct <= evidence["statements"].keys(), "Missing material needs direct affected nodes.")
                    need(item.get("dimension") in {"statement", "proof", "both"}, "Specify the affected dimension.")
                    paths = material_scope(vertices, direct, item["dimension"])
                    affected = {path["node"] for path in paths}
                    row = {"what": text(item.get("what"), "Material or ambiguity"),
                           "where": text(item.get("where"), "Expected material location"),
                           "nodes": sorted(direct), "dimension": item["dimension"], "paths": paths,
                           "outside_impact": sorted(evidence["statements"].keys() - affected)}
                    if "source" in item:
                        row["source"] = sources.span(item["source"])
                else:
                    need(nid in evidence["statements"], "Select an in-scope mathematical item.")
                    kind = text(item.get("kind"), "Record kind")
                    row = {"node": nid, "kind": kind}
                    if field == "parts":
                        need(kind in PARTS, "Invalid compound-statement part.")
                        row.update(label=text(item.get("label"), "Subclaim"),
                                   source=statement_span(item.get("source"), nid, sources, evidence))
                    elif field == "interfaces":
                        need(kind in CLAUSES, "Invalid statement clause category.")
                        row.update(label=text(item.get("label"), "Object, binder or statement clause"),
                                   source=statement_span(item.get("source"), nid, sources, evidence))
                    elif field == "risks":
                        need(kind in RISK_FIELDS, "Invalid local-check risk.")
                        _, anchor = RISK_FIELDS[kind]
                        if anchor == "source":
                            row[anchor] = statement_span(item.get(anchor), nid, sources, evidence)
                        elif anchor == "step":
                            step = item.get("step")
                            need(step in evidence["proofs"].get(nid, {}).get("steps", {}), "Unknown inference step.")
                            row["step"] = step
                        else:
                            uid = item.get("use")
                            use = evidence["uses"].get(uid, {})
                            need(use.get("node") == nid and use.get("role") == "proof", "Unknown operative citation use.")
                            row["use"] = uid
                        row["reason"] = text(item.get("reason"), "Why the local check is necessary")
                    else:
                        need(kind in ISSUE_KINDS, "Invalid issue category.")
                        row.update(reason=text(item.get("reason"), "Issue and consequence"),
                                   source=sources.span(item["source"]), impact=impacted_paths(evidence, nid))
                        row["related"] = sorted(names(item.get("related", []), "Related entries"))
                        if "recheck" in item:
                            row["recheck"] = text(item["recheck"], "Exact local recheck ID")
                            need(row["recheck"] in evidence.get("obligations", {})
                                 and evidence["obligations"][row["recheck"]]["node"] == nid,
                                 "The issue recheck must be an actual local obligation at the same node.")
                        if kind == "translation" and "repair" in item and rows is not None:
                            row["repair"] = translation(dictionary(item["repair"], "Lean translation revision"),
                                                        nid, report, sources, rows)
                table[field][identifier] = row
            except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError) as error:
                evidence["diagnostics"].append(f"{FIELD}/{field}/{identifier}: {error}")
    if final:
        known = {f"{kind}:{key}" for kind, entries in (("issue", table["issues"]), ("finding", evidence["findings"]),
                                                       ("obligation", evidence.get("obligations", {})),
                                                       ("repair", evidence.get("repairs", {})),
                                                       ("citation", evidence["uses"]),
                                                       ("contribution", evidence["contributions"]),
                                                       ("material", table["missing"])) for key in entries}
        for identifier, item in table["issues"].items():
            missing = set(item["related"]) - (known - {"issue:" + identifier})
            if missing:
                evidence["diagnostics"].append(f"{identifier}: unknown or self-referential issue links {sorted(missing)}.")
    original_steps = {}
    if final:
        from verification_interface import artifact
        from verification_proof import HANDOFF
        for aid in report.get("proof_handoff_artifacts", []):
            handoff = artifact(sources.run, sources.state, aid, HANDOFF)
            original_steps.update({nid: row["steps"] for nid, row in handoff["decisions"]["original_proofs"].items()})
    # Old reviewed inventories bind the exact evidence digest produced at intake.
    # Final checks must enforce the current policy even for those open runs.
    creation = (sources.state.get("events") or [{}])[0].get("details", {})
    include_whole_proofs = final or creation.get("verifier_local_check_policy") == WHOLE_PROOF_CITATION_POLICY
    table["required_checks"] = required_checks(evidence, table, vertices, original_steps,
                                               include_whole_proofs=include_whole_proofs)
    table["coverage"] = {
        "parts": coverage({key: row for key, row in table["required_checks"].items() if key.startswith("part:")}),
        "required_checks": coverage(table["required_checks"]),
    }


def coverage(checks, reviews=None):
    counts = {"total": len(checks), "proved": 0, "refuted": 0, "pending": 0}
    for row in checks.values():
        status = row["status"]
        if status in {"proved", "refuted"} and (reviews is None or (
                reviews.get(row["obligations"][0], {}).get("decision") == "consistent" and row["premises_closed"])):
            counts[status] += 1
        else:
            counts["pending"] += 1
    return counts


def required_checks(evidence, contract, vertices, original_steps=None, *, include_whole_proofs=True):
    """Select exact obligation keys from frozen positive scope and identified risks."""
    requirements = {}

    def require(key, node, kind, reason, **anchor):
        requirements[key] = {"node": node, "kind": kind, "reason": reason, **anchor}

    for pid, part in contract["parts"].items():
        kind = "construction" if part["kind"] == "construction" else "statement_clause"
        require("part:" + pid, part["node"], kind, "Compound statement", part=pid, source=part["source"])
    for rid, risk in contract["risks"].items():
        kind, field = RISK_FIELDS[risk["kind"]]
        if kind != "citation_conclusion":
            extra = {"risk": rid} if field == "source" else {}
            require("risk:" + rid, risk["node"], kind, risk["reason"], **{field: risk[field]}, **extra)

    task = evidence.get("verification_task", {})
    requested = set(task.get("required_proof_ids", []))
    scopes = {"whole-paper", "scoped"} if include_whole_proofs else {"scoped"}
    if not requested and task.get("scope") in scopes and task.get("proof_route") == "required":
        requested.update(evidence["proofs"])
    targets = set(evidence.get("main_nodes", [])) | requested
    critical = {(nid, "proof") for nid in targets}
    pending = list(critical)
    while pending:
        for dependency in set(vertices.get(pending.pop(), ())) - critical:
            critical.add(dependency)
            pending.append(dependency)
    risky_uses = {risk["use"]: risk["reason"] for risk in contract["risks"].values() if "use" in risk}
    for uid, use in evidence["uses"].items():
        if use["role"] != "proof":
            continue
        source_premises = {row["id"]: row for row in use["premises"]}
        actual_premises = use.get("applicability", {}).get("premises", {})
        unmatched = any("missing" in row["evidence"] for row in source_premises.values()) or any(
            row["state"] != "matched" for row in actual_premises.values())
        if (use["node"], "proof") not in critical and uid not in risky_uses and not unmatched:
            continue
        require(f"citation:{uid}:conclusion", use["node"], "citation_conclusion",
                risky_uses.get(uid, "Operative citation on a critical path or with an unresolved bridge"), use=uid)
        for pid in source_premises:
            require(f"citation:{uid}:premise:{pid}", use["node"], "citation_premise",
                    "Instantiated premise of a critical or uncertain citation", use=uid, premise=pid)
    for fid, finding in evidence.get("findings", {}).items():
        if finding["kind"] == "proof_step":
            require("finding:" + fid, finding["node"], "proof_step", "Reported original inference defect",
                    step=finding["step"], goal=finding["goal"])
    for nid, steps in (original_steps or {}).items():
        for step, verdict in steps.items():
            if verdict["decision"] in {"gap", "invalid"} and not any(
                row.get("step") == step and row["node"] == nid for row in requirements.values()
            ):
                require(f"review:{nid}:{step}", nid, "proof_step", "Independent review found an original inference defect",
                        step=step)
    obligations = evidence.get("obligations", {})
    for requirement in requirements.values():
        fields = requirement.keys() - {"reason"}
        matching = [oid for oid, row in sorted(obligations.items())
                    if row["required"] and all(row.get(field) == requirement[field] for field in fields)]
        requirement["obligations"] = matching
        requirement["status"] = (obligations[matching[0]]["status"] if len(matching) == 1
                                 else "missing" if not matching else "ambiguous")
        requirement["premises_closed"] = len(matching) == 1 and all(
            row["state"] == "available" for row in obligations[matching[0]]["context"])
    return dict(sorted(requirements.items()))


def bind_types(evidence, report, rows, sources):
    if rows is None:
        return
    mapped = {node["id"]: mapped_interfaces(node) for node in report["nodes"]}
    inspected = {}
    for clause in evidence["contract"]["interfaces"].values():
        clause["declarations"] = {}
        for name in mapped[clause["node"]]:
            if name not in inspected:
                actual = rows[name]
                item = {"name": name, "type_sha256": actual["expanded_type_fingerprint"], "type": actual["type"]}
                if actual.get("returns_prop") and not actual.get("is_proof"):
                    item["proposition_source"] = lean_excerpt(sources, actual, report["project_artifact"])
                inspected[name] = item
            clause["declarations"][name] = inspected[name]


def validate_frozen_inventory(graph, report):
    original, draft = (value["source_registry"] for value in (graph, report))
    need(original.get("main_results", {}) == draft.get("main_results", {}),
         "Step 5 changed the main results used to select critical checks; revise and review the source graph.")
    before, after = (value.get(FIELD, {}) for value in (original, draft))
    for field in FROZEN:
        need(before.get(field) == after.get(field),
             f"Step 5 {FIELD}/{field} differs from the reviewed graph; revise and review the source graph.")


def graph_review_scope(evidence):
    table = evidence.get("contract")
    if not table:
        return None
    scope = {field: sorted(table[field]) for field in FROZEN if field != "edition"}
    edition = table["edition"]
    return {"evidence_sha256": evidence["sha256"], "scope": scope,
            "edition": {"artifact": edition["artifact"], "pages": [row["page"] for row in edition["pages"]]}
            if edition else None}


def validate_graph_review(evidence, review):
    scope = graph_review_scope(evidence)
    if not scope:
        return
    audited = dictionary(review.get("inventory_contract"), "Independent review of the frozen intake and inventory")
    need(all(audited.get(key) == value for key, value in scope.items()) and audited.get("coverage_checked") is True,
         "The graph review must cover the exact intake and inventory register.")
    if scope["edition"]:
        need(scope["edition"]["artifact"] in review.get("evidence_hashes", {}),
             "Bind the rendered edition receipt as independent review evidence.")
        need(audited.get("edition_decision") == "same",
             "Resolve the TeX–PDF edition mismatch or uncertainty before approving the graph.")


def review(evidence, raw, result, decisions):
    table = evidence["contract"]
    fields = dictionary(raw.get("contract", {}), "Verification contract review")
    need(fields.keys() <= {"edition", "interfaces", "issues"}, "Unknown verification contract review field.")

    def clauses(cid, entry):
        targets = table["interfaces"][cid]["declarations"]
        name = entry.get("declaration")
        if entry["decision"] == "unresolved" and name is None:
            return {}
        if entry["decision"] == "missing" and name is None:
            return {}
        fragment = text(entry.get("lean_fragment"), "Verbatim excerpt of the compiled Lean interface")
        target = targets.get(name, {})
        need(target and entry.get("type_sha256") == target["type_sha256"], f"{cid}: bind the review to the actual Lean type.")
        field = entry.get("lean_field", "type")
        if field == "type":
            need(fragment in target["type"], f"{cid}: excerpt is absent from the actual type.")
        else:
            source = target.get("proposition_source")
            need(field == "proposition_source" and source and source["sha256"] == entry.get("lean_source_sha256")
                 and fragment in source["text"], f"{cid}: bind the exact compiled proposition definition and excerpt.")
        return {"declaration": name, "type_sha256": entry["type_sha256"], "lean_fragment": fragment, "lean_field": field}

    result["contract"] = {
        "interfaces": decisions(fields.get("interfaces", {}), table["interfaces"],
                                {"exact", "equivalent", "stronger", "weaker", "different", "missing", "unresolved"},
                                "Statement clause differences", detail=clauses),
        "issues": decisions(fields.get("issues", {}), table["issues"],
                           {"resolved", "confirmed", "dismissed", "unresolved"}, "Linked issues"),
        "coverage": {
            "parts": coverage({key: row for key, row in table["required_checks"].items() if key.startswith("part:")},
                              result.get("obligations", {})),
            "required_checks": coverage(table["required_checks"], result.get("obligations", {})),
        },
    }
    if table["edition"]:
        edition = table["edition"]
        def edition_scope(_aid, entry):
            pages = [row["page"] for row in edition["pages"]]
            need(entry.get("pages") == pages, "Edition review must cover exactly the frozen rendered pages.")
            return {"pages": pages}
        result["contract"]["edition"] = decisions(fields.get("edition"), {edition["artifact"]},
                                                   {"same", "different", "unresolved"}, "Edition review",
                                                   detail=edition_scope)
    for rid, row in table["required_checks"].items():
        if row["status"] in {"missing", "ambiguous"}:
            target = "formalization_blockers" if row["kind"] in {"statement_clause", "construction",
                                                               "representative_instance", "model_bridge"} else "paper_blockers"
            message = f"{row['node']}/{rid}: a mandatory local Lean check is missing or ambiguous."
            result[target].append(message)
            if target == "paper_blockers" and evidence["proof_route_required"]:
                result["route_blockers"].append(message)
    for cid, row in table["interfaces"].items():
        if result["contract"]["interfaces"].get(cid, {}).get("decision") not in {"exact", "equivalent"}:
            result["formalization_blockers"].append(f"{row['node']}/{cid}: the Lean statement clause needs review or correction.")
    if table["edition"] and result["contract"]["edition"].get(table["edition"]["artifact"], {}).get("decision") != "same":
        result["paper_blockers"].append("The TeX and PDF edition comparison has not passed independent review.")


def blockers(evidence, semantic, confirmed, nodes):
    table = evidence["contract"]
    reviewed = semantic.get("contract", {})
    if table["edition"] and reviewed.get("edition", {}).get(table["edition"]["artifact"], {}).get("decision") != "same":
        yield 1, None, "Independently resolve whether the frozen TeX and rendered PDF show the same mathematics."
    for mid, issue in table["missing"].items():
        yield 1, issue["nodes"][0], f"{mid}: required material is missing or ambiguous at {issue['where']}."
    for rid, row in table["required_checks"].items():
        if row["status"] in {"missing", "ambiguous"}:
            step = 4 if row["kind"] in {"proof_step", "citation_premise", "citation_conclusion"} else 3
            yield step, row["node"], f"{rid}: register exactly one required local Lean check."
    for cid, row in table["interfaces"].items():
        if reviewed.get("interfaces", {}).get(cid, {}).get("decision") not in {"exact", "equivalent"}:
            yield 3, row["node"], f"{cid}: resolve the statement clause and its actual Lean type."
    for iid, row in table["issues"].items():
        decision = reviewed.get("issues", {}).get(iid, {}).get("decision")
        if decision == "dismissed":
            continue
        current = nodes[row["node"]]
        if row["kind"] == "translation" and (decision != "resolved" or not row.get("repair")
                or current.get("statement_fidelity") != "passed" or current.get("model_fidelity") != "passed"):
            yield 3, row["node"], f"{iid}: a closed Lean translation repair needs checked before/after evidence."
        elif row["kind"] != "translation":
            linked_finding = any(key.startswith("finding:") and key[8:] in confirmed for key in row["related"])
            oid = row.get("recheck")
            rechecked = (evidence.get("obligations", {}).get(oid, {}).get("status") == "proved"
                         and semantic.get("obligations", {}).get(oid, {}).get("decision") == "consistent"
                         and all(item["state"] == "available" for item in evidence["obligations"][oid]["context"]))
            if not (decision == "resolved" and rechecked or decision == "confirmed" and linked_finding):
                yield 5, row["node"], f"{iid}: resolve the linked issue or certify it in the findings registry."


def add_cli(sub):
    parser = sub.add_parser(EDITION, help="Freeze rendered TeX–PDF edition evidence for independent review")
    parser.add_argument("run")
    parser.add_argument("--tex", help="Relative frozen TeX entrypoint")
    parser.add_argument("--pdf", help="Relative frozen PDF")
    parser.add_argument("--pdf-artifact", help="Checkpoint holding the exact reader PDF if outside the input")
    parser.add_argument("--page", type=int, action="append", help="Render a physical page; omit to render all pages")
    parser.add_argument("--session")
