"""Repair a rejected transport in its own live assignment, never a replacement review."""
import re
import time

from ...core.contracts import Interrupted, Result, digest, require, write_json
from ...core.continuity import observed_increment
from ...core.files import file_sha256, read_json_at
from ...core.review_reuse import sessions
from ...core.schemas import validate
from ...core.store import Store
from ..process import execute
from ..usage import codex_observation
from . import rules, supervisor


def _owner_turn(context, launch, directory, sid, previous, prompt, limit):
    argv, public, env = launch
    def resume(args):
        cmd = list(args) if args[-3:] == ["resume", sid, "-"] else [*args[:-1], "resume", sid, "-"]
        cmd[cmd.index("--output-last-message")+1] = str(directory/"response.json")
        return cmd
    start = time.monotonic()
    context.emit("recovery", {"action":"owner_started", "turn":directory.name})
    try:
        execute(resume(argv), context.work, directory/"execution", timeout=limit, cancelled=context.cancelled,
                stdin=prompt, env=env, receipt_argv=resume(public), native=True)
    finally:
        obs = codex_observation(directory/"execution/stdout.jsonl")
        same = obs["sessions"] == [sid]
        delta, scope = observed_increment(obs["usage"], previous["usage"]) if same else ({}, "unavailable")
        context.emit("recovery", {"action":"owner_finished", "seconds":time.monotonic()-start,
            "turn":directory.name, "usage":delta, "scope":scope, "complete":same and obs["completed"]})
        if same and obs["completed"]:
            # Native resume reports cumulative thread counters. Replace rather than add.
            obs.update(session_id=sid, synthetic=False)
            if scope != "observed-session-total-difference":
                obs["usage"] = {}
                context.emit("partial_review_usage", {"partial_native_usage":True})
            write_json(context.work/"usage-observation.json", obs)
    require(same and obs["completed"], "A repair must return from the original independent or author session.")
    return obs


def recover(task, context, launch, observation, assignment, schema, deadline):
    """Continue while the issue set shrinks. Permit only one supervisor-directed turn."""
    work = context.work
    mode = context.config.get("recovery_mode", "off")
    if mode == "off" or observation.get("synthetic") or not observation.get("completed"):
        return observation
    rules.unwrap(context, "response.json")
    response = read_json_at(work, "response.json")
    validate(response, schema)
    path = response.get("payload_path")
    if response["outcome"] != "complete" or response.get("rework_category") or not path:
        return observation
    if path == "candidate.json" and (work/path).is_file():
        rules.unwrap(context, path)
    if not assignment or path != "candidate.json":
        return observation
    sid = observation.get("session_id")
    require(sid and observation["sessions"] == [sid] and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*",sid),
            "Missing original review session.")
    require(assignment == rules.assignment_files(work), "The original review assignment changed.")
    request = read_json_at(work, "request.json")
    problems = rules.issues(work, request, path)
    if not problems:
        return observation
    if task.role in rules.READERS:
        require(not any(sid in sessions(v["result"]) for v in context.inputs.values()),
                "An independent reader cannot resume an upstream producer.")
    else:
        plan = context.config.get("author_continuation")
        require(task.role in rules.AUTHORS and (not plan or sid==plan["session_id"]),
                "Incorrect author continuation identity.")
    # A reopened task must not buy the same correction again against the same evidence.
    basis = digest([task.id, task.role, assignment.get("review-index.json"), assignment.get("translation-index.json"),
                    {k:v["manifest"]["sha256"] for k,v in context.inputs.items()}])
    ledger = Store(context.run)
    prior = {r["payload"].get("fault") for r in ledger.events(kind="recovery")
             if r["payload"].get("basis")==basis} if ledger.path.exists() else set()
    root = work/"recovery"
    root.mkdir(exist_ok=False)
    previous, escalated = set(), False
    before = {}
    if "invalid_json" not in problems:
        before = read_json_at(work, path)
    for turn in (1, 2, 3):
        if context.cancelled():
            raise Interrupted("Recovery paused.")
        fault = rules.fingerprint(problems)
        remaining = int(deadline-time.monotonic())
        if remaining < 1 or escalated or fault in prior:
            break
        sites = rules.addresses(problems)
        progressing = bool(previous and sites < previous)
        strategy = "Resolve only the listed preflight failures in your own submission."
        if turn > 1 and (not progressing or turn == 3):
            if mode != "auto":
                break
            escalated = True
            options = dict(supervisor.STRATEGIES)
            if task.role == "backtranslation":
                options.pop("recheck_sources")
            locations = [{k:v for k,v in row.items() if k in ("lines","aspect","field")}
                         for group in problems.values() for row in group if isinstance(row,dict)]
            packet = {"fault":"review_transport", "role":task.role, "sample":locations[:8],
                      "outstanding":{k:len(v) for k,v in problems.items()},
                      "unchanged":sites==previous, "choices":options}
            plan = supervisor.decide(context, root/"supervisor", launch[0][0], packet, options, remaining)
            strategy = options.get(plan["action"])
            if not strategy:
                break
        require(root.resolve()==work.resolve()/"recovery", "Changed recovery workspace.")
        folder = root / str(turn)
        folder.mkdir()
        write_json(folder/"issues.json", problems)
        saved = {}
        for name in ("response.json", path, "adjudication.json", "graph-adjudication-decisions.json"):
            if (work/name).exists():
                old = rules.local_file(work,name)
                (folder/name.replace(".json",".before.json")).write_bytes(old.read_bytes())
                saved[name] = file_sha256(old)
        write_json(folder/"binding.json", {"assignment":digest(assignment), "prior":saved, "fault":fault})
        context.emit("recovery", {"action":"review_return", "fault":fault, "basis":basis, "turn":turn,
                                   "count":len(sites), "repeat":sites==previous})
        previous = sites
        prompt = (strategy + f" Read recovery/{turn}/issues.json as data. Respect the original reading boundary. "
                  "Keep existing objections and unaffected decisions. Never broaden evidence to force a match. "
                  "Do not modify the assignment, recovery files, logs or frozen inputs. Run the assigned preflight "
                  "and return the same response format and candidate.json. If unresolved, return blocked.")
        remaining = int(deadline-time.monotonic())
        if remaining < 1:
            break
        observation = _owner_turn(context, launch, folder, sid, observation, prompt, min(remaining, 300))
        require(root.resolve()==work.resolve()/"recovery" and folder.resolve()==root.resolve()/str(turn),
                "Changed recovery workspace.")
        require(assignment == rules.assignment_files(work), "The original review assignment changed.")
        require(all(file_sha256(rules.local_file(folder, name.replace(".json",".before.json"))) == sha
                    for name, sha in saved.items()), "Saved review submissions changed during local repair.")
        response = read_json_at(folder, "response.json")
        validate(response, schema)
        require(response.get("payload_path") in (None, path), "A repair cannot switch review candidates.")
        write_json(work/"response.json", response)
        if response["outcome"] == "needs_revision":
            return observation  # preserve the existing mathematical revision route
        if response["outcome"] != "complete" or response.get("rework_category"):
            break
        require(response.get("payload_path")==path, "A completed repair must keep the review candidate.")
        problems = rules.issues(work, request, path)
        if "invalid_json" not in problems:
            rules.preserve_objections(before, read_json_at(work,path))
        if not problems:
            context.emit("recovery", {"action":"preflight_restored", "turn":turn, "publication":False})
            return observation
    key = rules.fingerprint(problems)
    count = len(rules.addresses(problems))
    context.emit("recovery", {"action":"review_held", "fault":key, "count":count})
    write_json(root/"outstanding.json",problems)
    reason = ("Submission still has " + str(count) + " unresolved preflight locations. "
              "See recovery/outstanding.json. " + (response["reason"] if response["outcome"]=="blocked" else ""))
    # Never turn an exhausted preflight into another blind self-retry. The raw
    # answers and original transport remain in the attempt, with no clearance.
    return Result({"controller_error":reason, "recovery_hold":key, **problems},
                  outcome="blocked", message=reason, session_id=sid, usage=observation["usage"])
