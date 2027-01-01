"""Transactional task state; mathematical workers have no ledger API."""
from __future__ import annotations

from collections import defaultdict, deque
from contextlib import contextmanager, closing
from dataclasses import asdict
from pathlib import Path
import json
import sqlite3
import time
import uuid
import zlib

from .contracts import Result, Task, canonical, digest, index_by_id, load_json, require

_RESULT_ENCODING = b"mpv-zlib/1\x00"


def encode_result(value):
    """Large compiler expressions stay lossless without duplicating GB of JSON."""
    raw = canonical(value)
    if len(raw) >= 65536:
        compressed = _RESULT_ENCODING + zlib.compress(raw)
        if len(compressed) < len(raw):
            return compressed
    return raw.decode()


def decode_result(value):
    if isinstance(value, bytes) and value.startswith(_RESULT_ENCODING):
        value = zlib.decompress(value[len(_RESULT_ENCODING):])
    return json.loads(value)


def _finish_search(db, aid):
    """Detach old-registry output atomically. It can supply documents only."""
    if not db.execute("DELETE FROM settings WHERE key='research_only' AND value=?", (aid,)).rowcount:
        return False
    db.execute("UPDATE jobs SET state='pending',generation=generation+1,attempt=NULL,started=NULL,"
               "ended=NULL,error=NULL WHERE id='literature' AND attempt=? AND state='running'", (aid,))
    return True


class Store:
    def __init__(self, run: Path):
        self.run = run.resolve()
        self.path = self.run / "state.sqlite3"

    @contextmanager
    def transaction(self, *, write=True):
        location = self.path if write else self.path.as_uri() + "?mode=ro"
        db = sqlite3.connect(location, timeout=30, uri=not write)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def initialize(self, tasks: list[Task]) -> None:
        require(not self.path.exists(), "This run already has a ledger.")
        self.run.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.executescript("""
                CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE jobs(id TEXT PRIMARY KEY, spec TEXT NOT NULL, state TEXT NOT NULL,
                  generation INTEGER NOT NULL DEFAULT 0, attempt TEXT, result TEXT, artifact TEXT,
                  artifact_manifest TEXT, result_meta TEXT, error TEXT, started REAL, ended REAL, active INTEGER NOT NULL DEFAULT 1);
                CREATE TABLE attempts(id TEXT PRIMARY KEY, job TEXT NOT NULL, generation INTEGER NOT NULL,
                  started REAL NOT NULL, ended REAL, state TEXT NOT NULL, inputs_sha256 TEXT NOT NULL,
                  result TEXT, result_meta TEXT, error TEXT, artifact TEXT, artifact_manifest TEXT);
                CREATE TABLE events(seq INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL,
                  kind TEXT NOT NULL, payload TEXT NOT NULL);
            """)
            db.executemany("INSERT INTO settings VALUES(?,?)", [("control", "ready"), ("human_review", "pending")])
            db.executemany("INSERT INTO jobs(id,spec,state) VALUES(?,?,?)",
                           [(task.id, canonical(task.json()).decode(), "pending") for task in tasks])
        self.event("created", {"tasks": len(tasks)})

    def event(self, kind: str, payload: dict) -> None:
        with self.transaction() as db:
            db.execute("INSERT INTO events(at,kind,payload) VALUES(?,?,?)", (time.time(), kind, canonical(payload).decode()))

    def control(self, value=None) -> str:
        with self.transaction(write=value is not None) as db:
            if value is not None:
                require(value in {"ready", "running", "reworking", "pause_requested", "paused", "blocked", "failed", "complete"},
                        "Invalid runtime state.")
                previous = db.execute("SELECT value FROM settings WHERE key='control'").fetchone()[0]
                db.execute("UPDATE settings SET value=? WHERE key='control'", (value,))
                if previous != value:
                    db.execute("INSERT INTO events(at,kind,payload) VALUES(?,?,?)",
                               (time.time(), "control_changed", canonical({"before": previous, "after": value}).decode()))
            return db.execute("SELECT value FROM settings WHERE key='control'").fetchone()[0]

    def jobs(self, *, with_results=True, only=None, include_inactive=False, manifest_summary=False,
             prefix=None) -> list[dict]:
        with self.transaction(write=False) as db:
            columns = "*" if with_results else "id,spec,state,generation,attempt,artifact,artifact_manifest,error,started,ended,result_meta AS result"
            if manifest_summary:
                result = "result" if with_results else "result_meta AS result"
                manifest = "CASE WHEN artifact_manifest IS NOT NULL THEN json_object('sha256', json_extract(artifact_manifest, '$.sha256')) END"
                columns = f"id,spec,state,generation,attempt,artifact,{manifest} AS artifact_manifest,error,started,ended,{result}"
            params = sorted(only) if only is not None else []
            # v0.1 archives remain readable, without changing their schema.
            has_active = any(row[1] == "active" for row in db.execute("PRAGMA table_info(jobs)"))
            where = " WHERE active=1" if has_active and not include_inactive else " WHERE 1=1"
            if only is not None:
                where += " AND id IN (" + ",".join("?" for _ in params) + ")"
            if prefix is not None:
                where += " AND substr(id,1,?)=?"
                params.extend((len(prefix), prefix))
            rows = [dict(row) for row in db.execute("SELECT " + columns + " FROM jobs" + where + " ORDER BY rowid", params)]
        for row in rows:
            row["spec"] = json.loads(row["spec"])
            for key in ("result", "artifact_manifest"):
                if row[key] is not None:
                    row[key] = decode_result(row[key]) if key == "result" else json.loads(row[key])
        return rows

    def completed(self, *, only=None, manifest_summary=False) -> dict:
        return {row["id"]: {"result": row["result"], "artifact": str(self.run / row["artifact"]),
                             "manifest": row["artifact_manifest"], "attempt": row["attempt"]}
                for row in self.jobs(only=only, manifest_summary=manifest_summary) if row["state"] == "done"}

    def current_receipts(self, state, previous):
        """Within the single engine lock, load only newly committed immutable attempts."""
        active = {key: attempt for key, status, _, attempt in state if status == "done" and attempt}
        retained = {key: value for key, value in previous.items() if active.get(key) == value["attempt"]}
        missing = active.keys() - retained.keys()
        if missing:
            retained.update(self.completed(only=missing))
        return retained

    def rework_instructions(self, after=0):
        # Worker prompts never consume the full previous response, file manifest or
        # transitive path list. Those remain bound in the ledger for inspection.
        with self.transaction(write=False) as db:
            return [{"seq": seq, "at": at, "payload": json.loads(payload)} for seq, at, payload in db.execute(
                "SELECT seq,at,json_remove(payload,'$.review.result','$.review.manifest.files','$.paths') "
                "FROM events WHERE kind='rework' AND seq>? ORDER BY seq", (after,))]

    def frontier_state(self):
        with self.transaction(write=False) as db:
            return tuple(tuple(row) for row in db.execute("SELECT id,state,generation,attempt FROM jobs WHERE active=1 ORDER BY rowid"))

    def plan_namespace(self, binding, attempt):
        """Revisiting A after A -> B keeps A's earlier dispatch specs immutable."""
        with self.transaction(write=False) as db:
            saved = dict(db.execute("SELECT key,value FROM settings WHERE key IN ('node_plan','node_namespace')"))
            prefix = binding[:16]
            if saved.get("node_plan") == binding:
                return saved.get("node_namespace", prefix)
            if db.execute("SELECT 1 FROM jobs WHERE id GLOB ?", ("node/" + prefix + "/*",)).fetchone():
                return prefix + "-" + digest([binding, attempt])[:16]
            return prefix

    def install_plan(self, binding, tasks, gates, *, namespace=None):
        """Install a frozen mathematical DAG, retaining superseded attempts."""
        with self.transaction() as db:
            saved = db.execute("SELECT value FROM settings WHERE key='node_plan'").fetchone()
            if saved and saved[0] == binding:
                return False
            require(not db.execute("SELECT 1 FROM jobs WHERE state='running' AND id LIKE 'node/%'").fetchone(),
                    "A graph revision cannot replace live node branches.")
            db.execute("UPDATE jobs SET active=0,generation=generation+1 WHERE id LIKE 'node/%'")
            for task in tasks:
                spec = canonical(task.json()).decode()
                old = db.execute("SELECT spec FROM jobs WHERE id=?", (task.id,)).fetchone()
                if old:
                    require(old[0] == spec, "A frozen node task changed without a new graph binding.")
                    db.execute("UPDATE jobs SET active=1 WHERE id=?", (task.id,))
                else:
                    db.execute("INSERT INTO jobs(id,spec,state) VALUES(?,?,?)", (task.id, spec, "pending"))
            for identifier, dependencies in gates.items():
                row = db.execute("SELECT spec,state FROM jobs WHERE id=?", (identifier,)).fetchone()
                require(row and row["state"] == "pending", "A node aggregation barrier has already executed.")
                spec = json.loads(row["spec"]); spec["dependencies"] = dependencies
                db.execute("UPDATE jobs SET spec=? WHERE id=?", (canonical(spec).decode(), identifier))
            db.execute("INSERT OR REPLACE INTO settings VALUES('node_plan',?)", (binding,))
            db.execute("INSERT OR REPLACE INTO settings VALUES('node_namespace',?)", (namespace or binding[:16],))
        self.event("node_plan_installed", {"binding": binding, "nodes_tasks": len(tasks)})
        return True

    def update_early_statement_jobs(self, groups, *, keep_prefixes=()):
        """Archive superseded local branches without changing the paper DAG."""
        prefixes = tuple(keep_prefixes) + tuple(group[0].id.rsplit("/", 1)[0] + "/" for group in groups)
        require(all(prefix.startswith("early-statement/") for prefix in prefixes), "Invalid early statement branch.")
        with self.transaction() as db:
            changed = False
            for row in db.execute("SELECT id FROM jobs WHERE active=1 AND id LIKE 'early-statement/%'").fetchall():
                if not row["id"].startswith(prefixes):
                    db.execute("UPDATE jobs SET active=0,generation=generation+1 WHERE id=?", (row["id"],))
                    changed = True
            for group in groups:
                for task in group:
                    row = db.execute("SELECT active FROM jobs WHERE id=?", (task.id,)).fetchone()
                    if row is None:
                        db.execute("INSERT INTO jobs(id,spec,state) VALUES(?,?,'pending')",
                                   (task.id, canonical(task.json()).decode()))
                        changed = True
                    elif not row["active"]:
                        db.execute("UPDATE jobs SET active=1 WHERE id=?", (task.id,))
                        changed = True
        return changed

    def replace_proof_suffix(self, prefix, jobs, gates, groups, fixed):
        """Atomically replace only unclaimed proof specs and unclaimed barriers."""
        require(prefix.startswith("node/") and prefix.endswith("/"), "Unknown batch namespace.")
        def mutable(key):
            return key.startswith(prefix + "proof") and key.split("/", 2)[2].split(":")[0] in {
                "proof", "proof_check", "proof_review", "proof_merge"}
        planned = {job.id: job.json() for job in jobs if mutable(job.id)}
        with self.transaction() as db:
            old = index_by_id(db.execute("SELECT id,spec,state,attempt,generation FROM jobs WHERE active=1"))
            previous = {k: row for k, row in old.items() if mutable(k)}
            new = {name: spec for name, spec in planned.items()
                   if name not in previous or canonical(spec).decode() != previous[name]["spec"]}
            removed = previous.keys() - planned.keys()
            guards = {}
            for name in ("proofs", "proof_review", "proof_checks", "archive_precheck"):
                if name in gates and name in old:
                    spec = json.loads(old[name]["spec"])
                    if spec["dependencies"] != gates[name]:
                        guards[name] = {**spec, "dependencies": gates[name]}
            touched = new.keys() | removed | guards.keys()
            if not touched or any(old[k]["attempt"] or old[k]["state"] != "pending"
                                  for k in touched if k in old):
                return False
            if any(row[0] in touched for row in db.execute("SELECT DISTINCT job FROM attempts")):
                return False
            for name in new.keys() - old.keys():
                if db.execute("SELECT 1 FROM jobs WHERE id=?", (name,)).fetchone():
                    return False
            final = (old.keys() - removed) | new.keys()
            for key in final:
                spec = new.get(key) or guards.get(key) or json.loads(old[key]["spec"])
                if set(spec["dependencies"]) - final:
                    return False
            # Never erase an attempt. Removed placeholders have never been dispatched.
            db.executemany("DELETE FROM jobs WHERE id=? AND state='pending' AND attempt IS NULL",
                           [(key,) for key in removed])
            for key, spec in {**new, **guards}.items():
                db.execute("INSERT INTO jobs(id,spec,state) VALUES(?,?,'pending') "
                           "ON CONFLICT(id) DO UPDATE SET spec=excluded.spec", (key, canonical(spec).decode()))
            db.execute("INSERT INTO events(at,kind,payload) VALUES(?,?,?)",
                       (time.time(), "proof_frontier_rebatched", canonical({"prefix": prefix, "fixed": fixed,
                        "groups": groups, "changed": sorted(touched), "prior": {
                            key: json.loads(old[key]["spec"])["options"]["target_nodes"] for key in previous
                            if old[key]["id"].startswith(prefix + "proof:")}}).decode()))
        return True

    def rebase_branch(self, target, baseline):
        with self.transaction() as db:
            row = db.execute("SELECT spec FROM jobs WHERE id=? AND active=1", (target,)).fetchone()
            require(row, "Unknown branch rebase target.")
            spec = json.loads(row[0])
            if baseline not in spec["dependencies"]:
                spec["dependencies"].append(baseline)
            spec["options"].get("input_aliases", {}).pop(baseline, None)
            spec["options"]["base_job"] = baseline
            spec["options"].pop("shared_proof_base", None)
            spec["options"].pop("queue_after", None)
            db.execute("UPDATE jobs SET spec=? WHERE id=?", (canonical(spec).decode(), target))
        self.event("branch_rebase", {"target": target, "baseline": baseline})

    def claim(self, task: Task, inputs: dict, *, context=None, ready_seconds=None) -> str:
        aid = uuid.uuid4().hex
        stamp = time.time()
        with self.transaction() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (task.id,)).fetchone()
            require(row and row["state"] == "pending", "Task is no longer pending.")
            db.execute("UPDATE jobs SET state='running',attempt=?,started=?,ended=NULL,error=NULL,result=NULL,result_meta=NULL,artifact=NULL,artifact_manifest=NULL WHERE id=?",
                       (aid, stamp, task.id))
            db.execute("INSERT INTO attempts(id,job,generation,started,state,inputs_sha256) VALUES(?,?,?,?,?,?)",
                       (aid, task.id, row["generation"], stamp, "running", digest({"inputs": inputs, "context": context})))
        self.event("task_started", {"job": task.id, "attempt": aid, "stage": task.stage, "role": task.role,
                                    "ready_seconds": ready_seconds,
                                    "input_attempts": sorted({row["attempt"] for row in inputs.values()}),
                                    "rework_attempts": sorted({Path(change["review"]["artifact"]).name
                                                               for change in (context or {}).get("rework", ())
                                                               if (change.get("review") or {}).get("artifact")})})
        return aid

    def attempt_current(self, job: str, aid: str, *, respect_control=False) -> bool:
        """Cheap read-only cancellation guard for a branch, not the whole run."""
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=30)) as db:
            row = db.execute("SELECT j.state,j.attempt,j.generation,a.generation,j.active,"
                             "(SELECT value FROM settings WHERE key='control') FROM jobs j "
                             "JOIN attempts a ON a.id=? WHERE j.id=?", (aid, job)).fetchone()
        return bool(row and row[0] == "running" and row[1] == aid and row[2] == row[3] and row[4]
                    and (not respect_control or row[5] not in {"pause_requested", "paused", "failed", "blocked"}))

    def commit(self, task: Task, aid: str, result: Result, artifact: str, manifest: dict) -> bool:
        result.validate()
        stamp, value = time.time(), encode_result(asdict(result))
        mapped = result.data.get("mappings"); reviewed = result.data.get("checks")
        summary = {"mappings": [{key: row.get(key) for key in ("node", "status", "statement", "proof", "conditional_goal", "file")} for row in mapped if isinstance(row, dict)] if isinstance(mapped, list) else [],
                   "checks": [{key: row.get(key) for key in ("item", "aspect", "decision")} for row in reviewed if isinstance(row, dict)] if isinstance(reviewed, list) else [],
                   "proof_assessments": result.data.get("proof_assessments", []), "verdict": result.data.get("verdict"), "ok": result.data.get("ok")}
        metadata = canonical({**{key: item for key, item in asdict(result).items() if key != "data"}, "summary": summary}).decode()
        state = "done" if result.outcome == "complete" else result.outcome
        with self.transaction() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (task.id,)).fetchone()
            attempt = db.execute("SELECT * FROM attempts WHERE id=?", (aid,)).fetchone()
            require(row and attempt and row["state"] == "running" and row["attempt"] == aid
                    and row["generation"] == attempt["generation"], "Stale task result cannot publish.")
            if (task.role or result.continuation or result.additional_sessions) and result.session_id:
                if result.continuation:
                    from .continuity import validate_continuation
                    validate_continuation(db, task, result)
                else:
                    current_sessions = {result.session_id, *result.additional_sessions}
                    # Keep the check under the publishing transaction. Reuse
                    # the exact session IDs including failed/nested attempts,
                    # without decoding historic checklists on every publish.
                    earlier = db.execute("SELECT json_extract(result_meta,'$.session_id','$.additional_sessions') "
                                         "FROM attempts WHERE id<>? AND result_meta IS NOT NULL", (aid,)).fetchall()
                    require(all(not current_sessions.intersection([sid, *(extra or ())])
                                for sid, extra in (json.loads(row[0]) for row in earlier)),
                            "A mathematical job requires a fresh actual session, not an earlier worker identity.")
            require(not task.role or result.session_id or result.origin or result.outcome != "complete", "A complete mathematical candidate needs an observed session or checked inheritance.")
            advisory = task.id == "literature" and _finish_search(db, aid)
            if advisory:
                if state != "done":
                    state = "interrupted"
            else:
                db.execute("UPDATE jobs SET state=?,result=?,result_meta=?,artifact=?,artifact_manifest=?,ended=? WHERE id=?",
                           (state, value, metadata, artifact, canonical(manifest).decode(), stamp, task.id))
            db.execute("UPDATE attempts SET state=?,result=?,result_meta=?,ended=?,artifact=?,artifact_manifest=? WHERE id=?",
                       (state, value, metadata, stamp, artifact, canonical(manifest).decode(), aid))
        self.event("task_finished", {"job": task.id, "attempt": aid, "state": state, "usage": result.usage,
                                     **({"research_only":True} if advisory else {})})
        return not advisory

    def fail(self, task: Task, aid: str, error: str, *, interrupted=False, observation=None) -> bool:
        stamp = time.time()
        state = "pending" if interrupted else "failed"
        with self.transaction() as db:
            if task.id == "literature" and _finish_search(db, aid):
                interrupted, state = True, "pending"
            current = db.execute("UPDATE jobs SET state=?,error=?,ended=? WHERE id=? AND attempt=? AND state='running' AND active=1",
                                 (state, error, stamp, task.id, aid)).rowcount
            db.execute("UPDATE attempts SET state=?,error=?,ended=?,result=?,result_meta=? WHERE id=? AND state='running'",
                       ("interrupted" if interrupted else state, error, stamp,
                        canonical(observation).decode() if observation else None,
                        canonical(observation).decode() if observation else None, aid))
        self.event("task_interrupted" if interrupted else "task_failed", {"job": task.id, "attempt": aid, "error": error})
        return bool(current)

    def halt_dispatch(self, task, aid, state, reason):
        """Stop only for a current gate. Preserve the interrupted branch and unrelated receipts."""
        require(state in {"failed", "blocked"}, "Invalid dispatch stop.")
        with self.transaction() as db:
            previous = db.execute("SELECT value FROM settings WHERE key='control'").fetchone()[0]
            if previous != "running" or not db.execute(
                    "SELECT 1 FROM jobs WHERE active=1 AND id=? AND attempt=? AND state=?",
                    (task.id, aid, state)).fetchone():
                return False
            db.execute("UPDATE settings SET value=? WHERE key='control'", (state,))
            payload = {"job":task.id, "attempt":aid, "before":previous, "after":state, "reason":reason}
            for kind in ("control_changed", "dispatch_stopped"):
                db.execute("INSERT INTO events(at,kind,payload) VALUES(?,?,?)", (time.time(),kind,canonical(payload).decode()))
        return True

    def routing_failure(self, job, aid, error):
        """Keep the real candidate/usage; classify an orchestration failure."""
        with self.transaction() as db:
            db.execute("UPDATE jobs SET state='failed',error=? WHERE id=? AND attempt=?", (error, job, aid))
            db.execute("UPDATE attempts SET error=? WHERE id=?", (error, aid))
        self.event("controller_routing_failed", {"job": job, "attempt": aid, "error": error})
        self.control("failed")

    def invalidate(self, job: str, reason: str, *, review=None) -> list[str]:
        return self.invalidate_many({job: reason}, review=review)

    def invalidate_many(self, targets: dict[str, str], *, review=None) -> list[str]:
        """Reopen both ends of a handoff and their shared descendants in one transaction."""
        origin = review or {}
        payload = (origin.get("result") or {}).get("data", {})
        items = sorted({row.get("id") or row.get("node") for row in payload.get("findings", [])
                        if row.get("id") or row.get("node")})
        with self.transaction() as db:
            has_active = any(row[1] == "active" for row in db.execute("PRAGMA table_info(jobs)"))
            query = "SELECT id,spec,attempt,generation,state FROM jobs" + (" WHERE active=1" if has_active else "")
            rows = index_by_id(db.execute(query))
            require(targets and targets.keys() <= rows.keys(), "Unknown rework target.")
            children = defaultdict(list)
            for row in rows.values():
                for parent in json.loads(row["spec"])["dependencies"]:
                    children[parent].append(row["id"])
            affected = set()
            live = rows.get("literature")
            preserve = (live and live["state"] == "running" and "inventory" in targets
                        and targets.keys() <= {"inventory", "independent_inventory"}
                        and json.loads(live["spec"])["options"].get("revision_gate") == "graph_review")
            for job, reason in targets.items():
                paths = {job: [job]}
                pending = deque([job])
                while pending:
                    parent = pending.popleft()
                    for child in children[parent]:
                        if child not in paths:
                            paths[child] = [*paths[parent], child]
                            pending.append(child)
                affected.update(paths)
                basis = {"target": job, "origin": origin.get("task"), "items": items, "reason": reason if not items else None}
                event = {"target": job, "affected": sorted(paths), "reason": reason, "review": review,
                         "reopened": {key: {"attempt": rows[key]["attempt"], "state": rows[key]["state"],
                                           "generation": rows[key]["generation"]} for key in sorted(paths) if rows[key]["attempt"]},
                         "issue_sha256": digest(basis), "first_invalidated_attempt": rows[job]["attempt"], "paths": paths}
                if preserve and job == "inventory" and "literature" in paths:
                    # Keep the old search alive across further edits. Its first
                    # return binds the original registry and exact attempt.
                    if db.execute("INSERT OR IGNORE INTO settings VALUES('research_only',?)", (live["attempt"],)).rowcount:
                        event["research_only"] = live["attempt"]
                db.execute("INSERT INTO events(at,kind,payload) VALUES(?,?,?)", (time.time(), "rework", canonical(event).decode()))
            if preserve:
                affected.discard("literature")
            elif "literature" in affected:
                db.execute("DELETE FROM settings WHERE key='research_only'")
            db.executemany("UPDATE jobs SET state='pending',generation=generation+1,attempt=NULL,result=NULL,artifact=NULL,"
                           "artifact_manifest=NULL,result_meta=NULL,started=NULL,ended=NULL,error=NULL WHERE id=?",
                           [(identifier,) for identifier in sorted(affected)])
        return sorted(affected)

    def attempts(self, *, with_results=True, only=None) -> list[dict]:
        with self.transaction(write=False) as db:
            columns = "*" if with_results else "id,job,generation,started,ended,state,inputs_sha256,error,result_meta AS result"
            where = "" if only is None else " WHERE job=?"
            params = () if only is None else (only,)
            rows = [dict(row) for row in db.execute("SELECT " + columns + " FROM attempts" + where + " ORDER BY started,id", params)]
        for row in rows:
            if row["result"] is not None:
                row["result"] = decode_result(row["result"])
        return rows

    def prior_progress(self, attempts):
        """Read compact, successful observations for display. Never load an old candidate."""
        if not attempts:
            return {}
        with self.transaction(write=False) as db:
            rows = db.execute(
                "SELECT id,job,generation,json_extract(result_meta,'$.summary.checks') AS checks "
                "FROM attempts WHERE state='done' AND id IN (SELECT value FROM json_each(?))",
                (json.dumps(list(attempts)),))
            return {(row["job"], row["generation"], row["id"]): json.loads(row["checks"] or "[]")
                    for row in rows}

    def accounting_attempts(self):
        """One ordered, read-only accounting view, including inactive jobs.

        No review reasons, complete job manifests, proof terms, or rework
        attachments are needed to calculate stage timing and token usage.
        Keep the actual usage objects and nullable fields intact.
        """
        with self.transaction(write=False) as db:
            records = list(db.execute(
                "SELECT a.id,a.job,a.started,a.ended,a.state,json_extract(j.spec,'$.stage') AS stage,"
                "json_extract(a.result_meta,'$.usage','$.session_id','$.additional_sessions',"
                "'$.synthetic','$.continuation','$.origin.kind') AS summary,"
                "json_array_length(a.result_meta,'$.reused_items') AS reused "
                "FROM attempts AS a JOIN jobs AS j ON j.id=a.job ORDER BY a.started,a.id"))
        for r in records:
            info = dict(r)
            packed = info.pop("summary")
            usage, session, extras, synthetic, continuation, origin = json.loads(packed) if packed else (None,) * 6
            yield {**info, "usage": usage or {}, "session_id": session, "additional_sessions": extras or [],
                   "synthetic": synthetic, "continuation": bool(continuation), "inherited": origin == "inherited"}

    def _receipt(self, identifier, row):
        """Decode only after the caller enforces the job and publication state."""
        return {"attempt": identifier, "artifact": str(self.run / row["artifact"]),
                "manifest": json.loads(row["artifact_manifest"]), "result": decode_result(row["result"])}

    def committed_attempt(self, identifier, *, db=None):
        """Read one published attempt without reopening its advisory inputs."""
        if db is None:
            with self.transaction(write=False) as connection:
                return self.committed_attempt(identifier, db=connection)
        row = db.execute("SELECT artifact,artifact_manifest,result FROM attempts WHERE id=? AND state='done'",
                         (identifier,)).fetchone()
        if row is None:
            return None
        return self._receipt(identifier, row)

    def held_graph(self, identifier):
        """A held receipt is never a completed prerequisite or an author return."""
        with self.transaction(write=False) as db:
            row = db.execute("SELECT artifact,artifact_manifest,result FROM attempts "
                             "WHERE id=? AND job='graph_review' AND state='blocked'", (identifier,)).fetchone()
        if not row or not row["artifact"] or not row["artifact_manifest"]:
            return None
        return self._receipt(identifier, row)

    def revision_submission(self, identifier, job):
        """Read an archived revision candidate from the exact job that submitted it."""
        with self.transaction(write=False) as db:
            row = db.execute("SELECT artifact,artifact_manifest,result FROM attempts "
                             "WHERE id=? AND job=? AND state='needs_revision' AND artifact_manifest IS NOT NULL",
                             (identifier, job)).fetchone()
        if row is None or not row["artifact"] or not row["result"]:
            return None
        return self._receipt(identifier, row)

    def _documentary_inputs(self, db, record, inputs):
        """Validate the old registry snapshot without installing it as the current registry."""
        from .files import file_binding, inside

        require(inputs.keys() == {"intake", "inventory", "inventory_checks"}, "Incomplete documentary snapshot.")
        context_path = inside(Path(record["artifact"]), "controller-context.json")
        require(file_binding(context_path)["sha256"] == record["manifest"]["files"][context_path.name]["sha256"],
                "Documentary acquisition context changed.")
        packet = record["result"]["data"]
        registry = inputs["inventory"]
        empty = (packet.get("ready") is False and "inventory_sha256" not in packet
                 and not any(packet.get(k) for k in ("documents", "uses", "operative_documents")))
        require(empty or packet.get("inventory_sha256") == registry["manifest_sha256"],
                "Documentary acquisition does not match its recorded registry version.")
        for name in ("inventory", "inventory_checks"):
            ref = inputs[name]
            row = db.execute("SELECT artifact,artifact_manifest FROM attempts WHERE id=? AND job=? AND state='done'",
                             (ref["attempt"], name)).fetchone()
            require(row is not None, "Missing documentary registry prerequisite.")
            manifest = json.loads(row["artifact_manifest"])
            path = inside(self.run / row["artifact"], "controller-context.json")
            require(manifest["sha256"] == ref["manifest_sha256"]
                    and file_binding(path)["sha256"] == manifest["files"][path.name]["sha256"],
                    "Documentary registry prerequisite changed.")
            archived = load_json(path)
            require(archived["task"]["id"] == name and archived["inputs"]["intake"] == inputs["intake"]
                    and (name != "inventory_checks" or archived["inputs"]["inventory"] == registry),
                    "Documentary registry snapshot mixes versions or manuscript editions.")
        return {"intake": inputs["intake"]}

    def checkpoint(self, subject):
        """Resolve an exact committed artifact and its recorded input DAG."""
        with self.transaction(write=False) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(attempts)")}
            require({"artifact", "artifact_manifest"} <= columns, "This older native archive has no per-attempt manifests; choose its current complete checkpoint.")
            has_active = any(row[1] == "active" for row in db.execute("PRAGMA table_info(jobs)"))
            job_query = "SELECT attempt FROM jobs WHERE id=? AND state='done'"
            if has_active:
                job_query += " AND active=1"
            current = db.execute(job_query, (subject,)).fetchone()
            if current:
                subject = current["attempt"]
            result, pending, seen = {}, [subject], set()
            while pending:
                identifier = pending.pop()
                if identifier in seen:
                    continue
                record = self.committed_attempt(identifier, db=db)
                require(record is not None, "A checkpoint refers to an unavailable prerequisite attempt." if seen
                        else "The exact requested baseline checkpoint is missing or uncommitted.")
                root = Path(record["artifact"])
                context = load_json(root / "controller-context.json")
                spec = context["task"]
                require(spec["id"] not in result, "Checkpoint inputs contain incompatible versions of one task.")
                result[spec["id"]] = {**record, "spec": spec}
                seen.add(identifier)
                inputs = context["inputs"]
                purpose = spec.get("options", {}).get("capability", spec["component"])
                if identifier != subject and purpose == "lean.support-draft":
                    draft = record["result"]["data"]
                    require(draft.get("source_only") and draft.get("acceptance_inherited") is False
                            and draft.get("intake_sha256") == inputs["intake"]["manifest_sha256"],
                            "An advisory Lean draft lacks its exact source-only binding.")
                    # The draft's provisional source registry stays with its
                    # own artifact. It supplies no formal checkpoint input.
                    inputs = {"intake": inputs["intake"]}
                elif (identifier != subject and spec["id"] == "citation_sources" and purpose == "citations.sources"
                      and spec["options"].get("snapshot_inventory") and spec["dependencies"] == ["intake"]):
                    inputs = self._documentary_inputs(db, record, inputs)
                elif (identifier != subject and spec["id"] == "literature_draft" and purpose == "history.dossier"
                      and spec["options"].get("snapshot_inventory") and spec["dependencies"] == ["intake", "citation_sources"]):
                    require(inputs.keys() == {"intake", "inventory", "inventory_checks", "citation_sources"},
                            "Incomplete literature draft provenance.")
                    snapshot = {key: value for key, value in inputs.items() if key != "citation_sources"}
                    inputs = {**self._documentary_inputs(db, record, snapshot), "citation_sources": inputs["citation_sources"]}
                pending.extend(value["attempt"] for value in inputs.values())
        return result

    def recover(self) -> None:
        """Called only while the caller owns the exclusive engine lock."""
        with self.transaction() as db:
            stamp = time.time()
            search = db.execute("SELECT value FROM settings WHERE key='research_only'").fetchone()
            if search:
                _finish_search(db, search[0])
            db.execute("UPDATE attempts SET state='interrupted',ended=?,error='Controller restarted' WHERE state='running'", (stamp,))
            db.execute("UPDATE jobs SET state='pending',error='Controller restarted' WHERE state='running'")
            # A parked dispute needs an actual revision before another
            # review. Resuming interrupted unrelated work grants no retry.
            db.execute("""UPDATE jobs SET state='pending' WHERE state IN ('failed','blocked')
                          AND NOT (id='graph_review' AND state='blocked' AND EXISTS
                            (SELECT 1 FROM events WHERE kind='registry_quarantined'
                             AND json_extract(payload,'$.attempt')=jobs.attempt))
                          AND NOT (id='final_review/literature' AND state='blocked' AND EXISTS
                            (SELECT 1 FROM events WHERE kind='literature_quarantined'
                             AND json_extract(payload,'$.attempt')=jobs.attempt))""")
        self.event("recovered", {})

    def event_summary(self):
        with self.transaction(write=False) as db:
            row = db.execute("SELECT MAX(seq),MAX(at) FROM events").fetchone()
            return {"sequence": row[0] or 0, "at": row[1] or time.time()}

    def events(self, after=0, *, kind=None, kinds=()) -> list[dict]:
        selected = (kind,) if kind else tuple(kinds)
        predicate = " AND kind IN (" + ",".join("?" for _ in selected) + ")" if selected else ""
        with self.transaction(write=False) as db:
            return [{**dict(row), "payload": json.loads(row["payload"])}
                    for row in db.execute("SELECT * FROM events WHERE seq>?" + predicate + " ORDER BY seq", (after, *selected))]
