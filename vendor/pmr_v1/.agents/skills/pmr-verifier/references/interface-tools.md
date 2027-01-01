# Verifier Step 3 interface checks and proof handoff

Start from a structurally checked Step 2 graph and its independent passed
review. Use the repository's record tool from its root. Use the pinned Lean
task and native sessions. Code, review and handoff records bind to the
current frozen graph and source.

## Select ready work

```sh
python3 scripts/research.py interface-ready "$RUN" --graph "$GRAPH" --graph-review "$GRAPH_REVIEW"
```

Read `translation_ready` and `proof_ready`. Each node has a `statement` record
and, for propositions, a `proof` record. Inspect `missing` for the prerequisite
node and dimension and `prerequisites` for the current evidence IDs.
`translation_ready` includes candidates marked `needs_review` when their
prerequisites are current. Use the recorded review to revise the candidate or
resolve the review finding. An old approval becomes stale when its
prerequisite records change. Keep other
branches moving. Return missing source items or edges to
[Step 2](inventory-tools.md). Definitions go to Step 5 after interface review.

## Check and freeze a Lean interface

Use the actual source, including inherited definitions and conditions.
Preserve the objects, binders, premises, conclusion and required mathematical
construction. Check actual library types and instances. Keep the paper-facing
declaration and a proved bridge for a changed representation. A proposition
awaiting proof can be a `def spec_ID : Prop := ...` or a parameterized
definition returning `Prop`. Preserve printed premises even when a stronger
internal result can supply a proof. Inspect encodings that make hypotheses
vacuous or store the target conclusion. Use actual definitions and proved dependencies.

Check elaboration in the pinned project. Archive the current source root
with `checkpoint --file` and record an actual
[Lean catalogue](lean-verification.md#step-5-checks-and-review) using
`command --kind lean-dependency-audit` and the bundled extractor. Bind all
Lean, configuration and pin files plus the Python extractor and Lean template.
Freeze the unmodified command stdout as the catalogue checkpoint.
Inspect imported targets and dependencies with `--inspect Full.name`.

For a project with one Lean source file, the complete invocation looks like
this. Add a `--bind` for every other source and pin file in the audited tree.

```sh
python3 scripts/research.py command "$RUN" --cwd "$LEAN_ROOT" --timeout 900 \
  --kind lean-dependency-audit --bind "$LEAN_ROOT/Main.lean" \
  --bind "$LEAN_ROOT/lakefile.toml" --bind "$LEAN_ROOT/lean-toolchain" \
  --bind "$LEAN_ROOT/lake-manifest.json" --bind "$PWD/scripts/lean_environment_audit.py" \
  --bind "$PWD/scripts/lean_environment_audit.lean.in" -- \
  python3 "$PWD/scripts/lean_environment_audit.py" "$LEAN_ROOT" Main
python3 scripts/research.py checkpoint "$RUN" --file "$RUN/commands/$AUDIT_COMMAND/stdout.txt"
```

```sh
python3 scripts/research.py interface-prepare "$RUN" --graph "$GRAPH" \
  --graph-review "$GRAPH_REVIEW" --node "$NODE" --declaration Paper.spec_ID \
  --project "$PROJECT" --catalogue "$CATALOGUE" --audit "$AUDIT_COMMAND"
```

Use the checkpoint IDs for `PROJECT` and `CATALOGUE`, and the command receipt
ID for `AUDIT_COMMAND`. Repeat `--declaration` for all mapped source-facing
declarations. Keep that order for Step 4. The response gives the interface
`id` and SHA-256. It binds the real types, definition bodies or constructors,
the local declarations they use, imports, pins, source spans and current
prerequisite records through the exact archived sources and audit.
Use the actual session ID with `--session` when `CODEX_THREAD_ID` is unavailable.

On exit 2, read `error`. Resolve missing prerequisites, an unavailable
declaration, invalid proof assumptions or a stale audit. Rebuild and re-audit
the correct snapshot if the Lean files or pins changed. Save a new candidate
when revising the interface.

## Back-translate and compare independently

```sh
python3 scripts/research.py interface-backtranslate "$RUN" --subject "$INTERFACE"
```

Give that Lean-only output to a fresh back-translator. The packet includes
checked type fingerprints, the frozen Lean statement or definition source
and the immediate local definitions it references. Lengthy compiled type
expansions are available on the same subject with `--expanded-type LEAN_NAME`.
Keep the paper, intended paraphrase and forward translation rationale out
of this packet. For a declaration that matters to the meaning, query
`interface-backtranslate` for the same subject with `--dependency LEAN_NAME`.
The packet lists the available names under `inspectable_dependencies`. If an
imported declaration is unavailable and necessary, include it with
`--inspect` in the Lean audit and freeze the enriched candidate.
The back-translator writes the actual mathematical statement or
definition in natural language, exposing objects, quantifiers, hypotheses,
relationships and constructions. Record ambiguous Lean terminology explicitly.
Save the actual output as a checkpoint with that agent's real session ID.
The JSON contains `interface_sha256` from the packet and `translations`, an
object mapping every name in `targets` to its natural-language restatement.

Then give a different fresh Agent the frozen source, actual Lean and the
back-translation using `review-packet RUN --subject INTERFACE --evidence-artifact TRANSLATION`.
Ask for two independent comparisons. Check the original against actual Lean
directly, then check the original against the natural-language restatement
and confirm that the restatement itself follows the Lean. Check object
domains, assumptions, quantifier order, both implications where applicable,
construction and witnesses. Give the specific disagreement or uncertainty
and its source/Lean location when an item cannot be confirmed.

The usual review JSON contains `subject_sha256`, `evidence_hashes`, `verdict`,
`summary`, `checked_items` and `issues`. Add `interface_review.direct` and
`interface_review.round_trip`, each a `decision` of `consistent`,
`different` or `unresolved` with a substantive `reason`. Register the actual
returned review with every mapped declaration name in `checked_items` for a
passing verdict. Use
`review`, the native reviewer ID and the same
`--evidence-artifact TRANSLATION`.
One independent Step 3 reviewer may cover distinct nodes within one frozen
graph. Record each exact subject and its own decisions. A revised candidate
with changed source scope or Lean interface requires a fresh reviewer.

```sh
python3 scripts/research.py interface-accept "$RUN" --subject "$INTERFACE" \
  --translation "$TRANSLATION" --review "$INTERFACE_REVIEW"
```

The program checks the bindings and that the forward author, back-translator
and reviewer are distinct. `status: accepted` requires a passed independent
review and both decisions consistent. `status: needs_review` preserves the
review without unlocking the interface. The returned `id` is the assessment
ID. On exit 2, correct a missing or stale evidence binding. On a mathematical
mismatch or uncertainty, resolve it from the original and actual Lean,
freeze any revised candidate and repeat the independent checks.

## Carry forward an unchanged reviewed interface

When prerequisite receipts change before you can record an independent
assessment, freeze the current candidate and keep the actual review bound to
the candidate the reviewer received. Then use the current statement-review
claim to accept the current candidate with the original artifacts.

```sh
python3 scripts/research.py interface-accept "$RUN" --subject "$INTERFACE" \
  --translation "$PRIOR_TRANSLATION" --review "$PRIOR_REVIEW" \
  --reuse-unchanged-review --claim "$CLAIM" --session "$SESSION"
```

The program checks both independent decisions and the exact reviewed target,
immutable source scope, actual Lean types and definition bodies, retained
imports, and current prerequisites. The receipt retains the earlier
`review_subject` alongside the current candidate. If an original judgment did
not pass, or any relevant source or Lean evidence changed, obtain a fresh
independent review of the current candidate.

When Step 2 produces a revised graph for the same frozen intake, prepare the
candidate on that graph with the current audit. If the statement review
already passed on the prior graph, use the exact earlier assessment.

```sh
python3 scripts/research.py interface-rebind "$RUN" --subject "$INTERFACE" \
  --previous "$PRIOR_ASSESSMENT"
```

The new receipt links to the previous assessment and the original independent
review and translation. The program compares the exact statement, registered
clauses, definitions and transitive statement dependencies. It also rechecks
the Lean declaration identities, types, definition bodies and imports against
the current audit. In a managed workflow pass the current statement-review
`--claim`. Resolve changed evidence with the usual independent review.

For several eligible nodes, select the current reviewed graph and use one
audit in graph order. The command obtains the current statement and review
claims as each node becomes ready. It keeps accepted nodes distinct from
pending nodes and gives the reason for each pending entry.
For a newer Lean snapshot on the current source graph, pass the same graph
and review as the old and the current pair. The command checks every retained
import fingerprint and each reachable declaration, and permits a removed
unused import when the current compiler audit still confirms these identities.

```sh
python3 scripts/research.py interface-rebind-ready "$RUN" \
  --previous-graph "$OLD_GRAPH" --previous-review "$OLD_GRAPH_REVIEW" \
  --graph "$GRAPH" --graph-review "$GRAPH_REVIEW" \
  --project "$PROJECT" --catalogue "$CATALOGUE" --audit "$AUDIT_COMMAND"
```

## Check the proof handoff and completion

Before starting Step 4, use the current project checkpoint and its current
catalogue in the following command. The outcome records the handoff ID.

```sh
python3 scripts/research.py interface-check "$RUN" --stage take --subject "$ACCEPTANCE" \
  --project "$PROJECT" --catalogue "$CATALOGUE" --audit "$AUDIT_COMMAND"
```

At completion, archive and audit the updated Lean source again. Add
`--compare Paper.spec_ID Paper.result` to the actual
`lean_environment_audit.py` invocation for every frozen interface and proof
pair with different names. Lean compares the actual proof type with the
frozen statement, including arguments of a parameterized specification.
Register the new output and receipt as above, then check completion.

```sh
python3 scripts/research.py interface-check "$RUN" --stage complete --subject "$ACCEPTANCE" \
  --take "$TAKE" --proof Paper.result \
  --project "$PROJECT" --catalogue "$CATALOGUE" --audit "$AUDIT_COMMAND"
```

Repeat `--proof` in the order of the frozen declarations. The checks compare
the actual interface types, definitions, relevant declarations and pinned
environment to the freeze. They require usable, pinned prerequisites and
Lean evidence of the target comparison before saving a proof completion.
On exit 2, follow the named changes or missing records. Restore the exact
interface or return to Step 3 to revise and review it. Return to Step 2 if
the source graph changed. Re-audit and retry when the problem is a stale
catalogue or a missing comparison. For scoped steps, branch baselines and the
handoff, use the [Step 4 proof evidence](proof-tools.md).

Set `source_graph_artifact` in the final report to the reviewed Step 2 graph.
The report binds final Lean mappings and checks to that graph. The workbench
shows interface code and reviewed semantics separately from proof code,
compilation and proof correspondence. Expand the interface review to read
the actual back-translation and independent decisions.
