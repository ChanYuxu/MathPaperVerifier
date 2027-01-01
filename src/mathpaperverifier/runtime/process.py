"""Observed process receipts and bounded cancellation; no shell interpolation."""
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from pathlib import Path
from threading import Event, Thread
import os
import signal
import subprocess
import time
import uuid

from ..core.contracts import Interrupted, ProcessFailure, require, write_json
from .process_slots import launch_scope


_proof_target = ContextVar("proof_target", default=None)
_evidence_limit = ContextVar("evidence_limit", default=None)


@contextmanager
def draft_deadline(agent_limit, *, proof_target=None):
    """A short discretionary evidence task may still use its configured time."""
    target = _proof_target.set(proof_target)
    token = _evidence_limit.set(agent_limit)
    try:
        yield
    finally:
        _evidence_limit.reset(token)
        _proof_target.reset(target)


@contextmanager
def background_monitor(name, observe, stop, *, inherit=True, finish=None):
    """Join before final polling, including when the foreground operation fails."""
    target = copy_context().run if inherit else observe
    worker = Thread(target=target, args=(observe,) if inherit else (), name=name, daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join()
        if finish is not None:
            finish()


def run_independent(operations, cancelled, *, max_workers=None):
    """Join independent operations; cancel and collect their peers on failure."""
    stop = Event()
    def should_stop():
        return stop.is_set() or cancelled()
    with ThreadPoolExecutor(max_workers=min(max_workers or len(operations), len(operations))) as pool:
        futures = [pool.submit(copy_context().run, operation, should_stop) for operation in operations]
        done, _ = wait(futures, return_when=FIRST_EXCEPTION)
        error = next((future.exception() for future in futures
                      if future in done and future.exception() is not None), None)
        if error is not None:
            stop.set()
            raise error
        return [future.result() for future in futures]


def execute(argv, cwd: Path, directory: Path, *, timeout: float, cancelled=lambda: False, stdin=None, env=None, receipt_argv=None,
            native=False):
    scope = launch_scope.get()
    if not scope:
        return _execute(argv, cwd, directory, timeout, cancelled, stdin, env, receipt_argv)
    slots, priority, work, emit = scope
    identifier = uuid.uuid4().hex
    relative = directory.relative_to(work).as_posix() if directory.is_relative_to(work) else directory.name
    with slots.acquire(priority, cancelled, native=native, work=work) as waiting:
        if cancelled():
            raise Interrupted("Dispatch stopped before process launch.")
        started = time.time()
        monotonic = time.monotonic()
        record = {"id": identifier, "name": relative, "started": started, "queue_seconds": waiting, "native": native}
        if native:
            record["track_action"] = True
            record["track_connection"] = True
        emit("managed_process_started", record)
        outcome = "failed"
        observer = None
        credit = progress = None
        if native:
            from .capacity import DraftBackoff, FirstAction, RetryObserver
            hard = _evidence_limit.get()
            if hard is not None and hard > timeout:
                credit = DraftBackoff(started, hard, timeout)
                if target := _proof_target.get():
                    from .proof_progress import ProofProgress
                    progress = ProofProgress(target)
            def notify(row):
                if row["reason"] == "request_timeout":
                    # Transport timeouts are not 429s. They must not pause unrelated
                    # jobs or silently extend any proof budget.
                    emit("native_request_timeout", {"id":identifier,"name":relative, **row})
                    return
                if credit is not None:
                    credit.observe(row)
                slots.backoff(row["seconds"], reason=row["reason"])
                emit("native_backoff", {"id": identifier, "name": relative, **row})
            observer = RetryObserver(directory / "stderr.txt", notify)
            def action(kind):
                slots.activity()
                emit("native_first_action", {"id": identifier, "name": relative, "activity": kind,
                                             "elapsed_seconds": time.monotonic() - monotonic})
            def fallback():
                emit("native_transport_fallback", {"id":identifier, "name":relative,
                       "elapsed_seconds":time.monotonic() - monotonic})
            activity = FirstAction(directory / "stdout.jsonl", action, fallback)
        def stop():
            if observer:
                observer.poll()
                activity.poll()
            return cancelled()
        try:
            result = _execute(argv, cwd, directory, timeout, stop, stdin, env, receipt_argv, credit=credit, progress=progress)
        except Interrupted:
            outcome = "interrupted"
            raise
        else:
            outcome = "passed"
            return result
        finally:
            if observer:
                observer.poll(final=True)
                activity.poll(final=True)
            emit("managed_process_finished", {**record, "ended": time.time(), "outcome": outcome,
                                               "monotonic_seconds": time.monotonic() - monotonic})


def _stop_group(process, receipt, grace=5.):
    """Only for a subprocess we launched in its own session. Reap it even on a polling error."""
    def send(sig):
        try:
            os.killpg(process.pid, sig)
            receipt.setdefault("stop_signals", []).append(sig.name)
        except ProcessLookupError:
            pass  # It exited between poll and signal.

    send(signal.SIGTERM)
    try:
        process.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass
    # A launcher may exit on TERM while leaving a compiler or a native client behind.
    send(signal.SIGKILL)
    try:
        process.wait(timeout=grace)
    except subprocess.TimeoutExpired as exc:
        receipt["cleanup_error"] = "Process did not exit after SIGKILL"
        raise ProcessFailure(receipt["cleanup_error"]) from exc


def _execute(argv, cwd, directory, timeout, cancelled, stdin, env, receipt_argv, *, credit=None, progress=None):
    require(timeout > 0, "Process timeout must be positive.")
    directory.mkdir(parents=True, exist_ok=True)
    started = time.time()
    monotonic_started = time.monotonic()
    receipt = {"argv": list(map(str, receipt_argv if receipt_argv is not None else argv)), "cwd": str(cwd), "started": started, "pid": None,
               "owner_pid": os.getpid(),
               "ended": None, "exit_code": None, "timeout": False, "interrupted": False}
    input_file = directory / "stdin.txt"
    input_file.write_text(stdin or "", encoding="utf-8")
    write_json(directory / "receipt.json", receipt)
    with input_file.open("rb") as source, (directory / "stdout.jsonl").open("wb") as out, (directory / "stderr.txt").open("wb") as err:
        process = subprocess.Popen(list(map(str, argv)), cwd=cwd, env=env, stdin=source, stdout=out, stderr=err,
                                   start_new_session=True)
        receipt["pid"] = process.pid
        try:
            write_json(directory / "receipt.json", receipt)
            while process.poll() is None:
                interrupted = cancelled()
                elapsed = time.monotonic() - monotonic_started
                allowance = credit.credit(elapsed) if credit is not None and elapsed > timeout else 0.
                if progress is not None and not interrupted:
                    progress.poll(directory/"stdout.jsonl", elapsed)
                    if elapsed > timeout+allowance:
                        extra = progress.decide(elapsed,credit.limit-allowance)
                        allowance = min(credit.limit, allowance+extra)
                        if extra and "proof_extension" not in receipt:
                            receipt["proof_extension"] = {"seconds":extra, "target":progress.target,
                                                          "observations":progress.samples[-3:]}
                            write_json(directory/"receipt.json", receipt)
                if interrupted or elapsed > timeout + allowance:
                    receipt["interrupted"] = interrupted
                    receipt["timeout"] = not receipt["interrupted"]
                    break
                time.sleep(.1)
            if credit is not None:
                wall = time.monotonic() - monotonic_started
                receipt["draft_budget"] = {"soft_seconds": timeout, "max_extra_seconds": credit.limit,
                                          "backoff_credit_used": min(credit.credit(wall),max(0.,wall-timeout))}
        finally:
            try:
                if receipt["timeout"] or receipt["interrupted"] or process.poll() is None:
                    _stop_group(process, receipt)
            finally:
                receipt["ended"] = time.time()
                receipt["elapsed_seconds"] = time.monotonic() - monotonic_started
                receipt["elapsed_wall_seconds"] = receipt["ended"] - started
                receipt["clock"] = "time.monotonic"
                receipt["exit_code"] = process.returncode
                write_json(directory / "receipt.json", receipt)
    if receipt["interrupted"]:
        raise Interrupted("Runtime pause requested; process was stopped.")
    if receipt["timeout"] or receipt["exit_code"] != 0:
        raise ProcessFailure(f"Process {'timed out' if receipt['timeout'] else 'exited ' + str(receipt['exit_code'])}; see {directory / 'stderr.txt'}")
    return receipt
