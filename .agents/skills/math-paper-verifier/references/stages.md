# Three execution phases and seven verification steps

Load this reference when selecting an entry point, resuming work, importing Lean,
or exporting. Mathematical workers receive only their role and selected inputs.

## Choose a boundary

| User request | Input and launch | Inspect before claiming success |
|---|---|---|
| Whole paper from scratch | Managed blank scaffold, exact manuscript, `fresh_manuscript: true`, `execution: "pipelined"`. Defaults request a continuous writer and full verification. | A new directory. No historical project, inherited review or cross-paper model thread. |
| Author first | Same, `execution: "sequential"` for ordered stages. Stop with `--until formalization` for an independent handoff. | `pipeline.checkpoints.formalization` and `candidate.zip`. Partial means incomplete. Candidate complete is machine coverage of provisional anchors only. |
| Audit an existing project | Supply exact manuscript plus `lean_project`, `execution: "external"`, `trust_project_build: true` only after the operator authorizes running this Lake code. Omit fresh, previous version and handoff. | Initial catalogue, submitted and relocated manifests, declaration ranges, coverage and subsequent source changes. No review or acceptance transfers from that project. |
| Verification checkpoint | Pass `--until verification` to start or resume. | Read the assessment, per-item findings and proof-route decisions. A reached checkpoint may have unresolved findings. |
| Publish without doing the math again | `./mpv publish RUN` on the paused verification checkpoint. | Only the Step 7 delivery job may remain. The checked draft, project, policies and versions must still match. |
| Review a previous edition or challenge | Use an explicit native baseline. For an objection use the workbench's selected node and state whether it is a challenge, repair or supplement. | New scope, immutable parent binding and current independent judgments on that node. Keep original proof and repair outcomes separate. |
| Browse or discuss | `./mpv web --port 0 [--include RUN]` or `./mpv serve RUN --port 0`. | The browser operates on localhost. A question or annotation cannot change any verification result. An older unplanned task is read-only in the workbench. |

If no stopping point is requested, run through delivery. The Web form first
freezes the edition and shows the plan. A launch from the form runs the same
controller as the Python or Skill entry point. Do not run a second executor to
keep a live page open. Local Codex CLI identity and quotas follow the process
launching the task. Do not put credentials in a request, ZIP or report.

## Evidence at each phase

1. The controller prepares `graphs/initial.json` before dispatch. A lead author
   reviews the reference-only hints once and writes `backbone-review.json` using
   the pinned version, main IDs, edge adjustments and notes. Use the supplied
   incremental compiler. The controller reads exact `-- mpv:node @label:LABEL` markers.
   Submit `candidate-map.json` for additional navigation or explicit exceptions only. Work on
   all substantial claims, prose definitions, constructions and proofs, even
   if absent from the preliminary graph. A missing primary map, open return,
   unaccounted declaration, failed build or graph cycle cannot clear that boundary.
2. Source readers, Lean-only translation, formal reviewers and literature work
   have different inputs. The program schedules these roles when evidence is
   ready, joins independent reviews and verifies all seven-step obligations.
   New or changed mathematics returns to its author. Invalidation suppresses
   stale claims while checking the exact affected evidence. A resumed session
   is not a new independent reviewer.
3. The live page is available from creation. Formal release uses the checked
   report and assessed source. `./mpv verify RUN` checks bindings. Use
   `./mpv export RUN --output NEW_DIRECTORY` only after the browser and archive
   checks have succeeded. Deliver report.html, lean-project.zip, verification.zip,
   REPRODUCE.md and release.json together. `./mpv snapshot RUN --output NEW_DIRECTORY`
   emits snapshot.html, snapshot.json, the initial candidate.zip if available and review-source.zip when an audited working version matches the visible source. It makes
   no release claim. Do not publish the task directory. For read-only observation,
   a historical page index or a trusted ZIP rebuild see [diagnostics](diagnostics.md).

## Source and literature choices

Use TeX by default. The frozen files and exact passages establish source identity.
TeX counters are hints. A separate disposable render recovers auxiliary labels,
page navigation and a PDF for reading. A preview failure leaves TeX review open
for work. If the operator designates a PDF, use `source_mode: "edition"` and
the specified `pdf`, or use a PDF entrypoint for a PDF-only manuscript. The
program then requires page coverage and independent edition evidence.

For `novelty_mode: "research"`, the independent research role searches public
sources, compares identified earlier results, and states limits. Keep the
documentary search separate from the proof of the manuscript. Do not turn a
qualitative resemblance into a proved implication. For `"formal"`, or when
claiming a formal reduction or strict extension in either mode, require the
isolated Lean bridge and its full receipt. Each operative citation use retains
its own applicability, assumptions and Lean evidence. Missing evidence stays open.

## Failure and cost

Keep status, timing, original and corrected proof judgments, verification
verdict, publication and human review separate. Before retrying, inspect the
job, latest bound artifact, diagnostics and pending instructions. Check for an
active executor. Resume a stopped run with the same controller only. A changed
release requires a new epoch or an explicit baseline. Exporting and resuming
are separate operations. Never replace a failed proof with a placeholder.
Use `./mpv timings RUN` for overlap, worker time, compilation and retry evidence.
When one partition has already returned a statement batch, let the scheduler
join the remaining peers and defer its new dependent proof calls. Keep
unrelated work moving. The merged diagnosis identifies mathematical items.
Use the normal role checks after repair. Never infer that an affected task
needs another model call from the dependency graph alone.
Cache input is part of input. Missing counts are unknown. Distinguish worker
time, active wall time and elapsed time including interruptions.
