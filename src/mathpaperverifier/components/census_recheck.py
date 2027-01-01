"""Route unresolved inverse coverage to a fresh, source-only census supplement."""
from pathlib import Path

from ..core.contracts import digest, require, write_json
from ..core.files import verify_tree
from ..core.policy import census_units, data, unique
from ..core.store import Store


def source_location_gaps(inputs):
    """Compare both inventories' enclosures without deciding mathematical identity."""
    from .source import census_location_candidates

    inventory = data(inputs, "inventory")["nodes"]
    census = data(inputs, "independent_inventory")["nodes"]
    candidates = census_location_candidates(inventory, census)
    located = {row["node"] for group in candidates.values() for row in group}
    # A source-first observation may enclose the author's shorter statement
    # or cover it only via an observed clause/inference. Leave these ambiguous
    # matches to the independent reviewer instead of ordering redundant reads.
    spans = [row["source"] for node in census for row in [node, *node["clauses"], *node["risks"], *node["proof_steps"]]]
    unmatched = [node for node in inventory if node["id"] not in located]
    isolated = [node["id"] for node in unmatched if not any(
        source["file"] == span["file"] and source["start_line"] <= span["end_line"] and span["start_line"] <= source["end_line"]
        for source in [node["source"], *(part["span"] for part in node["sources"])] for span in spans)]
    return {"registered_without_observation": sorted(node["id"] for node in unmatched),
            "registered_without_source_overlap": sorted(isolated),
            "observations_without_enclosure": sorted(node["id"] for node in census if node["id"] not in candidates)}


def early_supplement(inputs, missing, history):
    """Ask once about each unmatched source passage, even across overlapping scopes."""
    scope = recheck_scope(inputs, missing)
    if scope is None:
        return None
    visited = set()
    for event in history:
        prior = (event.get("review") or {}).get("source_census_recheck")
        if prior and prior["intake_sha256"] == scope["intake_sha256"]:
            visited.update(digest(passage) for passage in prior["passages"])
    pending = [row["node"] for row in scope["passages"] if digest(row) not in visited]
    return recheck_scope(inputs, pending)


def unmatched_review_scope(inputs, mappings, history):
    """Start inverse-coverage reconciliation as soon as an entire mapping exists."""
    units = census_units(data(inputs, "independent_inventory"))
    covered = {row["node"] for row in mappings if row["node"] is not None}
    registered = {row["id"] for row in data(inputs, "inventory")["nodes"]}
    if (len(mappings) != len(units) or {row["observed"] for row in mappings} != units.keys()
            or not covered <= registered):
        return None
    return early_supplement(inputs, registered - covered, history)


def scope_digest(scope):
    return digest({"intake":scope["intake_sha256"],"passages":scope["passages"],
                   **({"reference_targets":scope["reference_targets"]} if scope.get("reference_targets") else {})})


def recheck_scope(inputs, nodes, *, references=()):
    census = data(inputs, "independent_inventory")
    if census.get("census_kind") != "source-first/1":
        return None
    inventory = unique(data(inputs, "inventory")["nodes"])
    if not (nodes or references) or not set(nodes) <= inventory.keys():
        return None
    passages = [{"node": nid, "source": inventory[nid]["source"],
                 "other_passages": [row["span"] for row in inventory[nid]["sources"]]} for nid in sorted(nodes)]
    intake = inputs["intake"]["manifest"]["sha256"]
    record = inputs["independent_inventory"]
    scope = {"intake_sha256":intake,"passages":passages,"previous_attempt":record["attempt"],
             "previous_manifest":record["manifest"]["sha256"]}
    if references:
        from .census_references import subjects
        scope["reference_targets"] = subjects(census,references)
    return {**scope,"scope_sha256":scope_digest(scope)}


def prior_record(context):
    for revision in reversed(context.config.get("rework", [])):
        scope = (revision.get("review") or {}).get("source_census_recheck")
        if not scope:
            continue
        require(scope["intake_sha256"] == context.inputs["intake"]["manifest"]["sha256"],
                "A census supplement belongs to another frozen manuscript.")
        require(scope["scope_sha256"] == scope_digest(scope),
                "The original census supplement passages changed after assignment.")
        record = Store(context.run).committed_attempt(scope["previous_attempt"])
        require(record and record["manifest"]["sha256"] == scope["previous_manifest"],
                "The prior source-first census evidence changed.")
        verify_tree(Path(record["artifact"]), record["manifest"])
        census = record["result"]["data"]
        require(census.get("census_kind") == "source-first/1", "A census supplement needs source-first observations.")
        if targets := scope.get("reference_targets"):
            from .census_references import subjects
            require(targets == subjects(census,[r["number"] for r in targets]),"Changed reference assignment.")
        return scope, record
    return None


def prepare(context):
    previous = prior_record(context)
    if previous:
        scope, record = previous
        # Keep author-chosen labels and proposed mathematical claims outside
        # the independent source reader's packet.
        passages = [{"source": row["source"], "other_passages": row["other_passages"]} for row in scope["passages"]]
        write_json(context.work / "census-recheck.json", {"passages": passages, "allowed_lines": allowed_lines(scope),
                                                          "reference_targets":scope.get("reference_targets",[]),
                                                          "prior_census": record["result"]["data"],
                                                          "prior_attempt": record["attempt"], "scope_sha256": scope["scope_sha256"]})
    return previous


def bind_supplement(result, context):
    previous = prior_record(context)
    if not previous or not result.session_id:
        return
    from ..core.review_reuse import sessions

    scope, record = previous
    earlier = record["result"]
    producers = sessions(earlier)
    require(not ({result.session_id, *result.additional_sessions} & producers),
            "A source census supplement needs new independent producing sessions.")
    added = validate_supplement(result.data, scope, earlier)
    reused = {row["node"]: row for row in earlier.get("reused_items", [])}
    primary = earlier.get("session_id") or (earlier.get("origin") or {}).get("session_id")
    require(primary, "The previous census has no actual producing session.")
    result.reused_items = [reused.get(node["id"], {"node": node["id"], "role": "independent_inventory",
                          "attempt": record["attempt"], "session_id": primary, "artifact_sha256": record["manifest"]["sha256"],
                          "current_binding": digest(node), "synthetic": earlier["synthetic"]}) for node in earlier["data"]["nodes"]]
    result.synthetic |= earlier["synthetic"]
    # A prior reference reader may not own any of the retained nodes.
    # Carry that session as well, without adding its usage a second time.
    result.prior_producers = sorted(set(result.prior_producers) | producers)
    if targets := scope.get("reference_targets"):
        from .census_references import RECEIPT,receipt
        blocked = {sid for event in context.config.get("rework",[]) if
                   (event.get("review") or {}).get("source_census_recheck") == scope
                   for sid in event["review"].get("census_conflict_sessions",[])}
        require(blocked and not ({digest(result.session_id),*map(digest,result.additional_sessions)} & blocked),
                "A contested role must be re-read outside the author and graph reviewer sessions.")
        write_json(context.work / RECEIPT,receipt(scope,record,result.data,result.session_id))
        context.emit("source_reference_reading",{"numbers":[r["number"] for r in targets],
                     "previous_attempt":record["attempt"],"approval":False})
    context.emit("source_census_supplement", {"added": added, "retained": len(result.reused_items),
                                              "previous_attempt": record["attempt"]})


def allowed_lines(scope):
    """Never put an inventory writer's node IDs or opinions in the blind packet."""
    return [{"file": f, "first": a, "last": b} for f, a, b in sorted({
        (span["file"], span["start_line"], span["end_line"])
        for item in scope["passages"] for span in [item["source"], *item["other_passages"]]
    })]


def validate_supplement(candidate, scope, previous):
    base = previous["data"]
    checked = {"nodes"}
    if targets := scope.get("reference_targets"):
        from .census_references import validate_reading
        validate_reading(base,candidate,targets)
        checked.add("references")
    require({k: v for k, v in candidate.items() if k not in checked} == {k: v for k, v in base.items() if k not in checked}
            and candidate["nodes"][:len(base["nodes"])] == base["nodes"],
            "A scoped source census supplement may add observations and must preserve the original census.")
    locations = allowed_lines(scope)
    additions = candidate["nodes"][len(base["nodes"]):]
    outside = []
    for node in additions:
        source = node["source"]
        if not any(source["file"] == s["file"] and source["start_line"] <= s["last"]
                   and s["first"] <= source["end_line"] for s in locations):
            outside.append(f"{node['id']} ({source['file']}:{source['start_line']}-{source['end_line']})")
    require(not outside, "A new census observation lies outside the assigned original passages. "
            "Check these additions against allowed_lines in census-recheck.json: " + ", ".join(outside) +
            ". Never stretch a source span to qualify. Note separate out-of-scope findings in your explanation.")
    return len(additions)
