"""The lead selects mathematical contracts. The controller owns every write lease."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack, nullcontext
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from threading import Event, Lock, Thread
import time

from ..core.contracts import ContractError, Interrupted, digest, require, write_json
from ..core.files import freeze_files, inside, tree_manifest, file_sha256, read_json_at
from ..pipeline.controller import isolated_draft
from ..runtime.process_slots import launch_scope
from ..runtime.usage import author_subtotals
from . import core_branch, core_contract as contract, evidence_work
from .core_support import SupportCache

active_team = ContextVar("core_team",default=None)
ERRORS = (ValueError, Interrupted, OSError, KeyError, IndexError, TypeError, AttributeError)

LEAD = """
You are the mathematical lead. Own the global proof strategy, all shared definitions, API lemmas,
source-facing statements, and final integration. Use the parallel core authors for substantial
independent theorem proofs as soon as their exact Lean types and required imports are stable.
Build common contracts and test one representative use.
Prioritize shared prerequisites before using any suggested parallel group. In each delegated proof section
prepare compilable imports, prerequisites
and a closed namespace. Do not put the assigned theorem there yourself.
In this directory use Python: from mpv_core import prepare, submit, status, adopt, reclaim
Prioritize independent literal proofs. As soon as shared APIs are
stable call prepare with draft=True for each, using the actual TeX proof opening line:
prepare('left','PaperOrder/Section02.lean',{('paper.tex',123):'theorem Paper.left (n : Nat) : n = n'},'source argument',draft=True)
If the section imports form a chain, choose independent inner arguments instead of idle workers.
For disjoint inferences inside one proof use ('paper.tex',first_line,last_line) with inclusive
full lines strictly inside the same literal proof. One such range per order. Same-file peers compile in
separate copies of a single base. Review and adopt EACH before waiting for a combined append.
Explicitly reclaim failed peers. Never split mutually dependent arguments or approximate a range.
"""
REGISTRY = """
Read author-plan.json and author-board.json as the registry arrives.
Each receives only an isolated draft. Do not use a prepared proof until the exact checked source
has been rebound, you have read the proof and explicitly adopted it. Keep the lead busy with
unreserved work. For ambiguous spans, labels or multiple theorems, queue without draft=True:
prepare('group-a','PaperOrder/Section03.lean',{'exact-tex-label':'theorem Paper.actualName (x : Nat) : x = x'},'specific source route')
For an unlabelled proof use ('file.tex',123) with its exact proof start line instead of the label.
Do not edit a prepared file or its imports. Await checked source resolution, or explicitly reclaim.
Once the board is ready use submit for new orders:
submit('group-a', {'actual-node-id':'theorem Paper.actualName (x : Nat) : x = x'}, 'specific source steps and allowed premises')
"""
CANDIDATE = """
This is an isolated formalization phase. No checked registry will arrive in this phase. Use only
prepare(...,draft=True) with literal TeX lines. For ambiguous spans work locally. Read the proposal
against the frozen TeX before adoption. A draft marker is NOT a paper node. Supply candidate-map.json
entries for corresponding full backbone claims. Inner helpers do not satisfy a whole claim.
"""
HANDOFF = """
Replace the illustration. Use one-line theorem headers without := or proof bodies. Names must be
fresh and fully qualified. Give one group per independent proof file, in proof order. Submit multiple
independent groups together, then continue working on unreserved files. Never touch leased targets or
change their imports while pending. Do not redo their proofs or start nested authors.
Read status() for changes and status(full=True) for guides. Inspect core-proofs/<group>/proposal.lean
against the paper. Call adopt('group-a')
only on agreement. Wait for integrated before using it. For declined orders no lease exists.
Use a new key only after fixing the allocation. Call reclaim(group,reason) on failure,
changed mathematics, or unavailable capacity. Wait for reclaimed before taking over. Reclaim unresolved
groups and finish them yourself before returning. Never poll indefinitely. Build and correct the
joined project using incremental_lean_check. Check all source steps and include every integrated file
in your submission. No proposal confers review or acceptance.
"""


@dataclass
class Job:
    key: str
    root: Path
    spec: dict
    source: dict
    state: str = "queued"
    reason: str = ""
    stop: Event = field(default_factory=Event)
    future: object = None
    started: bool = False
    result: object = None
    suffix: str = ""
    start: float = 0.
    seconds: float = 0.
    queued_at: float = field(default_factory=time.monotonic)
    queue_seconds: float = 0.
    queue_extended: bool = False
    advance: object = None

    def describe(self):
        return {"state":self.state, "file":self.spec["file"], "targets":self.spec["targets"],
                "names":self.spec["names"], "basis_sha256":self.spec["basis_sha256"],
                "inputs":list(self.spec["inputs"]), "reason":self.reason, "seconds":self.seconds,
                "queue_seconds":self.queue_seconds, "queue_extended":self.queue_extended,
                "candidate_only":bool(self.spec.get("candidate_only")),
                "guide":self.result.data.get("guide","") if self.result else "",
                "proposal_sha256":sha256(self.suffix.encode()).hexdigest() if self.suffix else None,
                "acceptance_inherited":False}


class Team:
    def __init__(self,ctx,agent,width):
        self.ctx, self.agent, self.width = ctx, agent, width
        self.work = ctx.work
        self.orders = ctx.work/"core-orders"
        self.project = ctx.work/"project"
        self.stop, self.lock = Event(),Lock()
        self.jobs, self.rejected, self.early = {},{},set()
        self.prepared = {}
        self.pool = ThreadPoolExecutor(max_workers=width,thread_name_prefix="mpv-core")
        self.thread = None
        self.last = None
        self.problem = None
        self.joined = None
        self.cache = SupportCache()

    @property
    def author_only(self):
        return isolated_draft(self.ctx.config)

    def instructions(self):
        return LEAD+(CANDIDATE if self.author_only else REGISTRY)+HANDOFF

    def install(self, *, monitor=True):
        self.orders.mkdir()
        (self.work/"core-proofs").mkdir()
        manifest = tree_manifest(self.project)
        self.controls = {key:manifest[key] for key in contract.CONTROLS}
        (self.work/"mpv_core.py").write_bytes(Path(__file__).with_name("core_queue.py").read_bytes())
        self.publish()
        if monitor:
            self.thread = Thread(target=copy_context().run,args=(self.monitor,),name="mpv-core-leases",daemon=True)
            self.thread.start()

    def publish(self):
        rows = {k:job.describe() for k,job in self.jobs.items()}
        waiting = {k:{"state":"awaiting_inventory","file":row["file"]} for k,row in self.prepared.items()}
        board = {"groups":{**waiting,**rows,**self.rejected},"parallel_limit":self.width,
                 "controller_error":self.problem, "advisory_only":True}
        if board!=self.last:
            write_json(self.work/"core-status.json",board)
            self.last = board

    def reserve_early(self, plan):
        """An early local proof writer cannot own a live core file."""
        files = {n[k] for n in plan["nodes"] for k in ("statement_file","proof_file") if n[k]}
        with self.lock:
            if any(j.spec["file"] in files and j.state not in {"integrated","reclaimed"}
                   for j in self.jobs.values()):
                return False
            self.early.update(files)
            return True

    def current(self):
        pair = evidence_work.latest_basis(self.ctx)
        require(pair,"No checked working inventory yet. Keep working on shared definitions.")
        return pair[0]

    def register(self,key,order,source):
        if source is None:
            from .core_advance import provisional
            spec = provisional(self.ctx,self.project,order,self.controls,candidate_only=self.author_only)
        else:
            require(order["inventory"]==source["manifest"]["sha256"], "Reload the revised board and resubmit.")
            intake = self.ctx.inputs["intake"]["manifest"]["sha256"]
            spec = contract.plan(self.project,source["result"]["data"],order,intake,controls=self.controls)
        require(contract.SLUG.fullmatch(key) and key not in self.jobs,"Invalid or repeated group.")
        require(key!="joint-check","Reserved integration directory.")
        root = inside(self.work,"core-proofs/"+key,exists=False)
        with self.lock:
            require(spec["file"] not in self.early,"An evidence writer already holds the section.")
            for job in self.jobs.values():
                if job.state in {"integrated","reclaimed"}:
                    require(not (set(spec["targets"]) & set(job.spec["targets"]) or
                                 contract.overlap(spec["spans"],job.spec["spans"])),
                            "Already assigned. The lead owns any further repair.")
                    continue
                collision = contract.conflict(spec,job.spec)
                require(not collision or contract.joint_file(spec,job.spec),
                        f"Conflicts with {job.key}: {collision}. Finish its handoff first.")
            frozen = freeze_files(self.project,root/"base",list(spec["inputs"]))
            require(frozen["files"]==spec["inputs"],"Project changed during allocation.")
            write_json(root/"contract.json",spec)
            self.jobs[key] = Job(key,root,spec,source,advance=order if source is None else None)
        self.ctx.emit("core_proof_reserved",{"group":key,"file":spec["file"],"targets":spec["targets"]})

    def integration_source(self,jobs):
        if any(j.advance for j in jobs):
            require(self.author_only and all(j.advance and j.spec.get("candidate_only") for j in jobs),
                    "An unbound draft cannot enter a registry handoff.")
            return None
        return self.current()

    def verify_current(self,job,source):
        spec = job.spec
        if job.advance and job.suffix and spec.get("candidate_only"):
            from .core_advance import verify_candidate
            verify_candidate(self.ctx,job,self.controls)
        if not job.advance:
            now = contract.source_scope(source["result"]["data"],spec["targets"])
            require(now["source_sha256"]==spec["source_sha256"],"Affected source or prerequisite changed.")
        require(contract.inputs(self.project,spec["file"])==spec["inputs"]
                and not (self.project/"lakefile.lean").exists(),"Changed module, controls or imported API.")
        require(not set(spec["names"]).intersection(contract.names_in(self.project)),
                "The lead project already defines a proposed name.")

    def integrate(self,job,decision):
        spec = job.spec
        if spec.get("exact_range"):
            members = [j for j in self.jobs.values() if j.spec["file"]==spec["file"]
                       and j.state not in {"integrated","reclaimed"}]
            if len(members)>1:
                from .core_bundle import integrate
                return integrate(self,members)
        require(job.state=="ready" and decision["basis_sha256"]==spec["basis_sha256"]
                and decision["proposal_sha256"]==job.describe()["proposal_sha256"]
                and inside(job.root,"proposal.lean").read_bytes()==job.suffix.encode(),
                "The reviewed proof proposal changed.")
        self.verify_current(job,self.integration_source([job]))
        require(not self.stop.is_set() and not self.ctx.cancelled(),"Integration cancelled.")
        path = inside(self.project,spec["file"])
        require(path == self.project.resolve()/spec["file"], "Unexpected output path.")
        # No replacement or global rewrite. A withdrawal never discards lead edits.
        with path.open("a+b") as stream:
            stream.seek(0)
            base = stream.read()
            require(sha256(base).hexdigest()==spec["inputs"][spec["file"]]["sha256"],
                    "Lead target changed before append.")
            contract.validate_suffix(base.decode(),base.decode()+job.suffix,spec)
            stream.write(job.suffix.encode())
            stream.flush()
            require(path.read_bytes()==base+job.suffix.encode(),"Concurrent edit at integration. Recheck the target.")
        job.state = "integrated"
        self.ctx.emit("core_proof_integrated",{"group":job.key,"targets":spec["targets"],
                      "proposal_sha256":decision["proposal_sha256"],"acceptance_inherited":False})

    def reclaim(self,job,reason):
        require(isinstance(reason,str) and reason.strip(),"Give a takeover reason.")
        job.stop.set()
        job.state = "reclaiming" if job.future and not job.future.done() else "reclaimed"
        job.reason = reason[:500]

    def dispatch(self,job):
        job.start = time.monotonic()
        job.queue_seconds = job.start - job.queued_at
        job.state = "running"
        def cancelled():
            return self.stop.is_set() or job.stop.is_set() or self.ctx.cancelled()
        job.future = self.pool.submit(copy_context().run,core_branch.run,self.ctx,job,self.agent,cancelled,self.cache)
        self.ctx.emit("core_proof_dispatched",{"group":job.key,"targets":job.spec["targets"],
                                                "queue_seconds":job.queue_seconds,
                                                "basis_sha256":job.spec["basis_sha256"]})

    def collect(self,job):
        job.seconds = time.monotonic()-job.start
        if job.state=="invalidating":
            job.state="returned"
            return
        if job.state=="reclaiming":
            job.state="reclaimed"
            return
        if job.state!="running":
            return
        job.suffix = job.future.result()
        if job.advance and not job.spec.get("candidate_only"):
            self.verify_current(job,None)
            job.state="awaiting_binding"
            return
        self.release(job,self.integration_source([job]))

    def release(self,job,source):
        self.verify_current(job,source)
        if source is None:
            write_json(job.root/"binding.json",dict(kind="candidate-only",approval=False,
                       basis_sha256=job.spec["basis_sha256"],intake_sha256=job.spec["intake_sha256"],
                       source_sha256=job.spec["source_sha256"],proposal_sha256=job.describe()["proposal_sha256"],
                       registry_review_required=True))
        (job.root/"proposal.lean").write_bytes(job.suffix.encode())
        job.state="ready"
        self.ctx.emit("core_proof_ready",{"group":job.key,"seconds":job.seconds,"targets":job.spec["targets"]})

    def rebind(self,job,source):
        from .core_advance import bind
        spec,suffix = bind(self.project,job.advance,source,self.controls,job.spec,job.suffix)
        with self.lock:
            for other in self.jobs.values():
                if other is job or other.state == "reclaimed":
                    continue
                if other.state == "integrated":
                    require(not set(spec["targets"]).intersection(other.spec["targets"]) and
                            not contract.overlap(spec["spans"],other.spec["spans"]), "Already owned.")
                else:
                    require(not contract.conflict(spec,other.spec) or contract.joint_file(spec,other.spec),
                            "Rebound draft conflicts with an active author.")
            write_json(job.root/"binding.json",{"draft":job.spec["basis_sha256"],"bound":spec,
                       "draft_suffix":digest(job.suffix),"suffix":digest(suffix),
                       "inventory":source["manifest"]["sha256"],"approval":False})
            job.spec,job.suffix,job.source,job.advance=spec,suffix,source,None
        self.release(job,source)
        self.ctx.emit("core_proof_rebound",{"group":job.key,"targets":spec["targets"],"approval":False})

    def tick(self,slots,*,backlog=False):
        saved = None
        for path in sorted(self.orders.glob("*.submit.json")):
            key = path.name.removesuffix(".submit.json")
            if key in self.jobs or key in self.rejected:
                continue
            try:
                require(path.stat().st_size<=262144 and not path.is_symlink(),"Invalid proof order.")
                order = read_json_at(self.orders, path.name)
                require(isinstance(order,dict),"Invalid proof order.")
                advance = order.pop("draft", False)
                require(type(advance) is bool and (not advance or "anchors" in order), "Invalid advance mode.")
                if self.author_only:
                    require(advance, "No registry in this phase. Use prepare with exact TeX lines and draft=True.")
                    self.register(key,order,None)
                    self.ctx.emit("core_proof_staged",{"group":key,"approval":False})
                    continue
                if "anchors" in order:
                    require(contract.SLUG.fullmatch(key) and order==self.prepared.setdefault(key,order),
                            "Advance proof order changed.")
                    require(isinstance(order.get("file"), str), "Missing prepared target.")
                    if (self.orders/(key+".reclaim.json")).is_file():
                        reason = read_json_at(self.orders, key+".reclaim.json")["reason"]
                        require(isinstance(reason,str) and reason.strip(),"Give a takeover reason.")
                        self.rejected[key] = {"state":"reclaimed","reason":reason[:500]}
                        self.prepared.pop(key)
                        continue
                    if not saved:
                        pair = evidence_work.latest_basis(self.ctx)
                        if not pair:
                            if advance:
                                self.register(key,order,None)
                                self.prepared.pop(key,None)
                                self.ctx.emit("core_proof_staged",{"group":key,"approval":False})
                            continue
                        saved = pair[0]
                    order = contract.resolve_prepared(order,saved)
                saved = saved or self.current()
                self.register(key,order,saved)
                self.prepared.pop(key,None)
            except ERRORS as e:
                self.prepared.pop(key,None)
                self.rejected[key] = {"state":"declined","reason":str(e)[:500]}
        for job in list(self.jobs.values()):
            reclaim = f"{job.key}.reclaim.json"
            adopt = f"{job.key}.adopt.json"
            try:
                if job.state not in {"integrated","reclaimed","reclaiming"} and (self.orders/reclaim).is_file():
                    self.reclaim(job,read_json_at(self.orders, reclaim)["reason"])
                if job.state=="running" and not job.future.done():
                    try:
                        changed = any(file_sha256(inside(self.project,f))!=record["sha256"]
                                      for f,record in job.spec["inputs"].items())
                    except (OSError,ContractError):
                        changed = True
                    if changed:
                        job.stop.set()
                        job.state,job.reason="invalidating","Lead edited a pinned input. Recheck and reclaim."
                if job.state in {"running","reclaiming","invalidating"} and job.future.done():
                    self.collect(job)
                if job.state=="awaiting_binding":
                    if saved is None:
                        pair = evidence_work.latest_basis(self.ctx)
                        saved = pair[0] if pair else None
                    if saved:
                        self.rebind(job,saved)
                if job.state=="ready" and (self.orders/adopt).is_file():
                    self.integrate(job,read_json_at(self.orders, adopt))
            except ERRORS as e:
                job.state,job.reason="returned",str(e)[:500]
                self.ctx.emit("core_proof_returned",{"group":job.key,"reason":job.reason})
        available = min(slots,self.width-sum(j.state in {"running","reclaiming","invalidating"} for j in self.jobs.values()))
        # Give upstream proofs the first seat. Age takes precedence after a minute.
        now = time.monotonic()
        def rank(job):
            if now-job.queued_at >= 60:
                return (0,0,0)  # Python's stable sort retains admission order.
            nodes = job.source["result"]["data"]["nodes"] if job.source else ()
            roots = set(job.spec["targets"])
            fanout = sum(any(roots.intersection(n.get(role+"_dependencies", ()))
                             for role in ("statement","proof","context")) for n in nodes)
            return (1, -fanout, len(job.spec["requires"]))
        for job in sorted(self.jobs.values(),key=rank):
            if available<=0 or self.stop.is_set() or self.ctx.cancelled():
                break
            if job.state=="queued":
                try:
                    if not job.advance:
                        saved = saved or self.current()
                    self.verify_current(job,saved)
                    self.dispatch(job)
                    available-=1
                except ERRORS as e:
                    job.state,job.reason="returned",str(e)[:500]
        # Try the current tick's available seats first. A saturated first
        # review wave may outlast the ordinary lease. Extend once, never
        # restart the timer or bypass the provider's real admission queue.
        now = time.monotonic()
        budget = self.ctx.config["agent_timeout_seconds"] / 4
        for job in self.jobs.values():
            age = now - job.queued_at
            if job.state != "queued" or age < min(120, budget):
                continue
            if backlog and age < min(300, budget) and not job.queue_extended:
                job.queue_extended = True
                self.ctx.emit("core_proof_queue_extended", {"group":job.key, "queue_seconds":age,
                                                            "max_wait_seconds":min(300, budget)})
            if job.queue_extended and age < min(300, budget):
                continue
            job.queue_seconds = age
            job.state,job.reason = "returned","No spare seat. Reclaim this task and proceed locally."
            self.ctx.emit("core_proof_returned", {"group":job.key, "queue_seconds":age, "reason":job.reason})
        self.publish()

    def monitor(self):
        while not self.stop.wait(1.) and not self.ctx.cancelled():
            try:
                scope = launch_scope.get()
                self.tick(scope[0].spare_core() if scope else 0,
                          backlog=scope[0].core_backlog() if scope else False)
            except Exception as error:
                # Never strand a lead waiting on a failed background thread.
                self.problem = str(error)[:500]
                self.ctx.emit("core_proof_controller_failed",{"reason":self.problem})
                self.stop.set()
                self.publish()
                return

    def close(self):
        if getattr(self,"closed",False):
            return
        self.stop.set()
        if self.thread:
            self.thread.join()
        self.pool.shutdown(wait=True,cancel_futures=True)
        if self.orders.is_dir():
            for job in self.jobs.values():
                if job.state not in {"integrated","reclaimed"}:
                    job.state="unfinished"
                    job.reason=job.reason or "Lead ended before explicit integration or takeover."
                if job.start and not job.seconds:
                    job.seconds=time.monotonic()-job.start
            self.publish()
        self.closed=True
        if getattr(self, "reservation", None):
            self.reservation.close()

    def finish(self):
        self.close()
        jobs = [j for j in self.jobs.values() if j.state=="integrated"]
        if self.unresolved() or not jobs:
            return
        try:
            source = self.integration_source(jobs)
            for job in jobs:
                if source is None:
                    from .core_advance import verify_candidate
                    verify_candidate(self.ctx,job,self.controls)
                else:
                    require(contract.source_scope(source["result"]["data"],job.spec["targets"])["source_sha256"]
                            ==job.spec["source_sha256"],"Changed source at final proof handoff.")
            self.joined = core_branch.check_join(self.ctx,jobs,self.controls,self.cache)
            self.ctx.emit("core_proof_join_checked",{"input_sha256":self.joined,"groups":len(jobs),
                                                    "acceptance_inherited":False})
        except ERRORS as error:
            self.problem = str(error)[:500]
            self.publish()
            self.ctx.emit("core_proof_returned",{"group":"joint-check","reason":self.problem})

    def unresolved(self):
        pending = any(p.name.removesuffix(".submit.json") not in self.jobs.keys()|self.rejected.keys()
                      for p in self.orders.glob("*.submit.json"))
        return bool(self.problem or pending or self.prepared or any(j.state not in {"integrated","reclaimed"}
                                                   for j in self.jobs.values()))

    def account(self,session,usage,sessions,partial):
        """Every actual producer, including interrupted or discarded work, stays in provenance."""
        rows, counters = [],[usage]
        identities=list(sessions)
        for j in self.jobs.values():
            observed = j.root/"author/usage-observation.json"
            native = read_json_at(j.root, "author/usage-observation.json") if observed.is_file() else {}
            sid = j.result.session_id if j.result else native.get("session_id")
            cost = j.result.usage if j.result else native.get("usage",{})
            if j.started:
                counters.append(cost)
                if sid:
                    identities.append(sid)
                partial |= not bool(sid)
            rows.append({"group":j.key,**j.describe(),"session":sid,"usage":cost,"launched":j.started})
        require(not identities or (session and session not in identities and len(identities)==len(set(identities))),
                "Core proof producers need fresh, distinct sessions.")
        summary = {"groups":rows,"declined":self.rejected,"unresolved":self.unresolved(),
                   "join_input_sha256":self.joined,"problem":self.problem,
                   "synthetic":self.agent.info.synthetic,"acceptance_inherited":False}
        write_json(self.work/"core-proofs/receipt.json",summary)
        return summary,identities,author_subtotals(counters,partial=partial)


@contextmanager
def collaborating(context,agent,enabled):
    width=context.config.get("core_proof_workers",0)
    if not enabled or not width or not getattr(agent,"supports_core_proofs",False):
        yield None
        return
    scope = launch_scope.get()
    window = scope[0].proof_window(width) if scope else nullcontext(0)
    with ExitStack() as reservation:
        reserved = reservation.enter_context(window)
        context.emit("core_proof_window", {"requested":width,"protected":reserved})
        team=Team(context,agent,width)
        # The local-evidence join can outlive the lead and all core jobs.
        # Return their slots before it starts, even when the outer draft
        # context is still open. ExitStack handles cancellation and errors.
        team.reservation = reservation
        token=active_team.set(team)
        try:
            yield team
        finally:
            active_team.reset(token)
            team.close()
