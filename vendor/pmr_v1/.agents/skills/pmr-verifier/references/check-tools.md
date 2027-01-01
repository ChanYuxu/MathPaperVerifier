# Step 5 Lean checks and integrated review

Start when the authorized mathematical items have accepted interfaces and the
required proofs have [Step 4 handoffs](proof-tools.md#recheck-and-hand-off-to-step-5).
Run these commands from the record tool's repository. `--session` defaults to
the current Codex thread ID. Supply your actual native ID when using it explicitly.

## Freeze the check plan

Checkpoint the final **source-only** Lean project with `lean-toolchain`,
`lakefile.toml`, `lake-manifest.json` and `REPRODUCE.md`. In the author's shared
workspace, create new tasks through `Data/Formalizations/manage.py new` and use
the existing pinned dependencies. List the explicit build targets in
`REPRODUCE.md` when Lake's defaults cover only part of the project.

Checkpoint one draft report JSON. Use the same exact source inventory and
`source_registry` as the reviewed graph, with current Lean proof selections and
operative citation or bridge bindings. Set `source_graph_artifact`,
`project_artifact` and `proof_handoff_artifacts`. The program derives the Lean
declaration names from the accepted Step 3 and Step 4 records. Include the
report's `is_main`, `source_locator`, `coverage_status` and implementation
provenance before freezing the draft. See [report fields](report-format.md).

```sh
python3 scripts/research.py checkpoint "$RUN" --file report-draft.json
python3 scripts/research.py lean-check-plan "$RUN" --subject "$DRAFT"
```

The plan freezes the source and project hashes, the complete module-to-file map,
default and explicit build targets, mapped declarations, inspected imports,
and the identities of Lean, Lake and the audit tools. With lake dependencies add
`--dependencies-from PATH` pointing to the existing working project with the
same configuration and pins. Relative path dependencies keep their layout in
the isolated tree. Git dependencies reuse the existing checkout at the pinned
revision. Install or prepare dependencies separately if the plan reports missing
inputs. Use the installed pinned Elan toolchain. Package and target `srcDir`
settings are resolved from the frozen Lake config. For DSL configs the pinned
Lake translates the config first. The audit confirms the actual source path
of each module when using a custom source root. With `lakefile.lean`, the program queries each
compiled module path after the build and again after the isolated rebuild.
Both queries use `--no-build` and must identify the actual project-local
outputs later loaded by the kernel replay.
Review the [mandatory local targets and structured statement decisions](verification-contract-tools.md#steps-35-when-a-local-lean-check-is-required)
in the same plan and review packet.

The returned `id` is the plan. A stale Step 4 receipt, altered source inventory,
missing pin or incompatible project can stop planning before any Lean process
starts. Use the diagnostics to return to the affected step or select the
correct project and replan.

## Run and inspect the checks

```sh
python3 scripts/research.py lean-check-run "$RUN" --subject "$PLAN" --timeout 1800
```

The timeout is in seconds per command. The extractor also applies it to its
individual Lean/Lake invocations. The runner creates two isolated source copies
and keeps project build outputs separate from dependency outputs.

| Check | Evidence |
| --- | --- |
| Placeholder scan | The scanner's actual findings and exact Lean/config path and hash map. |
| Full project build | The root package's default targets and every explicit local module. The result lists the compiled artifacts of each local module. |
| Isolated rebuild | The same targets in the second source copy. The receipt observes an empty list of local compiled outputs at launch. |
| Types and axioms | The actual full declaration catalogue from the isolated rebuild, including private/unused declarations and requested imports. It binds types, axioms and Lean names to the recorded environment. The strict axiom allowlist is `propext`, `Classical.choice` and `Quot.sound`. |
| Fresh kernel replay | The bundled Lean adapter starts with every safe project declaration and every inspected external declaration. It follows their types, values, and kernel-required mutual declarations and replays that closure with the pinned `Environment.replay` in an empty environment. It reports loaded modules, checked targets and skipped declarations. The runner reconciles these with the catalogue and compares the loaded artifacts with the isolated build. A skipped or missing dependency of a replay target closes the gate. |

The runner checks the current accepted interfaces and Step 4 proof scopes
against the extracted environment. Extra import inspections needed by another
branch are available to Step 5 reviewers. Earlier proof scopes are compared
using their own recorded inspection boundary.

The returned `id` is a `lean-checks` record. `ok` describes the machine checks.
Read `coverage`, `commands` and `diagnostics`. The record binds the actual
process receipts, archived catalogue and raw audit inputs and logs. A failed
command returns exit 2 and preserves available receipts with the failing stage.
Inspect its saved stdout/stderr. Return to Step 2 for a source/graph change,
Step 3 for a changed interface, or Step 4 for a changed proof. Resolve a build,
dependency or replay problem in Step 5 and rerun the current plan. Use a new
plan after changing the frozen inputs or planned tool identities.

## Reuse machine checks after a report-only correction

Freeze and select the corrected report draft, then create its new check plan.
For a report-only change such as a corrected bibliographic excerpt, claim
the current `check-run` job and use the earlier successful check record.

```sh
python3 scripts/research.py lean-check-rebind "$RUN" --subject "$NEW_PLAN" \
  --previous "$OLD_CHECKS" --claim "$CLAIM"
```

The command checks that the plans differ only in their draft IDs. It
revalidates the archived command receipts, the compiled catalogue, the
current interface and proof handoffs and all report source bindings.
It records the original plan and check hashes in the new result. On a
changed machine input or an invalid archived receipt, run the current
plan through `lean-check-run`. Request a fresh independent review of the
new check record and its revised source evidence.

## Independently review the checked project

```sh
python3 scripts/research.py review-packet "$RUN" --subject "$CHECKS" > step5-review-packet.json
```

A fresh native reviewer reads the exact source, actual Lean, command receipts
and earlier handoffs. The packet uses paths within the frozen run, so give the
reviewer access to that run. Use `lean_checks.node_verdict_bindings` for the exact node
IDs, source hashes and mapped declaration names, files and type fingerprints.
Keep those bindings in the returned `node_verdicts`. Cover each mathematical
node once. Use the [structured verdict fields](report-format.md#native-semantic-review-and-live-proof-cards)
and include `model_relation`, `statement_reason` and `model_reason`. The
statement/model decisions use `passed`, `failed` or `unresolved`. For propositions,
add `original_proof_reason` and `lean_proof_correspondence_reason` beside the
separate original-proof and route decisions. Definition rows cover the model
and statement.

Include [`source_evidence_review`](source-registry.md#independent-review-and-deliverables)
against `lean_checks.source_evidence.sha256`. Review the mathematical meaning,
cross-module assumptions, original steps, registered citation uses and
dependency differences. Keep a valid alternative route, a gap in the original
argument and incomplete evidence as separate findings. Use `issues` and the
review verdict for unresolved findings.

Save the complete returned review through `review RUN --subject CHECKS --file
REVIEW.json --session REVIEWER`. Supply `--evidence-artifact ID` for each entry
in the packet's `evidence_hashes`. The program checks subject version, evidence
hashes, reviewer independence, node/decl coverage and consistency of the
recorded route decisions.

## Freeze the Step 6 subject

```sh
python3 scripts/research.py lean-check-handoff "$RUN" --subject "$CHECKS" --review "$REVIEW"
```

The returned `id` names the immutable Step 6 report subject. It binds the
machine checks and independent Step 5 review as `step5_checks_artifact` and
`step5_review_id`. When this command rejects a stale or incomplete review, use
the diagnostics and request a fresh review of the exact packet.

Use that subject with `preflight --phase final` and `review-packet`. Step 6
independently reviews the whole report with both Step 5 artifacts bound in its
packet. Include the current revision review decisions when required. `export`
rechecks the handoff and computes acceptance from the bound results. See
[Step 6 acceptance](report-format.md#step-6-acceptance).
