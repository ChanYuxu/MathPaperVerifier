"""Read-only navigation and stable requirements for parked historical questions."""
from ..core.contracts import load_json, require
from ..core.files import inside
from ..core.store import Store
from .literature_hold import JOB, notice


def check_supplement(before, after, request):
    """A reference supplement adds material without changing the selected edition."""
    original = before["binding"]["source"]["files"]
    require(all(before["request"].get(key)==request.get(key) for key in ("entrypoint","pdf","source_mode"))
            and all(after["files"].get(name)==entry for name,entry in original.items()),
            "A reference supplement must preserve the exact frozen edition. Use a revision for manuscript edits.")
    return sorted(after["files"].keys()-original.keys())


def additions(run):
    """List only files newly frozen for a scoped supplement. Never expose a parent workspace."""
    prior = run/"inputs/baseline/manuscript"
    selected = load_json(run/"bindings.json")["source"]["files"]
    return [{"file":name, "sha256":selected[name]["sha256"],
             "path":str(inside(run/"inputs/manuscript",name))}
            for name in sorted(selected) if not (prior/name).is_file()]


def comparison_rows(hold, node=None):
    """Bind prior IDs to the actual source finding rather than guessing from its name."""
    findings = hold.get("findings", [])
    rows = []
    for pending in hold.get("pending", []):
        linked = [finding for finding in findings if finding.get("component") == "prior:" + pending["item"]
                  and (node is None or finding.get("node") == node)]
        if linked:
            rows.append({"item":pending["item"], "aspect":pending["aspect"],
                         "nodes":sorted({f["node"] for f in linked if f.get("node")}),
                         "uses":sorted({f["use"] for f in linked if f.get("use")})})
    return sorted(rows, key=lambda r:(r["item"],r["aspect"]))


def supplement_requirements(parent, node):
    """Resolve both sources of outstanding questions and pin any blocked source receipt."""
    from .source_questions import pending as source_pending
    store = Store(parent)
    jobs = store.jobs(with_results=False, manifest_summary=True)
    held = notice(store, jobs)
    rows = comparison_rows(held or {},node)
    expected = [{"item":row["item"], "aspect":row["aspect"]} for row in rows]
    used = {use for row in rows for use in row["uses"]}
    registry = store.completed(only={"inventory"},manifest_summary=True).get("inventory")
    sources = source_pending(store,jobs,registry)
    outstanding = [v for v in (sources or {}).get("pending",[]) if v["node"]==node or v["item"] in used]
    used.update(v["item"] for v in outstanding)
    receipt = sources["manifest_sha256"] if outstanding else None
    if not used:
        return expected, [], receipt
    require(registry,"The selected edition has lost its citation inventory.")
    inventory = registry["result"]["data"]
    related = [{"item":occ["id"], "node":occ["node"], "external":occ["external"]}
               for occ in inventory["citation_uses"] if occ["id"] in used]
    require(used=={occ["item"] for occ in related},
            "The cited occurrence is missing from the selected edition. Check the registry.")
    return expected, sorted(related,key=lambda row:row["item"]), receipt


def requested_evidence(parent, node):
    return supplement_requirements(parent,node)[:2]


def pending(store):
    """A held item blocks its descendants. Do not suppress unrelated restarts."""
    hold = notice(store, store.jobs(only={JOB}, with_results=False, manifest_summary=True))
    if not hold:
        return None
    unresolved = comparison_rows(hold)
    nodes = {n for row in unresolved for n in row["nodes"]}
    uses = {n for row in unresolved for n in row["uses"]}
    from ..presentation import waiting_on
    roots = waiting_on(store.jobs(with_results=False,manifest_summary=True))["roots"]
    return {"open":len(hold["pending"]), "total":hold["rows"],
            "node":next(iter(nodes)) if len(nodes)==1 else None,
            "citation":next(iter(uses)) if len(uses)==1 else None,
            "aspects":sorted({row["aspect"] for row in unresolved}),
            "only_blocker":bool(roots) and all(row["job"]==JOB for row in roots)}


def report_dependency(store, jobs, completed):
    """Delay a volatile report only for an explicitly shared open citation.

    This is not a new acceptance requirement. The report can still be read
    or drafted, and all source, correspondence and proof checks can run.
    """
    state = {r["id"]:r["state"] for r in jobs}
    if (state.get(JOB)!="blocked" or state.get("final_review/report")!="pending"
            or state.get("final_review/citation_sources") not in ("running","pending")
            or not {"report_draft","citations","inventory"}<=completed.keys()):
        return []
    held = notice(store,jobs)
    if not held:
        return []
    used = {v["id"] for v in completed["citations"]["result"]["data"].get("uses",[])}
    listed = {v["id"] for v in completed["inventory"]["result"]["data"].get("citation_uses",[])}
    return sorted({use for item in comparison_rows(held) for use in item["uses"]} & used & listed)


_READERS = frozenset("final_review/" + name for name in
                     ("correspondence", "citation_sources", "citation_application", "literature"))


def wait_for_readers(ready, live, *, peers=_READERS):
    """Delay the report only for actual runnable or running evidence readers."""
    report = "final_review/report"
    queued = {t.id for t in ready}
    if report in queued and (not peers.isdisjoint(live) or not peers.isdisjoint(queued)):
        return [t for t in ready if t.id != report]
    return ready


def sequence_report(ready, live, shared):
    """Compatibility for callers asking about the documentary reader alone."""
    return wait_for_readers(ready, live, peers={"final_review/citation_sources"}) if shared else ready
