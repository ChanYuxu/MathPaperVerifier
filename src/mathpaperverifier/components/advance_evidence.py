"""Let spare authors bind stable compiled sections before the lead returns.

Only controller-built source closures are eligible. A proposal can enter the
ordinary join only if both the registry and its entire assignment still match.
It cannot generate an approval or supply binaries to the verifier.
"""
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from contextvars import copy_context
from threading import Event, Thread

from ..core.contracts import Interrupted, digest, load_json, require, write_json
from ..core.files import freeze_tree, inside, tree_manifest, verify_tree, read_json_at
from ..runtime.process_slots import launch_priority, launch_scope
from . import evidence_work as local
from .lead_cache import UNAVAILABLE


def choices(plans, modules, count, *, taken=(), capacity=2):
    """Do not split a writer's file or borrow any unfinished proof section."""
    available = {name.replace(".", "/") + ".lean" for name in modules}
    ready = []
    occupied = {name for _, (prior, _) in taken for name in prior["editable"]}
    used = {i for i, _ in taken}
    for i, plan in enumerate(plans, 1):
        if i in used or occupied.intersection(plan["editable"]):
            continue
        needed = {n[k] for n in plan["nodes"] for k in ("statement_file", "proof_file") if n[k]}
        if not set(plan["editable"]) <= needed <= available:
            continue
        weight = sum(2 if key == "goals" else 1 for key in ("nodes", "goals", "steps")
                     for item in plan[key] if not item.get("lead_selection"))
        if weight >= 14:
            ready.append((-weight, i))
    limit = min(capacity-len(used), count, len(plans)-len(used)-1)
    return [i for _, i in sorted(ready)[:max(0, limit)]]


def identical_scope(early, current):
    """The project can have grown only outside the pinned import closure."""
    def record(plan):
        content = {k: v for k, v in plan.items() if k != "basis_sha256"}
        require(digest(content) == plan["basis_sha256"], "Changed local evidence assignment.")
        return {**content, "basis": {k: v for k, v in content["basis"].items() if k != "lean_sha256"}}
    return record(early) == record(current)


class Advance:
    def __init__(self, context, prefix, agent):
        self.context, self.prefix, self.agent = context, prefix, agent
        self.root = context.work / "early-local-evidence"
        self.stop = Event()
        self.capacity = max(1, getattr(context, "config", {}).get("local_evidence_workers", 3)-1)
        self.pool = ThreadPoolExecutor(max_workers=self.capacity, thread_name_prefix="mpv-section")
        self.jobs, self.abort = {}, {}
        self.pins, self.tried = {}, set()
        self.prepared = {}
        self.announced = set()
        self.interrupted_advice = {}
        self.attached = set()
        self.thread = Thread(target=copy_context().run, args=(self.monitor,), name="mpv-early-local", daemon=True)

    def monitor(self):
        while not self.stop.wait(2.) and not self.context.cancelled():
            scope = launch_scope.get()
            if not scope:
                return
            if not self.prefix.ready:
                continue
            try:
                if len(self.jobs) >= getattr(self, "capacity", 2):
                    return
                # A newer snapshot may cover a different independent file.
                # prepare() still checks the full import closure and basis.
                built = next((p for p in reversed(tuple(self.prefix.ready))
                              if p.manifest["sha256"] not in self.tried), None)
                if built is None:
                    continue
                key = built.manifest["sha256"]
                # 'all' in prefix.tried means a build was *started*. Only
                # prefix.ready can supply a usable snapshot. The lead may
                # still be checking proofs when the last module succeeds.
                if not (count := scope[0].spare_native()):
                    if key not in self.announced:
                        self.announced.add(key)
                        self.context.emit("early_local_waiting", {"prefix": key, "reason": "capacity"})
                    continue
                if self.prepare(built, count):
                    self.tried.add(key)
                if len(self.jobs) >= getattr(self, "capacity", 2):
                    return
            except (Interrupted, *UNAVAILABLE) as error:
                self.context.emit("early_local_deferred", {"reason": str(error)[:200]})
                return

    def prepare(self, built, count):
        from .author_capture import capture
        ctx = self.context
        saved = local.latest_basis(ctx)
        if saved is None:
            return False
        source, checked = saved
        inventory = source["result"]["data"]
        groups = local.partition(inventory, ctx.config["local_evidence_workers"])
        project = inside(ctx.work, "project")
        if len(groups) < 2 or not built.compatible(project, tree_manifest(project)):
            return True
        verify_tree(built.folder, built.manifest)
        root = self.root / built.manifest["sha256"]
        basis = local.dispatch_basis(ctx, source, checked, built.manifest)
        if root in self.prepared:
            previous, plans = self.prepared[root]
            if previous != basis:
                return True
            verify_tree(root / "base", built.manifest)
        else:
            frozen = freeze_tree(built.folder, root / "base")
            require(frozen == built.manifest, "Changed prepared section closure.")
            view = root / "selections"
            freeze_tree(root / "base", view / "project")
            captured = capture(view, inventory)
            require(captured["project_sha256"] == frozen["sha256"], "Changed initial selection.")
            plans = [local.plan_for(inventory, files, targets, basis, captured["index"]) for files, targets in groups]
            self.prepared[root] = basis, plans
        selected = choices(plans, built.modules, count, taken=self.jobs.items(), capacity=getattr(self, "capacity", 2))
        from .core_team import active_team
        if (team := active_team.get()) and team.work == ctx.work:
            selected = [i for i in selected if team.reserve_early(plans[i-1])]
        if not selected or self.stop.is_set() or ctx.cancelled():
            return True
        from .evidence_cache import scratch_prefix
        try:
            scratch_prefix(ctx, root, built)
        except UNAVAILABLE as error:
            ctx.emit("early_append_unavailable", {"reason":str(error)[:180]})
        ctx.emit("early_local_dispatched", {**basis, "teams": selected, "modules": list(built.modules)})
        for i in selected:
            if self.stop.is_set():
                break
            plan = plans[i-1]
            self.pins[i] = built, root
            self.abort[i] = Event()
            self.jobs[i] = plan, self.pool.submit(copy_context().run, self.propose, plan, i, source)
        # A single spare slot may have opened while two disjoint scopes
        # were ready. Retry only that unclaimed part on the same snapshot.
        return (len(self.jobs) >= min(getattr(self, "capacity", 2), len(plans)-1)
                or not choices(plans, built.modules, 1, taken=self.jobs.items(), capacity=getattr(self, "capacity", 2)))

    def propose(self, plan, i, source):
        built, root = self.pins[i]
        ctx = self.context
        def cancelled():
            return self.abort[i].is_set() or ctx.cancelled()
        with launch_priority(4):
            proposal = local._branch(ctx, plan, root, i, source, self.agent, cancelled, prefix=built)
        if (not cancelled() and ctx.config.get("author_mode") == "continuous"
                and ctx.config.get("execution_profile") == "prompt-paced"):
            from ..runtime.usage import native_events
            from .core_team import active_team
            from .local_offers import offer
            try:
                log = inside(ctx.work, "execution/stdout.jsonl")
                lead = next((e.get("thread_id") for e in native_events(log) if e.get("type") == "thread.started"), None)
                crew = active_team.get()
                contributors = []
                if crew and crew.work == ctx.work:
                    with crew.lock:
                        contributors = [j.result.session_id for j in crew.jobs.values() if j.state == "integrated"]
                if lead and not cancelled():
                    offer(ctx,root,i,plan,proposal,built.manifest,lead,contributors,early=True)
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
                ctx.emit("local_offer_deferred", {"team":i,"reason":str(error)[:200]})
        return proposal

    def stop_launching(self):
        self.stop.set()
        if self.thread.ident is not None:
            self.thread.join()

    def attach(self, plans, frozen):
        self.stop_launching()
        keys = {}
        if not self.jobs:
            return keys
        project = inside(self.context.work, "project")
        # A changed ranking (for example more bindings in another section)
        # is not a change to an author's assignment. Reject ambiguous or
        # intersecting assignments rather than using dispatch order as proof.
        destinations = {}
        for index, current in enumerate(plans, 1):
            for name in current["editable"]:
                destinations.setdefault(name, set()).add(index)
        for i, (plan, _) in self.jobs.items():
            built, root = self.pins[i]
            try:
                verify_tree(root / "base", built.manifest)
                candidates = set().union(*(destinations.get(k,set()) for k in plan["editable"]))
                if plan.get("block"):
                    candidates = {k for k in candidates if plans[k-1].get("block")==plan["block"]}
                if len(candidates) != 1:
                    continue
                target = next(iter(candidates))
                if (target not in keys and built.manifest["sha256"] == plan["basis"]["lean_sha256"]
                        and built.compatible(project, frozen["files"]) and identical_scope(plan, plans[target-1])):
                    plans[target-1] = plan
                    keys[target] = i
            except UNAVAILABLE as error:
                self.context.emit("early_local_deferred", {"team": i, "reason": str(error)[:200]})
        self.attached = set(keys.values())
        for i in self.jobs.keys() - self.attached:
            self.abort[i].set()
        self.context.emit("early_local_comparison", {"same_assignment": sorted(self.attached),
                          "dispatch_to_original": {str(k): v for k,v in sorted(keys.items())},
                          "superseded": sorted(self.jobs.keys() - self.attached),
                          "full_project": frozen["sha256"],
                          "prefixes": {str(i): b.manifest["sha256"] for i,(b, _) in self.pins.items()}})
        return keys

    def receive(self, i):
        plan, future = self.jobs[i]
        result, edits, err = future.result()
        if err is None:
            _, root = self.pins[i]
            work = root / f"team-{i:02d}"
            require(read_json_at(work, "evidence-plan.json") == plan
                    and local.additions(work, root / "base", plan) == edits,
                    "The early branch changed after submission.")
        return result, edits, err

    def handoff(self, current):
        """A superseded proposal cannot supply a binding, source edit or approval."""
        from .earlier_section import advice, interrupted_text
        for i,(plan,future) in self.jobs.items():
            if (i in self.attached or future.cancelled() or self.context.cancelled()
                    or plan["editable"] != current["editable"] or plan.get("block")!=current.get("block")):
                continue
            # Only the new owner of the very same file may give a retiring
            # process a bounded chance to flush its final receipt. No
            # running work is read, and all other sections can start now.
            if not future.done() and self.abort[i].is_set():
                wait([future], timeout=7.)
            if not future.done() or future.cancelled() or self.context.cancelled():
                continue
            try:
                result, edits, error = self.receive(i)
                if error is None and (note := advice(plan,current,result,edits)):
                    self.context.emit("early_section_advice", {"team":i, "choices":len(note["options"]),
                                      "assignment":current["basis_sha256"], "approval":False})
                    return note
            except (Interrupted, IndexError, *UNAVAILABLE) as error:
                self.context.emit("early_advice_unavailable", {"team":i,"reason":str(error)[:180]})
            if not self.abort[i].is_set() or self.context.cancelled():
                continue
            try:
                built, root = self.pins[i]
                verify_tree(root / "base", built.manifest)
                note = interrupted_text(root / f"team-{i:02d}", root / "base", plan, current)
                if note and not self.context.cancelled():
                    self.interrupted_advice[i] = (note["session_digest"],digest(note))
                    self.context.emit("early_section_text", {"team":i,"choices":0,"approval":False,
                                      "assignment":current["basis_sha256"], "sha256":digest(note),
                                      "append_sha256":note["append_sha256"]})
                    return note
            except (IndexError, *UNAVAILABLE) as error:
                self.context.emit("early_text_unavailable", {"team":i,"reason":str(error)[:180]})

    def close(self):
        self.stop_launching()
        for event in self.abort.values():
            event.set()
        self.pool.shutdown(wait=True)

    def account(self, summary, lead_session, lead_usage):
        """Retain even superseded producer identities and measured usage."""
        from ..runtime.usage import author_subtotals
        if not self.jobs:
            return summary
        sessions = list(summary["sessions"]) if summary else []
        usages = [summary["usage"] if summary else lead_usage]
        rows = []
        for i, (plan, future) in self.jobs.items():
            try:
                r, _, _ = future.result()
                sid, usage = r.session_id, r.usage
            except (Interrupted, *UNAVAILABLE) as error:
                self.context.emit("early_local_unavailable", {"team": i, "reason": str(error)[:180]})
                file = self.pins[i][1] / f"team-{i:02d}" / "usage-observation.json"
                obs = load_json(file) if file.is_file() else {}
                sid, usage = obs.get("session_id"), obs.get("usage", {})
            included = bool(summary and i in self.attached)
            if i in self.interrupted_advice:
                expected, _ = self.interrupted_advice[i]
                if not sid:
                    record = read_json_at(self.pins[i][1], f"team-{i:02d}/usage-observation.json")
                    sid, usage = record.get("session_id"), record.get("usage", {})
                require(not included and sid and digest(sid) == expected,
                        "An interrupted section's native producer changed.")
            if included and sid:
                require(sid in summary["sessions"], "An attached early author was not recorded.")
            rows.append({"team": i, "assignment": plan["basis_sha256"], "session": sid, "usage": usage,
                         "prefix": self.pins[i][0].manifest["sha256"],
                         **({"text_only_sha256":self.interrupted_advice[i][1]} if i in self.interrupted_advice else {}),
                         "included_in_dispatch": included, "acceptance_inherited": False})
            if not included:
                usages.append(usage)
                if sid:
                    sessions.append(sid)
        require(lead_session not in sessions and len(sessions) == len(set(sessions)),
                "An early section author shared a session.")
        write_json(self.root / "receipt.json", {"proposals": rows})
        data = summary["summary"] if summary else {"available": False, "acceptance_inherited": False}
        return {"summary": {**data, "early_teams": len(rows)}, "sessions": sessions,
                **author_subtotals(usages, partial=bool(summary and summary.get("partial_native_usage")))}


@contextmanager
def preparing(context, prefix, agent):
    if not prefix:
        yield None
        return
    early = Advance(context, prefix, agent)
    early.thread.start()
    try:
        yield early
    finally:
        early.close()
