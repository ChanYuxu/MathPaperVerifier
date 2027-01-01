# Lean source archive and HTML workbench

## Lean project organization and storage

Build a single pinned Lake package around the manuscript. Give the reader a
paper-order view and an actual dependency view of that same checked project.

```text
PaperName.lean                    Builds the full paper project
PaperName/
  Support/
    Definitions.lean              Objects, notation, and shared hypotheses
    <MathematicalTopic>/          Reusable technical results and proofs
    Citations/                    Local proofs and bridges for cited results
  PaperOrder.lean                 Imports the paper-order files in source order
  PaperOrder/
    S02_Preliminaries.lean        Section without subsections and main statement
    S05_01_Dilation.lean          Subsection 5.1
    S05_02_InverseGenerators.lean Subsection 5.2
    S06_Regularization.lean       Section 6 and the deferred main proof
  MainResults.lean                Imports the source-facing main results
```

Put exact source-facing statements and substantive steps of the written proof
in the subsection that introduces each of them. Extract reusable definitions,
technical lemmas and external bridges into `Support/`. Keep one implementation
of each substantial proof, and record the actual supporting declarations and
spans for each mapped step. Use named propositions for statements with deferred
proofs when this gives the section files a sound import order. In that case
link the proposition and the checked later proof to the same source ID. Preserve
the original numbering in the index.

Use one module per in-scope subsection and one module for an in-scope section
without subsections. Give any separately formalized material before a
section's first subsection its own ordered entry. Record the original title,
number and covered source IDs. Use a stable ordered prefix, starting with a
letter, for filename sorting. For a prose-only subsection in the reading
sequence, record its source position and coverage in a Lean module comment.
A scoped verification provides the corresponding ordered modules for its
selected source bounds.

Use an acyclic import graph that follows actual dependencies. Bind each
paper item to its exact source-facing declaration and actual proof. Apply the
proof-route review to that evidence, including intermediate steps implemented
in `Support/`. Include all subsection and support modules in the project build
and Lean audit. List the paper and main-results entrypoints and the section
order in `REPRODUCE.md`. Describe moved code and name or proof-body changes in
the revision evidence.

Register the layout in the current report's `paper_layout` object with
`schema_version: pmr-paper-order/1`, `main_results` and `sections` in manuscript
order. Each section gives `id`, `number`, `title`, `file`, `source_file`,
`source_line` and `source_end_line`. Each entry in `entries` gives the stable
`node` ID, `role` (`statement` or `proof`), inclusive Lean `start_line` and
`end_line`, and original `source_line` and `source_end_line`. Record the
exact `declaration` and set `file` when the declaration is in another
module, for example a shared definition in `Support/`. Map a cross-section
proof in the section that actually contains the proof, using the same
node ID as the statement.

Bind the file bytes with `file_sha256`. Anchors with `declaration_line` and
`identifier` (`text` and zero-based `column`) also link the declaration in
the full file back to its paper position. Use its identifier even when the
highlighted proof starts later than the declaration.

Record `page` and an optional normalized `page_offset` in `[0, 1)` after
checking the selected location against the frozen PDF. Retain the TeX line
binding when the PDF position is unresolved. The current reader resolves
every Lean path within the selected frozen project. It lists `sections`
in the paper-order view and builds the dependency view from actual source
imports. Both views use the same Lean files.

For an inherited project, use the documented entrypoint and distinguish the
paper's public declarations from the reused modules. Preserve published
import compatibility when it matters. Treat a source tree reorganization as
a new snapshot and regenerate its source mappings and check receipts. Follow
[Lean project setup](lean-verification.md#step-5-checks-and-review) for the
pinned environment.

1. Freeze the complete source root with `checkpoint RUN --file LEAN_ROOT`. It
   includes the `.lean` files, `lakefile.toml` or `lakefile.lean`, `lean-toolchain`,
   `lake-manifest.json` and `REPRODUCE.md` with the actual build and replay
   entrypoints. Record reproducible pinned origins for reused local libraries.
   Stage a source-only tree with reproducible dependency references.
2. Set `project_artifact` to that checkpoint ID in the separately frozen report
   JSON. The run keeps the source tree under `artifacts/<CHECKPOINT-ID>/`.
   Bind build, catalogue and review evidence to those exact files. Each revised
   tree gets a new checkpoint.
3. Use [Step 7 delivery](delivery-tools.md) with the saved acceptance receipt.
   The bundle includes that exact tree under `lean-project/` alongside the
   report, index and evidence manifest.

For each paper item, use a stable source ID and the exact manuscript location.
Preserve `lean_declarations` names, `lean_sources` file paths and
hashes, and `expanded_type_fingerprints`. The file paths are relative to the
project root. An item can use declarations in several files. Keep supporting
declarations traceable to their own files. The reader resolves displayed line
ranges from the matching frozen source and shows code availability from that
binding. Use the [source registry](source-registry.md) for the exact binding
schema and [project evidence](report-format.md#whole-project-evidence) for
the machine receipts.

## Live Verifier workbench

Use the existing `/verifier/` workbench. Surface the current paper, result and
open issues before technical details. Give scope and version in the check
records. The selected run and checkpoint drive the source, code and status in
all four reader views. Record checks and independent reviews as soon as they finish.
Update the live states from receipts bound to the current checkpoint and
evidence. Keep commands, hashes and acceptance blockers in check records.

| View | What the reader can see and do |
| --- | --- |
| Node dependencies | Above the graph show the current verification outcome and one row of clickable cards for revision impact, body-text definitions, citations, source evidence and remaining nodes. Use counts from the current checkpoint and mark unavailable percentages explicitly. Open with the full graph and offer a compact graph of definitions and results with verified printed numbers. Mark paths through hidden auxiliary nodes. Support pan, zoom and clicking blank space to clear highlighting. List numbered items below the graph in natural paper order with separate checks for statement code, statement semantics, proof code, compilation and proof correspondence. Selecting a row opens its original statement and Lean code. |
| Lean source | Offer paper order with the main results entry, numbered sections and shared sources. Offer dependency order with the project-relative tree, direct imports and module graph. Keep the selected file when switching views. Mark unavailable imported source and show its importers. Open the paper comparison from a mapped declaration. |
| Paper comparison | Show a continuous PDF at left and the complete matching Lean file at right. Offer separate statement and proof positions when available. Selecting a position scrolls to its verified PDF location and highlights its Lean lines. Selecting a mapped declaration in either Lean view opens the same paper item and position. Preserve the printed heading and the verified TeX label, with unavailable labels marked. Let readers resize the panes and use the remaining viewport for reading. Stack the panes on narrow screens. |
| Literature review | Show scannable summaries for contribution comparisons and individual citation uses. Display bounded novelty decisions, prior-result comparisons, and recorded search limits. For each citation, show attribution and proof applicability separately, with the exact use location, excerpts and review reason on demand. Let readers filter unresolved items and open related paper items. |
| Check records | Show the task scope, route policy, acceptance and current export state. Link the report, correspondence, acceptance receipt, reproduction and optional Lean ZIP. Label the mathematical and whole-report reviews separately. |

Show missing evidence and unlocated items explicitly. Distinguish original
proof validity, a valid alternate Lean route, compilation and human review.
Show [main-statement acceptance](interface-tools.md) from the frozen interface
record independently of proof completion. Link the back-translation and actual
independent review in the selected node's details.
Show a successful compilation when the build receipt covers the displayed Lean
sources in the current project snapshot. Keep the final report verdict bound to
its acceptance evidence and show status for unfinished checks separately.
Use current command heartbeats for executing states and show command failure
separately from confirmed manuscript findings. An offline report shows the
archived outcome, with Lean evidence and overall acceptance both visible.
Use the frozen source excerpts when the PDF location is unresolved. Preserve
reading position on refresh or a live update while the run, selection and
source bindings match. Follow the [live loading and version rules](../../../../docs/LIVE-WORKBENCHES.md#synchronization-and-boundaries).

## Offline report

Every Verifier delivery produces a self-contained `report.html` for the exact
frozen version, including incomplete runs. A browser can open the single file
via `file://` while offline. It uses the five reader views above and includes
the full evidence report with scope, verdicts, blockers and reproduction details.

The offline dependency view shows the distribution of the five item checks.
Each chart counts the in-scope mathematical items to which its check applies.
Click a count to list the items in that outcome and open one in the graph
inspector. Proof correspondence reports valid alternative proofs, missing
written proofs and checked refutations separately.

For new runs, Step 5 stores checked local types and Lean excerpts once by
SHA-256 in the frozen audit evidence. The reader shows the result and source
location before the full Lean text is requested. Opening a local type, target or
proof panel loads the bound evidence and checks its hash. A standalone report
decompresses the selected text from an embedded payload.

Readers can edit the report's review note and the note and follow-up status
for each registered item. Open 审阅批注 or use 条目批注 from an item inspector
or the paper comparison. The browser stores notes separately under the run,
report checkpoint and subject hash. Export and import the notes as JSON to
move them between copies of that exact version. Import keeps existing notes
for the same locations. The exported acceptance and check records retain
their original evidence binding.

In the connected workbench, open 问 AI and choose 编辑报告 to describe a
change to the whole-report review summary or selected item's note and
follow-up state. Inspect the before-and-after preview and apply it from
the chat panel. The review area uses the same version-bound notes. In a
standalone copy, the same panel can prepare an edit request and preview and
apply a pasted proposal. Check its report hash and item binding.

For edits at a particular original passage, use 审查编辑 in the paper comparison
or 审查此步 in the proof registry. An offline copy downloads a version-bound
proposal for import into the connected workbench. A delivered version carries
the dispositions and corrected mappings supported by its recorded checks.
Follow the [source edit procedure](revision-review.md#apply-source-anchored-researcher-edits).

When available, freeze the matching rendered PDF with the input source. At
export, embed its original bytes and continuous page images, the frozen Lean
sources and mappings, command receipts and independent review. Use Poppler
during export. Show any unavailable PDF, source or verified location in the
reader with its actual evidence status and any verified excerpt. The export
also carries the separate index, evidence and reproducible Lean project.

For a multi-file manuscript, freeze the entry TeX file, its included files
and its matching PDF together. Record validated PDF statement spans when the
printed location needs an explicit binding.

## Reader and export checks

Copy only the delivered `report.html` to an empty directory and open it in a
browser via `file://` with networking disabled. Exercise the dependency graph,
merged Lean source workspace, literature review and check records. Confirm that
the literature counts, filtered uses and reviewed excerpts agree with the
current live version. Check the item-count denominators and open a matching
item from the chart. Enter a note, reload, and confirm that importing its
exported JSON restores it for the same version. Verify that selecting an
archived module in its import graph opens the corresponding file and marks
its directory entry. In the comparison, select a
paper item and verify the page position and exact highlighted Lean lines. Select
a mapped Lean declaration and verify the paper location moves with it. Check
that the Lean source view also links back to the comparison. Verify each
numbered item's category, number and statement region against the rendered PDF.
Check the exact TeX labels, declaration ranges and receipts. Include ambiguous
locators and proof-line citations when testing heading extraction. Confirm that
the HTML, index and evidence identify the same frozen artifact version.
