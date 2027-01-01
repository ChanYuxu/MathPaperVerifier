"""Carry exact source archives into a same-version literature revision."""
import json
from pathlib import Path

from ..core.contracts import digest, load_json, require, write_json, index_by_id, receipt_pointer
from ..core.files import freeze_files, inside, snapshot_copy, file_sha256
from ..core.policy import data, validate_literature_evidence
from ..core.source_access import TEXT_MATERIALS, source_material, work_key


def archive_citation_documents(completed, destination):
    """Freeze raw primary texts separately from the all-background inheritance gate."""
    job = "citations" if "citations" in completed else "citation_sources"
    saved = completed[job]
    root = Path(saved["artifact"])
    packet = data(completed, job)
    uses = packet.get("uses", []) + packet.get("operative_documents", [])
    originals = index_by_id(data(completed, "inventory").get("citation_uses", []))
    cache, works, ambiguous = {}, {}, set()
    for row in uses:
        name = row.get("source_file") or ""
        original = originals.get(row["id"])
        if (not original or row.get("source_status") != "verified" or not name.startswith("citation-sources/")
                or source_material(row, root, cache) not in TEXT_MATERIALS):
            continue
        key = work_key(original)
        sha = saved["manifest"]["files"][name]["sha256"]
        edition = (row.get("edition_access") or {}).get("selected")
        entry = works.setdefault(key, {"file": name, "sha256": sha, "edition": edition})
        if (sha, edition) != (entry["sha256"], entry["edition"]):
            ambiguous.add(key)
    for key in ambiguous:
        works.pop(key)
    files = {entry["file"] for entry in works.values()}
    whole = ({"proofs","proof_checks","citations","citation_checks"} <= completed.keys() and uses
             and all(row["decision"] == "background" and row["source_status"] == "verified" for row in uses))
    if whole:
        files.update(row["source_file"] for row in uses)
    if not files:
        return {}
    material = "materials/citations"
    frozen = freeze_files(root, destination / material, sorted(files))
    require(all(saved["manifest"]["files"].get(k) == v for k, v in frozen["files"].items()),
            "An imported source differs from the original citation archive.")
    result = {"citation_documents": {"root": material, "works": works}} if works else {}
    if whole:
        result["citation_materials"] = {"root": material, "manifest": frozen}
    return result


def stage_document(work, path, sha):
    relative = "source-documents/" + sha + path.suffix.lower()
    dest = inside(work, relative, exists=False)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        snapshot_copy(path, dest)
    require(dest.is_file() and file_sha256(dest) == sha, "A staged source document changed.")
    return relative


def prior_documents(context, *, reopened=(), covered=()):
    """Offer only raw bytes for currently requested works. Never expose earlier judgments."""
    from .revision import reuse_sources
    wanted = {}
    for use in data(context.inputs, "inventory").get("citation_uses", []):
        if use["external"] not in covered and (not reopened or use["id"] in reopened):
            wanted.setdefault(work_key(use), set()).add(use["external"])
    if not wanted:
        return []
    staged = {}
    for base, prior in reuse_sources(context.run, containing="materials/citations/"):
        archive = prior.get("citation_documents")
        if not archive:
            continue
        for key in sorted(wanted.keys() & archive["works"].keys()):
            entry = archive["works"][key]
            sha = entry["sha256"]
            path = inside(inside(base, archive["root"]), entry["file"])
            require(file_sha256(path) == sha, "A prior citation document changed.")
            if sha not in staged:
                staged[sha] = {"file": stage_document(context.work, path, sha), "sha256": sha,
                               "edition": entry["edition"], "citation_keys": set()}
            staged[sha]["citation_keys"].update(wanted.pop(key))
        if not wanted:
            break
    return [{**row, "citation_keys": sorted(row["citation_keys"])} for row in staged.values()]


def stage_primary_documents(context, *, search=False, reopened=()):
    """Offer document bytes already obtained for this edition, without importing a citation verdict."""
    from ..core.store import Store

    saved = context.inputs.get("citation_sources") or Store(context.run).completed(only={"citation_sources"}).get("citation_sources")
    if not saved:
        return []
    root = Path(saved["artifact"])
    provenance = inside(root, "controller-context.json")
    files = saved["manifest"]["files"]
    require(file_sha256(provenance) == files["controller-context.json"]["sha256"],
            "Citation acquisition provenance changed.")
    if load_json(provenance)["inputs"]["intake"]["manifest_sha256"] != context.inputs["intake"]["manifest"]["sha256"]:
        return []
    packet = saved["result"]["data"]
    staged = {}
    documents = dict(packet.get("documents", {}))
    if reopened and not search:
        # Closed occurrences already have protected copies in citation-sources/.
        # Offer the writer only the relevant earlier leads and no earlier verdict.
        external = {use["external"] for use in data(context.inputs,"inventory")["citation_uses"]
                    if use["id"] in reopened}
        hits = {u["source_file"] for u in packet.get("uses", []) + packet.get("operative_documents", [])
                if u["id"] in reopened or u["external"] in external}
        documents = {k:v for k,v in documents.items() if k in hits}
    leads = []
    if search and context.config.get("check_novelty"):
        claims = {c["id"]: digest(c) for c in context.inputs["inventory"]["result"]["data"]["contributions"]}
        leads = [row for row in packet.get("search_leads", ())
                 if claims.get(row["claim"]) == row["claim_sha256"]]
        documents.update({row["document"]: row["document_sha256"] for row in leads if row["document"]})
    limits = {}
    for name, sha in documents.items():
        if name.endswith(".access.txt"):
            path = inside(root, name)
            require(name.startswith("citation-sources/") and
                    files[name]["sha256"] == sha == file_sha256(path),
                    "The retrieval record changed.")
            keys = sorted({u["external"] for u in packet.get("uses", []) + packet.get("operative_documents", [])
                           if u["source_file"] == name})
            if keys:
                limits[name] = {"external": keys, "sha256": sha, "note": path.read_text(encoding="utf-8")}
            continue
        suffix = Path(name).suffix.lower()
        if suffix not in {".pdf", ".txt", ".tex", ".html", ".htm", ".md"}:
            continue
        path = inside(root, name)
        require(name.startswith("citation-sources/") and files[name]["sha256"] == sha == file_sha256(path),
                "The archived citation document has a different fingerprint.")
        if sha not in staged:
            relative = stage_document(context.work, path, sha)
            staged[sha] = {"file": relative, "sha256": sha, "citation_keys": set()}
        for row in packet.get("uses", []) + packet.get("operative_documents", []):
            if row["source_file"] == name:
                staged[sha]["citation_keys"].add(row["external"])
    if limits:
        write_json(context.work / "source-access-limits.json", limits)
    if leads:
        write_json(context.work / "search-leads.json", {"source_attempt": saved["attempt"],
            "source_manifest_sha256": saved["manifest"]["sha256"], "verdict_inherited": False,
            "leads": [{**lead, "document": staged.get(lead["document_sha256"], {}).get("file")} for lead in leads]})
    return [{**row, "citation_keys": sorted(row["citation_keys"])} for row in staged.values()]


def evidence_references(candidate):
    evidence = [row[field] for claim in candidate["claims"] for row in claim["priors"]
                for field in ("date_source", "statement_source", "proof_source") if row[field]]
    evidence.extend(row["source"] for row in candidate["problem_reviews"])
    evidence.extend(row[field] for row in candidate["comparisons"]
                    for field in ("publication_source", "prior_source", "proof_source"))
    return evidence


def document_names(candidate):
    return sorted({row["file"] for row in evidence_references(candidate)})


def prepare_literature_revision(context, *, store=None):
    """Prepare editable research material while preserving the published originals."""
    from ..core.store import Store

    changes = [row for row in context.config.get("rework", []) if row["target"] == "literature" and row.get("review")]
    if not changes:
        return None
    store = store or Store(context.run)
    previous = next((row for row in reversed(store.attempts(only="literature"))
                     if row["state"] == "done" and row["artifact"] and row["result"]["session_id"]), None)
    if previous is None or previous["result"]["synthetic"]:
        return None
    root = inside(context.run, previous["artifact"])
    manifest = json.loads(previous["artifact_manifest"])
    provenance = inside(root, "controller-context.json")
    require(file_sha256(provenance) == manifest["files"][provenance.name]["sha256"],
            "The previous literature task's source binding changed.")
    references = {key: receipt_pointer(item)
                  for key, item in context.inputs.items()}
    if load_json(provenance)["inputs"] != references:
        return None
    payload = inside(root, "component-result.json")
    require(file_sha256(payload) == manifest["files"][payload.name]["sha256"]
            and load_json(payload) == previous["result"], "The previous literature record changed.")
    candidate = previous["result"]["data"]
    names = document_names(candidate)
    # Review drafts may point to any allowed local evidence. Copy only files
    # that neither replace controller records nor collide with current work.
    staged = {name: inside(context.work, name, exists=False) for name in names}
    reserved = {"request.json", "response.json", "candidate-schema.json", "response-schema.json",
                "execution", "prior-literature-candidate.json", "prior-literature-archive.json",
                "assigned-objections.json", "historical-return-scope.json", "history-worklist.json"}
    if any(Path(name).parts[0] in reserved for name in staged):
        return None
    hashes = {}
    for name in names:
        exact = inside(root, name)
        sha = file_sha256(exact)
        require(sha == manifest["files"][name]["sha256"], "A previous primary source file changed.")
        target = staged[name]
        if target.exists() and (not target.is_file() or file_sha256(target) != sha):
            return None
        hashes[name] = sha
    for name, target in staged.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            snapshot_copy(inside(root, name), target)
        require(file_sha256(target) == hashes[name], "A copied primary source file changed.")
    validate_literature_evidence(candidate, context)
    review = changes[-1]["review"]
    review_root = Path(review["artifact"]).resolve()
    require(review_root.is_relative_to(context.run), "A literature rework finding escaped the run.")
    review_attempt = next((row for row in store.attempts(only=review["task"])
                           if row["id"] == review_root.name and row["state"] == "needs_revision" and row["artifact"]), None)
    require(review_attempt and inside(context.run, review_attempt["artifact"]) == review_root,
            "The exact independent literature rework finding is unavailable.")
    review_manifest = json.loads(review_attempt["artifact_manifest"])
    review_result = inside(review_root, "component-result.json")
    require(review_manifest["sha256"] == review["manifest_sha256"]
            and file_sha256(review_result) == review_manifest["files"][review_result.name]["sha256"],
            "The independent literature rework finding changed.")
    feedback = load_json(review_result)
    require(feedback == review_attempt["result"], "The literature finding differs from its committed result.")
    affected = sorted({item["contribution"] for item in feedback["data"].get("findings", [])
                       if item["kind"] == "literature" and item.get("contribution")})
    note = {"candidate": "prior-literature-candidate.json", "original_attempt": previous["id"],
            "original_archive_sha256": manifest["sha256"], "recorded_findings": affected, "document_sha256": hashes}
    from .scheduled_review import RECEIPT
    if RECEIPT in review_manifest["files"]:
        basis = inside(review_root, RECEIPT)
        require(file_sha256(basis) == review_manifest["files"][RECEIPT]["sha256"],
                "Historical review scope changed.")
        ledger = load_json(basis)
        if (ledger.get("part") == "literature" and ledger.get("history_scope")
                and ledger.get("history_source") == manifest["sha256"]):
            scope = revision_scope(candidate, context.inputs["inventory"]["result"]["data"],
                                   ledger["history_scope"], hashes)
            require(sorted(scope["targets"]) == ledger["history_rechecks"], "Historical recheck keys changed.")
            note["return_scope"] = "historical-return-scope.json"
            write_json(context.work / note["return_scope"], scope)
            from .history_return import author_view
            worklist, packed = author_view(scope, feedback["data"])
            note["worklist"] = "history-worklist.json"
            note["numbered_records"] = packed
            note["base_sha256"] = digest(candidate)
            write_json(context.work / note["worklist"], worklist)
    if "revision-decision.json" in review_manifest["files"]:
        path = inside(review_root,"revision-decision.json")
        require(file_sha256(path)==review_manifest["files"][path.name]["sha256"],
                "Changed dispute ledger on the literature return.")
        issues = load_json(path)
        require(issues["attempt"] == review_attempt["id"], "A dispute belongs to a different attempt.")
        note["objections"] = "assigned-objections.json"
        write_json(context.work / note["objections"],issues["issues"])
    write_json(context.work / note["candidate"], candidate)
    write_json(context.work / "prior-literature-archive.json", note)
    context.emit("literature_revision_material", {"prior_attempt": previous["id"], "primary_documents": len(names),
                                                  "target_contributions": affected})
    return note


def revision_scope(candidate, inventory, trace, hashes):
    """Bundle exact locations for revision. Never copy historical judgments into evidence."""
    claims = index_by_id(inventory["contributions"])
    priors = {c["id"]+"/"+p["id"]:p for c in candidate["claims"] for p in c["priors"]}
    comparisons = index_by_id(candidate["comparisons"])
    rows = {}
    for key, row in trace.items():
        if not row["recheck"]:
            continue
        claim = claims[row["claim"]]
        work = priors.get(key) or comparisons[key]
        sources = {name:work[name] for name in row["documents"]}
        require(all(hashes[span["file"]]==row["documents"][name] for name,span in sources.items()),
                "Historical comparison targets a different source edition.")
        rows[key] = dict(**row, author_claim=claim, passages=sources, edition=work.get("edition"),
                         title=work.get("title"), url=work.get("url"),
                         possible_uses=[{k:use.get(k) for k in ("id","node","step","external","source","premises","result")}
                                        for use in inventory.get("citation_uses",[]) if use["node"] in row["nodes"]])
    return dict(targets=rows, inherited_verdict=False,
                instruction="Inspect the exact historical theorem and premises. Check each possible use separately. "
                            "Same-node use locations are search leads, not a prior-to-citation identification.")
