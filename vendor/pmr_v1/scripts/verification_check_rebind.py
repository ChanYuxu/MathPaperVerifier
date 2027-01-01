"""Reuse exact Step 5 machine evidence when only the report draft changed."""
from pathlib import Path

import research as records
from verification_checks import (
    CHECKS, PLAN, catalogue_policy, check_commands, final_report, plan_scope, store,
)
from verification_interface import actual_audit, artifact, final_interface_evidence
from verification_proof import final_proof_evidence
from verification_workflow import guard_receipt


def rebind(args):
    with records.locked(args.run):
        run, state = records.state_of(args.run)
        session = records.session_id(args.session)
        plan = artifact(run, state, args.subject, PLAN)
        guard_receipt(run, state, CHECKS, session, {"plan": args.subject}, args.claim)
        old = artifact(run, state, args.previous, CHECKS)
        previous = artifact(run, state, old["plan"], PLAN)
        records.require(old["ok"] and previous["draft"] != plan["draft"],
                        "Choose a successful check record for a different report draft.")
        changed = sorted(key for key in plan.keys() | previous.keys()
                         if key != "draft" and plan.get(key) != previous.get(key))
        records.require(not changed, "Machine-check inputs changed: " + ", ".join(changed))
        records.require(all(plan[key] == value for key, value in plan_scope(run, state, plan["draft"]).items()),
                        "Step 3 or Step 4 changed. Freeze a new Lean check plan.")
        records.require(all(records.sha(Path(path).read_bytes()) == digest
                            for path, digest in plan["tool_hashes"].items()),
                        "A planned Lean executable or audit tool changed. Run the new plan.")
        check_commands(run, state, old, previous)
        binding = {"project_artifact": plan["project_artifact"],
                   "declaration_catalog_artifact": old["declaration_catalog_artifact"],
                   "project_commands": old["commands"]}
        context = actual_audit(run, state, binding)
        raw = records.artifact_json(run, state, binding["declaration_catalog_artifact"], unique_keys=True)
        catalogue_policy(plan, raw, context["rows"])
        report = final_report(run, state, plan, binding, context["rows"])
        interface_blockers, _ = final_interface_evidence(run, state, report)
        proof_blockers, _, _ = final_proof_evidence(run, state, report)
        evidence, _ = records.verifier_evidence(run, state, report)
        diagnostics = interface_blockers + proof_blockers + evidence["diagnostics"] + evidence["route_diagnostics"]
        records.require(not diagnostics, "\n".join(diagnostics))
        origin = {"checks": args.previous, "plan": old["plan"],
                  "checks_sha256": state["artifacts"][args.previous]["sha256"],
                  "plan_sha256": state["artifacts"][old["plan"]]["sha256"]}
        result = {**old, "plan": args.subject, "report": report, "reused_machine_evidence": origin}
        return store(run, state, CHECKS, session, result, plan, claims=args.claim)


def add_cli(sub):
    parser = sub.add_parser("lean-check-rebind", help="Reuse machine checks for a revised report with identical check inputs")
    parser.add_argument("run")
    parser.add_argument("--subject", required=True, help="Current check plan for the revised report")
    parser.add_argument("--previous", required=True, help="Successful checks from the previous report in this run")
    parser.add_argument("--session")
    from verification_workflow import add_claim_option
    add_claim_option(parser)
