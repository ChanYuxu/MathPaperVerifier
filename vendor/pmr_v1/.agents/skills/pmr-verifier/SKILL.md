---
name: pmr-verifier
description: Verify mathematical papers in Lean 4. Use for whole-paper formalization, scoped audits of original proofs, manuscript revisions, and Prover or Writer handoffs. Deliver a reproducible Lean project, a source-to-Lean index, and an HTML evidence report.
---

# Source-bound mathematical verification

Use native Codex for mathematics and independent review. The record tool
checks and preserves evidence. The [Verifier specification](../../../docs/VERIFIER-SPEC.md)
defines the task scopes and acceptance standards.

For a whole paper, formalize every operative definition, construction, claim
and substantive argument. Follow the [whole-paper workflow](references/whole-paper-workflow.md).
Independently review the complete inventory and graph first. Review shared
models and key definitions together, then freeze the remaining interfaces in
dependency order. Start each proof when its own interface and proof
prerequisites have passed. Use one integrated snapshot for whole-paper
acceptance. Use the [author's invocation](references/full-paper-prompt.zh-CN.md)
as the reusable request.

## Checkpoint workflow

Choose the next step from the current evidence. Read that step's flowchart and
re-enter affected steps when evidence changes. Blue arrows are ordinary
handoffs, green arrows carry independent review inputs or decisions, and
dashed arrows mark corrective or blocked paths.

Use the [workflow commands](references/workflow-tools.md) to pin the graph,
claim ready jobs, and publish the existing Step 2–7 receipts. Use the job's
current inputs when resuming or delegating a branch.
If independent review flags a problem, use the
[finding and rework guide](references/revision-review.md#classify-and-route-review-findings).

For concurrent definition, statement or proof work, use the
[coordinator prompt](references/parallel-formalization.md#choose-and-assign-ready-work).
Once the whole-paper graph is frozen and independently reviewed, start the
[parallel citation and contribution checks](references/parallel-formalization.md#run-citation-and-contribution-checks-in-parallel).
When planning large projects or diagnosing costly graph queries, Lean checks
or evidence storage, read the [large-project guide](references/large-scale-formalization.md).

| Step | Read when doing this work |
| --- | --- |
| 1. Freeze intake | [Identify and freeze the exact source and scope](references/intake-and-dependency-graph.md#step-1-intake-and-freezing) |
| 2. Inventory and graph | [Build or revise the frozen source graph](references/intake-and-dependency-graph.md#step-2-inventory-and-dependency-graph) |
| 3. Definitions and statements | [Translate, independently review and freeze the source-facing Lean interface](references/lean-development.md#step-3-definitions-and-statements) |
| 4. Proof formalization | [Prove frozen targets and review parallel branches](references/lean-development.md#step-4-proof-formalization) |
| 5. Checks and review | [Run actual Lean checks](references/lean-verification.md#step-5-checks-and-review) and [review the current source correspondence](references/source-registry.md#independent-review-and-deliverables) |
| 6. Acceptance | [Review and freeze the current acceptance decision](references/report-format.md#step-6-acceptance). On revisions use [impact review](references/revision-review.md) |
| 7. Delivery | [Package and verify the current acceptance receipt](references/report-format.md#step-7-delivery). Use [portable delivery](references/portable-delivery.md) when requested |

## Intake and frozen scope

Freeze the authorized version, scope and proof-route policy. A scoped check of
a written proof requires actual Lean verification for that proof and its
operative prerequisites. For handoff details, use [Step 1](references/intake-and-dependency-graph.md#step-1-intake-and-freezing).

For protected runs, launch workers with `projects/verifier/start --run RUN`
from the custodian's terminal. Workers write under `work/`. The custodian
publishes receipts through the active record tool using the actual producing
and reviewing session IDs. See the [custody boundary](references/intake-tools.md#protected-custody).
Read the named frozen rules, source and current checkpoint. Use the active
record tool described in [RECORDS.md](../../../docs/RECORDS.md#inputs-working-copies-and-checkpoints).
Keep status-only tasks read-only.

During active work, report verified results and concrete blockers through
[live progress](../../../docs/LIVE-WORKBENCHES.md#live-progress-from-a-native-skill).
Record the coordinator's actual Step 1–7 transitions with
[`verifier-phase`](../../../docs/LIVE-WORKBENCHES.md#verifier-phase-time-and-observed-token-counts).
Capture the Step 1 start before intake when the run directory does not yet exist.
Leave the total token budget unset by default. Use observed usage for reporting
and continue toward the frozen task's acceptance criteria.
Import actual native token counters for the sessions working on those intervals
when the local meter is available.
Record each worker or reviewer with the matching `agent-start` and `agent-end`
actions when its native session ID is available.
Use the current report subject for [per-node progress and commands](../../../docs/LIVE-WORKBENCHES.md#per-node-progress-and-the-dependency-workbench).
Keep compiler arguments and hashes in the evidence details.

## Source, model and proof correspondence

[Inventory the source](references/intake-and-dependency-graph.md#step-2-inventory-and-dependency-graph)
and [freeze reviewed Lean interfaces](references/lean-development.md#step-3-definitions-and-statements)
before writing dependent proofs. For protected whole-paper runs, the graph
reviewer first makes a [source-first section census](references/inventory-tools.md#independent-section-census).
Use the [source registry](references/source-registry.md)
for prose definitions, external results and proof-step correspondence.
[Close external proof dependencies in Lean](references/source-registry.md#close-external-proof-dependencies)
and verify the applicability of each citation separately. Assess the written
argument and any alternative Lean proof as separate results.
Use [manuscript evidence and disposition](references/manuscript-evidence-tools.md)
for main results, per-use applicability, contribution comparisons and checked
refutations. It defines the records read by the live and offline workbenches.
Use the [intake and local-check register](references/verification-contract-tools.md)
for edition binding, missing materials, compound statements, mandatory local
checks and Lean translation corrections. For verified reductions or strict
extensions use the [isolated historical comparison](references/historical-comparison-tools.md).

Run [preflight before review and replay](../../../docs/PIPELINE-WORKFLOW.md#cheap-checks-before-expensive-review-and-kernel-replay).
Use [revision review](references/revision-review.md) after source, interface,
proof or dependency changes. Decisions follow the current frozen evidence.

## Lean work and trust

Use the pinned shared environment and actual [Lean checks](references/lean-verification.md).
Before introducing mathematical infrastructure in Step 3 or Step 4, use
[Lean library lookup and reuse](references/lean-retrieval.md) in the intended
environment. Check promising results against the exact type or proof goal.
Follow the [Lean source archive guide](references/source-archive-and-workbench.md#lean-project-organization-and-storage)
to organize and freeze the project. Keep source-facing reasoning in its
paper-order subsection and shared infrastructure in `Support/`. Bind statement
and proof locations separately when the manuscript places them apart.
Strict completion requires kernel-checked proofs, the declared standard logical
axiom allowlist and full coverage of the authorized scope. Resolve placeholders
such as `sorry` and `admit`, unproved mathematical assumptions, unsafe trust
shortcuts and proof debt before acceptance. Track refutations, corrections
and conditional results against their own source and Lean evidence.

See the [research playbook](references/research-playbook.md) for adopted methods.

## Reports, feedback and completion

Apply [acceptance](references/report-format.md#step-6-acceptance) and
[delivery](references/report-format.md#step-7-delivery) to the exact current scope.
Deliver checked, reproducible Lean sources, the source-to-Lean index and a
[self-contained offline `report.html`](references/source-archive-and-workbench.md#offline-report).
Use the [archive reproduction commands](references/delivery-tools.md#run-a-fresh-archive-rebuild-and-replay)
when an actual delivery rerun is requested.
Check both directions of PDF–Lean navigation in the delivered file. Report
incomplete results with their precise blockers.
Keep source fidelity, original-proof validity, Lean evidence, runtime progress
and human review distinct.

Continue through checkpoints on the authorized scope. Save the resume point
for blocked work and advance independent ready nodes within the user's limits.
