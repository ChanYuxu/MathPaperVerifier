"""Stream checked graph shards into draft preparation, never into acceptance.

A scope contains only the observations assigned to that independent worker.
Later scopes may dispute an earlier mapping. The complete graph join and
the ordinary Step 3 clearance remain the only formal source permissions.
"""
from pathlib import Path
from threading import Lock

from ..core.contracts import ContractError, digest, load_json, require, write_json
from ..core.files import inside, file_sha256
from ..core.policy import unique
from ..core.store import Store
from .source_dimensions import SCHEMA as DIMENSION_SCHEMA, core_closure, typed_bindings
from .section_clearance import INPUTS, SectionEvidence, blocked_nodes, row_positive, wave_rows


SCHEMA = "mpv-source-draft-frontier/1"
GUIDE = ("Draft suggestions only. Core means the statement and its registered statement/context parents. "
         "Local also checks current goal/permission inputs. Never drop a goal, infer a verdict, or submit "
         "suggested obligations until they appear in your own controller assignment.")


class SourceProjection:
    """Same arithmetic for the in-flight controller and an offline ledger replay."""

    def __init__(self, inputs):
        self.evidence = evidence = SectionEvidence(inputs)
        self.spine = evidence.checked.get("statement_spine")
        self.parents = {nid: core_closure(evidence.nodes, nid) for nid in evidence.nodes}
        self.dimensions = typed_bindings(evidence, self.parents)
        self.dimensions_sha256 = digest(self.dimensions)
        self.core_rows = {}
        for nid in evidence.nodes:
            keys = set()
            for key in evidence.statement_rows[nid]:
                item, aspect = key
                if aspect in {"inventory", "dependencies", "dependency_role"} or item.startswith("census-section:"):
                    keys.add(key)
                if item.startswith("census:") and evidence.observed[item[7:]]["unit"]["kind"] in {"node", "clause"}:
                    keys.add(key)
            self.core_rows[nid] = keys

    def evaluate(self, outcomes, provenance):
        """Build two tentative queues. A missing local judgment cannot clear a local item."""
        e = self.evidence
        available, matches, findings = wave_rows(e, outcomes, provenance, provisional=True)
        _, denied, accounted, objections, global_objection = blocked_nodes(e, available, matches, findings)
        raw = {nid: set(rows) for nid, rows in self.core_rows.items()}
        for iid, match in matches.items():
            if match["node"] and e.observed[iid]["unit"]["kind"] in {"node", "clause"}:
                raw[match["node"]].add(("census:" + iid, "coverage"))
        excluded = {nid for nid, rows in raw.items() if nid not in accounted or
                    not all(row_positive(key, available) for key in rows)}
        excluded.update(nid for _, owners in objections for nid in owners)
        excluded.update(e.unavailable)
        if global_objection or any(e.inputs[key]["result"]["synthetic"] for key in INPUTS):
            excluded.update(e.nodes)
        core = [nid for nid, deps in self.parents.items() if not deps.intersection(excluded)]
        local = [nid for nid in core if not e.closure(nid, statement_only=True).intersection(denied)]
        spine = {}
        if self.spine:
            focus = set(self.spine["nodes"])
            spine = {"spine_progress":{"topology":self.spine["topology"], "total":len(focus),
                     "core_candidates":sorted(focus.intersection(core)),
                     "local_candidates":sorted(focus.intersection(local)), "candidate_only":True}}
        return {"schema": SCHEMA, "advisory_only": True, "guide": GUIDE, **spine,
                "expected_rows": len(e.expected), "checked_rows": len(available),
                "core_candidates": core, "local_candidates": local,
                "open_findings": len(findings),
                "dimensions_sha256": self.dimensions_sha256,
                "core_bindings": {nid: self.dimensions[nid]["statement"] for nid in core},
                "goal_bindings": {gid: key for nid in local for gid, key in self.dimensions[nid]["goals"].items()}}


def check_shard_receipt(work, sid):
    """A worker's model output alone cannot establish an observed scope."""
    usage = inside(work, "usage-observation.json")
    receipt = inside(work, "execution/receipt.json")
    observed = load_json(usage)
    require(sid and observed["completed"] and not observed["synthetic"]
            and observed["sessions"] == [sid] and observed["session_id"] == sid,
            "A draft projection requires a single completed observed graph reviewer.")
    executed = load_json(receipt)
    require(executed["exit_code"] == 0 and executed["ended"] and not executed.get("interrupted")
            and not executed.get("timeout"), "A graph shard process did not finish normally.")
    return {"usage_sha256": file_sha256(usage), "execution_sha256": file_sha256(receipt)}


def candidate_edits(evidence, submissions):
    """Preflight interacting proposals without changing the actual inventory."""
    from .graph_review import finding_records
    from .registry_edits import conflicting_findings, suggested_inventory

    findings, _ = finding_records(submissions.items(), evidence.review.view)
    if not findings or evidence.review.view is None:
        return {}
    conflicts = conflicting_findings(findings, evidence.review.view)
    rows = [row for row in findings if row["id"] not in conflicts and row.get("registry_edits")]
    if not rows:
        return {"conflicts": sorted(conflicts)}
    candidate, edits, pending = suggested_inventory(evidence.inventory, rows, evidence.review.view,
                                                   evidence.nodes, unique(evidence.inventory["premises"]))
    # Never supply an executable patch to the author. Inform the writer of
    # concrete prospective obligations while other reviewers finish.
    old = {goal["id"] for nid in evidence.nodes for goal in evidence.goals[nid]}
    goals = [{"node": n["id"], **g} for n in candidate["nodes"] for g in n["required_checks"]
             if g["id"] not in old]
    return {"conflicts": sorted(conflicts), "pending": pending, "edits_prechecked": len(edits),
            "possible_additional_goals": goals}


class GraphStream:
    """A run-local, lock-serialized snapshot of actual returned worker scopes."""

    def __init__(self, context, assigned, retained):
        self.context = context
        self.assigned = assigned
        self.completed = dict(retained)
        self.submissions = {}
        self.lock = Lock()
        self.projection = None
        self.prior = {}
        self.inputs = {key: context.inputs[key]["manifest"]["sha256"] for key in INPUTS}
        self.retained_sessions = {item["reviewer"]["session"] for old in retained.values()
                                  for item in old.get("retained_checks", [])}

    def submit(self, name, work, result):
        ctx = self.context
        if (result.synthetic or result.retry_self or result.outcome not in {"complete", "needs_revision"}
                or ctx.cancelled()):
            return
        with self.lock:
            try:
                scope = name.removesuffix("-retry")
                require(scope in self.assigned and scope not in self.completed, "Unknown or duplicated graph scope.")
                require(result.session_id not in self.retained_sessions, "Review session conflicts with retained evidence.")
                observed = check_shard_receipt(work, result.session_id)
                if self.projection is None:
                    self.projection = SourceProjection(ctx.inputs)
                    write_json(ctx.work / "checks/source-frontier/source-bindings.json", {
                        "schema": DIMENSION_SCHEMA, "inputs": self.inputs,
                        "sha256": self.projection.dimensions_sha256, "nodes": self.projection.dimensions})
                shard = {"session": result.session_id, "candidate": result.data, "outcome": result.outcome,
                         "rows": sorted(self.assigned[scope])}
                source = {"attempt": ctx.attempt, "artifact_sha256": digest([self.inputs, scope, shard, observed])}
                complete = {**self.completed, scope: shard}
                brief = self.projection.evaluate(complete, source)
                receipt = {"schema": SCHEMA, "advisory_only": True, "scope": scope, "worker": name,
                           "inputs": self.inputs, "observation": observed, "shard": shard, "source": source}
                packet = ctx.work / "checks" / "graph-shards" / (name + ".json")
                write_json(packet, receipt)
                ctx.emit("graph_review_shard_ready", {"scope": scope, "rows": len(shard["rows"]),
                         "session": result.session_id, "packet_sha256": file_sha256(packet),
                         "candidate_only": True})
                self.completed, self.submissions[scope] = complete, result
                self.publish(brief)
            except (ContractError, OSError, KeyError, TypeError, ValueError) as exc:
                # Do not turn a failed advisory projection into a graph verdict.
                # Remove the live preview if a later scope contradicted it.
                ctx.emit("graph_shard_preview_unavailable", {"scope": name, "reason": str(exc)})
                self.projection = None
                try:
                    self.publish({"schema": SCHEMA, "advisory_only": True, "guide": GUIDE,
                                  "core_candidates": [], "local_candidates": [], "checked_rows": 0,
                                  "unavailable": True})
                except (OSError, ContractError) as failure:
                    ctx.emit("graph_shard_preview_unavailable", {"scope": name, "reason": str(failure)})

    def publish(self, brief):
        ctx = self.context
        if ctx.cancelled():
            return
        summary = {key: brief[key] for key in ("core_candidates", "local_candidates", "checked_rows")}
        if "spine_progress" in brief:
            summary["spine_progress"] = brief["spine_progress"]
        for key in ("core_candidates", "local_candidates"):
            prior = set(self.prior.get(key, []))
            summary["new_" + key] = sorted(set(brief[key]) - prior)
            summary["withdrawn_" + key] = sorted(prior - set(brief[key]))
        self.prior = brief
        snapshot = {**brief, "inputs": self.inputs, "graph_attempt": ctx.attempt,
                    "completed_scopes": sorted(self.completed)}
        key = digest(snapshot)
        write_json(ctx.work / "checks/source-frontier" / (key + ".json"), snapshot)
        author = {k: v for k, v in snapshot.items() if k not in {"core_bindings", "goal_bindings"}}
        if self.projection is not None:
            author["preparation"] = candidate_edits(self.projection.evidence, self.submissions)
        path = inside(ctx.run, "source-frontier/latest.json", exists=False)
        write_json(path, author)
        ctx.emit("graph_source_frontier", {**summary, "snapshot": key, "candidate_only": True,
                                           "brief_sha256": file_sha256(path)})


def latest_author_brief(run, intake_sha256):
    """Return a pointer only for the current, unsuperseded advisory summary."""
    root = Path(run)
    if not (root / "source-frontier/latest.json").is_file() or not (root / "state.sqlite3").is_file():
        return None
    try:
        path = inside(root, "source-frontier/latest.json")
        brief = load_json(path)
        if (brief["schema"] != SCHEMA or brief.get("unavailable") or brief["advisory_only"] is not True
                or brief["inputs"]["intake"] != intake_sha256):
            return None
        store = Store(root)
        events = store.events(kinds=("graph_source_frontier", "graph_shard_preview_unavailable"))
        if not events or events[-1]["kind"] != "graph_source_frontier":
            return None
        event = events[-1]["payload"]
        current = store.jobs(only={*INPUTS, "graph_review"}, with_results=False, manifest_summary=True)
        inputs = {r["id"]: r["artifact_manifest"]["sha256"] for r in current if r["state"] == "done"
                  and r["id"] in INPUTS and r.get("artifact_manifest")}
        if inputs != brief["inputs"] or event["attempt"] != brief["graph_attempt"]:
            return None
        if not any(r["id"] == "graph_review" and r["attempt"] == event["attempt"]
                   and r["state"] in {"running", "done", "needs_revision"} for r in current):
            return None
        if file_sha256(path) != event["brief_sha256"] or digest(brief) != digest(load_json(path)):
            return None
        return {"path": str(path), "sha256": event["brief_sha256"],
                **{k: brief[k] for k in ("guide", "core_candidates", "local_candidates")}}
    except (KeyError, TypeError, OSError, ValueError):
        return None
