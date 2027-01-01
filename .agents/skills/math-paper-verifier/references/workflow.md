# Seven-step verification loop

[Three phases](stages.md) define invocation and handoff. The seven steps
classify evidence and return points across the phases.

These diagrams explain the engine. Workers do not execute them as shell steps.
Blue edges are flow/data transfer; purple self-loops are independent Agent review.

The stage numbers identify acceptance obligations. A frozen intake releases
the paper author, census and inventory in parallel. A checked provisional
inventory releases primary-source acquisition. A compiled working module can
receive independent feedback against the source while the graph is open.
The program later binds the authoritative direct and round-trip reviews to
the approved inventory and the compiler's actual declarations.
The first proof window can open after the statement reviews covering that
window and its transitive prerequisites. One writer carries the project
forward while reviewers read immutable submissions. For implementation limits,
rework and timing interpretation see [incremental execution](incremental-and-batches.md).

```mermaid
%%{init:{'theme':'base','flowchart':{'nodeSpacing':18,'rankSpacing':24},'themeVariables':{'fontSize':'12px','primaryColor':'#f3f7fd','primaryBorderColor':'#b8cce4'}}}%%
flowchart LR
 S1[1 Freeze] --> S2[2 Census and DAG] --> S3[3 Statements] --> S4[4 Proofs and sources] --> S5[5 Checks] --> S6{6 Accept?} --> S7[7 Deliver]
 S2 -->|independent census review| S2
 S3 -->|direct and round-trip review| S3
 S4 -->|original proof and route review| S4
 S5 -->|whole-report review| S5
 S6 -->|targeted rework| S2
 S6 -->|interfaces| S3
 S6 -->|proof or citation| S4
 linkStyle 0,1,2,3,4,5,10,11,12 stroke:#6896c7
 linkStyle 6,7,8,9 stroke:#9981bc,stroke-dasharray:4 3
```

## Step 1 — freeze

```mermaid
flowchart LR
 A[Request] --> B[Input and bundle hashes] --> C[Frozen TeX or selected edition]
 C -->|independent edition check| C
```

The program validates handoff bytes, copies source and code/policy/component pins,
and renders designated PDFs. The edition reviewer inspects all selected physical
pages. Missing or ambiguous mathematics enters `materials` with affected nodes
and dimensions. Strict acceptance does not silently discard missing evidence.

## Step 2 — inventory and graph

```mermaid
flowchart LR
 A[Frozen source] --> B[Inventory plus source-only census] --> C[Bind excerpts and validate graph] --> D[Freeze plan and readiness]
 C -->|independent coverage and edge review| C
```

Register numbered and prose definitions, constructions, split components, main
results, sections, original inference steps, source premises, external results,
each citation use and contribution/open-problem claims. Preserve original and
supplemental numbers. Compound components, identified model/vacuity/boundary
risks and disputed steps generate mandatory local Lean goals. Registered TeX
references must resolve to an edge/use or explicit background explanation.
The program derives offsets from exact source excerpts. For an explicitly designated PDF it
checks the start and end of each TeX statement and proof in the frozen physical
page text. A brief formula can use the page of a verified single-page TeX
enclosure. The reader starts at the verified physical page and shows the full
bound page range. Inspect the rendered pages independently for edition and
formula fidelity. Ambiguous anchors remain unresolved.
Program-derived change paths compare both graphs without requiring Lean.
An explicitly cited earlier-result premise contributes an edge from its
consuming proof step. The program records the exact premise and step with the
edge. The independent reviewer checks the actual role of the premise.
Keep a numbered result with its adjacent proof when assigning TeX regions.
Register an inference in the source item that proves it. Link the enclosing
proof through its dependency on that item. The controller stores each exact
frozen proof passage once, with the source owner, proposed readings and their
use sites. In the review packet, a step can refer to a passage and reading ID.
The reviewers check every shared passage with different proposed readings,
including the context and premises at each use. Report a located finding when
the readings conflict. Each local Lean obligation keeps its original item
and step identity.

After a graph revision, the program rebinds positive independent judgments
against the evidence for the individual check. Statement meaning, proof
premises, reference occurrences, census matches and presentation locators
have their own bindings. Review uncertain findings, changed judgments and
whole-scope coverage afresh. A changed statement can affect all checks that
use its meaning. Each retained row carries its original reviewer and artifact.
For a partially revised compound observation, the program reserves the local
certificates of its retained clauses. Review the open clauses against their
own certificates. Report a located finding if a prior allocation needs to
change. Joint clearance still checks the distinct certificates across the
whole observation.
The graph freezes only after the combined results cover the current checklist
and the independent consensus validates exact source correspondence.
On rework, the controller applies independently proposed operations against
the exact reviewed registry. It validates related graph edges, local
permissions and premise uses together. The author receives open findings,
conflicting proposals and their local registry records on the post-edit hash.
Use a separate locator-only finding with `pdf_locator_parts` for a physical
page correction. Whole-paper coverage is decided by the fresh graph review
after the registry edits.
Each independent worker gets the source evidence for its assigned checks and
access to the complete frozen registry and manuscript for context.
Distinct clauses identified by the census require distinct local certificates.
When an observed review has a malformed match, the program saves the error
and retries that scope with exact item IDs. Other scopes can finish and retain
their results. Repeated mechanical failures keep graph acceptance open.
When the source-first census has already committed, the author’s structural
preflight can show possible component or risk omissions at exact source
locators. Its suggestions retain both parties’ source evidence. The independent
graph reviewer decides mathematical coverage and the roles of dependencies.

## Step 3 — definitions and statement interfaces

```mermaid
flowchart LR
 A[Ready subsection batches] --> B[Statement workers] --> C[Actual types and definitions] --> D[Checked batch merge]
 C --> E[Lean-only back-translation] --> C
 C -->|independent direct and round-trip review| C
```

Translate exact objects, assumptions, quantifiers and witnesses. Inspect pinned
Mathlib, other proved libraries and compatible previous work before rebuilding
infrastructure. Keep source-facing code in the planned subsection file; shared
helpers belong in `Support`. Freeze actual types, definition bodies, local goals,
contexts and review evidence. Back-translation cannot consult the manuscript.
The author packet lists local libraries from the Lake lockfile and supplies
declaration search and targeted build commands. Search hits give a candidate
module and source location. Verify the actual declaration and imports in Lean.
The controller records a successful targeted build with its source hash.
Blind reviewers start with the compiler packet and reachable definition slice.
Complete Lean-only support, bodies and signatures remain accessible.
The freeze compares the compiler's expression structure and dependencies.
It disregards module-specific names on generated instance binders. The original
expressions and source locations remain available as review evidence.
A construction needs its actual witness/function, not only an existence sentence.
Batching retains item identities and obligations; see
[batch execution and safe reuse](incremental-and-batches.md).
An optional exploratory Lean worker starts from the frozen intake and a blank
scratch project. Finished source fragments can inform author tasks after the
graph has frozen. The formalization author decides what to adopt. The controller
checks the integrated statements, proofs and reviews against the frozen paper.
TeX heading anchors determine draft placement. The staging receipt lists exact
retained bytes, import relocations and any deferred file. A missing anchor
defers that draft module and its dependents.
Independent reviewers of one compiled batch finish their assigned checks before
the author receives a revision. The controller links each submitted diagnosis
and routes the combined required changes. A malformed transport can be retried
for its own reviewer while the other reviewers continue.
For semantic and proof review, the reading packet pairs assigned source items
with their exact local premises. The prerequisite index links the supporting
items and the full registry remains available for any wider dependency check.
After a local revision, earlier completed judgments from this run can be
reused before the first integrated statement freeze. The program checks the
latest review's actual artifact and compiled inputs. Every changed statement,
proof fragment, local goal or dependency is subject to its applicable review.

## Step 4 — proof branches and documents

```mermaid
flowchart LR
 A[Frozen interfaces and prerequisites] --> B[Subsection proof batches] --> C[Incremental preflight] --> D[Checked batch merge] --> E[Postflight]
 C -->|independent original-step and route review| C
 D -->|conflict: rebase only this branch| B
 E -->|changed frozen interface| A
```

The program supplies the base version and designated file. Bind every original
substantive inference to actual Lean code and an owning declaration in the proof
closure. Local checks use the recorded original context; own/downstream results
cannot replace a missing local premise. Review originality and method from the
actual argument, not dependency overlap alone. Register all repairs/alternatives.
The author checklist groups open mappings by their actual Lean modules and
lists prerequisite nodes. A prepared proof from the statement branch can enter
the ordinary proof checks when the current source project, mapped declarations,
inferences, goal coverage and context evidence qualify. Each original step and
certificate is still published separately.
Definitions with mandatory local goals join this stage for separate checked
certificates. Their source-facing definitions remain fixed. The integrated
proof check requires every non-citation local certificate before reviewing uses.
Citation workers save exact sources and provide each operative premise certificate
and a separate consequence bridge. The coordinator binds the citation occurrence,
the cited premise IDs, and their frozen Lean goals in `operative-citation-checklist.json`.
The `lean_candidate_preflight` command reports missing, duplicate or unexpected
premises and mismatched Lean goals before the candidate is submitted. Available
manuscript context is listed separately. A difficult external result may remain an
explicit condition, with an exact kernel-checked implication; it cannot be an axiom
or receive strict final acceptance. Literature work can run independently. An
identical manuscript, proof tree and imported environment may inherit verified
background-use records with their original document bytes and session. The
citation worker can still flag a missing occurrence in an initially empty
registry. The final reviewer checks each registered occurrence.
New source-and-application proofs that use the checked manuscript can live in
a citation module importing the required sections. Reopen the earlier proof
task if its argument must be repaired.

With early citation sources enabled, a documentary author opens each primary
source once for its grouped occurrences as Lean work runs. The handoff retains
separate locators for each use and shares matching file bytes. The integrated
citation author verifies the recorded proof-use locator against the checked
proof, establishes applicability and supplies all operative certificates.
Every occurrence receives final independent review.

## Step 5 — integrated checks and review

```mermaid
flowchart LR
 A[Integrated snapshot] --> B[Full build and clean rebuild from ZIP] --> C[Exact targets, axioms and replay] --> D[Report candidate]
 E[Ready original sources and historical comparison] --> F[Independent documentary review]
 C --> G[Independent citation applicability review]
 D --> H[Independent whole-report review]
 F --> I[Exact review checklist]
 G --> I
 H --> I
 C -->|failure with evidence| A
```

Program checks all local source modules/declarations, placeholders, transitive
axioms, exact positive/negative goals, immutable interfaces and actual replay.
Machine receipt reuse requires exact source/tool/check/import bindings. Historical
comparison uses source-only `History` modules, program-controlled configuration,
no manuscript project/packages, explicit background, and separate bridge/separation
targets. Review every prior statement/proof/publication source and original problem
part. Independent revision review covers the exact program-selected candidates.
A literature candidate can propose a `kind_correction` for an existing contribution.
The program binds both kinds to the existing author passage and preserves its
mathematical nodes and problem links. The final contribution review confirms the
label, displays it with the original, and checks author overstatement separately.
The program only uses a corrected kind after this independent judgment.
The manuscript reviewer inspects `report_draft` and the integrated evidence.
Independent documentary reviews start when their exact citations or history are
available. The controller assembles and validates the complete final checklist.
When correspondence review is scheduled separately, it can start from the
integrated compiler and proof review evidence before the fixed report exists.
The whole-report reviewer examines presentation and consistency on the actual
report. Both independent scopes contribute to the same exact final checklist.
When a complete documentary checklist identifies a local revision, exact positive
units remain eligible for reuse. The adverse unit and any changed evidence
go back to independent review, and an open partition cannot clear acceptance.
The current report can group dependency judgments whose node binding, source
steps and diagnostics match the actual independent proof review. The final
reviewer confirms each applicable group by hash or judges its items separately.
The program expands confirmed groups into the exact per-item checklist and
records both review identities. Changed, adverse and repair items stay separate.

## Step 6 — acceptance

```mermaid
flowchart LR
 A[Current evidence] --> B{Fixed policy}
 B --> C[Accepted]
 B --> D[Completed with findings]
 B --> E[Interim and precise next steps]
```

Keep formalized truth, original argument, Lean route, fidelity and human review
separate. Exact negation closes only its theorem/component/step/citation target.
A prose gap is not a refutation. An alternate proof alone does not disprove the
original. Conflicting judgments, conditional premises, stale coverage and missing
material remain open. Repair does not erase the original problem.
Open obligations carry the evidence attempt and manifest, affected item and
responsible phase. Rework records the first invalidated attempt and the exact
downstream dependency paths. Unresolved mathematics remains an independent
judgment.

## Step 7 — reproducible delivery

```mermaid
flowchart LR
 A[Current acceptance and ZIP rebuild receipt] --> B[Check exact published bytes and evidence] --> C[Publish HTML, registry, source ZIP and manifest]
 B -->|binding failure| A
```

Required output: `lean-project/`, `REPRODUCE.md`, `REPRODUCE.py`, source ZIP,
`correspondence.json`, `source-evidence.json`, `assessment.json`,
`change-impact.json`, `phase-metrics.json`, `review-records.json`, check and
reproduction receipts, self-contained `report.html` and a content manifest.
Step 5 executes the independent rebuild, declaration checks and replay on a
clean extraction of the exact delivery ZIP after dependency relocation. Step 7
checks its digests and publishes that ZIP and its execution receipts. A report
recovery or a component without an archive-bound receipt rebuilds from the ZIP
in Step 7.
Live/offline readers share the evidence model: three graphs, numbered/main-result
list, continuous PDF/full Lean file, two-way locations, source/import navigation,
citation/novelty records and structured repairs/revisions. Live updates preserve
reading position. Machine/token observations are labeled; unknown is not zero.
The HTML-embedded archive and live, version-bound download match the delivered
ZIP hash. Metrics distinguish archive preparation or reuse, HTML generation,
browser checks and final publication. Use `timings` for the published ledger.
