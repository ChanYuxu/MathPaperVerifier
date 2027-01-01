# Step 4 proof evidence

Start with the reviewed Step 2 graph, the accepted Step 3 interfaces and the
already proved prerequisites. Use [interface checks](interface-tools.md#check-the-proof-handoff-and-completion)
at take and completion. These commands read actual audited Lean and frozen
files. Use the current record tool from the repository root. `--session` uses the
actual native Agent or thread ID when it is supplied explicitly.

## Assign a proof branch

The coordinator freezes the branch before a worker edits its assigned files.
For each independent branch, archive the starting Lean tree and use the
catalogue and audit of that exact tree. Pass each assigned proof ID and each
owned project-relative file separately. Include files the branch is authorized
to add or delete.

```sh
python3 scripts/research.py proof-branch "$RUN" --graph "$GRAPH" --graph-review "$GRAPH_REVIEW" \
  --project "$BASE" --catalogue "$BASE_CATALOGUE" --audit "$BASE_AUDIT" \
  --node "$NODE" --allow-file Formalization/Proof.lean
```

The returned `id` freezes the baseline, file ownership, accepted interfaces
and external prerequisite receipts. Proofs assigned to the same branch can
unlock one another in graph order. Use the returned ID as `--branch` on
`interface-check --stage take`. The completion receipt inherits it. For a proof
developed directly on the main tree, use the take and complete commands without
a branch ID.

If an external prerequisite is missing, choose ready work or complete that
prerequisite. If an accepted interface or external prerequisite changed, record
a new evaluated baseline before continuing the assignment.

## Bind and preflight the proof

After `interface-check --stage complete`, map each frozen original step ID to
the Lean fragments implementing it. Use `source-span RUN --artifact PROJECT
--file FILE --match TEXT` or `--bytes START END` and copy the returned `span`.
For `--lines FIRST LAST`, check that the whole selection, including line endings,
lies inside the audited declaration range. Use `expanded_type_fingerprint` from
the audited row as `type_sha256`. Repeat the fragment for every supporting declaration or relevant
range. Use `[]` for a step with no Lean counterpart and explain the disposition
in the review. The frozen graph supplies the original text, step IDs and
premises.

Checkpoint one JSON object with this shape. `uses` keys are the frozen
operative citation-use IDs for the proof. Each supplies the `lean` disposition
and any updated `bridges` described in the [source registry](source-registry.md).
Use an empty object for a proof without citations.

```json
{
  "schema_version": "pmr-verifier-proof-map/1",
  "graph": "GRAPH",
  "graph_review": "GRAPH-REVIEW",
  "project_artifact": "LEAN-PROJECT",
  "declaration_catalog_artifact": "AUDITED-CATALOGUE",
  "project_commands": {"lean-dependency-audit": "AUDIT-COMMAND"},
  "proofs": {
    "SOURCE-ID": {
      "receipt": "INTERFACE-PROOF-RECEIPT",
      "steps": {"STEP-ID": [{
        "name": "Paper.helper",
        "type_sha256": "<audited fingerprint>",
        "source": {
          "artifact": "LEAN-PROJECT",
          "file": "Formalization/Proof.lean",
          "file_sha256": "<file hash>",
          "start": 120,
          "end": 164,
          "sha256": "<excerpt hash>"
        }
      }]},
      "uses": {}
    }
  }
}
```

```sh
python3 scripts/research.py checkpoint "$RUN" --file path/to/proof-map.json
python3 scripts/research.py proof-preflight "$RUN" --subject "$MAP" --node "$NODE"
python3 scripts/research.py proof-preflight "$RUN" --subject "$MAP" --branch "$BRANCH" --save
```

The first preflight example shows a direct proof. Add the matching `--branch`
for a branch proof. Omit `--node` for all proof IDs in the map, or repeat it
for a subset. Use `--save` once the desired scope is structurally valid and
ready for review. The command returns `ok`, original and Lean spans, the
current proof receipts, file changes and compiled dependency comparisons.
The saved result gives an immutable preflight `id`.

For each step, `dependencies` shows paths from the theorem to registered
source premises and proved citation uses.
When the bound fragment belongs to a reachable supporting declaration with
an audited body, `localized` shows the paths through that declaration. A
mixed comparison shows `partial_subproofs`. A fragment inside the theorem
itself has `whole_proof` scope when there is no separately traceable anchor.
An explicit Lean fragment may lie in a helper inside another mapped proof.
Its reachability is checked against the compiled proof bodies. The comparison
of top-level source dependencies still stops at the first mapped result.
Read `type_only`, `dependency_boundary` and `differences` alongside the paths.
The shortest recorded path is a witness. A missing path or extra dependency
is a review finding to investigate. For inlined tactics, the exact fragment
still anchors the Agent's individual step review.

On exit 2, read diagnostics and correct the offending node, step, file range
or receipt. Return to [Step 2](intake-and-dependency-graph.md#step-2-inventory-and-dependency-graph)
for a new source item or edge and to [Step 3](lean-development.md#step-3-definitions-and-statements)
for an interface change. Freeze the repaired evidence and run preflight again.

## Independently review the original and the Lean route

Send a fresh independent Agent the output of `review-packet RUN --subject PREFLIGHT`.
The packet provides exact `evidence_paths`, `evidence_hashes` and the audit
receipt. Read the preflight JSON at the subject path for the scope digest,
individual steps and difference IDs. Review what each original inference
requires, what the Lean fragment establishes and whether each recorded
dependency is used in the same mathematical role.

Save a standard `review` payload with `subject_sha256`, `evidence_hashes`,
`verdict`, `summary`, `checked_items` and `issues`. Add these two judgments.

| Field | Record |
| --- | --- |
| `original_proofs[NODE]` | `decision`, concrete `reason` and `steps` for every frozen step ID. Original proof and step decisions use `valid`, `minor_completion`, `gap`, `invalid` or `unresolved`. A proof with no written argument can use `not_in_manuscript` at node level. |
| `source_evidence_review` | Set `evidence_sha256` from the packet. Set `definitions` to `{}` at this scope. For each proof citation use set `uses[ID]` to a decision with a reason. For each proof set `proofs[NODE]` to a route decision and reason, `steps` for correspondence and `differences` for each reported difference. Use the [source registry review vocabulary](source-registry.md#independent-review-and-deliverables). |

Call `review RUN --subject PREFLIGHT --file REVIEW.json --session REVIEWER` with
`--evidence-artifact ID` for each ID in `evidence_hashes`. Return a finding
when a step or inference remains unclear. Use the
[finding and rework guide](revision-review.md#classify-and-route-review-findings)
to identify the required evidence and the step to reopen. A
`passed` review supports the submitted Lean proof and the recorded route
findings. A valid alternate proof can proceed to the project checks alongside
a recorded source gap or route departure. In Step 6 a required-route task
passes only with a faithful reproduction of a valid original argument, with
any minor completion explicitly reviewed.

## Recheck and hand off to Step 5

For a direct proof, freeze the checked handoff with one command.

```sh
python3 scripts/research.py proof-handoff "$RUN" --stage direct --subject "$PREFLIGHT" --review "$REVIEW"
```

For a branch, checkpoint the current integration target and check all assigned
nodes against it before integrating. The `before` receipt gives the expected
combined file manifest. Integrate the reviewed file changes into that target.
Checkpoint the combined tree, record a fresh Lean dependency audit and bind
its saved catalogue and command to `after`.

```sh
python3 scripts/research.py proof-handoff "$RUN" --stage before --subject "$PREFLIGHT" \
  --review "$REVIEW" --target "$TARGET"
python3 scripts/research.py proof-handoff "$RUN" --stage after --subject "$BEFORE" \
  --project "$MERGED" --catalogue "$MERGED_CATALOGUE" --audit "$MERGED_AUDIT"
```

Before merge the tool rechecks the branch scope, review, approved interfaces,
prerequisites and competing file edits. After merge it checks the combined
bytes, current interfaces and prerequisites, reviewed Lean spans and the
compiled proof closure. This includes local helper bodies, proof dependencies
and imported module hashes. On an overlap, use an updated target and re-evaluate
the branch. When proof evidence changes, preflight the resulting candidate and
review it again. Keep prior receipts as history.

The direct and after commands return `proof-step5` artifact IDs. Put them in
`proof_handoff_artifacts` in the Step 5 report. Use the report's reviewed graph
and cover every required proof node once. For a task with explicit
`required_proof_ids`, other supporting results retain their existing Lean
checks. Carry forward the same proof registry. Generate the Lean span selectors
against the final project.

When the graph or project changes without affecting an independently reviewed
group of direct proofs, create the new interface and proof receipts and freeze
an exact preflight for the same nodes. The following command can carry the
same independent decisions through the new scope.

```sh
python3 scripts/research.py proof-handoff "$RUN" --stage rebind \
  --subject "$PREFLIGHT" --previous "$PRIOR_HANDOFF"
```

Pass the current handoff claims in a managed workflow. The program compares the
original proof and all source premises, the audited proof closure and import
hashes, and the exact Lean and citation evidence. The receipt retains the
original review subject and the previous handoff. On a changed proof route,
binding, dependency comparison or named proof, obtain independent review of the
new preflight.
When edits elsewhere shift a declaration, the tool can relocate a reviewed
fragment inside the byte-identical declaration at its audited position.
Rechecks use the dependency labels available at the saved preflight.
Later acceptance of other nodes can add labels in the current report.
The reviewed scope still checks the current prerequisites and exact
compiled declaration signatures.
Step 5 rechecks the bound proof scope in the final tree and retains the
original-proof and route judgments in `assessment.json`. Continue with the
[whole-project checks and independent review](lean-verification.md#step-5-checks-and-review).
