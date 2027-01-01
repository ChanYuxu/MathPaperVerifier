# Evidence-driven Verifier workflow

Run these commands as `python3 scripts/research.py <command> RUN …` from the
owning repository. Continue to use the stage tools for their actual checks.
Codex decides mathematics, proof strategy, reuse, worktree boundaries and
what to fix after an independent review.

## Pin the work

1. Use Step 1 to freeze the authorized input and scope. Save the Step 2
   inventory as a checkpoint as described in [inventory tools](inventory-tools.md).
2. Use `workflow-select RUN --graph GRAPH --session SESSION`. This runs the
   source graph checks and records the exact selection. Review the graph
   independently through the `graph-review` job. A matching previously saved
   review can already satisfy that job.
3. Use `workflow-status RUN` to see the current frontier and per-step counts.
   `--job JOB` shows the version, prerequisite receipts and missing graph
   dependencies for one job. Use `--all` for the full queue when needed.
   In `observed` mode the same view can inspect a historical checkpoint
   without changing it. Adopt a historical run only when resuming authorized
   work on its exact source and scope.
4. Once the necessary proofs and handoffs are ready, freeze the integrated
   Step 5 draft and select it with
   `workflow-select RUN --draft DRAFT --expect REVISION --session SESSION`.
   Read `selection.revision` from the current status. This changes the
   Step 5–7 selection while leaving live claims on the same graph intact.
   When the source graph changes, compare it with `graph-impact` first and
   select the new graph with `--graph NEW_GRAPH --expect REVISION`.
   A different graph requires version-bound review.

## Claim and complete

```sh
python3 scripts/research.py workflow-status "$RUN" --job "$JOB"
python3 scripts/research.py workflow-claim "$RUN" --job "$JOB" --version "$VERSION" --session "$SESSION"
```

Use the returned `claim.id` as `--claim ID` on the evidence-producing command.
Use the actual session ID of the person or Agent whose receipt the command
records. The program takes the claim off the queue when it commits the receipt.
Draft checkpoints, review packets, back-translations, audit commands and branch
baselines retain their existing inputs and outputs.

| Job | Command that commits it |
| --- | --- |
| `graph-review` | `review` of the frozen graph with the actual independent reviewer ID |
| `statement:NODE` | `interface-prepare`. For types, dependencies and bodies see [Step 3](interface-tools.md) |
| `statement-review:NODE` | `interface-accept` after the independent back-translation and semantic review |
| `proof:NODE` | `interface-check --stage take` checks the claim and keeps it active. Use the same claim on `--stage complete` with the take receipt |
| `proof-handoff:NODE` | `proof-handoff --stage direct` or `--stage after`. Supply one `--claim` per covered node when handing off a reviewed branch. See [Step 4](proof-tools.md) |
| `check-plan`, `check-run`, `check-review` | `lean-check-plan`, `lean-check-run`, `lean-check-handoff` respectively. Use the frozen inputs and [Step 5 tools](check-tools.md) |
| `final-review` | `review` of the Step 6 subject with the structured acceptance review and its actual independent reviewer ID |
| `acceptance`, `delivery` | `acceptance-check --save` with the selected review, then `deliver --lean-zip` as required. Use the [acceptance](acceptance-tools.md) and [delivery](delivery-tools.md) evidence |

For a failed review or check, inspect the returned receipt and replan from
the updated frontier. If a completed interface, proof or report needs revision,
use `workflow-claim --redo` for a job whose detail has `redo: true`. On a
replacement proof receipt, dependent proof jobs are re-evaluated from their
own prerequisite IDs. On a changed interface, follow the affected statement
and proof edges. A proof handoff or draft that refers to superseded receipts
needs a current replacement.

## Recovery

- Claims expire after an hour by default. `--lease-seconds SECONDS` configures
  the lease, and `workflow-renew RUN --claim ID --session SESSION` extends a
  current claim. For a long deterministic command, set enough time or renew
  while it runs. The lease is renewable and independent of time or token budgets.
- On an unavailable job, check its current version and continue independent
  ready work. Use `workflow-release RUN --claim ID --session SESSION` when
  abandoning an attempt. Expired or stale claims leave the current frontier
  and cannot publish a new domain receipt. Auxiliary logs and checkpoints
  remain available for diagnosis.
- On a selection conflict, reread the current selection and re-evaluate the
  intended scope. Recover from a lost command response by checking the job
  and its receipt in `workflow-status`. Review and acceptance retain their
  version-bound requirements. A queued or claimed job carries no correctness
  or completion verdict.

The live dependency graph shows the next useful action. The review page shows
ready or claimed work and steps waiting for prerequisites. Preserve separate
records for actual executing processes, Lean coverage, independent mathematical
review, the acceptance verdict and human approval.
