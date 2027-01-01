---
name: math-paper-verifier
description: Run the program-controlled MathPaperVerifier on a whole manuscript, scoped original proof, or revised edition. Resolve the source and parameters, invoke one entrypoint, and inspect actual bound results. The program dispatches mathematical workers and independent reviews, controls node merges and rework, and publishes standardized evidence.
---

# MathPaperVerifier

Use the [three phases and handoffs](references/stages.md) to select the run.
For a module move or comparison of checked editions use [project layout](references/project-layout.md).
For a graph return, an interrupted reader, or a candidate ZIP check, load only
the relevant section of [diagnostics and recovery](references/diagnostics.md).
Leave `recovery_mode` at `auto` unless requested. The controller owns recovery.
For a held submission inspect [automatic recovery](references/diagnostics.md#automatic-recovery)
before considering another run. Never manually clear a hold.
For a blank whole manuscript, default to pipelined execution through all seven
steps. A partial candidate, successful build or finished process carries no
source-fidelity decision. For interactive operation use `./mpv web --port 0`.

Resolve the user's exact manuscript, any designated PDF, scope, proof-route requirement,
existing Lean environment, and optional previous version or incoming handoff.
Infer routine parameters from available evidence. Read
[request parameters and failures](references/request.md) before writing the request.
New canonical mathematical workspaces use `Data/Formalizations/manage.py new`;
read that workspace's instructions. Keep old runs and original manuscripts intact.

For a new task the project requests `gpt-6.2-sol` at `high`. Leave the Codex
fields out unless the user selects another setting. Do not copy a previous
benchmark's model, worker cap or session. Keep an explicit user limit.
For a long run, inspect the resolved settings without launching a worker.
Then invoke the controller once from this repository.

```sh
./mpv plan --request /absolute/request.json
./mpv start --request /absolute/request.json --run /absolute/new-run --detach --port 0
```

This is the same entrypoint as `python run.py start ...`; a user can prepare the
request and run it without a chat. See [standalone execution](../../../docs/STANDALONE.md).
The Python controller invokes the configured Codex CLI, rather than asking the
outer conversation to call Agent jobs or intermediate stage commands.

The returned PID, log and observer URL are actual program outputs. The **program**
controls Steps 1–7, node readiness, worker dispatch, machine checks, independent
review, revision loops, serial integration, inheritance, acceptance and delivery.
Do not manually sequence old Verifier commands. Mathematical workers choose
representations, library reuse, proof strategies, tools and native collaboration.
See the [seven-stage loop and worker obligations](references/workflow.md).
For source corrections or external Lean, follow the
[statement graph and incremental review rules](references/incremental-reviews.md).
Execution defaults to coherent paper-sized batches, continued author sessions,
and incremental machine checks; use section batches for larger parallel work.
For a fresh whole-paper run, declare the blank scaffold and available capacity
as described in [request parameters](references/request.md). Use
[continuous authorship](references/continuous-author.md) for the single mathematical
workspace, automatic binding, asynchronous feedback, and fallback behavior.
For a repair, open the [prior argument and evidence](references/incremental-reviews.md#argument-memory)
before rereading unrelated sections. Check [current bindings, review batches and source limits](references/returns.md#current-evidence)
when an earlier result is visible. Use the assigned current evidence for every decision.
At Step 2 [enter each argument once](references/incremental-reviews.md#first-reading)
with its actual premise, mathematical object, use, local targets and route.
[Separate declaration, proof and local uses](references/incremental-reviews.md#dependency-roles)
on first reading. Independently verify each role against its own passage.
Check the [inference plan](references/incremental-reviews.md#inference-plan) together on the first reading.
Inspect [first-pass questions](references/incremental-reviews.md#before-independent-review)
at the consuming step. [Trace object inputs](references/incremental-reviews.md#object-inputs-at-each-proof-step)
before changing any edge. Review each [argument and its evidence](references/incremental-reviews.md#argument-readings)
together. Read shared premises once per assigned reader. Submit a mathematical
problem with all its named, individually evidenced parts when one independent
conclusion applies. Keep a witness for each correspondence.
For compound inferences bind each use to its named outputs. Inspect the
first-draft census hints when available. A reviewer may submit [one judgment
with named consequences](references/incremental-reviews.md#named-consequences)
only after independently checking each consequence and its evidence.
Separate the mathematical judgment, selected local checks and their submitted
order. Follow the [selection rules](references/returns.md#selection-and-order)
for changes to a correspondence. Distinguish a fresh reading, a comparison, explicit impact review
and an unchanged match bundled with its owner. Follow the assigned
[review packet](references/incremental-reviews.md#returned-graph-assignments).
When repairs overlap disputes, use the [reopened uses](references/incremental-reviews.md#reopened-uses)
protocol. Every comparison still needs an independent response.
For a [scoped graph adjudication](references/returns.md#scoped-graph-adjudication),
decide every dispute, check [impacts on signed judgments](references/returns.md#impacts-on-signed-judgments),
check [within-theorem disputes](references/returns.md#within-theorem-disputes),
and reopen any earlier judgment contradicted by new evidence. Only the controller assembles the full review.
As soon as the shared API compiles, delegate disjoint source arguments via
[advance orders](references/core-proof-authors.md#advance-orders). Continue the lead development.
For a sequential start or a formalization stop, follow the
[isolated handoff](references/core-proof-authors.md#isolated-formalization)
and [build feedback](references/continuous-author.md#one-call-build-feedback).
When the registry runs concurrently, use [local statement offers](references/continuous-author.md#local-statement-offers)
to overlap evidence work with checks. Preserve the independent review and final rebuilt snapshot.
For scoped edits, historical findings and costs use the
[rework and token accounting guide](references/returns.md#rework-and-token-accounting).
Use [returns and adjudication](references/returns.md) for failed gates,
repeat objections, the distinction between source and applicability, and
evidence required to resume. Keep paused records immutable during offline replay.
Preserve the independently reviewed manuscript graph. Compare the actual
definition, statement and proof paths using the
[dependency review rules](references/incremental-reviews.md#source-and-lean-dependencies).
Never edit a source edge to match the compiled proof.
On a revision, distinguish the full checklist, exact carry, targeted decisions
and full re-readings. A source position is a reading aid. Each mathematical
obligation still requires its own evidence. Follow the [core proof queue](references/core-proof-authors.md)
when sharing capacity with the independent readers.
During Step 2, follow [registry returns and local progress](references/returns.md#registry-returns-and-local-progress),
[shared changes](references/incremental-reviews.md#reviewing-changed-registry-scope)
and [returned arguments](references/incremental-reviews.md#returned-arguments).
For working_draft use the [active continuation](references/continuous-author.md#continuation-during-registry-repair)
preflight. Preserve unresolved source questions even if a draft builds.

The controller overlaps Lean authoring, source review, and citation acquisition. A working
module can receive early feedback. On prompt-paced runs, a locally cleared
set of nodes within a subsection can also enter formal statement compilation, independent
back-translation and review while the whole graph is still being revised.
Advisory shard suggestions and author checkpoints do not clear review.
The controller forms proof batches as the frozen
prerequisites of its assigned nodes have cleared independent review. Per-item evidence and
final acceptance gates remain mandatory. Read
[batch execution and safe reuse](references/incremental-and-batches.md) for
checkpoint continuation and performance comparisons. Do not restart an author
for individual definitions, transport corrections or already checked code.
Read the whole short paper or assigned region together. Plan every proof's
obligations in that pass, including implicit steps. Use the full module
batches indexed by `binding-frontier.json`. Read only changed modules or
a new inventory. The five next actions are hints only.
Let the controller flag downstream work and clear the flag after reintegration.
Do not request new judgments solely because an ancestor was repaired.
Use [one edition per work](references/returns.md#one-edition-per-work) for
source checks and disclosed access limits.

Observe with `./mpv status RUN`; explicitly pause with `./mpv pause RUN`; resume
unchanged authorized work with `./mpv resume RUN --detach`. Read failed job and
process receipts before making a targeted fix. Changed code or component pins
require a new run with an explicit baseline; never rewrite frozen records.
See [versions, repairs and parallel integration](references/evidence.md).
For a parked literature dispute or interrupted statement turn use
[bounded recovery](references/returns.md#parked-literature-and-author-recovery).

Report execution state, mathematical verdict and human review separately. A
stopped executor is not still running. Preserve original-proof judgments after
repair. A green compiler, different proof or fluent back-translation does not
establish manuscript correctness. Literature claims remain bounded by sources.

Publish the bound report.html, lean-project.zip, verification.zip,
REPRODUCE.md and release.json with `./mpv export RUN --output NEW_DIRECTORY`.
Keep correspondence, source registry, assessment, change impact, metrics and
reproduction receipts available in the evidence. Label interim snapshots separately.
The same reader must expose graphs, original/Lean navigation, code structure,
citation/novelty results and structured review/repair records without a server.
Synthetic workers test control flow and cannot obtain mathematical acceptance.
The current [specification audit](../../../docs/SPEC-AUDIT.md) separates
implemented gates, exercised tests, Agent judgments and deployment conditions.

## Repair batches

Use [repair and review assignments](references/returns.md) when a batch is returned.
Let the controller group and track issues. Choose mathematical repairs freely
within the assignment and keep unresolved objections visible.
