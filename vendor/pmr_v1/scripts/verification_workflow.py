"""Schedule native Verifier work from frozen evidence and guard its commits."""
from collections import Counter, defaultdict
from functools import lru_cache
import time

import research as records
from verification_acceptance import KIND as ACCEPTANCE
from verification_checks import CHECKS, PLAN, STEP6, math_nodes, plan_bindings
from verification_interface import CANDIDATE, DECISION, PROOF, TAKE, readiness
from verification_proof import HANDOFF
from verification_task import is_report, read_task

SCHEMA = "pmr-verifier-workflow/1"
SELECTED = "workflow_selected"
CLAIMED = "workflow_claimed"
RENEWED = "workflow_renewed"
RELEASED = "workflow_released"
DEFAULT_LEASE = 3600
STEPS = {
    "source-graph": 2, "graph-review": 2, "statement": 3, "statement-review": 3,
    "proof": 4, "proof-handoff": 4, "check-draft": 5, "check-plan": 5,
    "check-run": 5, "check-review": 5, "final-review": 6, "acceptance": 6, "delivery": 7,
}
COMMANDS = {
    "source-graph": "workflow-select", "graph-review": "review",
    "statement": "interface-prepare", "statement-review": "interface-accept",
    "proof": "interface-check", "proof-handoff": "proof-handoff",
    "check-draft": "workflow-select", "check-plan": PLAN, "check-run": "lean-check-run",
    "check-review": "lean-check-handoff", "final-review": "review",
    "acceptance": "acceptance-check", "delivery": "deliver",
}
PROTECTED = {
    CANDIDATE: "statement", DECISION: "statement-review", TAKE: "proof", PROOF: "proof",
    HANDOFF: "proof-handoff", PLAN: "check-plan", CHECKS: "check-run",
    STEP6: "check-review", ACCEPTANCE: "acceptance", "export": "delivery",
}


def selection(state):
    return next((event["details"] for event in reversed(state["events"])
                 if event["action"] == SELECTED), None)


def claims_for(state):
    claims = {}
    for event in state["events"]:
        details = event["details"]
        if event["action"] == CLAIMED:
            claims[details["id"]] = dict(details)
        elif event["action"] == RENEWED:
            claims[details["id"]]["expires_at"] = details["expires_at"]
        elif event["action"] == RELEASED:
            claims.pop(details["id"], None)
        for identifier in details.get("workflow_completed", ()):
            claims.pop(identifier, None)
    return claims


def job_id(kind, node=None):
    return kind if node is None else f"{kind}:{node}"


def lease_time(ttl, now):
    records.require(ttl > 0, "Pass a positive lease duration in seconds.")
    return now + ttl


class Workflow:
    def __init__(self, run, state, *, read=None, read_scope=None, fallback=None, now=None):
        records.require(state["role"] == "verifier", "Workflow scheduling requires a Verifier run.")
        self.run, self.state = run, state
        self.now = int(time.time()) if now is None else now
        self.read = lru_cache(maxsize=None)(
            read or (lambda aid: records.artifact_json(run, state, aid, unique_keys=True)))
        self.read_scope = read_scope
        self.artifacts = state["artifacts"]
        self.by_kind = defaultdict(list)
        for aid, item in self.artifacts.items():
            self.by_kind[item["kind"]].append(aid)
        self.selected = selection(state)
        self.managed = self.selected is not None
        if not self.managed:
            self.selected = self.historical_selection(fallback)
        self.graph = self.selected.get("graph")
        self.draft = self.selected.get("draft")
        self.graph_review = None
        self.report = self.draft or self.graph
        self.acceptance_status = None
        self.jobs = {}
        self.claims = claims_for(state)
        self.build()
        self.active = {claim["job"]: claim for claim in self.claims.values() if self.current(claim)}

    def historical_selection(self, subject):
        if subject is None:
            for event in reversed(self.state["events"]):
                if event["action"] not in records.REPORT_FREEZE_EVENTS:
                    continue
                aid = event["details"]["artifact"]
                files = self.artifacts[aid]["files"]
                if len(files) == 1 and next(iter(files)).endswith(".json") and is_report(self.read(aid)):
                    subject = aid
                    break
        report = self.read(subject) if subject else {}
        graph = report.get("source_graph_artifact")
        if not graph and is_report(report) and "source_registry" in report and not report.get("project_artifact"):
            graph = subject
        if graph not in self.artifacts:
            return {}
        # With an old saved Step 5 handoff, its plan names the actual input draft.
        checks = report.get("step5_checks_artifact")
        draft = subject if report.get("project_artifact") else None
        if self.artifacts.get(checks, {}).get("kind") == CHECKS:
            plan = self.read(checks).get("plan")
            if self.artifacts.get(plan, {}).get("kind") == PLAN:
                draft = self.read(plan)["draft"]
        return {"graph": graph, "draft": draft}

    def latest(self, kind, predicate):
        return next((aid for aid in reversed(self.by_kind[kind]) if predicate(aid)), None)

    def independent_review(self, subject, *, final=False):
        subject_record = self.artifacts[subject]

        def matches(aid):
            item = self.artifacts[aid]
            meta = item["metadata"]
            if (meta.get("subject_id") != subject or meta.get("subject_sha256") != subject_record["sha256"]
                    or meta.get("input_sha256") != self.state["input"]["sha256"]
                    or item["producer_session_id"] == subject_record["producer_session_id"]):
                return False
            result = self.read(aid)
            return result.get("verdict") == meta.get("verdict") and (not final or "acceptance_review" in result)
        return self.latest("review", matches)

    def passed(self, aid):
        if not aid:
            return False
        review = self.read(aid)
        return (review.get("verdict") == "passed" and bool(review.get("checked_items"))
                and not any(row.get("severity") in {"critical", "major", "high", "blocking"}
                            for row in review.get("issues", ())))

    def job(self, kind, status, *, node=None, basis=None, missing=None, reason=None, receipt=None, redo=False):
        key = job_id(kind, node)
        refs = basis or {}
        dimensions = {"input": self.state["input"]["sha256"], "rules": self.state["rules"]["sha256"],
                      "graph": self.graph, "graph_epoch": self.selected.get("graph_epoch")}
        if STEPS[kind] >= 3:
            dimensions["graph_review"] = self.graph_review
        if STEPS[kind] >= 5:
            dimensions["draft_epoch"] = self.selected.get("draft_epoch")
        version = records.sha(records.encoded({"job": key, "scope": dimensions, "basis": refs}))
        self.jobs[key] = {"id": key, "kind": kind, "step": STEPS[kind], "node": node, "state": status,
                          "version": version, "inputs": refs, "missing": missing or [], "reason": reason,
                          "receipt": receipt, "redo": redo, "command": COMMANDS[kind]}

    def build(self):
        if not self.graph:
            self.job("source-graph", "waiting_input")
            return
        graph = self.read(self.graph)
        if self.managed:
            diagnostics = []
        else:
            checked, _ = records.frozen_source_graph(self.run, self.state, self.graph)
            diagnostics = checked["diagnostics"]
        self.job("source-graph", "waiting_input" if diagnostics else "done", receipt=self.graph,
                 reason=diagnostics[0] if diagnostics else None)
        if diagnostics:
            return
        latest_review = self.independent_review(self.graph)
        if self.passed(latest_review):
            from verification_inventory import enabled as sections_enabled
            if not sections_enabled(self.run, self.state) or "section_inventory_sha256" in self.artifacts[latest_review]["metadata"]:
                self.graph_review = latest_review
        self.job("graph-review", "done" if self.graph_review else "ready", receipt=latest_review,
                 basis={"graph": self.graph, "previous_review": latest_review})
        if not self.graph_review:
            for node, entry in math_nodes(graph).items():
                self.job("statement", "blocked", node=node, reason="graph-review")
                if entry["kind"] != "definition":
                    self.job("proof", "blocked", node=node, reason="graph-review")
            return
        stages = readiness(self.state, self.graph, graph)["nodes"]
        task = read_task(self.run, self.state, self.read_scope) or {}
        required = set(task.get("required_proof_ids", ())) or {node for node, stage in stages.items() if "proof" in stage}
        handoffs = {}
        for aid in self.by_kind[HANDOFF]:
            if self.artifacts[aid]["metadata"].get("graph") != self.graph:
                continue
            value = self.read(aid)
            for node, receipt in value["proof_receipts"].items():
                handoffs[node, receipt] = aid
        for node, stage in stages.items():
            self.add_node(node, stage, handoffs)
        if any(stage["statement"]["state"] != "accepted" or
               ("proof" in stage and stage["proof"]["state"] not in {"complete", "refuted"})
               for stage in stages.values()):
            self.job("check-plan", "blocked", reason="formalization-pending")
            return
        if any(not self.jobs.get(job_id("proof-handoff", node), {}).get("receipt") for node in required):
            self.job("check-plan", "blocked", reason="proof-handoff-pending")
            return
        if not self.draft:
            self.job("check-draft", "waiting_input")
            return
        try:
            bindings = plan_bindings(self.run, self.state, self.draft, read=self.read,
                                     read_scope=self.read_scope, stages=stages)
            project = self.read(self.draft)["project_artifact"]
            records.require(any(path.endswith(".lean") for path in self.artifacts[project]["files"]),
                            "Draft has no frozen Lean project.")
        except (ValueError, KeyError, OSError, TypeError) as error:
            self.job("check-draft", "waiting_input", receipt=self.draft, reason=str(error))
            return
        self.job("check-draft", "done", receipt=self.draft)
        self.add_checks(bindings, project)

    def add_node(self, node, stage, handoffs):
        main = stage["statement"]
        main_state, candidate = main["state"], main.get("candidate")
        approved = main_state == "accepted"
        if main["missing"]:
            statement_status = "blocked"
        elif main_state in {"awaiting_review", "accepted"}:
            statement_status = "done"
        else:
            statement_status = "ready"
        self.job("statement", statement_status, node=node, missing=main["missing"], receipt=candidate,
                 basis={"graph": self.graph, "graph_review": self.graph_review, "prior": candidate,
                        "prerequisites": main["prerequisites"]}, redo=statement_status == "done")
        if not main["missing"] and main_state in {"awaiting_review", "accepted", "needs_review"}:
            self.job("statement-review", "done" if approved else "ready", node=node,
                     receipt=main.get("assessment"), basis={"candidate": candidate,
                     "prerequisites": main["prerequisites"], "prior": main.get("assessment")})
        if "proof" not in stage:
            return
        proof = stage["proof"]
        finished = proof["state"] in {"complete", "refuted"}
        receipt = proof["receipt"] if finished else None
        self.job("proof", "done" if finished else "blocked" if proof["missing"] else "ready",
                 node=node, missing=proof["missing"], receipt=receipt,
                 basis={"graph": self.graph, "candidate": candidate, "approval": main.get("assessment"),
                        "prerequisites": proof["prerequisites"], "prior": receipt}, redo=finished)
        if finished:
            handoff = handoffs.get((node, receipt))
            self.job("proof-handoff", "done" if handoff else "ready", node=node, receipt=handoff,
                     basis={"graph": self.graph, "proof": receipt, "prior": handoff}, redo=bool(handoff))

    def add_checks(self, bindings, project):
        expected = {**bindings, "project_artifact": project}
        plan = self.latest(PLAN, lambda aid: self.artifacts[aid]["metadata"].get("graph") == self.graph
                           and all(self.read(aid).get(key) == value for key, value in expected.items()))
        # Store the actual inputs in the job version without repeating large maps in the status payload.
        basis = {"draft": self.draft, "project_artifact": project,
                 "bindings_sha256": records.sha(records.encoded(expected)), "prior": plan}
        self.job("check-plan", "done" if plan else "ready", basis=basis, receipt=plan, redo=bool(plan))
        if not plan:
            return
        check = self.latest(CHECKS, lambda aid: self.artifacts[aid]["metadata"].get("graph") == self.graph
                            and self.read(aid).get("plan") == plan)
        ok = bool(check and self.read(check).get("ok") is True)
        self.job("check-run", "done" if ok else "ready", receipt=check, basis={"plan": plan, "prior": check},
                 reason=(self.read(check).get("diagnostics") or [{}])[0].get("message") if check and not ok else None)
        if not ok:
            return
        final = self.latest(STEP6, lambda aid: self.artifacts[aid]["metadata"].get("graph") == self.graph
                            and self.read(aid).get("step5_checks_artifact") == check)
        step5_review = self.read(final).get("step5_review_id") if final else None
        reviewed = self.passed(step5_review)
        self.job("check-review", "done" if reviewed else "ready",
                 receipt=final, basis={"checks": check, "prior": final}, redo=reviewed)
        if not reviewed:
            return
        self.report = final
        review = self.independent_review(final, final=True)
        self.job("final-review", "done" if review else "ready", receipt=review, redo=bool(review),
                 basis={"subject": final, "prior": review})
        if not review:
            return
        acceptance = self.latest(ACCEPTANCE, lambda aid: self.artifacts[aid]["metadata"].get("graph") == final
                                 and self.read(aid).get("review") == review)
        self.job("acceptance", "done" if acceptance else "ready", receipt=acceptance, redo=bool(acceptance),
                 basis={"subject": final, "review": review, "prior": acceptance})
        if not acceptance:
            return
        self.acceptance_status = self.read(acceptance)["status"]
        exported_ids = {row["id"] for row in self.state["exports"]}
        export = next((event["details"]["id"] for event in reversed(self.state["events"])
                       if event["action"] == "exported"
                       and event["details"].get("acceptance_artifact") == acceptance
                       and event["details"]["id"] in exported_ids), None)
        self.job("delivery", "done" if export else "ready", receipt=export, redo=bool(export),
                 basis={"acceptance_artifact": acceptance, "acceptance_status": self.acceptance_status,
                        "prior": export})

    def current(self, claim):
        job = self.jobs.get(claim["job"])
        return bool(job and job["version"] == claim["version"] and claim["expires_at"] > self.now
                    and (job["state"] == "ready" or (claim["redo"] and job["redo"])))

    def status(self, *, all_jobs=False, item=None):
        jobs = []
        for key, job in self.jobs.items():
            active = self.active.get(key)
            if active:
                job = {**job, "state": "held", "expires_at": active["expires_at"]}
            jobs.append(job)
        totals = {}
        for step in range(2, 8):
            counts = Counter(job["state"] for job in jobs if job["step"] == step)
            if counts:
                totals[str(step)] = dict(counts)
        priority = {"ready": 0, "waiting_input": 1, "held": 2, "blocked": 3, "done": 4}
        jobs.sort(key=lambda job: (priority[job["state"]], job["step"]))
        available = [job for job in jobs if job["state"] != "done"]
        output = {"schema_version": SCHEMA, "mode": "managed" if self.managed else "observed",
                  "run_id": self.state["id"], "selection": self.selected, "report": self.report,
                  "graph_review": self.graph_review, "totals": totals, "pending": len(available),
                  "acceptance_status": self.acceptance_status}
        if item is not None:
            records.require(item in self.jobs, f"No such workflow job: {item}.")
            return {**output, "job": next(job for job in jobs if job["id"] == item)}
        return {**output, "jobs": jobs if all_jobs else available[:12]}

    def workbench(self):
        status = self.status()
        jobs = [
            {key: job[key] for key in ("id", "kind", "step", "node", "state")}
            for job in status["jobs"] if job["state"] != "blocked"
        ][:6]
        return {"mode": status["mode"], "jobs": jobs, "totals": status["totals"],
                "acceptance_status": self.acceptance_status,
                "next_expiry": min((item["expires_at"] for item in self.active.values()), default=None)}

    def owned(self, identifier, session):
        claim = self.claims.get(identifier)
        records.require(claim and claim["session"] == session, "Use a claim owned by this Codex session.")
        return claim

    def claim(self, args):
        session = records.session_id(args.session)
        job = self.jobs.get(args.job)
        records.require(job and job["version"] == args.version, "Job version changed. Refresh workflow-status.")
        held = self.active.get(args.job)
        if held:
            records.require(held["session"] == session, "This job already has an active claim.")
            return {"claim": held, "job": job}
        records.require(job["state"] == "ready" or (args.redo and job["redo"]),
                        "Job is not ready. Inspect its current prerequisites.")
        claim = {"id": records.ident("CLAIM"), "job": args.job, "version": args.version, "session": session,
                 "inputs": job["inputs"], "claimed_at": self.now, "redo": args.redo,
                 "expires_at": lease_time(args.lease_seconds, self.now)}
        records.persist(self.run, self.state, CLAIMED, claim)
        return {"claim": claim, "job": job}


def select(run, state, args):
    before = selection(state) or {}
    records.require(before.get("revision") == args.expect,
                    "Selection changed. Use workflow-status and pass its selection.revision as --expect.")
    graph = args.graph or before.get("graph")
    records.require(graph, "Pass an exact frozen source graph as --graph.")
    draft = args.draft if args.draft is not None else before.get("draft") if graph == before.get("graph") else None
    records.require(not args.clear_draft or not args.draft, "Choose --draft or --clear-draft.")
    if args.clear_draft:
        draft = None
    if before and graph == before["graph"] and draft == before.get("draft"):
        return before
    if graph != before.get("graph"):
        checked, _ = records.frozen_source_graph(run, state, graph)
        records.require(checked["ok"], "Source graph: " + " ".join(checked["diagnostics"]))
    if draft:
        value = records.artifact_json(run, state, draft, unique_keys=True)
        records.require(is_report(value) and value.get("source_graph_artifact") == graph
                        and value.get("input_sha256") == state["input"]["sha256"]
                        and value.get("project_artifact") in state["artifacts"],
                        "Use a frozen report draft for this graph, source and Lean project.")
    revision = records.ident("WORKFLOW")
    graph_epoch = before["graph_epoch"] if graph == before.get("graph") else revision
    chosen = {"revision": revision, "graph": graph, "graph_epoch": graph_epoch, "draft": draft,
              "draft_epoch": revision, "session": records.session_id(args.session)}
    records.persist(run, state, SELECTED, chosen)
    return chosen


def receipt_jobs(kind, value, graph):
    """Return the job and input fields witnessed by an existing domain command."""
    if kind in {ACCEPTANCE, "export"} and value.get("status") == "interim" and value.get("review") is None:
        # An unreviewed preview is evidence about open gates. It has no
        # final-review job and does not advance the managed workflow.
        return {}
    if kind == "review":
        if value["subject_id"] == graph:
            return {"graph-review": {"graph": graph}}
        if value.get("structured_acceptance"):
            return {"final-review": {"subject": value["subject_id"]}}
        return {}
    if kind == HANDOFF:
        return {job_id("proof-handoff", node): {"graph": value["graph"], "proof": receipt}
                for node, receipt in value["proof_receipts"].items()}
    if kind in {CANDIDATE, DECISION, TAKE, PROOF}:
        keys = {
            CANDIDATE: ("graph", "graph_review", "prerequisites"),
            DECISION: ("candidate", "prerequisites"),
            TAKE: ("graph", "candidate", "approval", "prerequisites"),
            PROOF: ("graph", "candidate", "approval", "prerequisites"),
        }[kind]
        return {job_id(PROTECTED[kind], value["node"]): {key: value[key] for key in keys}}
    keys = {PLAN: {"draft": "draft", "project_artifact": "project_artifact"},
            CHECKS: {"plan": "plan"}, STEP6: {"checks": "step5_checks_artifact"},
            ACCEPTANCE: {"subject": "subject", "review": "review"},
            "export": {"acceptance_artifact": "acceptance_artifact"}}[kind]
    return {PROTECTED[kind]: {key: value[field] for key, field in keys.items()}}


def guard_receipt(run, state, kind, session, value, claims=()):
    """Call under the run's write lock, immediately before publishing evidence."""
    chosen = selection(state)
    if chosen is None or kind not in (PROTECTED.keys() | {"review"}):
        records.require(not claims, "This command has no selected workflow receipt to commit.")
        return {}
    expected = receipt_jobs(kind, value, chosen["graph"])
    if not expected:
        records.require(not claims, "This is an auxiliary receipt. Omit --claim.")
        return {}
    records.require(len(claims) == len(expected) and len(set(claims)) == len(expected),
                    "Pass one active --claim for each workflow job covered by this receipt.")
    flow = Workflow(run, state)
    seen = set()
    for identifier in claims:
        claim = flow.owned(identifier, session)
        key = claim["job"]
        records.require(flow.current(claim) and claim["expires_at"] > time.time(),
                        "Claim expired or its inputs changed. Refresh workflow-status.")
        records.require(key not in seen and key in expected
                        and all(flow.jobs[key]["inputs"].get(field) == bound for field, bound in expected[key].items()),
                        "Claim does not match the receipt's current job and prerequisite evidence.")
        seen.add(key)
    return {"workflow_completed": list(claims)} if kind != TAKE else {}


def add_claim_option(parser):
    parser.add_argument("--claim", action="append", default=[],
                        help="Active workflow claim ID (repeat for each node of a combined proof handoff).")


def add_cli(sub):
    status = sub.add_parser("workflow-status", help="List Verifier jobs from current frozen evidence")
    status.add_argument("run")
    scope = status.add_mutually_exclusive_group()
    scope.add_argument("--all", action="store_true", help="Include all ready, blocked and finished jobs")
    scope.add_argument("--job", help="Inspect one exact job and its required evidence")
    choose = sub.add_parser("workflow-select", help="Pin the exact source graph and optional Step 5 draft")
    choose.add_argument("run")
    choose.add_argument("--graph")
    choose.add_argument("--draft")
    choose.add_argument("--clear-draft", action="store_true")
    choose.add_argument("--expect", help="The previous selection.revision when updating an active workflow")
    choose.add_argument("--session")
    claim = sub.add_parser("workflow-claim", help="Reserve a runnable Verifier job")
    claim.add_argument("run")
    claim.add_argument("--job", required=True)
    claim.add_argument("--version", required=True)
    claim.add_argument("--redo", action="store_true", help="Claim an explicitly revisable completed job")
    claim.add_argument("--session")
    claim.add_argument("--lease-seconds", type=int, default=DEFAULT_LEASE)
    for action in ("renew", "release"):
        parser = sub.add_parser("workflow-" + action, help=action.capitalize() + " a Verifier job claim")
        parser.add_argument("run")
        parser.add_argument("--claim", required=True)
        parser.add_argument("--session")
        if action == "renew":
            parser.add_argument("--lease-seconds", type=int, default=DEFAULT_LEASE)


def run_cli(args):
    if args.action == "workflow-status":
        run, state = records.state_of(args.run)
        return Workflow(run, state).status(all_jobs=args.all, item=args.job)
    with records.locked(args.run):
        run, state = records.state_of(args.run)
        records.require(state["role"] == "verifier", "Workflow scheduling requires a Verifier run.")
        if args.action == "workflow-select":
            return select(run, state, args)
        flow = Workflow(run, state)
        records.require(flow.managed, "Pin the source graph with workflow-select first.")
        if args.action == "workflow-claim":
            return flow.claim(args)
        claim = flow.owned(args.claim, records.session_id(args.session))
        if args.action == "workflow-release":
            records.persist(run, state, RELEASED, {"id": args.claim})
            return {"released": args.claim, "job": claim["job"]}
        records.require(flow.current(claim), "Claim expired or its inputs changed. Refresh workflow-status.")
        expires = max(claim["expires_at"], lease_time(args.lease_seconds, flow.now))
        records.persist(run, state, RENEWED, {"id": args.claim, "expires_at": expires})
        return {**claim, "expires_at": expires}
