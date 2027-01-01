"""Compile eligible sections from observed primary snapshots without a second writer."""
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.contracts import Context, ContractError, Result, digest, require, write_json
from ..core.files import freeze_tree, inside, snapshot_copy, tree_manifest, verify_tree, read_json_at
from ..core.policy import data, payload_path
from ..core.store import Store
from ..runtime.usage import native_events
from .continuous import full_interfaces, project_index
from . import local_offers
from .early_author import SETTLE_SECONDS, checkpoint_path, primary_sources


CHECKPOINTS = {"primary_draft": "primary_author_source_checkpoint", "working_draft": "author_source_checkpoint"}


def live_owner(db):
    """Only the latest real writing turn may supply new snapshots.

    A closed optional slot that never launched the author has no session and
    does not supersede the primary submission.
    """
    return db.execute("""SELECT j.id, j.attempt, j.state, a.inputs_sha256 FROM jobs j
                         JOIN attempts a ON a.job=j.id AND a.id=j.attempt
                         WHERE j.active=1 AND a.generation=j.generation AND j.state=a.state
                         AND j.state IN ('running','done') AND (j.id='primary_draft'
                         OR (j.id='working_draft' AND (j.state='running'
                         OR json_extract(j.result_meta,'$.session_id') IS NOT NULL)))
                         ORDER BY j.id DESC LIMIT 1""").fetchone()


def snapshot_identity(run, source, intake, event):
    """Bind the author's exact session, source closure, edition and controller dispatch."""
    from .author_scope import same_author
    from .section_statements import reference
    aid = source["attempt"]
    job = source.get("job")
    require(job in CHECKPOINTS and source["intake_sha256"] == intake,
            "Expected a same-intake author checkpoint.")
    store = Store(run)
    with store.transaction(write=False) as db:
        owner = live_owner(db)
        local = "assignment" in source
        row = db.execute("SELECT payload FROM events WHERE kind=? AND seq=?",
                         (local_offers.EVENT if local else CHECKPOINTS[job], event)).fetchone()
        if local:
            require(owner and job=="primary_draft" and owner["state"]=="running" and
                    not db.execute("SELECT 1 FROM events WHERE kind='local_evidence_joined' "
                                   "AND json_extract(payload,'$.attempt')=?", (aid,)).fetchone(),
                    "Finished local proposals require the ordinary signed author handoff.")
    require(owner and (owner["id"], owner["attempt"]) == (job, aid) and row and json.loads(row[0]) == source,
            "Unbound or superseded author checkpoint event.")
    root = inside(run, source["root"])
    files = source["manifest"]["files"]
    if local:
        branch = "local-evidence"
        if early := source.get("early_base"):
            require(len(early)==64 and all(ch in "0123456789abcdef" for ch in early), "Invalid snapshot name.")
            branch = "early-local-evidence/" + early
        require(root.parent.parent == inside(run,f"work/{aid}/{branch}/offers")
                and root.name=="project" and root.parent.name.isdecimal(), "Unbound local snapshot.")
    else:
        require(root == checkpoint_path(run, aid, source["module"], files), "Unbound author snapshot.")
    verify_tree(root, source["manifest"])
    work = inside(run, f"work/{aid}")
    require(primary_sources(inside(work, "project"), source["module"].replace(".", "/") + ".lean") == (source["base"] if local else files),
            "The live source or its imports changed after this checkpoint.")
    log = inside(work, "execution/stdout.jsonl")
    session = next((e.get("thread_id") for e in native_events(log) if e.get("type") == "thread.started"), None)
    require(isinstance(session, str) and session, "No observed author for this snapshot.")
    if job == "working_draft":
        lead = store.completed(only={"primary_draft"}).get("primary_draft")
        turn = read_json_at(work, "author-continuation.json")
        dispatch = read_json_at(work, "controller-context.json")
        require(lead and same_author(lead, turn, session, intake)
                and dispatch["task"]["id"] == job and dispatch["task"]["options"].get("resume_unfinished")
                and dispatch["inputs"]["primary_draft"] == reference(lead)
                and dispatch["inputs"]["intake"]["manifest_sha256"] == intake
                and digest({key: dispatch[key] for key in ("inputs", "context")}) == owner["inputs_sha256"],
                "The continuation does not match its committed primary author.")
    return session


def candidate_from_checkpoint(task, context, proof):
    """Restore the exact published import closure into the frozen blank scaffold."""
    from .author_layout import initialize_paper_modules
    source, session = proof["source"], proof["author"]
    intake = context.inputs["intake"]
    require(snapshot_identity(context.run, source, intake["manifest"]["sha256"], proof["event"]) == session,
            "Changed primary author session.")
    require(task.options.get("early_statement_section") and proof["job"] == task.id,
            "A primary checkpoint must be bound to one eligible subsection.")
    root = inside(context.run, source["root"])
    base = payload_path(context.inputs, "intake", data(context.inputs, "intake")["baseline"])
    project = context.work / "project"
    freeze_tree(base, project)
    if context.config.get("lean_project"):
        from .lean import relocate_paths
        relocate_paths(project, Path(context.config["lean_project"]))
    layout = data(context.inputs, "node_plan")["module_layout"]
    initialize_paper_modules(project, layout)
    write_json(context.work / "early-statement-base.json", tree_manifest(project))
    for relative in source["manifest"]["files"]:
        require(relative.endswith(".lean") and Path(relative).name != "lakefile.lean",
                "A Lean checkpoint cannot replace the Lake configuration.")
        dest = inside(project, relative, exists=False)
        dest.parent.mkdir(parents=True, exist_ok=True)
        snapshot_copy(inside(root, relative), dest)
    section = layout[task.options.get("early_proof_section") or task.options["early_statement_section"]]
    require(section == source["module"].replace(".", "/") + ".lean"
            and primary_sources(project, section) == source["manifest"]["files"],
            "The candidate's local imports differ from the author's snapshot.")
    explicit = transfer = None
    producers = [session]
    store = Store(context.run)
    from .author_scope import author_holds, joined_author, releasable
    from ..core.review_reuse import sessions

    primary = None
    if source["job"] == "working_draft":
        primary = store.completed(only={"primary_draft"})["primary_draft"]
        require(releasable(task, context, primary), "The original author has outstanding questions on this closure.")
        producers.extend(sorted(sessions(primary["result"]) - {session}))
        if info := store.committed_attempt(source["attempt"]):
            current, held = joined_author(store)
            require(held is not None and current["attempt"] == source["attempt"]
                    and info["result"]["data"].get("working_statements") and proof.get("committed_mapping"),
                    "A continued draft needs a bound submission after it closes.")
        else:
            # A still-live turn has no signed mapping yet. Only read its own
            # current registry, never assume a previous objection is resolved.
            dispatch = read_json_at(context.run, "work/" + source["attempt"] + "/controller-context.json")
            from .section_statements import reference
            require(all(dispatch["inputs"][key] == reference(context.inputs[key]) for key in ("inventory", "inventory_checks")),
                    "The live continuation is writing against another source inventory.")
    # A child may have appended mathematical text. During the brief interval
    # between the join and the lead receipt there is no immutable contributor
    # record, so do not dispatch those snapshots as if the lead wrote them.
    if not proof.get("committed_mapping"):
        with Store(context.run).transaction(write=False) as db:
            published = db.execute("SELECT 1 FROM events WHERE kind='local_evidence_joined' "
                                   "AND json_extract(payload,'$.attempt')=? AND seq<=?",
                                   (source["attempt"], proof["event"])).fetchone()
        require(not published,"Waiting for joined authors and their scoped return.")
    if "assignment" in source:
        require(not proof.get("committed_mapping"), "Local preview is not a committed mapping.")
        explicit=local_offers.explicit_offer(task,context,source,session)
        producers=list(source["producers"])
    prior_partial = primary and author_holds(primary["result"])
    if proof.get("committed_mapping") or prior_partial:
        from .working_statements import seed_working_mappings
        saved = store.committed_attempt(source["attempt"]) if proof.get("committed_mapping") else primary
        require(saved and (not proof.get("committed_mapping") or proof["committed_mapping"] == saved["manifest"]["sha256"]) and
                saved["result"]["session_id"] == session, "Unbound committed working mappings.")
        require(releasable(task,context,saved),"An outstanding coauthor issue touches this scope.")
        producers.extend(sorted(sessions(saved["result"]) - set(producers)))
        explicit = {"project": "project", "modules": [], "mappings": [], "local_goals": [],
                    "local_checks": [], "local_contexts": [], "proof_steps": [], "repairs": []}
        transfer = seed_working_mappings(task, context, saved, explicit)
        if transfer and transfer["proof_evidence_reopened"]:
            require(task.role == "statements" and not task.options.get("early_proof")
                    and transfer["proof_evidence_reopened"] == transfer.get("statement_only_rechecks")
                    and not transfer["missing_local_goals"],
                    "A changed proof needs a fresh submission. Only identical statement targets can be checked early.")
        if not transfer or any(transfer[field] for field in ("remaining", "missing_local_goals",
                               "missing_local_contexts", "statement_layout_repairs")):
            require(not prior_partial and not author_holds(saved["result"]) and not task.options.get("early_proof")
                    and not (transfer or {}).get("proof_evidence_reopened"),
                    "A partially released assignment requires every exact local binding.")
            explicit = None
    value, receipt = project_index(context.work, data(context.inputs, "inventory"), task.options["target_nodes"],
                                   explicit=explicit)
    value["modules"] = [source["module"]]
    require(full_interfaces(task, context, value), "Waiting for exact declarations and local targets.")
    if task.options.get("early_proof"):
        from .proof_stream import complete_candidate
        complete_candidate(task, context, value)
    if transfer and explicit and transfer.get("statement_only_rechecks"):
        receipt.update(statement_only_rechecks=transfer["statement_only_rechecks"], proof_inherited=False)
    if "assignment" in source:
        receipt.update(local_assignment=source["assignment"], local_bindings=source["selected"],
                       source_event=proof["event"], proof_inherited=False,
                       original_inventory=source["source_attempt"], current_inventory=context.inputs["inventory"]["attempt"])
        context.emit("local_offer_adopted", dict(source=source["attempt"], event=proof["event"],
                                                module=source["module"], targets=task.options["target_nodes"],
                                                approval=False))
    write_json(context.work / "author-capture.json", receipt)
    return Result(value, origin={"kind": "inherited", "role": task.role, "session_id": session,
                  "producer_sessions": producers, "attempt": source["attempt"], "source_checkpoint": source["manifest"]["sha256"],
                  "automatic_capture": True, "event": proof["event"], "checkpoint_module": source["module"]})


def current_proof(store, record):
    """Do not send stale proof work to a reader or back to a live author."""
    try:
        origin = record["result"]["origin"]
        if not origin or not origin.get("automatic_capture") or origin.get("role") != "proofs":
            return False
        with store.transaction(write=False) as db:
            owner = live_owner(db)
            if not owner or owner["attempt"] != origin["attempt"]:
                return False
            event = db.execute("SELECT payload FROM events WHERE seq=? AND kind=?",
                               (origin["event"], CHECKPOINTS[owner["id"]])).fetchone()
        if not event:
            return False
        source = json.loads(event[0])
        project = inside(store.run, f"work/{origin['attempt']}/project")
        return (source.get("job") == owner["id"] and source["attempt"] == origin["attempt"]
                and source["module"] == origin["checkpoint_module"]
                and origin["source_checkpoint"] == source["manifest"]["sha256"]
                and primary_sources(project, source["module"].replace(".", "/") + ".lean") == source["manifest"]["files"])
    except (ContractError, OSError, KeyError, ValueError):
        return False


class PassiveSections:
    """Dispatch only complete local candidates, leaving incomplete work to the main author."""

    def __init__(self, store, config):
        self.store = store
        self.config = config
        self.memo = {}

    def select(self, ready, completed):
        authors = [t for t in ready if t.options.get("early_statement_section") and t.role in {"statements", "proofs"}]
        if not authors:
            return {}
        with self.store.transaction(write=False) as db:
            owner = live_owner(db)
            if not owner:
                return {}
            latest, offers = {}, {}
            if owner["id"]=="primary_draft" and owner["state"]=="running":
                for seq,at,body in db.execute("SELECT seq,at,payload FROM events WHERE kind=? "
                        "AND json_extract(payload,'$.attempt')=? ORDER BY seq DESC",
                        (local_offers.EVENT, owner["attempt"])):
                    entry = json.loads(body)
                    offers.setdefault(entry["module"], (seq,at,entry))
            for row in db.execute("SELECT seq,at,payload FROM events WHERE kind=? "
                                  "AND json_extract(payload, '$.attempt')=? ORDER BY seq DESC",
                                  (CHECKPOINTS[owner["id"]], owner["attempt"])):
                source = json.loads(row[2])
                latest.setdefault(source["module"], (row[0], row[1], source))
        choices = {}
        for t in authors:
            relative = t.options["planned_files"][t.options.get("early_proof_section") or t.options["early_statement_section"]]
            module = relative[:-5].replace("/", ".")
            local = offers.get(module)
            if (local and t.role == "statements" and set(t.options["target_nodes"]) <= set(local[2]["nodes"])
                    and self.memo.get((t.id,local[0],owner["state"],digest(t.options["pinned_inputs"]),()), True)):
                # A sealed worker submission has no edit-settling delay.
                event, at, source = local
            elif module in latest:
                event, at, source = latest[module]
                if owner["state"] == "running" and time.time() - at < SETTLE_SECONDS:
                    continue
            else:
                continue
            key = (t.id, event, owner["state"], digest(t.options["pinned_inputs"]),
                   tuple(completed[k]["attempt"] for k in t.dependencies) if t.options.get("early_proof") else ())
            try:
                live = inside(self.store.run, f"work/{owner['attempt']}/project")
                if primary_sources(live, relative) != source.get("base", source["manifest"]["files"]):
                    if "assignment" in source:
                        self.memo[key] = None
                    continue
                if key not in self.memo:
                    self.memo[key] = self._check(t, completed, source, event)
                if self.memo[key]:
                    choices[t.id] = self.memo[key]
            except (ContractError, OSError, KeyError, ValueError) as error:
                if key not in self.memo:
                    self.store.event("local_capture_deferred", {"job": t.id, "event": event, "reason": str(error)[:260]})
                    self.memo[key] = None
        return choices

    def _check(self, task, completed, source, event):
        from .section_statements import pinned_inputs
        inputs = pinned_inputs(task, self.store)
        inputs["node_plan"] = completed[task.options["input_aliases"]["node_plan"]]
        if task.options.get("early_proof"):
            inputs.update({key: completed[key] for key in task.dependencies})
            inputs.update({alias: completed[key] for alias, key in task.options["input_aliases"].items()})
        session = snapshot_identity(self.store.run, source, inputs["intake"]["manifest"]["sha256"], event)
        proof = {"source": source, "author": session, "event": event, "job": task.id}
        owner = completed.get(source["job"])
        if (owner and owner["attempt"] == source["attempt"] and owner["result"]["data"].get("working_statements")
                and owner["result"]["data"].get("native_response_complete")):
            proof["committed_mapping"] = owner["manifest"]["sha256"]
        with TemporaryDirectory() as directory:
            preview = Context(self.store.run, Path(directory), "preview", self.config, inputs, lambda: False, lambda *_: None)
            candidate_from_checkpoint(task, preview, proof)
        return proof
