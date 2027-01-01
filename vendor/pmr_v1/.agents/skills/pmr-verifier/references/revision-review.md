# Verifier revision review

Use this guide after an independent review flags a problem or when a manuscript,
Lean declarations, dependency configuration or source graph changes. A new
Writer manuscript with a comparable verified baseline uses the same procedure.

```mermaid
---
config:
  theme: base
  themeVariables:
    fontFamily: "system-ui, sans-serif"
    primaryColor: "#F8FAFD"
    primaryTextColor: "#182941"
    primaryBorderColor: "#B6C6DC"
    lineColor: "#416BC8"
    edgeLabelBackground: "#EDF2F9"
    clusterBkg: "#EFF4FC"
    clusterBorder: "#B9CBE5"
    titleColor: "#233C62"
  themeCSS: |
    .node rect { rx: 9px; ry: 9px; }
    .cluster rect { rx: 12px; ry: 12px; stroke-dasharray: 4 3; }
    .marker path { fill: context-stroke; stroke: context-stroke; }
    .flowchart-link { stroke-linecap: round; stroke-linejoin: round; }
    .edgeLabel .labelBkg:not(:empty) { background-color: #EDF2F9; border-radius: 4px; }
  flowchart: { nodeSpacing: 19, rankSpacing: 24, padding: 8 }
---
flowchart LR
    A("Bind baseline<br/>and current version") --> B("<b>change-impact</b><br/>Trace old and new edges")
    B --> C("Separate statement<br/>and proof queues")
    C -->|"Affected items"| D("<b>Independent Agent</b><br/>Reviews actual impact")
    D -.->|"Changes needed"| E("<b>Steps 2–5</b><br/>Refresh evidence")
    E -.->|"Updated evidence"| B
    D -->|"Bound decisions"| F("<b>Step 6</b><br/>Reassess")

    classDef review fill:#EAF8F3,stroke:#83BCAE,color:#134638,stroke-width:1.2px;
    class D review;
    classDef milestone fill:#E7EFFD,stroke:#A3B9E1,color:#1D3763,stroke-width:1.2px;
    class F milestone;
    linkStyle default stroke:#416BC8,color:#2B50A2,stroke-width:1.9px;
    linkStyle 2,5 stroke:#1A856E,color:#116653,stroke-width:1.9px;
    linkStyle 3 stroke:#1A856E,color:#116653,stroke-width:1.5px,stroke-dasharray:5 4;
    linkStyle 4 stroke:#6E7C92,color:#475976,stroke-width:1.5px,stroke-dasharray:5 4;
```

## Classify and route review findings

The independent reviewer locates each finding in the frozen subject and records
the node ID and exact step, clause or citation-use ID where applicable. Describe
the affected inference or interface, its available premises where relevant, and
the judgment and reason in the existing review fields. Keep original-proof
correctness and Lean route correspondence separate. Explain dependency
differences that the checked evidence resolves.

The program checks the evidence bindings, review independence, required Lean
certificates and acceptance gates. Use `return_to` from `acceptance-check`
when available. The coordinator chooses the mathematical repair and the jobs
to reopen under the frozen task scope and proof-route policy. Refresh
`workflow-status` and use [current claims](workflow-tools.md#claim-and-complete)
when resubmitting. Use `--redo` for completed jobs that allow revision.

| Finding | Evidence to save | Return to | Recheck before handoff |
| --- | --- | --- | --- |
| Missing source item or incorrect dependency edge | Exact original span, affected source IDs, and the dependency role and reason. | Step 2. Freeze the revised inventory or graph. | Independently check the changed coverage and edges. Recompute statement and proof impact for the new graph. |
| Lean definition, model, construction or statement differs from the source | Exact source clause, actual Lean type or body, and the difference in assumptions, scope, construction or conclusion. Include a checked bridge if the encoding changes. | Step 3. Correct and freeze a new interface candidate. | Repeat independent back-translation and source comparison on the new candidate. Revalidate dependent interfaces and proofs. |
| Routine omitted inference (`minor_completion`) | Original step, available premises and the Lean fragment that supplies the omitted derivation. | Step 4. Complete the derivation using the existing premises. | Independently check that the inserted steps follow from those premises and preserve the original argument. |
| Gap or invalid inference (`gap`, `invalid`) | Exact step, local context, missing premise or failing inference, and its consequence. Register the required local Lean goal and its proof, exact negation or pending status. | Step 4. Choose a local fix, substantial completion or independently justified alternative. Reopen Step 3 if the public claim or construction changes, and Step 2 if the source graph changes. | Check the exact local goal in Lean. Independently review the original finding, the checked repair or refutation, and the affected later steps. |
| Lean proof or step mapping defect | Frozen step, candidate proof or fragment, and the mismatched target, dependency path or binding. | Step 4. Correct the proof or the mapping and rerun preflight. | Confirm the proof still targets the accepted interface. Independently check the corrected mapping and its mathematical role. |
| Different valid route (`different_valid_route`) | Checked proof of the same frozen statement, the changed inference or construction, and a separate judgment on the written proof. | Step 4. For a required-route task, restore the original route if valid or follow the original-proof finding. For an allowed alternative, record the route and proceed to project checks. | Independently verify the actual route and its difference from the source. Apply the frozen proof-route policy at acceptance. |
| Missing evidence or unwritten original proof (`unresolved`, `not_in_manuscript`) | Exact source or citation location, the absent item and affected nodes. | Step 1 for missing source material, Step 2 for missing source registration, or Step 4 for the original argument or its correspondence. Keep unresolved work pending. | Check the recovered material against the original scope. Independently reassess the affected inferences and route once the evidence is available. |
| Missing, stale or failed machine check | Failing command and output or the missing receipt, exact snapshot, and affected declarations or checks. | Step 5 for integrated checks. Return to Step 3 or Step 4 for a candidate's interface or proof evidence. | Bind the new machine receipt to the current snapshot. Independently recheck the affected evidence and the scope of the result. |
| Counterexample to the entire original statement | Full frozen statement and an actual Lean proof of its exact negation, with the counterexample's checks against the original assumptions where applicable. | Step 4. Register the checked refutation. Route any authorized statement revision through Step 3 as a separate target. | Independently check the refutation and its scope. Trace the downstream proofs and recompute their eligibility. Report the original disposition separately from any verified revision. |

Apply the [mandatory local checks](verification-contract-tools.md#steps-35-when-a-local-lean-check-is-required)
from the frozen contract. For a Step 4 `gap` or `invalid` judgment, register the
required `proof_step` check. A pending result leaves that obligation open.
Bind a [refutation](manuscript-evidence-tools.md#steps-46-evidence-of-a-defect)
to the exact theorem or local step audited. A verified problem can be reported
as a finding at acceptance.

Keep ordinary omissions distinct from repairs to a defective argument. Save
revised text separately and use the
[repair records](manuscript-evidence-tools.md#steps-46-verify-a-manuscript-repair).

- For `local_fix`, verify the corrected step and affected later steps under the
  original conditions. Check that the original public claim and core method
  are preserved.
- For `substantial_completion`, also bind the new lemmas, their mathematical
  roles and their checked use in the repaired proof. Review whether the core
  method is preserved.
- For `statement_revision`, bind the old and revised claims separately.
  Review the new interface in Step 3 and verify the revised target in Step 4.

Freeze the new candidate and prepare a fresh review packet. Obtain independent
review of the revised evidence and use the impact checks below for affected
dependents. Keep the original assessment bound to the original source.

## Select the baseline

Bind the current source, Lean files and prior verified evidence to their exact
versions. The default impact calculation uses the last earlier export in the run
whose revision review cleared. A first edition is recorded with no baseline.
For a newly received manuscript without comparable prior source, verify its own
source-to-Lean correspondence and reuse applicable existing proofs as evidence.

For changes to the frozen source graph before Lean evidence is ready, use
[Step 2 graph comparison](inventory-tools.md#compare-graph-checkpoints).
Use `change-impact RUN --subject REPORT` for the implementation comparison.
Use `--baseline OLD_REPORT` for an explicit older checkpoint and
`--baseline-run OLD_RUN` if it belongs to another run. Explicit comparisons
guide planning and review. To use a chosen baseline in final preflight, the
review packet and acceptance, bind it in the draft with
[acceptance-baseline](acceptance-tools.md#bind-the-current-and-prior-editions).
See the [command contract](../../../../docs/RECORDS.md#revision-impact).

## Apply source-anchored researcher edits

Use 审查编辑 from the paper comparison or 审查此步 from the registered proof
steps. The workbench submits a new `source-edit` artifact under the run's
`artifacts/` directory. It binds the exact report hash, manuscript, node
and original excerpt. A mapping proposal gives the physical PDF page and
the named Lean declaration's file and line range. A dependency proposal
names the prerequisite and its statement or proof role. A revision proposal
records replacement text and a reason. Each record gives the return step,
judgments to recheck and paths to affected items.

An offline copy downloads the same proposal format. Import it on the
matching workbench or through the record tool. Use a separate draft for the
proposed decisions.

```sh
python3 scripts/research.py source-edit-submit "$RUN" --file "$REQUEST"
python3 scripts/research.py source-edit-draft "$RUN" --edit "$EDIT" > "$DRAFT"
```

Set `source_review_edits[EDIT].repair` to the matching registered repair for
an adopted revision. Freeze its revised text and supply the actual Lean
certificates. For a new dependency, freeze and review the revised graph and
refresh affected interfaces or proof handoffs. For a proof-step mapping,
check the corrected fragment in the proof registry and update the reviewed
handoff if that registry changes. A locator-only proposal can reuse the
machine receipts through `lean-check-rebind` when the machine inputs match.
Use `--dismiss REASON` when the candidate proposes to retain the original
binding. Treat either disposition as pending until review.

Run the normal Step 5 checks and independent review. The final review packet
binds each edit, its original report and its proposed disposition. Cover its
program-selected checks and the applicable change-impact decisions. A saved
Step 6 receipt supplies the outcome shown next to the edit. The reader uses
the approved corrected page and Lean range for the accepted version.

## Recheck the affected work

1. Save the current source/Lean evidence and freeze the current report. Compute
   the affected statement and proof lists and inspect the triggering paths.
2. Return to Step 2 for missing or incorrect source items and edges. Return to
   Step 3 for a changed Lean definition, model or statement, Step 4 for proof
   changes and Step 5 for missing current checks or independent review. Use the
   current evidence to decide which jobs can proceed together.
3. Bind the actual independent decisions to the exact impact digest in the
   current review packet. Each (node, dimension) needs a decision and supporting
   evidence. Compare the actual declaration and source bytes before carrying an
   earlier decision forward. Submit current build/audit receipts for checks
   whose inputs or coverage changed. [Revision evidence fields](report-format.md#revision-evidence)
4. Repeat after a changed report or unresolved finding. Evaluate the current
   results in [Step 6](report-format.md#step-6-acceptance). A blocked branch keeps
   its exact unresolved item and resume point while other work progresses.

If the current impact includes `literature_queue`, supply a
`change_impact_review.literature` array alongside the node decisions under
the same impact digest. Each item binds the program's `kind` (`citation`
or `contribution`) and `id` and gives a `decision` and `reason`.
The decisions match the node review vocabulary. Cover each queued item once.
Check the cited version, local use or author claim and the related result
before carrying forward the earlier judgment.
