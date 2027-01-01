# Reading, technical recovery and benchmark boundaries

The normal interfaces remain `./mpv web`, `./mpv plan`, `./mpv start` and
`./mpv resume`. Use the matching release for a live controller. A later
read-only viewer may inspect earlier receipts without changing them.

## Observe and verify a candidate

```sh
./mpv serve "$RUN" --observe-only --port 0
./mpv snapshot "$RUN" --output "$NEW_SNAPSHOT"
PYTHONPATH=src .venv/bin/python scripts/check_candidate_snapshot.py "$RUN" "$NEW_CHECK"
# Only when the selected snapshot contains review-source.zip
.venv/bin/python scripts/check_review_source.py "$RUN" "$NEW_SNAPSHOT" auto "$REVIEW_CHECK" --relocate
PYTHONPATH=src .venv/bin/python scripts/measure_pipeline.py "$RUN"
```

The first two commands may also use `--refresh-navigation` for a trusted
historical TeX build. The check renders in a temporary location. A different
manuscript, PDF hash or page hash prevents adoption of any regenerated index.
A nearby line is explicitly approximate. The source remains available.
Compiler ranges identify declarations. A definition can embody an equivalence
without providing a separate proof range. The reader labels this fallback.

Use a fresh directory outside the run and snapshot for each check. The
review diagnostic resolves the audit from the archive, verifies the ledger,
mapping, step and certificate identity, rebuilds the actual source and
replays the kernel. For an older snapshot supply the explicit matching
attempt in place of `auto`. Inspect `diagnostic.json`, `relocation.json` and
the distinct input and rebuilt archive hashes. Only the latter names the
optional `review-relocatable.zip`. This local test does not assert portability
on a second machine, a source verdict or a delivery.

A provisional reader may display `candidate_steps` when the source ID
exists, one author marker resolves and the span lies within a compiled
theorem. Both directions of navigation use that span. No provisional
position goes into the approved proof-step ledger. Successful fresh Lean
checks can also return `marker_review`, a bounded hint about markup. Its
presence or absence never changes the check result. A theorem supporting
a step still needs the ordinary statement and route review.

Run the third command only on a trusted native project. It executes Lake and
Lean. It verifies the working ZIP against the candidate manifest, builds it
twice, compares every indexed declaration and checks kernel replay. It uses the
pinned local dependencies. The diagnostic records every omitted non-project
file and deliberately carries no acceptance or portability claim.

Source reviews have distinct mathematical and transport obligations. The
change preflight covers new and edited proof steps as well as removed witnesses.
The independent reviewer sees source positions of selected checks. An
unrelated locus warrants inspection. The program cannot choose the witness.
Changed literature inputs reopen the associated decisions. Archived material
can prevent repeated downloads. It cannot certify applicability or novelty.

## Recover a scoped adjudication

This path is specific to an archived scoped judge whose local work is complete,
whose explicit response requests an inventory repair, and whose full ledger
could not be assembled by the affected controller. It never recovers a pass.
The script requires the original frozen issue IDs, actual native session, all
preflight answers, sealed current inputs, complete reconstructed census,
registry site and one verified revision route. It rejects unresolved findings,
tampering and a second recovery. An ordinary failure requires investigation.

Use a trusted checkout matching the original execution. Set `TRUSTED` to that
checkout and `COMPAT` to a new directory under the experiment. The first
command replays without writing to the run. The second stages a trusted copy
with exactly the adjudication adapter and the previous-repair guard updated.
The third prepares a fresh sibling execution directory. None starts a model.

```sh
PY="$PWD/.venv/bin/python"
PYTHONPATH=src "$PY" scripts/recover_graph_return.py "$RUN"
PYTHONPATH=src "$PY" scripts/recover_graph_return.py "$RUN" --prepare-controller "$TRUSTED" "$COMPAT"
PYTHONPATH="$COMPAT/src" "$PY" "$COMPAT/scripts/recover_graph_return.py" "$RUN" --new-run "$CONTINUATION"
"$PY" "$COMPAT/run.py" verify "$CONTINUATION"
```

Continue only a previously authorized task with the same request and runtime.

```sh
"$PY" "$COMPAT/run.py" resume "$CONTINUATION"
```

The original run stays blocked. The sibling retains its ledger, attempts, raw
return, issue identity, source evidence and candidate. Its new controller,
previous bindings and changes are recorded. The sole automatic outcome is to
request repair. The graph review must be repeated in full by a fresh judge.
No old approval is issued for the repaired graph. The controller retains
the adjudicated site guard. A repeated unresolved defect cannot loop forever.

## Compare performance

The report records wall time from the first dispatch, known suspension,
inter-epoch recovery gaps, compiler feedback and published usage. Do not sum
parallel phases. Separate cached input, uncached input and output. Counters
may be missing on an interrupted CLI. The startup interval ends at the first
visible action and includes initialization and reasoning. A network timeout
retry, a service rate limit, a Lean diagnostic and a mathematical return are
four different observations. Never subtract their counts from wall time.

A continuation remains one interrupted experiment with the original request
and its total observed cost. Keep the first candidate time, time to independent
verification, release time and any missing final milestones separate.

## Late registration and written review

Release 0.13.2 checks the immutable primary project when the existing
working turn would be skipped solely because the primary had no index.
Only a fresh pipelined request can take this path, and only before graph
approval. It checks intake, session, primary attempt, all retained Lean
sources and current register. A projected index contains the author's own
markers. `unfinished-source.json` records the reason and outstanding local
names and steps. The editable copy is matched again before seeding. The
author must submit a candidate. Final cross-version adoption still checks
statements, dependencies and exact proof records separately.

The written reviewer receives a numbered list of source items and steps,
with an optional equivalent expanded representation. Run
`./mpv preflight-review-candidate WORK RELATIVE_ANSWER` inside the controller
checkout or use the exact command array in the assignment. Repeated, missing,
foreign or stale assignments fail locally. The check never assigns judgments
or suppresses an adverse observation. An incomplete early batch gives no
credit. Its items must be checked in the later proof review.

The reader distinguishes a received preliminary opinion from a final
route review. A running author no longer implies five running checks.
In `scripts/measure_pipeline.py`, `failed` counts only failed compiler
executions. `clean_build_unready` is a subset of successful compiler exits.
A rejected ledger and source edits during compilation are separate signals.
The timing projection reports an unknown exit if an old failure lacks
sufficient evidence. Neither diagnostics nor draft progress affect acceptance.

## Bounded stops and author continuity in 0.13.3

A submitted historical comparison can have a genuine unresolved question.
The scheduler checks the native log, previous return, four current receipts,
every requested row, mapped findings and every dispute decision before
parking `final_review/literature`. This is a scheduling exception only.
The job stays blocked. At quiescence the run stops without publication.
A restart rechecks the hold against its exact inputs. Invalid provenance
or incomplete coverage cannot enable the exception. `verify` reports
integrity and whether an acceptance receipt exists as separate facts.

For a stopped statement batch, the same author may receive only its previous
Lean source differences and compact index for the exact assignment. The
controller checks the interrupted process, author continuation, edition,
input hashes, evidence plan and original template. It imports no configuration,
commands, responses, compiled files or approvals. The author decides whether
to adopt text and must submit again. Working previews are disabled on
read-only historical tasks and never become sealed evidence. A dedicated
local observer can show current editing activity with explicit draft labels.

The release-specific operator script `scripts/recover_literature_hold.py RUN`
checks a historical stop without launching a model. Its optional sibling
migration works only with the exact two reviewed 0.13.0 controller hashes.
The source, original adverse decision, worker identities and previous costs
remain unchanged. New controllers need no migration script. Do not present
a recovered execution as a separate cold benchmark.

## Reading a recovered run

Use this only when the original interrupted process logs stayed in their
earlier sibling directories. Supply the most recent parent first.

```sh
.venv/bin/python scripts/measure_pipeline.py "$RUN" --prior "$RETURN1" --prior "$ORIGINAL"
```

The measurement tool checks each request, source, controller transition,
recovery receipt and historical attempt identity before looking up any
missing failed or interrupted log. A supplied mismatch is an error. Omitting
a parent leaves those logs unobserved. No evidence is imported into the run.
Use `rework.cases` to see the requested mathematical items and counts of
affected tasks. Use the repeat-call totals for actual redispatch. A held
model call is neither a failed proof nor a measured time saving.

In the reader, open 核查记录 → 历次局部修订. Each entry names the mathematical
items when that scope was recorded. Its links show the current manuscript
mapping. Earlier decisions stay bound to the original version.
