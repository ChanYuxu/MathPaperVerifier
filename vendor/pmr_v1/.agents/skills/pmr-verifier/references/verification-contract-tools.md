# Intake, local checks and linked findings

Use these registers for runs whose frozen rules contain
`verification_contract.py`. Use `source-span` to create selectors for each
excerpt. Keep the exact selectors in the graph checkpoint and in its Step 5
draft.

## Steps 1–2. Edition and missing materials

Freeze the TeX entrypoint and the PDF actually designated for reading.
Use `new verifier … --entrypoint main.tex --edition-pdf published.pdf` for
files in the intake directory. A same-stem PDF beside the designated TeX
entrypoint is selected automatically when no PDF is explicitly designated.
For an authorized PDF held in a separate checkpoint, omit `--edition-pdf`
and supply `--pdf exported.pdf --pdf-artifact PDF_CHECKPOINT` below.

```sh
python3 scripts/research.py intake-edition "$RUN" --session "$NATIVE_SESSION"
python3 scripts/research.py verify-graph "$RUN" --subject "$GRAPH"
python3 scripts/research.py review-packet "$RUN" --subject "$GRAPH" --inventory
```

`intake-edition` returns `id`, the exact TeX and PDF hashes, the physical page
count and frozen PNGs. Use `--tex` when there is no designated TeX entrypoint.
Omit `--page` to render the whole PDF. A scoped audit can repeat `--page`
for the relevant physical pages. A whole-paper edition receipt requires all
pages. For PDF-only or TeX-only intake, use the ordinary source freeze.

Set `source_registry.verification_contract.edition` to this receipt ID.
The independent reviewer opens the rendered pages and checks the mathematical
content, including equations, diagrams and material across pages. If the
editions differ or cannot be compared, record the particular discrepancy and
resolve which edition is authorized before approving the graph.

Use `verification_contract.missing` keyed by stable issue ID. Each entry has
`what`, `where`, directly affected mathematical `nodes`, and
`dimension: statement | proof | both`. An optional `source` binds the text
that requires the unavailable material. The graph check computes downstream
paths by dimension. Missing proof material can block dependent proofs while
ready interfaces and independent branches continue. When the evidence is
available, freeze it and re-review a refreshed graph. Start new intake when
the authorized source bytes change.

## Steps 2–3. Compound statements, clauses and risks

Store these maps in the frozen graph under `source_registry.verification_contract`.

| Map | Fields per stable ID |
| --- | --- |
| `parts` | `node`, `kind` (`implication`, `existence`, `uniqueness`, `construction`, `bound`, `case`, or `other`), `label`, and exact statement `source`. Use one ID for each material part, including each direction of an equivalence. |
| `interfaces` | `node`, `kind` (`binder`, `assumption`, `conclusion`, or `model`), `label`, and exact statement `source`. Register the operative objects, quantifiers, assumptions, conclusions and model clauses needing individual comparison. |
| `risks` | `node`, `kind`, and `reason`. Use `domain_boundary` or `model_conversion` with statement `source`, `disputed_inference` with proof `step`, or `citation_bridge` with operative citation `use`. |

The inventory reviewer reconciles these entries with the original manuscript.
When the packet includes `inventory_review.inventory_contract`, copy that
exact scope into the review's `inventory_contract`, then add
`coverage_checked: true` after checking for omitted parts, clauses and risks.
For both TeX and PDF add `edition_decision: same` only when supported by the
reviewed pages. Save with the packet's evidence hashes. If the reviewer finds
an omission, fix the graph and request a fresh review before submitting a
passing decision. Identical wording can legitimately contain distinct
subclaims. The program counts the independently inventoried IDs.

## Steps 3–5. When a local Lean check is required

| Trigger | Required certificate |
| --- | --- |
| Each registered compound part | `statement_clause`, or `construction` for a construction part. Use its exact `source` and `part` ID. |
| Possible vacuity, omitted boundary case or exclusion of a permitted object | `representative_instance` with the exact statement `source` and `risk` ID of the registered `domain_boundary`. |
| Nontrivial conversion between models, restrictions or representations | `model_bridge` with the exact statement `source` and `risk` ID of the registered `model_conversion`. |
| Registered disputed inference, Step 4 independent judgment of `gap` or `invalid`, or a reported local proof defect | `proof_step` for the exact node and step. A local finding also binds the exact goal. |
| Operative citation in a main result, a required proof node, or on their proof dependency path | One `citation_premise` for every registered instantiated premise and a separate `citation_conclusion` for the conclusion bridge. When the task requires the original route and omits explicit route IDs, use every registered proof in the frozen scope, including the full inventory for a whole-paper task. |
| Any operative citation with a missing or unresolved premise, or a registered nontrivial citation bridge | The same premise and conclusion checks for the specific use. |

Other locally selected checks remain available. A contextual reference does
not create a proof obligation. Use the [local obligation schema](manuscript-evidence-tools.md#steps-35-local-lean-obligations).
For an older in-progress run, its reviewed inventory retains the original
digest. Check the final draft's derived targets for the current requirements.
Every automatic target must have exactly one matching required obligation.
`required: false` is for additional diagnostics. Missing and competing
matches stay visible and block acceptance. Both verified negative outcomes and
positive proofs use the same exact-goal machinery. Resolve a negative case
through its own reviewed finding and preserve the original source decision.

At Step 5 use `source_evidence_review.contract.interfaces` keyed by the frozen
clause IDs. Every row carries `decision` (`exact`, `equivalent`, `stronger`,
`weaker`, `different`, `missing`, or `unresolved`) and a `reason`.
Where a Lean counterpart exists, supply a mapped `declaration`, its
`type_sha256`, and a verbatim `lean_fragment`. For an interface defined as a
proposition, add `lean_field: proposition_source` and `lean_source_sha256`
from the audited definition excerpt. A `missing` or `unresolved` decision
can omit the Lean counterpart. A non-equivalent aggregate judgment requires
a corresponding structured clause judgment. Check the mathematical meaning,
notational equivalence and scope using the actual Lean type or proposition.

For the edition add `source_evidence_review.contract.edition` keyed by the
receipt ID with `decision: same | different | unresolved`, `pages` matching
the rendered pages and a `reason`. The program verifies version and page
coverage. The independent reviewer verifies mathematical correspondence.

## Steps 5–6. Linked issues and Lean translation corrections

Use `verification_contract.issues` in the final draft with `node`, source
selector `source`, `reason` and `kind: source | citation | novelty |
translation | environment | evidence`. Link relevant records through
`related` with `issue:`, `finding:`, `obligation:`, `repair:`,
`citation:`, `contribution:` or `material:` and the actual ID.
Set `recheck` to a same-node local check when resolving an issue by a
new certificate. To confirm an original issue through a checked finding,
link that finding. The program rejects stale evidence and unknown or
self-referential links, and computes downstream impact.

For a Lean-only correction use `kind: translation` and `repair` with
`baseline` (an actual earlier Step 3 candidate at the same source node),
`before` (the previous declaration name) and `after` (current `name` and
`type_sha256`). Both Lean snapshots are audited and shown beside the original
source. Use the manuscript repair register when revising the manuscript itself.
Record independent decisions in `source_evidence_review.contract.issues`
with `decision: resolved | confirmed | dismissed | unresolved` and `reason`.
A resolved Lean correction requires the exact before/after evidence and the
current statement and model review.

The workbench and standalone report use the same record. See the material
impact, scope counts and edition under 核查记录, and open relevant nodes for
their clauses, required checks and linked issues. Draft errors appear in
`verify-graph` or `preflight`. A missing check or unresolved issue keeps
acceptance interim. Re-enter the step responsible for the evidence.
