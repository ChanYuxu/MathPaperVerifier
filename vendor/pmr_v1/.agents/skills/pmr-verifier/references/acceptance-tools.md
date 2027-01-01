# Step 6 acceptance tools

Use the exact report returned by [Step 5](check-tools.md#freeze-the-step-6-subject).
Resolve the remaining evidence gaps and freeze any revised report before
requesting a fresh independent review.

## Bind the current and prior editions

By default the comparison uses the last earlier export in the run whose
revision review cleared. The subject's freeze event fixes that choice,
including reports created by `lean-check-handoff`. A first edition has
`no_baseline`.

For a specifically chosen prior report, including a previous manuscript in
another run, record the baseline before freezing the report draft.

```sh
python3 scripts/research.py acceptance-baseline "$RUN" --subject "$OLD_REPORT" --baseline-run "$OLD_RUN"
```

Set `revision_baseline_artifact` in the draft to the returned ID. Omit
`--baseline-run` for a prior report in the same run. Preflight, the review
packet and acceptance use that binding. Keep the prior run accessible while
checking this revision. A different baseline requires a new report subject
and current impact review. For work planning before the report exists, use
[change impact](revision-review.md).

## Independently review the current report

```sh
python3 scripts/research.py preflight "$RUN" --subject "$REPORT" --phase final
python3 scripts/research.py review-packet "$RUN" --subject "$REPORT" > acceptance-review-packet.json
```

Read the preflight diagnostics even when it exits 2. A valid frozen report
with open gates can still receive an interim acceptance receipt.

Read the full current report, its Step 5 check and review artifacts, and any
required prior edition. The independent Agent examines whether the summary
and limits follow from the checked work. Reuse the actual Step 5 decisions on
definitions, statements and proofs. Follow up on discrepancies in the
responsible phase.

Return the standard review fields and an `acceptance_review` object. Set
`evidence_sha256` to the packet's `acceptance_review.sha256`. Copy the exact
`node_ids`. Under `checks`, give each packet check ID a `decision` and a
specific `reason`. Supported check IDs come from the packet. Use `consistent`
for a clear check, `issue` for a problem and `unresolved` for incomplete
evidence. A blocking check takes a `needs_work` or `inconclusive` verdict.
For a revision, include the exact
[impact decisions](report-format.md#revision-evidence) as well.

Save the complete original review with `review RUN --subject REPORT --file
REVIEW.json --session REVIEWER`. Repeat `--evidence-artifact ID` for the
IDs in `evidence_hashes`. This reviewer is independent of the proof authors,
the report producer and the Step 5 reviewer. If the program rejects the
contract before saving, preserve the original output and have the same Agent
correct the format. A new registered review requires a fresh native session.

## Evaluate and freeze the decision

```sh
python3 scripts/research.py acceptance-check "$RUN" --subject "$REPORT" --review "$REVIEW" --save
```

The command checks the exact report, evidence, review coverage and impact
digest. Omit `--save` for a read-only assessment. Omit `--review` to record
the evidence with the final review pending. `--session` takes an actual
native ID when the environment supplies none.

Read `status`, `assessment` and `return_to`. An `interim` receipt is a
successfully evaluated incomplete result. It records which gates are open.
`accepted` means the frozen request passed its applicable gates. The
assessment reports strict formalization, written-proof support, route
correspondence and human review separately. Required original proofs need
both sound original reasoning within the requested scope and actual Lean
route evidence. Supporting results retain their Lean checks.

`completed_with_findings` closes the frozen scope with confirmed manuscript
findings. The disposition retains the original negative evidence and the
affected paths. See [checked findings](manuscript-evidence-tools.md#steps-46-evidence-of-a-defect).

Use the reported findings and affected IDs to return to Steps 2–5 or get a
current final review. Correct a malformed or missing binding before retrying.
Use the saved receipt's `id` for [Step 7 delivery](delivery-tools.md).
