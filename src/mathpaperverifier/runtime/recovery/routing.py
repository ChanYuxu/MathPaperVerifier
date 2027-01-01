"""Schedule only unaccepted work. The dependency frontier never sees a held result."""
import errno
import time

from ...core.contracts import Context, Interrupted, canonical, digest


def transient(error):
    return isinstance(error, (TimeoutError, ConnectionResetError, ConnectionAbortedError)) or (
        isinstance(error, OSError) and error.errno in {errno.EAGAIN, errno.EBUSY, errno.ETIMEDOUT})


def retry_machine(store, task, aid, error):
    """Atomic, one retry per job generation, including across controller restarts."""
    if task.role or not transient(error) or task.id in ("acceptance", "delivery"):
        return False
    with store.transaction() as db:
        current = db.execute("""SELECT j.generation, a.inputs_sha256 FROM jobs j JOIN attempts a ON a.id=j.attempt
            WHERE j.id=? AND j.attempt=? AND j.state='failed' AND j.active=1 AND a.generation=j.generation
            AND (SELECT value FROM settings WHERE key='control')='running'""", (task.id,aid)).fetchone()
        if not current:
            return False
        key = digest([task.id, current["generation"]])
        if db.execute("SELECT 1 FROM events WHERE kind='recovery' AND json_extract(payload,'$.retry_key')=?",
                      (key,)).fetchone():
            return False
        db.execute("UPDATE jobs SET state='pending',attempt=NULL,started=NULL,ended=NULL,error=NULL WHERE id=?",
                   (task.id,))
        record = {"job":task.id, "attempt":aid, "action":"machine_retry", "retry_key":key,
                  "fault":type(error).__name__, "inputs_sha256":current["inputs_sha256"]}
        db.execute("INSERT INTO events(at,kind,payload) VALUES(?,?,?)",
                   (time.time(),"recovery",canonical(record).decode()))
    return True


def park_review(store, task, aid, result, decision):
    """Drain independent branches only. No local projection of an uncertified graph."""
    from .rules import AUTHORS, READERS
    if task.role in READERS | AUTHORS and (key := result.data.get("recovery_hold")):
        for event in reversed(store.events(kind="recovery")):
            row = event["payload"]
            if (row.get("action")=="review_held" and row.get("attempt")==aid and row.get("fault")==key):
                store.event("recovery", {"job":task.id,"attempt":aid,"action":"branch_parked",
                                         "count":row["count"],"fault":key})
                return True
    if task.id != "graph_review" or not decision.get("adjudication_required") or decision.get("action") != "hold":
        return False
    gaps = result.data.get("unbound_graph_judgments")
    if not gaps or not result.data.get("controller_error"):
        return False
    store.event("recovery", {"job":task.id, "attempt":aid, "action":"branch_parked",
                             "count":len(gaps), "fault":digest(gaps)})
    return True


def diagnose_component(engine, task, aid, error, emit):
    """Preserve the original exception. Never run a diagnostic on a binding/permission failure."""
    if (engine.config.get("recovery_mode") != "auto" or engine.config.get("agent_component")!="codex.exec"
            or type(error) not in (KeyError,IndexError,AttributeError,TypeError,RuntimeError)
            or not engine.store.attempt_current(task.id, aid, respect_control=True)):
        return
    from .supervisor import propose_patch
    try:
        engine.verify_bindings()
        worker = engine.registry.get("codex.exec", "agent")
        if worker.info.synthetic or not (executable := worker.executable()):
            return
        work = engine.run/"work"/aid
        ctx = Context(engine.run, work, aid, engine.config, {},
                      lambda: not engine.store.attempt_current(task.id,aid,respect_control=True), emit)
        propose_patch(ctx, executable, error)
    except Interrupted:
        raise
    except Exception as secondary:
        emit("recovery", {"action":"proposal_unavailable", "fault":type(secondary).__name__})
