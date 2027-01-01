"""Retrieve existing declarations for an external author, without deciding a source claim."""
from pathlib import Path
import re

from ..core.contracts import digest, require, write_json
from ..core.files import inside, tree_manifest
from ..core.store import Store
from ..core.dispositions import dependencies
from .lean import local_dependency_errors, proved
from .lean_registry import search
from .section_statements import bound_json, reference


def current_index(snapshot, project):
    """A changed baseline or absent catalogue simply uses ordinary authorship."""
    record = snapshot["result"]["data"]
    if (snapshot["result"].get("synthetic") or not record.get("external")
            or record.get("status") != "build_passed" or not record.get("index_sha256")):
        return {}
    require(digest(snapshot["manifest"]["files"]) == snapshot["manifest"]["sha256"]
            and bound_json(snapshot, "component-result.json") == snapshot["result"],
            "External candidate index is detached from its receipt.")
    frozen = inside(Path(snapshot["artifact"]), record["project"])
    before = tree_manifest(frozen)
    require(digest(before) == record["manifest"], "External project changed after indexing.")
    if tree_manifest(project) != before:
        return {}
    index = bound_json(snapshot, "declarations.json")
    require(digest(index) == record["index_sha256"] and len(index) == record["declarations"],
            "External declaration index changed.")
    return index


def _terms(text):
    tokens = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", text)
    return {s.lower() for s in tokens if len(s)>=3} - {
        "the","and","for","with","from","that","this","not","are","all","have","has",
        "one","into","use","using","each","prove","proof","check","lemma","clause","step",
        "cert","goal","show","main","statement","exists","definition","then","where","such"}


def candidates(plan, catalog, index, captured=None, *, known=None):
    """Rank by name and signature only. Require the author to inspect the actual type."""
    rows = {}
    for name, entry in index.items():
        if len(catalog.get(name, ())) != 1 or name.startswith("_private."):
            continue
        code = catalog[name][0]
        position = entry.get("source_range")
        if (entry.get("private") or entry.get("unsafe") or entry.get("partial") or not position or len(position) != 4
                or entry.get("source_file") != code["file"]
                or not code["start_line"] <= position[0] <= code["end_line"]):
            continue
        rows[name] = dict(file=code["file"], line=position[0], end=position[2] - (position[3] == 0),
                          signature=code["code"].split(":=",1)[0].strip()[:240], proof=proved(entry))
    proofs = {name:r for name,r in rows.items() if r["proof"]}
    terms = {name:_terms(name.split(".")[-1]) for name in rows}
    mappings = {}
    for nid, exact in (captured or {}).get("nodes", {}).items():
        if isinstance(exact,dict) and (name:=exact.get("proof") or exact.get("proved")) in proofs:
            mappings[nid] = {"proof":name,"status":"proved"}
    mappings.update(known or {})
    closures = {}
    nodes = {r["key"]:r for r in plan["nodes"]}
    selections, markers = {}, {}
    pending = plan["completion"]
    targets = plan.get("proof_targets", {})
    keys = set(pending["statements"] + pending["goal_names"] + pending["steps"]) | targets.keys()
    # This is a lookup hint, never a definitional equality verdict. In particular,
    # the type of a Prop-valued definition is Prop, not its mathematical content.
    proof_types = {}
    if targets:
        for name in proofs:
            if typ := index[name].get("type_expr_repr"):
                proof_types.setdefault(typ, []).append(name)
    for item in (*plan["nodes"], *plan["goals"], *plan["steps"]):
        alias = item["key"]
        if alias not in keys:
            continue
        owner = nodes[item.get("owner", alias)]
        text = (item.get("claim") or " ".join(owner["clauses"])) + " " + item["id"]
        pool = rows if alias.startswith("N") else proofs
        exact = (captured or {}).get("nodes", {}).get(owner["id"])
        names = [exact] if isinstance(exact, str) else list((exact or {}).values())
        if alias.startswith("N") and names and all(name in rows for name in names):
            head = exact if isinstance(exact, str) else exact.get("statement") or exact.get("proved")
            proof = None if isinstance(exact, str) else exact.get("proof") or exact.get("proved")
            if (head in rows and rows[head]["file"] == owner["statement_file"]
                    and not (owner["kind"] == "definition" and (proof or head in proofs))
                    and (not proof or proof in proofs and rows[proof]["file"] == owner["proof_file"])
                    and (owner["kind"] != "construction" or isinstance(exact,dict) and exact.get("construction"))):
                markers[alias] = exact
                selections[alias] = names
                continue
        words = _terms(text)
        relevant = {name:r for name,r in pool.items() if
                    len(terms[name] & words)>=2 or any(len(t)>=6 for t in terms[name] & words)}
        hints = search(relevant, text.replace("_"," "), {owner["statement_file"],owner["proof_file"]})
        root = mappings.get(owner["id"],{}).get("proof")
        if alias.startswith("S") and root in index:
            if root not in closures:
                closures[root] = dependencies(index, root) | {root}
            hints = [name for name in hints if name in closures[root]]
        if alias in targets:
            entry = index.get(targets[alias], {})
            typ = entry.get("type_expr_repr" if entry.get("is_proof") else "body_expr_repr")
            typed = [n for n in proof_types.get(typ, ()) if n not in names]
            hints = list(dict.fromkeys(typed + hints))
        if alias.startswith("G") and mappings and hints:
            # Apply the same mapped-theorem boundaries as the formal gate.
            scope = {"nodes":[{"id":owner["id"], "required_checks":[item]}]}
            checks = [{"id":item["id"], "proof":name, "goal":targets.get(alias,name)} for name in hints]
            excluded = {r["proof"] for r in local_dependency_errors(scope, checks, mappings, index)}
            hints = [name for name in hints if name not in excluded and name not in names]
        if hints:
            selections[alias] = hints[:3]
    return {"suggestions":selections, "markers":markers, "declarations":rows, "basis":plan["basis_sha256"],
            "explicit_selection_required":True, "acceptance_inherited":False}


def offer(context, request, plan, catalog, *, proof=False):
    project = inside(context.work, "project")
    if proof:
        from ..core.repair_positions import checked_catalogue
        snapshot = context.inputs.get("interface_checks")
        if not snapshot or snapshot["result"].get("synthetic"):
            return
        manifest = tree_manifest(project)
        if manifest != snapshot["result"]["data"].get("source_manifest"):
            return
        index = checked_catalogue(snapshot)
        expected = digest(manifest)
    else:
        if not (context.run / "state.sqlite3").is_file():
            return
        snapshot = Store(context.run).completed(only={"candidate_snapshot"}).get("candidate_snapshot")
        if not snapshot:
            return
        index = current_index(snapshot, project)
        expected = snapshot["result"]["data"].get("manifest")
    if not index:
        return
    from .author_capture import capture
    captured = capture(context.work, context.inputs["inventory"]["result"]["data"],
                       targets=[r["id"] for r in plan["nodes"]])
    require(captured["project_sha256"] == expected,
            "Source changed while reading external markers.")
    known = {m["node"]:m for m in snapshot["result"]["data"]["mappings"]} if proof else None
    packet = candidates(plan, catalog, index, captured["index"], known=known)
    if not packet["declarations"]:
        return
    packet["source"] = reference(snapshot)
    path = "existing-evidence.json"
    write_json(context.work/path, packet)
    request["existing_evidence"] = {"file":path, "assignment":packet["basis"], "markers":sorted(packet["markers"]),
                                    "suggested":len(packet["suggestions"])}
    context.emit("existing_evidence_offered", request["existing_evidence"])
    request["instructions"] += (
        "\nBefore adding declarations inspect b.existing('N1','G2','S1') for relevant existing Lean names, "
        "source ranges and signatures. Name and type hints are advisory. Read the declaration and assumptions. "
        "After checking each original marker, b.use_markers('N2','N5') copies just your selected mappings. "
        "Use b.theorem for an exact existing conclusion and b.reuse_goals([('G2','Fully.Qualified.helper')]) "
        "for individually checked existing proofs of local claims. Frozen targets retain their original names. "
        "No wrapper is needed for an exact witness. "
        "Never use the conclusion under review to justify its own step. Keep every premise, step and review. "
        "Supply a separate goal or proof for any gap or mismatch.")
