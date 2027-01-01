"""Exact evidence invalidation and bounded node-level work for the final reviewers."""
from collections import defaultdict
from math import ceil

from ..core.traversal import reachable
from ..core.contracts import canonical, digest, require
from ..core.policy import data
from ..core.proof_impact import prerequisites, review_graph
from ..core.review_owners import check_owners, checklist_owners


def closures(graph):
    for key in graph:
        yield key, reachable([key], graph.__getitem__)


def correspondence_keys(inputs, bindings):
    """Bind judgments to prerequisites, prior judgments and the compiled slice.

    Old machines lack a per-declaration dependency closure. Their complete
    compiler snapshot stays bound even when that costs more re-review.
    """
    inventory = data(inputs, "inventory")
    checks = data(inputs, "citation_checks")
    graph = review_graph(inventory, checks)
    require(graph.keys() == bindings.keys(), "Every final correspondence node needs a source binding.")
    compiled = checks.get("review_inputs") or {}
    fallback = None
    local, global_rows = defaultdict(list), []
    owners = {row["id"]: row["node"] for row in inventory.get("citation_uses", [])}
    repairs = data(inputs, "proofs").get("repairs", ()) if "proofs" in inputs else ()
    repair_owners = {row["id"]: row["node"] for row in repairs}
    index = checklist_owners(inventory, (data(inputs, name) for name in
                             ("interface_checks", "proof_checks", "citation_checks") if name in inputs), repairs)
    goals = {iid: nid for nid, binding in checks.get("node_bindings", {}).items()
             for iid in binding.get("local_goals", {})}
    for name, fields in (("inventory", ("premises", "citation_uses")),
                         ("proofs", ("repairs", "local_checks", "local_contexts", "local_goals")),
                         ("proof_review", ("checks", "repair_decisions", "findings")),
                         ("statement_review", ("checks", "proof_assessments", "findings")),
                         ("backtranslation", ("translations", "local_translations")),
                         ("citations", ("uses",))):
        if name not in inputs:
            continue
        record = data(inputs, name)
        for field in fields:
            for row in record.get(field, []):
                key = row.get("node")
                if field == "checks":
                    candidates = check_owners(row, graph, index)
                    key = next(iter(candidates)) if len(candidates) == 1 else None
                elif field == "repair_decisions":
                    key = repair_owners.get(row["id"])
                elif field == "uses":
                    key = owners.get(row["id"])
                elif field.startswith("local_"):
                    key = goals.get(row["id"])
                (local[key] if key in graph else global_rows).append([name, field, row])
    # Unassigned references remain global. An explicitly registered result
    # follows every occurrence, then the affected mathematical consumers.
    references = defaultdict(set)
    for use in inventory.get("citation_uses", []):
        if use.get("external"):
            references[use["external"]].add(use["node"])
    for entry in inventory.get("external_results", []):
        users = references.get(entry.get("id"))
        row = ["inventory", "external_results", entry]
        if not users or not users <= graph.keys():
            global_rows.append(row)
        else:
            for nid in users:
                local[nid].append(row)
    common = digest([global_rows, compiled.get("build_config")])
    direct = {}
    for nid in bindings:
        node = compiled.get("nodes", {}).get(nid)
        if not (compiled.get("schema") == "compiled-review-inputs/1" and compiled.get("build_config")
                and node and all(node.get(k) for k in ("interface", "proof", "context", "status"))
                and isinstance(node.get("repairs"), dict) and all(node["repairs"].values())):
            if fallback is None:
                fallback = digest(checks)
            node = fallback
        else:
            # exact_fallback fingerprints the *entire* build. Use it only if
            # local evidence is incomplete, via the conservative branch above.
            node = {k: value for k, value in node.items() if k != "exact_fallback"}
        direct[nid] = digest([bindings[nid], node, local[nid]])
    return {nid: digest(["final-correspondence/2", common, {dep: direct[dep] for dep in sorted(deps)}])
            for nid, deps in closures(graph)}


def citation_basis(inventory, candidate, check):
    """Only a complete environment, premise cone and certificate cone can replace a whole-tree binding."""
    graph = prerequisites(inventory, reading=True)
    reach = dict(closures(graph))
    compiled = check.get("review_inputs") or {}
    nodes = compiled.get("nodes", {})
    common = [compiled.get("build_config"), check.get("signature", {}).get("environment")]
    fallback = None
    def basis(use):
        nonlocal fallback
        terms = compiled.get("citation_uses", {}).get(use["id"])
        current = {}
        for name in reach.get(use["node"], ()):
            row = nodes.get(name) or {}
            if (not all(row.get(field) for field in ("interface", "proof", "context", "status"))
                    or not isinstance(row.get("repairs"), dict) or not all(row["repairs"].values())):
                current = {}
                break
            current[name] = {k:v for k,v in row.items() if k != "exact_fallback"}
        if compiled.get("schema") == "compiled-review-inputs/1" and terms and all(common) and current:
            return digest(["citation-use/1", common, terms, current])
        if fallback is None:
            fallback = digest(["unlocalized",candidate,check])
        return fallback
    return basis


def citation_rechecks(units, review, positive, part):
    """A defective primary source affects all its uses. An application objection can be local."""
    affected = {r["item"] for r in review["checks"] if r["decision"] not in positive}
    if not affected <= units.keys():
        return set(units)
    for finding in review["findings"]:
        use = finding.get("use")
        if ((finding.get("scope") == "citation" or part == "citation_sources" and finding.get("scope") == "source")
                and finding.get("kind") == "citation"
                and use in units and finding.get("node") in units[use]["nodes"]):
            affected.add(use)
        else:
            related = {key for key,unit in units.items() if finding.get("node") in unit["nodes"]}
            affected.update(related or units.keys())
    if not affected or part != "citation_sources":
        return affected
    def sources(key):
        value = units[key]["evidence"]
        occurrence = value.get("occurrence") or {}
        fields = {"document":(value.get("document") or {}).get("sha256"),
                  "external":occurrence.get("external"), "bibliography":occurrence.get("bibliographic_source")}
        return {(field,ident) for field,ident in fields.items() if isinstance(ident,str) and ident}
    while True:
        source = set().union(*(sources(key) for key in affected))
        if not all(sources(key) for key in affected):
            return set(units)
        related = {key for key in units if source.intersection(sources(key))}
        if related <= affected:
            return affected
        affected.update(related)


def contribution_rechecks(units, review, positive):
    """A localized novelty return can retain positive unrelated claims only."""
    affected = set()
    claims = {k:u for k,u in units.items() if u["evidence"].get("author_claim")}
    for finding in review.get("findings", []):
        key = finding.get("contribution")
        if (finding.get("scope") != "contribution" or key not in claims or
                finding.get("kind") != "literature" or finding.get("node") not in claims[key]["nodes"]):
            return set(units)
        affected.add(key)
    for row in review.get("checks", []):
        if row["decision"] not in positive:
            if row["aspect"]!="contribution" or row["item"] not in claims:
                return set(units)
            affected.add(row["item"])
    def basis(unit):
        evidence = unit["evidence"]
        documents = list(evidence["primary_files"].values())
        documents.extend(v["files"] for v in evidence["historical_bridges"].values())
        return ({("document",item["sha256"]) for group in documents for item in group.values()} |
                {("node",n) for n in unit["nodes"]} |
                {("search",digest(row)) for row in evidence["searches"]} |
                {("work",p["url"]) for p in evidence["assessment"].get("priors",[]) if p.get("url")})
    shared = {key:basis(unit) for key,unit in claims.items()}
    while affected:
        deps = set().union(*(shared[key] for key in affected))
        linked = {key for key,value in shared.items() if deps & value}
        if linked <= affected:
            break
        affected.update(linked)
    return affected


def historical_works(units):
    """Join every use of the same primary work, transitively. Keep separate rows."""
    roots = {key:key for key in units}
    def root(key):
        while roots[key] != key:
            roots[key] = roots[roots[key]]
            key = roots[key]
        return key

    first = {}
    for key, unit in sorted(units.items()):
        evidence = unit["evidence"]
        files = evidence.get("files", {})
        marks = {("sha256", f["sha256"]) for name,f in files.items() if f and f.get("sha256")
                 and name in {"proof_source","statement_source","prior_source"}}
        if previous := evidence.get("prior"):
            if url := previous.get("url"):
                marks.add(("url",url))
        if not marks:
            return {}  # keep a single review if document identity is unknown
        for mark in sorted(marks):
            old = root(first.setdefault(mark,key))
            roots[root(key)] = old

    sets = defaultdict(set)
    for key in units:
        sets[root(key)].add(key)
    return sets


def history_rechecks(units, review, positive):
    """An explicit prior-specific objection cannot clear any other use of that source."""
    affected = {row["item"] for row in review["checks"] if row["decision"] not in positive}
    shared_dates = {row["item"] for row in review["checks"]
                    if row["decision"] not in positive and row["aspect"] == "prior_publication"}
    for finding in review["findings"]:
        component = finding.get("component") or ""
        key = component.removeprefix("prior:")
        unit = units.get(key)
        if (component.startswith("prior:") and unit and unit["evidence"].get("prior")
                and finding.get("scope") == "contribution" and finding.get("kind") == "literature"
                and finding.get("contribution") == unit["evidence"]["author_claim"]["id"]
                and finding["node"] in unit["nodes"]):
            affected.add(key)
        else:
            broad = {name for name, value in units.items() if finding["node"] in value["nodes"]
                     or finding.get("contribution") == value["evidence"].get("author_claim", {}).get("id")}
            if not broad:
                return set(units)
            affected.update(broad)
    if not affected:
        return set()
    works = historical_works(units)
    if not works or not affected <= units.keys():
        return set(units)
    if shared_dates:
        def date(key):
            value = units[key]["evidence"]["files"]
            return (value.get("date_source") or value.get("publication_source") or {}).get("sha256")
        dates = {date(key) for key in shared_dates}
        if None in dates:
            return set(units)
        affected.update(key for key in units if date(key) in dates)
    # Formal comparisons are separate projects. Revisit the bridge as well
    # when one of its claim's historical premises has been questioned.
    while True:
        previous = set(affected)
        for members in works.values():
            if affected.intersection(members):
                affected.update(members)
        for key, unit in units.items():
            if bridge := unit["evidence"].get("comparison"):
                related = {name for name, value in units.items() if
                           value["evidence"].get("author_claim", {}).get("id") == bridge["target_claim"]}
                if key in affected or affected.intersection(related):
                    affected.update(related | {key})
        if previous == affected:
            return affected


def historical_assignments(units, width):
    """Group by primary text, then balance work. A date index alone is not a common text."""
    count = sum(len(u["rows"]) for u in units.values())
    width = min(4, width, ceil(count / 18)) if count > 30 else 1
    if width < 2:
        return {}
    sets = historical_works(units)
    width = min(width,len(sets))
    if width < 2:
        return {}
    labels = [f"works-{i+1}" for i in range(width)]
    cost = {key:sum(len(units[m]["rows"]) for m in members) for key,members in sets.items()}
    loads = dict.fromkeys(labels,0)
    groups = {name:set() for name in labels}
    for entry in sorted(sets,key=lambda k:(-cost[k],k)):
        target = min(loads,key=loads.get)
        groups[target].update(sets[entry])
        loads[target] += cost[entry]
    return groups


def assignments(part, units, config):
    """Never divide one node's evidence. Reserve slots for the report and checks."""
    workers = config.get("workers", 1)
    capacity = min(workers, config.get("process_workers", workers))
    width = min(4, config.get("review_parallelism", 1), max(1, capacity - 2))
    if width < 2 or not units:
        return {}
    if part == "literature" and config.get("execution_profile") == "prompt-paced":
        return historical_assignments(units,width)
    if part == "report":
        interfaces = {key for key, unit in units.items() if all(a == "interface_revision" for _, a in unit["rows"])}
        if len(interfaces) < 8:
            return {}
        return {"report": set(units) - interfaces, "interfaces": interfaces}
    if part != "correspondence":
        return {}
    width = min(width, len(units), ceil(sum(len(unit["rows"]) for unit in units.values()) / 96))
    if width < 2:
        return {}
    cost = {k: len(canonical(v)) + 1024 * len(v["rows"]) for k, v in units.items()}
    loads = {f"nodes-{index+1}": 0 for index in range(width)}
    groups = {label: set() for label in loads}
    for key in sorted(cost, key=lambda k: (-cost[k], k)):
        target = min(loads, key=loads.get)
        groups[target].add(key)
        loads[target] += cost[key]
    return groups


def history_trace(units, review, positive, affected):
    """Explain the existing conservative closure. No eligibility decision here."""
    direct = defaultdict(list)
    for row in review["checks"]:
        if row["decision"] not in positive:
            direct[row["item"]].append(row["aspect"])
    trace = {}
    for key, unit in units.items():
        ev = unit["evidence"]
        claim = ev.get("author_claim", {}).get("id") or ev.get("comparison", {}).get("target_claim")
        related = [row for row in review["findings"]
                   if row["node"] in unit["nodes"] or claim and row.get("contribution") == claim]
        exact = [row for row in related if row.get("component") == "prior:"+key]
        if key not in affected:
            reason = "outside_return_scope_check_binding_and_independence"
        elif key in direct:
            reason = "nonpositive_check"
        elif exact:
            reason = "specific_objection"
        elif related:
            reason = "shared_claim_node_or_source"
        else:
            reason = "linked_document_date_bridge_or_uncertain_identity"
        trace[key] = dict(reason=reason, recheck=key in affected, claim=claim, nodes=unit["nodes"],
                          aspects=sorted(set(direct.get(key,()))),
                          findings=[r.get("id") for r in (exact or related)] if key in affected else [],
                          documents={name:v.get("sha256") for name,v in ev.get("files",{}).items() if v})
    return trace
