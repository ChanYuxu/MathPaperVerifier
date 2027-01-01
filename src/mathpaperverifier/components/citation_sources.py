"""Collect primary citation documents while Lean work is in progress."""
from dataclasses import replace
from collections import defaultdict
import json
from pathlib import Path
import shutil

from ..runtime.usage import observed_usage
from .registry import AgentComponent
from ..core.contracts import (
    ComponentInfo, ContractError, Result, digest, load_json, require, write_json, receipt_pointer,
)
from ..core.files import freeze_tree, inside, tree_manifest, file_sha256
from ..core.policy import data, payload_path, unique
from ..core.schemas import SCHEMAS, validate
from ..core.source_access import access_limit, check_choices, check_source, work_key


def source_use_bindings(inputs):
    """Identify unchanged documentary assignments across same-run inventory revisions."""
    registry = data(inputs, "inventory")
    nodes = unique(registry["nodes"])
    external = unique(registry["external_results"])
    premises = unique(registry["premises"])
    by_owner, references = defaultdict(list), defaultdict(list)
    for pid, premise in premises.items():
        owner = premise.get("node")
        by_owner[owner if owner in nodes else None].append(pid)
    for reference in registry["references"]:
        references[reference["node"]].append(reference)
    intake = inputs.get("intake", {}).get("manifest", {}).get("sha256")
    bindings = {}
    for use in registry["citation_uses"]:
        if not intake or use.get("node") not in nodes or use["external"] not in external:
            continue
        owners, context = {}, {}
        pending = [use["node"]]
        # Explicit citation context may name an earlier premise that the node
        # does not list as a statement/proof predecessor.
        needed = [*use.get("context", []), *by_owner[None]]
        while pending or needed:
            if needed:
                pid = needed.pop()
                if pid in context:
                    continue
                if pid not in premises:
                    break
                premise = context[pid] = premises[pid]
                if premise.get("node") in nodes:
                    pending.append(premise["node"])
                pending.extend(premise["dependencies"])
                continue
            owner = pending.pop()
            if owner in owners:
                continue
            if owner not in nodes:
                break
            node = owners[owner] = nodes[owner]
            needed.extend(by_owner[owner])
            needed.extend(pid for step in node["proof_steps"] for pid in step["premises"])
            needed.extend(ref["local_premise"] for ref in references[owner] if ref.get("local_premise"))
            for key in ("context_dependencies", "statement_dependencies", "proof_dependencies"):
                pending.extend(node[key])
        else:
            links = {nid: references[nid] for nid in owners}
            # A material with no known scope remains relevant throughout the
            # manuscript. Explicitly scoped records follow their affected nodes.
            materials = {row["id"]: row for row in registry["materials"]
                         if not row.get("nodes") or not set(row["nodes"]) <= nodes.keys()
                         or not owners.keys().isdisjoint(row["nodes"])}
            bindings[use["id"]] = digest([intake, use, external[use["external"]], owners, links, context, materials])
    return bindings


def collect_search_leads(rows, claims, context):
    """Share only pinned primary materials and observed search metadata, never a verdict."""
    from ..core.evidence_dates import validate_evidence_date

    leads = {}
    for row in rows:
        if row["claim"] not in claims:
            continue
        try:
            validate_evidence_date(row["search"]["date"])
            name = row["document"]
            sha = None
            if name is not None:
                path = inside(context.work, name)
                require(name.startswith("citation-sources/") and path.relative_to(context.work).as_posix() == name
                        and not name.endswith(".access.txt") and path.is_file() and path.stat().st_size,
                        "Invalid prior-work document.")
                sha = file_sha256(path)
            leads[digest(row)] = {**row, "document_sha256": sha, "claim_sha256": claims[row["claim"]]}
        except (ContractError, OSError):
            context.emit("literature_lead_discarded", {"claim": row["claim"]})
    return list(leads.values())


class CitationSources(AgentComponent):
    info = ComponentInfo("citations.sources", "7", ("citations.sources",))

    def execute(self, task, context):
        uses = data(context.inputs, "inventory")["citation_uses"]
        claims = {}
        if (context.config.get("execution_profile") == "prompt-paced" and context.config.get("check_novelty")
                and context.config.get("novelty_mode", "formal") == "formal"
                and self.registry.supports(task.options["agent"], "search_leads")):
            claims = {c["id"]: digest(c) for c in data(context.inputs, "inventory").get("contributions", [])}
        if not uses and not claims:
            return Result({"ready": False, "reason": "The registry has no citation uses."})
        agent = self.agent_for(task)
        result = None
        failure = None
        try:
            by_result = {}
            for row in uses:
                # One fetch can supply multiple theorems and multiple occurrences.
                key = work_key(row)
                by_result.setdefault(key, []).append({"id": row["id"], "role": row["role"],
                                                      "external": row["external"]})
            options = {**task.options, "citation_use_ids": [row["id"] for row in uses], "documentary_groups": by_result}
            if claims:
                options.update(search_contributions=sorted(claims), instructions=(
                    "During primary source acquisition, also search for the closest earlier results for the listed contributions. "
                    "Use search_leads to report actual query dates, URLs and locators. Reuse the same downloaded files under "
                    "citation-sources/. Provide leads only. Leave novelty judgments and formal comparisons to the separate review. "
                    "Do not postpone returning citation documents for an exhaustive search."))
            result = agent.execute(replace(task, role="citation_sources", options=options), context)
            result.validate()
            if result.outcome in {"complete", "needs_revision"} and result.data and not result.retry_self:
                validate(result.data, SCHEMAS["citation_sources"])
                assigned = unique(uses)
                submitted = unique(result.data["uses"])
                require(submitted.keys() <= assigned.keys(), "The documentary worker returned an unassigned citation.")
                require(result.session_id and not result.origin, "Documentary evidence needs an observed, same-run citation author.")
                # Only the early packet may be partial. The join rechecks the
                # bytes and leaves all missing uses to the formal assignment.
                verified, documents, errors = {}, {}, {}
                for iid, row in submitted.items():
                    if row["source_status"] != "verified" and not access_limit(row):
                        continue
                    try:
                        files = validate_documentary_uses([assigned[iid]], [row], context.work)
                    except (ContractError, OSError) as exc:
                        errors[iid] = str(exc)
                        continue
                    require(all(documents.get(name, sha) == sha for name, sha in files.items()),
                            "A shared documentary source changed during collection.")
                    documents.update(files)
                    verified[iid] = row
                check_choices(verified.values(), uses, root=context.work)
                background = [row for row in verified.values() if row["decision"] == "background"]
                operative = [row for row in verified.values() if row["decision"] == "unresolved"]
                skipped = sum(map(access_limit, verified.values()))
                context.emit("early_citation_sources", {"verified_uses": len(verified)-skipped,
                                                        "skipped_uses": skipped,
                                                        "documents": sum(not k.endswith(".access.txt") for k in documents),
                                                        "unverified_uses": len(assigned) - len(verified),
                                                        "invalid_uses": sorted(errors)})
                leads = collect_search_leads(result.data.get("search_leads", []), claims, context)
                context.emit("early_literature_search", {"claims": len(claims), "leads": len(leads)})
                return Result({"ready": bool(verified), "search_leads": leads, "uses": background, "operative_documents": operative,
                               "documents": documents, **({"document_errors": errors} if errors else {}),
                               "inventory_sha256": context.inputs["inventory"]["manifest"]["sha256"],
                               "source_use_bindings": source_use_bindings(context.inputs),
                               "source_outcome": result.outcome,
                               "unverified_uses": sorted(assigned.keys() - verified.keys()), "reason": result.message},
                              session_id=result.session_id, usage=result.usage, synthetic=agent.info.synthetic or result.synthetic)
            failure = result.message
        except (ContractError, FileNotFoundError) as error:
            failure = str(error)
            result = None
        observed = observed_usage(context.work)
        return Result({"ready": False, "reason": failure or "Citation source work is incomplete."},
                      session_id=result.session_id if result else observed.get("session_id"),
                      usage=result.usage if result else observed.get("usage", {}), synthetic=agent.info.synthetic)


def validate_documentary_uses(uses, submitted, root):
    root = root.resolve()
    originals = unique(uses)
    current = unique(submitted)
    check_choices(submitted, uses, root=root)
    require(current.keys() == originals.keys(), "Bind every citation occurrence separately.")
    files = {}
    for iid, item in current.items():
        original = originals[iid]
        decision = "background" if original["role"] == "background" else "unresolved"
        require(item["decision"] == decision and original["external"] == item["external"]
                and (item["source_status"] == "verified" or access_limit(item)),
                "Incomplete or mismatched documentary citation: " + iid)
        check_source(item, root)
        require(not any(item[key] for key in ("premises", "conclusion", "result_declaration", "conditional_parameters")),
                "A source-only record cannot supply an operative Lean premise.")
        name = item["source_file"]
        require(name and (item.get("source_locator") or "").strip(), "A verified primary source needs a file and exact locator.")
        path = inside(root, name)
        require(path.is_file() and path.stat().st_size and path.relative_to(root).as_posix() == name and name.startswith("citation-sources/"),
                "Save the exact primary source under citation-sources/ for " + iid)
        files[name] = file_sha256(path)
    return files


def exact_source_packet(context):
    inputs = context.inputs
    if "citation_sources" not in inputs:
        return None
    saved = inputs["citation_sources"]
    record = data(inputs, "citation_sources")
    if not record["ready"] or any(row["target"] == "citations" for row in context.config["rework"]):
        return None
    root = Path(saved["artifact"])
    observations = record["uses"] + record.get("operative_documents", [])
    if record["inventory_sha256"] != inputs["inventory"]["manifest"]["sha256"]:
        previous = record.get("source_use_bindings", {})
        current = source_use_bindings(inputs)
        observations = [row for row in observations if row["id"] in current
                        and current[row["id"]] == previous.get(row["id"])]
        if not observations:
            return None
        kept = {row["id"] for row in observations}
        paths = {row["source_file"] for row in observations}
        record = {**record, "uses": [row for row in record["uses"] if row["id"] in kept],
                  "operative_documents": [row for row in record.get("operative_documents", []) if row["id"] in kept],
                  "documents": {name: sha for name, sha in record["documents"].items() if name in paths}}
    present = unique(observations).keys()
    eligible = [row for row in data(inputs, "inventory")["citation_uses"] if row["id"] in present]
    require(validate_documentary_uses(eligible, observations, root) == record["documents"],
            "The early source packet no longer matches its bound documents.")
    require(saved["result"]["session_id"], "The retained documentary evidence lost its actual author identity.")
    return saved, record


def assemble(task, context):
    """Use this run's complete documentary record plus the exact checked proof project."""
    if task.id != "citations" or any(row["role"] == "proof" for row in data(context.inputs, "inventory")["citation_uses"]):
        return None
    inputs = context.inputs
    if not {"proofs", "proof_checks"} <= inputs.keys():
        return None  # A documentary packet alone cannot establish a Lean submission.
    proof = data(inputs, "proofs")
    content = {key: proof[key] for key in SCHEMAS["citations"]["properties"] if key not in {"uses", "project"}}
    allowed = SCHEMAS["citations"]["properties"]["mappings"]["items"]["properties"]
    content["mappings"] = [{key: value for key, value in row.items() if key in allowed} for row in content["mappings"]]
    content["project"] = "project"
    empty = (context.config.get("author_mode") == "continuous" and not context.config.get("rework")
             and not data(inputs, "inventory")["citation_uses"] and not data(inputs, "proofs")["repairs"])
    if empty:
        # No occurrence to research or rewrite. Bind the approved source directly
        # and run the same integration checks, including the independent review.
        saved = inputs["proofs"]
        producers = data(inputs, "proofs").get("producer_sessions", [])
        record = {"uses": [], "documents": []}
    else:
        from .citation_returns import after_locator_change
        from ..core.review_reuse import sessions

        packet = exact_source_packet(context) or after_locator_change(context,content)
        if not packet:
            return None
        saved, record = packet
        author = saved["result"]["session_id"]
        producers = [author, *sorted(sessions(saved["result"]) - {author})]
    if not producers or not all(producers):
        return None
    if len(record["uses"]) != len(data(inputs, "inventory")["citation_uses"]):
        return None
    source = payload_path(inputs, "proofs", proof["project"])
    if tree_manifest(source) != data(inputs, "proof_checks")["source_manifest"]:
        return None
    root = Path(saved["artifact"])
    content["uses"] = record["uses"]
    validate(content, SCHEMAS["citations"])
    freeze_tree(source, context.work / "project")
    for name in record["documents"]:
        target = inside(context.work, name, exists=False)
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(inside(root, name), target)
    session = producers[0]
    origin = {"kind": "checked_empty_citations" if empty else "assembled_sources",
              "session_id": session, "producer_sessions": producers, "records": [
              {"attempt": saved["attempt"], "artifact_sha256": saved["manifest"]["sha256"], "session_id": session}]}
    if record.get("locator_return"):
        context.emit("citation_sources_rebound",record["locator_return"])
    context.emit("citation_sources_assembled", {"uses": len(record["uses"]),
                 "skipped_uses": sum(map(access_limit, record["uses"])),
                 "documents": sum(not k.endswith(".access.txt") for k in record["documents"])})
    return Result(content, origin=origin, synthetic=saved["result"]["synthetic"])


PARTIAL_PACKET = "checks/early-citation-documents.json"


def previous_background_packet(context):
    """Retain documentary rows after the citation author reports an unresolved source."""
    from ..core.store import Store

    revisions = [row for row in context.config["rework"] if row["target"] == "citations"]
    review = (revisions[-1].get("review") or {}) if revisions else {}
    if review.get("task") != "citations":
        return None  # A machine check or an independent finding can reopen any use.
    archive = Path(review["artifact"]).resolve()
    previous = next((row for row in reversed(Store(context.run).attempts(only="citations"))
                     if row["id"] == archive.name and row["state"] == "needs_revision" and row["artifact"]), None)
    require(previous is not None and inside(context.run, previous["artifact"]) == archive,
            "The exact citation rework evidence is unavailable.")
    result = previous["result"]
    if result["retry_self"] or result["rework_category"] != "citation" or not result["session_id"]:
        return None
    manifest = json.loads(previous["artifact_manifest"])
    require(digest(manifest["files"]) == manifest["sha256"] == review["manifest_sha256"],
            "The previous citation evidence manifest changed.")
    for name in ("controller-context.json", "component-result.json"):
        require(file_sha256(inside(archive, name)) == manifest["files"][name]["sha256"],
                "The previous citation evidence record changed.")
    current = {key: receipt_pointer(row)
               for key, row in context.inputs.items()}
    if load_json(archive / "controller-context.json")["inputs"] != current:
        return None
    require(load_json(archive / "component-result.json") == result, "The previous citation record differs from its commit.")
    candidate = result["data"]
    try:
        validate(candidate, SCHEMAS["citations"])
        submitted = unique(candidate["uses"])
    except ContractError:
        return None
    uses = unique(data(context.inputs, "inventory")["citation_uses"])
    # Reuse is restricted to unresolved background documents in an otherwise
    # complete source-only assignment. Operative uses remain separate work.
    if (submitted.keys() != uses.keys() or any(row["role"] != "background" for row in uses.values())
            or any(row["decision"] != "background" or row["external"] != uses[iid]["external"]
                   for iid, row in submitted.items())
            or not any(row["source_status"] == "unresolved" for row in submitted.values())):
        return None
    verified = {iid: row for iid, row in submitted.items() if row["source_status"] == "verified" or access_limit(row)}
    if not verified:
        return None
    documents = validate_documentary_uses([uses[iid] for iid in verified], list(verified.values()), archive)
    require(all(manifest["files"].get(name, {}).get("sha256") == sha for name, sha in documents.items()),
            "A previously verified citation document changed.")
    # Negative candidates returned with carried evidence also need its actual
    # source authors. Only a prior controller join can supply that provenance.
    origin = result["origin"]
    if PARTIAL_PACKET in manifest["files"] and (not origin or origin["kind"] != "merged_citation_sources"):
        return None
    return {"attempt": previous["id"], "artifact": str(archive), "manifest": manifest, "result": result}, {
        "uses": list(verified.values()), "documents": documents,
    }


def prepare_partial_packet(context):
    """Present same-edition documents, with each proof-use decision still open."""
    from .citation_returns import review_return

    packet = exact_source_packet(context) or previous_background_packet(context) or review_return(context)
    if not packet:
        return None
    saved, record = packet
    copies = {}
    by_content = {}
    for name, checksum in record["documents"].items():
        suffix = ".access.txt" if name.endswith(".access.txt") else Path(name).suffix
        # A source already reviewed in this run keeps its precise path. A
        # new path would change its binding and trigger another full review.
        stable = bool(record.get("return_scope"))
        key = name if stable else (checksum, suffix)
        if key not in by_content:
            relative = name if stable else "citation-sources/documents/" + checksum + suffix
            target = inside(context.work, relative, exists=False)
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copy2(inside(Path(saved["artifact"]), name), target)
            require(file_sha256(target) == checksum, "A carried primary document changed.")
            by_content[key] = {"path": relative, "sha256": checksum}
        copies[name] = by_content[key]
    document_origin = {"attempt": saved["attempt"], "artifact_sha256": saved["manifest"]["sha256"],
                       "session_id": saved["result"]["session_id"]}
    previous = saved["result"].get("origin") or {}
    result = {"uses": [{**row, "source_file": copies[row["source_file"]]["path"]} for row in record["uses"]],
              "operative_documents": [{**row, "source_file": copies[row["source_file"]]["path"]}
                                       for row in record.get("operative_documents", [])],
              "documents": list(by_content.values()), "sources": [document_origin, *previous.get("records", [])],
              "synthetic": saved["result"]["synthetic"]}
    if scope := record.get("return_scope"):
        result["return_scope"] = scope
        context.emit("citation_return_scoped", {"retained":len(result["uses"]),"fresh":scope["reopen"],
                                                "review":scope["review"]["attempt"]})
    write_json(context.work / PARTIAL_PACKET, result)
    return result


def join_partial_packet(result, packet, context):
    validate(result.data, SCHEMAS["citations"])
    require(load_json(context.work / PARTIAL_PACKET) == packet, "The background citation handoff changed during review.")
    for row in packet["documents"]:
        require(file_sha256(inside(context.work, row["path"])) == row["sha256"],
                "A carried background document changed during the citation author turn.")
    carried = unique(packet["uses"])
    submitted = unique(result.data["uses"])
    require(all(iid not in submitted or submitted[iid] == row for iid, row in carried.items()),
            "A background citation changed; rerun this citation scope with the new evidence.")
    require(result.session_id and result.session_id not in {row["session_id"] for row in packet["sources"]},
            "The completing and documentary citation work must have distinct observed sessions.")
    merged = carried | submitted
    if packet.get("return_scope"):
        ordered = [r["id"] for r in data(context.inputs,"inventory")["citation_uses"]]
        require(merged.keys() <= set(ordered), "Unregistered citation in a scoped source return.")
        if result.outcome=="complete":
            require(set(ordered)==merged.keys(), "Every reopened source needs a current assessment.")
        result.data["uses"] = [merged[key] for key in ordered if key in merged]
    else:
        result.data["uses"] = list(merged.values())
    result.origin = {"kind": "merged_citation_sources", "records": packet["sources"]}
    result.synthetic = result.synthetic or packet["synthetic"]
    context.emit("citation_background_joined", {"uses": len(carried),
                 "skipped_uses": sum(map(access_limit, carried.values())),
                 "documents": sum(not d["path"].endswith(".access.txt") for d in packet["documents"])})
