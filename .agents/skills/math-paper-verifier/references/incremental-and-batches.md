# Continuous author work and incremental checks

For cold starts use [the continuous author protocol](continuous-author.md).
The stages below describe the evidence gates. In continuous mode one initial
turn may supply candidates for multiple stages. A separate working draft and
the graph-triggered handoff apply only to staged scheduling.

If unchanged mathematics has completed and only a report-generation fault
prevents delivery, use [report-only recovery](report-recovery.md). This freezes
a new delivery epoch and retains the original failed run, timings and findings;
it is not another whole-paper verification or a speed benchmark.

Use the normal independent Python entrypoint. Defaults are
`execution_granularity: "paper"`, `continuous_authors: true`, and
`incremental_checks: true`. A paper batch keeps one author responsible for all
assigned items, with separate statement-freeze and proof stages. Files still
follow paper subsections. The author continues its actual CLI thread across
these stages and repairs; the new absolute task directory is explicit. Only the
controller selects a committed same-owner session. Independent translators and
reviewers always start separately and cannot continue the author's session.

The native inventory author can continue its own run-local session when
revising the proposed inventory. Independent source census and graph-review
sessions are separate. Intake supplies the inventory roles with numbered
frozen text, rendered pages and mechanical candidate IDs. A compact source
pointer selects exact lines or a unique quotation within them. The controller
recovers the original excerpt and offsets, then runs the same source checks.
The independent census records observed clauses, risks, proof steps and the
roles of dependencies. The proposed inventory remains the production registry.
Run `source_preflight.command` with the draft's relative path appended before
returning an inventory. Resolve each structural error against the frozen text.
For a readable invalid draft, `inventory_problems` names the affected items or
duplicate IDs. `reference_problems` gives the exact registered occurrences and
the corresponding role or binding errors.
Regional authors use the same command with their assigned `--region`. The
controller checks the local ownership and joins the available candidates for
diagnostics. Submit the local region without waiting for other authors. For a
missing cross-region label with a unique frozen position, the program first
asks that region to revise its proposal. Keep unrelated regions intact and
retain the independent graph review after the join.
For a repeated local premise ID, the join checks each declaration and consumer
against its node and inference. Inspect the renaming receipt for unambiguous
bindings. Resolve any ambiguous source or citation role within the owning region.
The local check also identifies each item without any claimed statement
before other regions finish. If a submitted region still has such omissions,
the controller asks its owner to finish those source records. It does not
derive a mathematical claim from a heading.
An explicitly consumed definition or earlier-result premise supplies a proof
edge in the registry. It can also have a separate statement role. The
controller derives the edge from the premise's exact recorded upstream IDs,
and the independent graph reviewer checks the mathematical use.
For a compound statement with dependencies use `n.clause(..., allowed=[...])`
for each separate conclusion or link its named local check. Pass `allowed=[]`
for a clause that needs no manuscript item. Select only the dependencies
appropriate to this conclusion. The program copies its exact source span and
claim into the corresponding obligation. Check `inherited_clause_permissions`
and `clauses_with_all_statement_inputs` in the first-pass preview for older
or wide permissions. A reviewer still checks each list against the source.
Compare `statement_in_exclusion` against the actual excluded prose. Verify
`split_proof_sentence` at the word boundary. Check distant inferences in
`check_separate_proof_passage` and register separate proof sources as needed.
For `hypotheses_with_introducing_step` inspect whether the fact is assumed
or derived and name the introducing step when it is derived.
Check the source passages indicated in the independent census preview when
it is available. Review candidate dependencies, risks, and separate compound
clauses against the source. The proof-context preview identifies allowed
dependencies without explicit recorded use. Add only the premises the written
inference consumes. The previews record no acceptance. The controller repeats
the structural checks on submission. For large graphs, the review roster partitions the exact source
and census checklist before joining the independent judgments.
When only part of the inventory needs rework, use the edit form against the
exact run-local inventory basis. The controller rechecks the full result.
For a within-item proof reference, bind its earlier labeled premise and
consuming inference. Use the inter-item graph for dependencies across items.
The graph-review outcomes ledger preserves both the earlier reviewer identity
and the exact current scope when an unchanged partition rebinds. The whole
manuscript coverage judgment is always fresh.
When an earlier whole-paper coverage concern is accompanied by source-located
findings, those findings veto the affected local bindings. Independent positive
judgments on exact unchanged evidence remain eligible for reuse. A whole-paper
status of unresolved or a negative section decision keeps its wider recheck.
An individual TeX reference-role judgment can also rebind when its occurrence,
owner, target, premises, and statement context remain exact. The full graph
dependency and coverage judgments use the broader evidence binding.
Local material records follow their assigned nodes and dependency closure.
Global material records still bind every scope.
The controller checks clause-group coverage and distinct owned certificates
before reusing earlier graph decisions. A reviewer of a changed clause
receives its related clauses and the certificates already reserved by unchanged
siblings. The controller rejects a certificate reused for two distinct
obligations in that group. The review
packet automatically includes exact source-context comparisons for its scope.
Repeated source passages link to exact excerpts in the scoped passage file.
Compound statement clauses stay together. Proof observations and references
are assigned by the lines where those inferences and uses occur; their
owning statement and proof context remain available to the assigned reviewer.
The graph worker request supplies a local preflight for its submitted JSON and
exact checklist coverage. It uses the installed verifier and gives an error
before submission for missing, repeated, or stale rows and census observations.
For a proposed new premise the preflight also checks its introducing step
against the ordered steps of the owning node. Use the reported earlier steps
and the source to correct the origin. If the text leaves it ambiguous, retain
the finding for adjudication without the optional structured edit.
It checks that each matched local obligation is registered to the correct
node and that mandatory compound clauses have distinct checks. It also checks
whether proposed closure agrees with the recorded individual judgments.
For additive fixes with exact existing IDs, a graph reviewer can propose a
dependency edge, attach a registered premise to its consuming inference, or
register a local check using the finding's exact original source.
The controller binds the proposals to the exact previous inventory and checks
the resulting source registry. If findings remain, the compact revision starts
from the candidate with the compatible edits already applied. If a batch is
structurally incompatible, the controller narrows the conflict and retains
valid edits with separate evidence. A complete mechanically applicable proposal can
go directly to fresh independent graph review. A new Lean proof or mathematical
verdict never follows from applying a registry edit.
Each applied edit records its actual proposing session. The program preserves
original authorship and rechecks affected judgments independently. Positive
judgments from other sessions can rebind only to unchanged assigned evidence.
Independent dependency additions to the same check are combined against the
same reviewed baseline. The program can locate a source-only premise update
when its original passage intersects exactly one registered use. Any corrected
source offset is recorded with the unmodified review proposal. Ambiguous
locations still require an author decision.
For a page objection give the exact registered excerpt for that part.
Use `r.locator` separately for statement and proof when their excerpts
differ, even on one line. Inspect `locator_passage_errors` and preserve
an objection about the source boundary as its own source finding.
If a reviewer proposes the same passage both as a premise's main origin
and as supporting evidence, the local author must choose the role and
address both reports. When `source-repairs.json` lists `exclusions`, compare
each option with the original prose. To carve just the exact registered
statement use `p.carve(i, key, reasons)` with the local finding number, the
original string index and a reason per remaining part. The program binds
the exact surrounding text. Moving the statement or removing an entire
exclusion requires a full-scope decision. Independent scope review follows.
For premises that combine an exact definition or earlier result with a
separate original specialization, keep the primary source and register each
additional passage with its role and applicability reason. The program binds
the passages independently, preserves the existing premise and recalculates
affected proof and local-goal review signatures. Use the premise-source
section of the report to examine those passages together.
When opted in, the controller starts isolated Lean exploration at intake.
The support worker investigates reusable infrastructure. The primary draft
worker tackles the core construction and written proof. A finished draft
reaches the actual statement or proof author only under the same intake hash.
The author selects what to adopt and recompiles it in the official worktree.
Ordinary jobs can start while drafts are still running. The draft has no
review authority. Back-translation, source review and proof review consume
the same formal evidence as a run without exploration.
If the exploratory native process reaches its deadline, the controller can
select candidate files using its local compiler outputs, then scan and build
those files from the pristine scaffold within a short recovery allowance.
Only passing source is offered for adoption. Token counters from the
interrupted worker are reported as partial observations.
For a completed draft the program binds every submitted file to its exact
project-relative source. It can resolve a leading `project/` directory
when the two possible locations are unambiguous.
When the full-paper statement author continues its own committed primary
draft on the managed scaffold, the program stages exact module sources within
the managed Lean library and records each file hash. The section files and
entrypoint stay authoritative for final integration. The author chooses the
applicable modules and ensures coverage in the current compiled project.
The proof or citation author can start with Lake products copied from the
preceding program-owned build when the entire Lean source tree and compiled
manifest still match. The copies belong to the editable author project.
The controller never imports those author-side build products into a later
formal check. Final isolated rebuilding and kernel replay still run.

For larger papers select `section`: the controller groups items by subsection,
joins cyclic groups, and runs ready branches concurrently. It freezes membership,
prerequisites and planned files. Workers use the prepared project and
`reuse-candidates.json`; they do not launch a nested pipeline for every item.

Every item, definition body, mandatory goal, local context, inference step and
source use retains its own record. Back-translation and independent review
must cover the exact per-item checklist; one omitted item blocks publication.
The proof-author checklist groups steps that cite the identical original
passage. The author judges whether the steps share a derivation under their
respective premises. Lean checks each certificate and every source-to-proof
binding individually, even when the Lean fragment or theorem is shared.
An enabled written-proof audit starts after the source graph is accepted,
alongside Lean statement work. Clear source-only proofs with complete step
coverage retain their original independent review when the edition, inventory
and graph match. The proof-route review still needs the compiled snapshot.
Findings, repairs and unresolved originals receive the usual complete review.
The process observer reads committed ledger state without acquiring its write
lock. The controller publishes progress immediately on changed tasks and
periodically refreshes the elapsed-time snapshot while the frontier is steady.
Compilation precedes review. Integration compares every batch member and all
previously accepted nodes with their frozen bindings. Acceptance coverage is
recorded separately for statements and proofs. A proof already present during
statement translation is not a reviewed proof. Its closure may change before
its own proof batch; its statement, definition body and local goals stay frozen.
Previously reviewed proofs, including their dependencies, must remain identical.
If a paper-batch statement candidate already includes compiling proof sources,
exact inference mappings and every required proof certificate, the controller
carries the same-run candidate into Step 4 once statement review clears. Proof
compilation, frozen-interface comparisons, independent review and integration
remain part of the normal workflow. Incomplete candidates open the ordinary
proof author worktree.

Set `review_parallelism` above one to review a large compiled batch in
parallel under the request's `workers` limit. Each statement review receives
its own Lean-only back-translation of the assigned statements and local goals.
The controller joins disjoint reviews of one checked snapshot before merging.
Use the numeric IDs in the review index when available. The controller
expands the individual decisions and rejects stale IDs, duplicates and
incomplete coverage. Reports contain the same per-item evidence.
With `parallel_statement_review`, the direct source/Lean comparison starts
as soon as the preflight succeeds, alongside blind back-translation. A
separate reviewer checks the round trip after back-translation. Integration
waits for complete independent checklists for both dimensions, bound to the
same compiled batch. A reused round-trip judgment also requires the exact same
per-item translation text and translated local goals.

For a changed Lean module, append its project-relative file to
`incremental_lean_check.command`. Inspect the focused diagnostics and consult
the full log when needed. Use Lean language-server inspection for goals and
library lookup. The controller independently audits the submitted source.
Every deferred proof change is recorded in `integration-differences.json`, and
the final proof aggregate requires independent proof integration for every
non-definition item. Missing legacy phase coverage stops as a controller problem;
rebuild the checked integration chain rather than rewriting mathematics.
Existing inference
locations cross the statement/proof barrier through `interface_checks`; later
merges use their checked integration audit. Missing handoff bindings stop before
compilation as a controller/dependency problem, never as mathematical proof
rework. Compiler-derived ranges and exact inference-fragment hashes remain
mandatory after integration.

`candidate-template.json` removes compiler-only transport fields and preserves
available mappings. Its author-side preflight checks each local goal and source
premise ID, which premises are original hypotheses, whether an established
premise has a positive certificate, and whether a construction names its
actual witness. The optional compiled preflight also checks whether witnesses
are used and returns dependency paths and declaration ranges for proof fragments.
Resolve the reported IDs and ranges during authoring. The controller still
compiles, freezes, and independently audits the submitted evidence.
The same compiled preflight inspects the actual frozen declaration types and
definition bodies when a proof or citation candidate supplies a starting
interface receipt. It reports the changed declarations and their current
Lean ranges before the integrated audit.
If the proof reviewer identifies a route that needs an author-supplied repair
record, keep that judgment. Use `review_preflight` for the affected item and
required classification. The program sends the item to the proof author so
the evidence can undergo the ordinary checks and independent review.

Use the optional `premise-bindings.json` for a Lean proof available at several
original inference locations. List the exact local goal IDs that can use it.
The controller expands the list into the ordinary per-use records, rejects
unknown and conflicting uses, and checks each local obligation in Lean.
The author can choose `all_assigned_uses` for one premise ID when the same
certificate is applicable in every assigned context. The active scope
determines those uses. The checklist identifies an earlier registered claim
when it has the same source passage. The author still checks that it
establishes the required premise at each use.
A positive proof submission must bind available source premises before the
proof check and independent review. The author preview lists the blocking uses
and failures are returned before compilation. Citation premises and the external
facts assigned to a particular operative use can be completed at the citation
gate. Conditional, refuted and interim outcomes remain distinct in the record.

For a fresh, empty managed Lean scaffold, the controller creates the
paper-order library and the planned section files before the provisional or
formal paper author starts. The author can compile the exact planned module
paths immediately and supplies their mathematical contents.
When the same run's provisional modules bind exactly to the approved section
locations, the controller can stage them in the empty files. It checks the
artifact hashes and local import closure of the staged modules. The statement
author submits the current interfaces for the usual kernel and independent
semantic checks.

If a resumed author has the same frozen assignment and prerequisites, the
controller can seed the new working tree and candidate template from that
author's previous committed submission. The original draft and its record stay
bound to the earlier attempt. The agent applies the current findings, and the
new submission receives the normal checks and independent review.

Baseline code and old run acceptance never imply current acceptance. The controller can
rebind individual reviewed items after checking their source, current compiled
statement/definition, goals, environment and (for proofs) proof closure and
inference-fragment hashes. Batch membership alone does not invalidate an item.
Dispatch only changed items, then combine evidence under the full exact-coverage
gate. Preserve each original reviewer identity and artifact binding; never imply
the new reviewer inspected inherited items. A completed review with findings may
supply only its individually clear items: exact coverage, positive checks, no
own finding and (for proofs) a valid, faithful/routine route are required. Other
items remain fresh obligations; combining them must retain the unresolved finding
and its verdict. An explicit newer mathematical finding
blocks reuse even if code is unchanged. Goal-source/context changes reopen their
statement-fidelity checks even when the main theorem type is unchanged. Proof
review packets include dependency differences for the assigned nodes; the final
coverage gate still uses the complete original inputs. Repair records remain
global obligations and require fresh review. Author code can be rebound across old
batch boundaries only when checked branches restore the same complete source
tree. Missing coverage, conflicting trees or changed mathematics need an author.
An inventory correction first snapshots the latest checked mathematical head.
After independent graph review, inheritance compares each batch against that
epoch, separately for statement and proof impact. A citation-application change
requires fresh review of the affected proof; a background-only bibliography or
locator correction reopens citation evidence without rewriting mathematics.
Unchanged statements are not
translated again merely because the graph has a new version. These are new
bound receipts, not restored job states or a blanket old acceptance flag.
Source-only census and bounded literature results retain their earlier identities
only when manuscript, scope, obligations and source documents match exactly.
Source-span coordinates are normalized by program only when their exact excerpt
occurs uniquely in the named frozen file. Both proposed and resolved coordinates
are recorded. Repeated/absent excerpts and mathematical interpretation return to
the worker; no fuzzy text substitution or source edits are allowed.
Search dates and limits stay intact; final review and historical applicability
checks remain required.

At Step 5, Lake finishes the default build and the independent build from the
extracted source ZIP. Declaration extraction and kernel replay then read the same
completed isolated build concurrently. The controller joins both receipts and
compares the full replay target set with the extracted catalogue.

The native Codex adapter schedules independent reviews as their inputs become
ready. Historical material and citation provenance can be checked before the
final Lean replay. Proof-relevant citation applicability needs the current
checked certificate. The manuscript reviewer independently inspects the fixed
report as a whole and adjudicates its remaining checklist. The report review
can start while documentary reviews are still running. Each role sees a packet
of exact evidence and pointers to complete source material.

For a retry within the run, the controller rebinds individually clear judgments
when the original source, checked mathematical evidence and assigned review unit
have the same fingerprint. The receipt preserves the actual original session
and attempt. Affected or adverse units are reviewed afresh. The current report
always gets its own independent inspection. The controller verifies the union of
the role checklists against the full acceptance policy.
If the optional local Playwright/Chrome test installation is available, the
controller opens the fixed draft offline before sending the report reviewer. The hash-bound result
records coverage of its graph, Lean and citation links, author passages, and
documentary statuses. The independent workers can inspect that evidence without
rebuilding browser checks for every paper and still judge the semantic record.

The controller owns persistent `.runtime/lean-workspaces/`, updates changed
sources and retains unchanged timestamps. It verifies compiled-product hashes
before reuse; unrecognized products are quarantined and rebuilt. Workers'
`.lake/build` directories are never imported as trusted evidence.

Snapshots use independent copy-on-write files on supported APFS volumes, with
ordinary copies elsewhere and unchanged byte-hash verification. Large ledger
payloads are stored losslessly compressed; old plain JSON ledgers remain readable.
Per-node environment references resolve to one hash-checked import map in each
check. Older inline maps remain readable with the same fingerprint comparison.
Optional cache storage exhaustion does not discard an existing compiler receipt;
mandatory evidence publication and final acceptance still have to succeed.
Do not remove proofs, frozen inputs or audit history to make room for caches.

A checked author branch may be restored before its first merge, for statements
as well as proofs, by three-way merging its frozen base into the current head.
Conflicts require a worker. Rebind declaration ranges only from compiler evidence
whose source-file hash matches the restored file. An older stem locator must not
overwrite a newer proof branch's range. Preserve unchanged inference explanations
and original review identities; current compilation and exact review bindings
remain required before inheritance or integration.
In an exact whole-paper rerun, restore the checked statement snapshot when
the prior delivery has a different layout. Rebase the saved proof branch on
that checked stem. Use the compiler receipt for each exact phase snapshot.
Use specific imports when preparing new source. A shared Lake dependency can
provide the pinned package environment without a project-level umbrella import.
Ancestor candidate projects are carried forward as code-only material even
when they are outside the selected mathematical checkpoint. They cannot supply
an inherited review. First branches record their actual checked base so a later
three-way merge does not use an older manuscript edition by mistake.

Module evidence reuse requires matching source/import-closure/configuration/tool
hashes, compiled module parts and current external-import fingerprints. Unknown
import syntax triggers conservative invalidation. Receipts distinguish fresh
extraction from rebound rows and retain their original provenance. The global
development check uses the controller's existing integration workspace. The
final full build and independent rebuild from the exact clean ZIP, all-declaration
and axiom checks, and kernel replay execute anew. Historical isolation never uses manuscript
build caches. Compiler or cache success is not a semantic verdict.
A development check may rebind a subset of a stronger immutable compiler
receipt only when the entire source tree, real compiler/extractor, external
imports and every requested goal/proof comparison match. A missing comparison
is a cache miss, including a missing negative comparison. The receipt records
that no new process was executed and that final replay remains unsatisfied.
An immutable current preflight receipt can supply this check after an identical
merge, with the same source, tools, imports and comparison requirements.
Changed sources/imports fall back to current compilation and extraction.
Proof-review inheritance also checks exact source and step dependency diagnostics.
Version review compares current integrated evidence with the previous integrated
evidence, using earlier checkpoints only when the previous version stopped there.

Observe `incremental_workspace`, `module_evidence_reuse`, audit-cache and rework
events. Diagnostic settings `execution_granularity: "node"` and
`incremental_checks: false` retain the previous strategy with the same criteria.
Review packets show actual typed Lean source and small definition bodies inline;
large compiler expressions are stored losslessly in hash-bound `lean-bodies/`
attachments. Read the named declaration first and open an attachment when needed;
do not repeatedly read whole compiler catalogues. Blind translation attachments
contain Lean only, without manuscript excerpts or author explanations.
Very large printed types may use `.json.gz`. Verify the compressed
file against its reference, then read it as gzip-compressed JSON.
The reader checks the expanded content against its filename as well.
Ordinary JSON attachments use the existing format.
The default view summarizes environment import vectors by hash/count; the full
vectors remain in the immutable receipt. Identical input aliases share one
reading packet. This reduces reading overhead without changing machine checks.

Before proof/citation editing read `frozen_declarations`: it names actual approved
non-proof declarations and their original code. A source relocation/format change
is only an advisory difference; actual compiler types/bodies decide drift.
If those bindings change, the machine names the declarations/imports in
`interface-freeze-diff.json`. Restore accidental changes in the proof task;
request statement rework explicitly when mathematics requires a new stem.
The program resolves that request by batch membership, not its first node's ID.
A controller routing failure stops the run with the real candidate/error intact;
it must not keep unrelated workers running or leave a phantom running state.

Subsection layout is a preflight requirement, before back-translation and
independent mathematical review. Read per-node `batch.node_files`, then use the
compiler-derived statement/proof locations. `source-layout-check.json` lists each
node, declaration, actual file and expected file. Move arguments to the planned
subsection and shared prerequisites to Support while preserving actual frozen
types/bodies; a required file move is allowed. Integration still checks the layout.
Proof author preflight reports unambiguous draft declarations in the wrong
section before building, and checks actual compiled locations when requested.
Proof preflight also checks the unchanged, unassigned frozen local certificates
that integration will retain, in the same Lean extraction. It never replaces the
assigned candidate's choice. An identical integration can reuse that stronger
receipt; final rebuild/replay remain fresh. All frozen stem declarations are
inspected before proof review, including stems outside the current proof batch.
An explicitly authorized prior theorem can supply its checked statement at a
local inference. Its proof internals remain in the full dependency and axiom
records. If the local check relies on its own item's conclusion through that
theorem or any helper, preflight reports the actual path.
Before program-routed mathematical rework, a completed-frontier checkpoint keeps
actual compiled/reviewed evidence, including unmerged independent reviews. It
does not restore acceptance: ordinary per-item source/Lean/route checks decide
reuse, and newer adverse judgments continue to block their affected nodes.
Capture before rebasing a branch. Export each record's task parameters from its
actual frozen `controller-context.json`, never from the mutable current job row.

Token totals are observed counters, not estimates. Native CLI events report
session totals: for continued authors the controller records the raw totals and
subtracts the previous observed totals once. Missing/reset counters stay unknown.
The reader distinguishes unique sessions, turns, continuations and inherited
items. A timed-out native session
without final usage remains explicitly unreported; the reader labels known
totals as incomplete instead of assigning zero to that session.
Process deadlines use a monotonic clock; receipts retain wall and monotonic
durations separately. Stage wall intervals and measured worker totals are not
interchangeable, particularly after machine suspension. On macOS the program's
`prevent_idle_sleep: true` default holds only a process-scoped idle assertion and
releases it on exit. It changes no power settings and cannot guarantee operation
with a closed lid; retain checkpoints across suspension.

After an explicit pause completes, keep the old run and start a new run with an
exact native baseline. A null baseline subject imports current completed
evidence, its checked head and saved candidate code. Never resume changed code
over frozen bindings.
If a newer registry correction was committed after the checked mathematical
checkpoint, set `baseline.inventory_subject` to its exact native attempt.
`baseline.subject` still selects the mathematical evidence; the separate
inventory is only a candidate and must pass current structural checks and
independent graph review. The program carries its supporting review artifacts
into source-aware worker packets, never into blind back-translation.

`scripts/benchmark_incremental.py RUN --job CHECK_JOB --output NEW_DIRECTORY`
compares actual machine checks on an already checked snapshot without model
calls. It rejects changed node bindings or declaration evidence. Compare whole
runs separately: warm continuation and an incomplete older run are not equal
cold-start workloads.

A newer native registry can come from another run: keep `baseline.path` and
`baseline.subject` on the checked Lean checkpoint; set `baseline.inventory_path`
and `baseline.inventory_subject` to the exact newer registry or graph-review
checkpoint. The program requires identical manuscript bytes and effective scope,
verifies actual artifacts and normative rules, then may rebind its independent
census and exact graph review. Mathematical impact is still measured against the
older checked interfaces; no whole-paper acceptance is imported. Whole-paper
revision and whole-paper verification have the same effective source scope.
Identical source bytes plus different registration windows do not imply a global
notation change; actual unregistered source edits still invalidate conservatively.

## Working continuously across review gates

Each completed graph-review wave, including a wave requesting revisions, can
release individual subsections in a prompt-paced run. The controller checks
the subsection's source coverage, bound prerequisites and outstanding findings.
Released subsections use the actual Step 3 compiler, independent blind
back-translation, manuscript comparison and back-translation comparison. The
original graph wave and source receipts bind every local job.

The full statement stage reuses each independent decision only when the
source, actual Lean evidence and review assignment still match. A compiled
section with conflicting file edits is offered as a separate source project
for reconciliation. The integrated project still undergoes the full graph,
all proof and citation checks, independent final review, and archive replay.

During fresh whole-paper work the controller can resume the same observed
author on provisional source obligations. The author edits one working project
and uses `check-author-file` with the optional `--candidate` to compile a module
and check its submission against the currently assigned goals. An independent
reviewer can return advice on an immutable compiled working module. Early advice
carries its edition, version and author/reviewer identities. Each observation
must locate the quoted passage and the named Lean declaration. Read the
per-observation reason when a row cannot be bound. If the author times out,
the controller can recompile saved Lean files against the intake layout.
The formal writer receives uniquely located draft declarations, their actual
and expected files, and the current premise list in the candidate template.
Supply the remaining goals and prove each open use when required. Formal
statement review still requires direct source review and blind translation.
A local proof window requires formal clearance of its own statement,
proof and context prerequisites. On merge, the whole integrated project and
all frozen interfaces are checked. The accepted proof windows and the current
window must discharge their positive proof obligations. The merge receipt lists
future premise obligations by node, goal and premise. A controller-scope error
identifies a gate whose assigned author cannot supply its required inputs.
The final integrated project must discharge every required proof obligation.

After a revision, compare statement inputs and proof inputs separately. Use
the compiler's declaration types, definition bodies, dependency closures,
local certificates and exact source steps. A theorem whose statement survives
a proof edit can retain its statement review. A different original argument,
new adverse finding, changed repair or changed premise reopens its affected
judgments. Incomplete historical extractor data can require fresh review.
The artifact identifies the earlier reviewer and version for every inherited
judgment. The graph coverage decision is renewed on each changed checklist.

Citation collection can run against a provisional registry. On a revised
registry, retain a documentary judgment only for an identical occurrence and
relevant context. The worker can reopen the archived primary document even
when the applicability judgment needs to be made again. Literature comparison
uses isolated Lean projects. Each comparison rebuilds its own predecessor
before checking its bridge or separating example.

### Rolling evidence and costs in 0.9.49

Use the same Python entrypoint. For multiple review groups set the explicit
prompt-paced profile and provide adequate process and worker capacity. Automatic
three-slot execution normally has one statement group. Small assignments stay
together. Never split the source to manufacture more workers.

1. A shard can suggest work in the author brief. A committed wave can release
   ready nodes within a subsection. Do not publish draft observations as passes.
2. Use the supplied lean-index-template.json when available. Enter the actual
   declaration and local goal names and exact inference fragments with reasons.
   Retain explicit source ranges for ambiguous anchors. Reconcile continued-index.json
   before submission. Compile through the provided author commands to share
   identical builds. A raw Lake invocation does not participate in request joining.
3. For blind translation use translation-index.json and return each reading
   with its exact packet hash and row index. Other reviewers use review-brief.json
   when present. Consult the complete evidence when the reading view is insufficient.
   Every assigned decision and its reason are required.
4. The controller coalesces the ready proof targets after reviews return. Continue
   the current Lean project. Treat historical search leads as unverified material.
   The controller may test an isolated archive candidate before the last reviewer
   returns. It checks the final integrated edition separately.
5. Inspect ./mpv timings RUN. work_cost separates cumulative agent process
   time, occupied intervals, dispatch waits, token coverage and repeated
   attempts by triggering event. Follow ledger paths to determine the cause.
   An observed repeat can include essential new mathematics. Never interpret
   the repeated total as recoverable wall time.
