# Complete paper formalization: fixed mission

Use for an entire paper unless the user selects a narrower scope. Prioritize
mathematical correctness and complete source coverage through final integration.

## Source and infrastructure

Apply [intake and inventory](intake-and-dependency-graph.md) to the entire
authoritative source. Include every definition, result, construction, witness,
substantive example, operative prose claim and proof-only fact. Each numbered
item needs a public source-facing declaration. An unnumbered internal fact can
be inlined with its exact owning declaration.

Assign stable source IDs and distinguish statement dependencies from proof
dependencies. Freeze the whole inventory and graph, obtain an independent
review of their coverage and edges, and select that reviewed revision before
dispatching [interface or proof jobs](workflow-tools.md#pin-the-work).
Then assign the [citation and contribution checks](parallel-formalization.md#run-citation-and-contribution-checks-in-parallel)
to a separate Agent alongside formalization.

Plan reusable definitions and APIs, foundational lemmas, paper constructions
and source-facing wrappers. Use [Lean library lookup](lean-retrieval.md) for
pinned libraries and registered prior formalizations. Classify each component
as `new`, `adapted` or `reused`, with its actual type, correspondence and
any origin/version. Keep source-specific
semantics in the owning task. Promote broadly useful proved and audited
results to the common base with narrow imports.

## Shared models and interface batches

Start [Step 3](lean-development.md#step-3-definitions-and-statements) with
the shared models and key definitions and their prerequisites. Review them
together against the source and the same frozen Lean project so that branches
use consistent objects, operations, constructions and conventions. Record
an accepted interface and the exact source ID to Lean declaration mapping for
each node in the group. When a construction needs a proved property, follow
its dependency edge and check the required proof as soon as its own interface
and prerequisites are ready.

Translate the remaining interfaces in dependency-ordered batches. Freeze
each candidate with its source ID, declaration mapping, actual Lean types
and definition bodies where applicable, and current prerequisite receipts.
Use the [interface checks](interface-tools.md) to independently back-translate
and compare that frozen candidate against the source. Save the resulting
assessment for each node.

Generate `source_items` and `nodes` from the same bindings. After interface
repairs, recheck both views and the construction and helper ownership in the
graph. Inspect the actual [review judgments and proof cards](report-format.md#native-semantic-review-and-live-proof-cards).
Resolve weaker or stronger Lean interfaces in the declarations and verify the
updated types and model. Use [impact review](revision-review.md) to recheck
the dependent interfaces and proofs against the revised version.

## Proof work by node

Start a [Step 4 proof job](lean-development.md#step-4-proof-formalization)
once its own current interface is accepted and every proof prerequisite
has a usable receipt. Use [the proof handoff check](interface-tools.md#check-the-proof-handoff-and-completion)
to bind the exact interface and prerequisites at take and completion. Ready
proofs can proceed while independent interface batches are in review. Use
[native coordination](parallel-formalization.md) where the graph allows
independent work.

Account for the substantive arguments and dependencies of every written
proof, including proofs whose Lean versions use permitted different routes.
Map substantive steps to checked Lean fragments and obtain
[independent review of the written argument and Lean route](proof-tools.md#independently-review-the-original-and-the-lean-route).

## Errors and continued research

Investigate the smallest failing inference, then develop a counterexample,
missing premise or proof repair as appropriate. Follow the
[refutation and correction rules](lean-development.md#repair-from-evidence-and-keep-interfaces-stable).
Keep `refuted_as_printed` and verified corrections separate and recompute
downstream impact. Resolve repeated failures by revisiting the proof method or
prerequisites. Continue unaffected branches and record any unresolved
mathematical obstruction with its exact scope.

## Sustained execution

Checkpoint the source, typed graph and work frontier, worker ownership,
diagnostics, new lemmas, failed approaches, open obligations and next actions.
Resume the exact task and source version. Continue across checkpoints within the
user's actual limits. Use Goal mode when the user activates it for this task.

## Final acceptance and required delivery

Freeze one integrated Lean project snapshot for the whole-paper decision.
Bind the final source ID to Lean mappings, interface and proof evidence,
per-use citation and contribution evidence, check plan and reviews to that
snapshot and the current reviewed graph. Use
[Step 5](lean-verification.md#step-5-checks-and-review) on every local module,
including private or unused declarations. Complete the current mathematical
and Lean/source reviews and the fresh
[whole-report review](report-format.md#step-6-acceptance) on that evidence.
Use isolated negative gate fixtures with the scope described in the
[Lean check guide](lean-verification.md). When the integrated snapshot
changes, [recheck the affected work](revision-review.md) and revalidate
eligible existing receipts against the new snapshot before carrying them
forward.

Use [Step 7](report-format.md#step-7-delivery) to deliver the full pinned Lean
project, complete correspondence and offline report. Show proof dependency
structure, reused and new infrastructure, source defects and verified
corrections with their evidence. Record full original formalization, corrected
coverage, source-proof correctness and human review separately.
