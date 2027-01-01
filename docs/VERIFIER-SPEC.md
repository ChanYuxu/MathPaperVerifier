# MathPaperVerifier specification — program-driven edition

The normative mathematical requirements are the unchanged, hash-bound original
[VERIFIER-SPEC](../vendor/pmr_v1/docs/VERIFIER-SPEC.md). Its requirement IDs
1.1–7.5 and A.1–B.4 are retained. This document defines their execution and
receipt model in this independent repository. The original document's shell
commands describe its original implementation; the new user entrypoint is
`mpv start`, not a sequence of old manual commands.

## Current contract for 0.13

[Workspace layout](WORKSPACE.md) and the [implementation matrix](BUILD-CHECKLIST.md)
describe the physical boundaries. The current execution contract below governs
new requests. Older release notes describe the evidence they introduced and
remain applicable to the relevant task and edition. Old bound runs retain their
own policies and receipts.

The unit of verification is one identified manuscript with an explicit scope.
A finding about its wording, argument, proof implementation or priority remains
distinguishable in the reader. The program owns selection, accounting, identity,
scheduling, retries, proof-state checks and publication. Agents determine the
mathematics and justify judgments against the current evidence. A job state
change is a ledger update. It need not cause a fresh model turn.

### External proof evidence and returns in 0.13.24

* For external paper batches, index the submitted Lean before requesting new
  mathematics. Expose only unambiguous names and compiler locations from an
  unchanged project. Match exact markers separately from type and name hints.
  The author selects each witness. Keep frozen goals, source premises, local
  dependency limits, construction witnesses and every substantive step.
  A matching name, marker, type or compiler result never supplies a verdict.
* Keep the existing prerequisite gate for provisional authors. A graph
  reader may retrieve the exact text for several questions once. Preserve
  each distinct occurrence, decision, match, objection and review identity.
* For the same external statement or proof task and session, an explicitly recorded
  substantive completion may remain in the editable draft on identical inputs,
  goal, assignment, branch and validated source spans. No review travels with
  it. Preserve its classification and keep original and repaired results separate.
  Offer the compiler's exact declaration range and dependency choices for an
  unchanged checked proof. A routine completion with no registered steps may
  explicitly select the whole source node. The author identifies additions, permissions, effect
  and affected steps. Independent readers reassess all required repair judgments.
* Run compiler-backed preflight for external paper submissions. Report missing
  repair dependencies together, with an actual path per violation. The final
  gate applies the same rules. Missing permission never becomes implicit.
* A recorded extraction kill after a successful build permits one retry on
  unchanged input, with the same modules, comparisons, inspections and kernel
  obligations. Preserve the failed process record. A repeated kill blocks
  the machine check. Cancellation stops work and a concrete certificate
  mismatch takes precedence over retry.

### Indexed review and external candidate handoff in 0.13.23

The source reader may combine grouped and individual judgments in one submission.
The controller supplies exact checklist IDs and identifies census matches.
The optional helper resolves explicit owners and local checks, collects entry
errors together, and rejects gaps or repeated IDs. It supplies no decision,
owner or mathematical rationale. The normal preflight and independent validation
run over the expanded answers, including adverse and unresolved findings.

An external paper batch may reuse an early author's entire submission when all
assigned targets, statement and proof bindings, current source references,
unmodified Lean files, layout, mappings and required local goals agree. Bind the
original attempt, session lineage and compiler receipt. Never charge a second
author turn for this transfer. Partial coverage or changed inputs require normal
reconciliation. Retire the optional draft if no statement binding survives.
An invalid evidence hash is an integrity failure. The handoff conveys no
acceptance, machine approval or independent judgment. The ordinary compiler,
backtranslation, independent reviews and final checks still apply.

### Statement dependencies and external verification in 0.13.22

Step 2 publishes a candidate statement graph in `statement-spine.json`.
Roots include definitions, named result kinds, main contributions and requested
targets. Follow statement prerequisites recursively. The topology digest covers
IDs and edges. It grants no semantic or coverage credit. The independent graph
checklist still includes all inventory, coverage, dependency roles, shared
passages, local goals, exclusions and whole-scope judgments. Ancillary evidence
can change while the topology stays fixed. The monitor records provisional
readiness separately from any accepted node status.

When an exclusion changes under a single section objection, the old and new
exclusions and every original objection can be supplied together to a fresh
reader. The controller requires an explicit decision per affected key. Missing
or ambiguous prior evidence falls back to full reading. A common repair site
groups opinions for editing only. Every finding retains its identity.

Standard staged external verification in paper mode may prepare one batch
while source corrections continue. It needs at least three worker and process
slots, three locally cleared spine nodes and at least half the spine. Recheck
each signed slice, its prerequisites and the immutable receipt before dispatch.
The batch performs mapping and compilation only. Unchanged external trees can
seed exact per-item mappings. File edits require compatibility of the whole
batch and its imports. The full graph, ordinary Lean checks, independent
translation, review and final acceptance still run. Do not open a new batch at
graph closure or retry a failed preview as a manuscript repair.

Step 3 computes the earliest compatible paper-order file for a proof from
source locations, statement prerequisites and the transitive physical locations
of required proofs. Keep the original section, TeX bindings and proof edges in
the source inventory. Only the execution plan can move the Lean proof. Drain
old node workers before replacing a plan. Step 4 may reuse exact checked
fragments from the external writer, with all final checks intact.

### Repair decisions in 0.13.21

These rules supersede the earlier routing rules. The seven acceptance steps and
independence requirements apply to all execution modes. The controller records
progress separately from mathematical approval.

| Handoff | Controller obligation | Agent responsibility |
|---|---|---|
| First inventory or local edit | Group uncovered inferences by owner. Freeze each mapping obligation and the checks allocated to it. | Supply the local proof, identify shared checks, explain a connective step or flag an allocation question. |
| Independent source review | Bind the complete group to its dependency decision in `inference-review.json`. Require current Lean and original-step receipts separately. | Explain coverage for the group and locate each gap. The author's classification never grants credit. |
| Returned findings | Store one frame per review, including unlocated findings. Resolve citation uses and unique internal references separately. Compare evidence at the applicable step, clause, reference or source. | Use one author turn for related repairs. Decide the mathematics and how to correct it. |
| Split adjudication | Keep prior negatives in the sealed review. Withhold repeated proposals from the edit packet, keep them in `pending_registry` and force fresh owner and dependency readings. | Address each outstanding objection against the current source, with reasons. Preserve unresolved findings. |
| Recovery | Resume a failed judgment only on an explicit outstanding adjudication with the original issues. Verify the new reader and current inputs. | Reassess the full assignment when the earlier adjudication could not be verified. |
| Research during registry edits | Allow an active research search to finish as a document archive. Reset its live job, invalidate downstream authority and wait for graph clearance before reassessment. | Reuse available primary evidence and queries. Assess current claims and scope independently. |

A source overlap warns about possible aliases. Separate bound sibling steps
and disjoint registered clauses or uses can share a line. Changing IDs,
check order or commentary alone earns no credit. A previously adjudicated
site has at most one additional repair on changed evidence. An unverified
owner migration or missing history cannot authorize a split. Ordinary
returns keep conservative fallback for unknown scope and repeated aliases.
Only a current verified independent resolution can close a deferred issue.

A new source-only passage can require a supplement even after three unrelated
preflights. Replaying the same frozen passages cannot extend that allowance.
Machine checks track failures by target and basis, including nonconsecutive
repeats. Three occurrences of the same basis stop automatic attempts when
no other target can progress. Unlocalized technical churn is bounded at eight
visits per target. Incomplete requests, failed worker responses and unsupported
formats keep conservative guards. Stopping never establishes a mathematical result.

### Evidence and bounded source repairs in 0.13.20

1. On the first inventory, inspect uncovered steps in a single preflight.
   After a change, inspect the affected steps and their premise and goal
   bindings. Freeze `inventory_checks.inference_plan` before independent
   review. Every target step needs a Lean mapping and an independent
   original-step judgment. A statement clause alone cannot certify a derivation.
   Shared proofs may serve several inferences. Each use retains its own
   snippet, declaration binding and independent judgment. The dependency
   reader decides whether separate local goals are needed. The controller
   compares the frozen plan, source review, checked Lean bindings and proof
   review at acceptance. Missing evidence blocks clearance.
2. Normalize reviewer offsets only for an exact quotation with one occurrence
   within the specified frozen file and line range. Preserve the submission
   and log adjustments. Repeated, absent or differently scoped text receives
   no guessed binding. This operation cannot certify a mathematical edit.
3. Separate registry defects, citation use, attribution, statement and
   inference in the repair record. Keep both kinds of objection even if they
   occur on the same line. Reuse only eligible independent positives on
   unchanged evidence. Reopening a coverage question preserves the guards on
   all consumers. One submission can address many issues in the same owner.
4. For a fully located registry return, track previous evidence by issue and
   source range. Repeated unchanged evidence, a previously adjudicated site
   or a fourth visit to a location triggers independent adjudication. Four
   distinct unrelated returns alone do not trigger it. Unscoped reviews
   retain the conservative return limit. A verified new defect can receive a
   repair. The same adjudicated site can receive at most one further correction
   on changed structured evidence. Rewording an objection, renaming a node
   or changing an unrelated item cannot grant another correction. A citation
   finding stays available for independent use review and never earns a
   registry retry by itself.
5. Preserve both the complete dispute request and a reading copy omitting
   routing history. Require every decision and verify both against the task.
   A verified unresolved site parks the graph and allows unrelated work.
   Uncertain scope or missing history confers no such authorization. Keep the
   execution outcome, manuscript verdict and outstanding findings separate.
   A replay never changes a frozen decision or counts as new evidence.

### Independent authoring in 0.13.19

1. Before the candidate checkpoint, sequential execution and any run stopping
   at formalization must not wait for the Step 2 registry. Keep the provisional
   backbone, source checkpoints and real build telemetry. Defer live registry
   queries and local evidence authors. A full pipelined run still requires
   checked registry rebinding before releasing an early proposal.
2. An isolated author may delegate one literal TeX proof or a disjoint inner
   line range per order. Pin the intake, exact excerpt, name, theorem header,
   target, local imports and build controls. Reject ambiguous orders immediately.
   Check the isolated compilation and tactic-only edit, rederive the contract,
   require the lead's adoption of those exact bytes and serialize same-file
   peers. Rebuild the joined modules. A stale, unadopted or unrebuilt integration
   cannot complete the candidate. Explicit reclamation returns ownership.
3. Retain the draft binding and all producer costs. The inert `mpv-draft`
   marker has no formal owner. A full provisional claim still needs its own
   candidate mapping. No adoption grants mathematical approval, source
   coverage or inherited credit. On verification, establish the formal source
   and dependency registry, independent readings, proof-route correspondence,
   local obligations and all checks on the actual integrated project.
4. The native author gets a one-call wait routine and a one-shot editor probe.
   Keep full diagnostic files behind concise replies. Only an explicitly
   brief draft check may redisplay a recent identical local failure. Require
   matching pinned dependencies, compiler inputs, source, process and log
   evidence. Record no new compiler invocation for a replay. Changes and
   candidate checks bypass this shortcut. Process failures, interruption and
   compiler-reported deterministic limits are distinct. Lookup hints for
   pinned packages and editor diagnostics have no acceptance authority.

### Local review and evidence reuse in 0.13.18

1. Resolve checklist owners from registered node, step, goal, dependency and
   repair IDs. Slashes can be part of each ID. Ambiguous rows cannot certify
   a single owner. The live reader uses the same ownership rules.
2. Trace proof changes through mathematical prerequisites and observed Lean
   edges. A reading link alone does not require another proof review. Missing
   compiler coverage widens the repair scope. A missing path never certifies
   independence or stops the reader from displaying progress.
3. Preflight and submission use the same rules for the assigned citation
   judgments. Submission rebuilds the owner and access information from
   frozen inputs. Bind an exact source objection to the occurrence and
   its document, work and result family. Preserve other uses only on exact
   bindings and independent positive readings. Keep unknown owners broad.
4. A mixed baseline can supply archived primary texts by work. Recheck file
   hashes, the edition, the specific passages and every application. Access
   logs, abstracts and metadata are ineligible as prior texts. File availability
   alone grants no inheritance of reviews or formal certificates.
5. A repeated historical objection can go to a fresh adjudicator with only
   affected works and their shared sources, dates and formal comparisons.
   Require the immediate return, unchanged inputs and unit bindings, exact
   targets and recomputed scope. Retain only reasoned valid or consistent
   readings with verified producers. Otherwise expand the assignment. Check
   the merged review and the adjudicator's own answers separately. Account
   for every issue and retain both sets of unit IDs in the decision record.

### Assignment, repair and source rules in 0.13.17

1. A short single-TeX paper has one inventory author by default. Larger
   assignments can cover several passages or sections. Submit the complete
   inventory for the assignment in one pass, including obligations outside
   explicit proof environments. Literal proof ranges are navigation hints.
   Each substantive inference retains its own ID, proof obligations, consumers
   and independent judgments. The author's binding board groups all pending
   IDs by Lean module and source span. Five suggested next actions are a
   preview only. Place a step's goals and certificates in its proof module
   even when the theorem was stated earlier. Withdraw the active index when
   the registry or checked snapshot becomes unavailable. Consult only the
   current inventory attempt and project digest. A shared source passage
   never erases a distinct use. A reader can state a common objection once
   across unchanged items, with explicit IDs, decisions and local grounds on
   each argument card. Changed witnesses and disputed roles stay individual.
2. For an active upstream correction, show a temporary dependency flag with
   its path. Leave the consumer's existing judgment intact. A repair that
   passes reintegration clears the flag automatically. Only a closed,
   independently confirmed failure of an upstream result or required component
   marks dependent support as blocked. This does not refute the consumer.
   Propagate through statement and proof dependencies. A reading-context
   citation alone gets only a direct informational notice after closure.
   Preserve independently observed Lean dependencies even on shared edges.
   A timeout or interruption is not a mathematical failure. Retain approved
   work only on a matching source, checked interfaces, proof evidence,
   provenance and review inputs. A new downstream proposition, contradictory
   finding or failed integration requires its own checks. No author or reviewer
   is dispatched solely to toggle a flag. While waiting, the reader may show
   the last successful observation for the immediately superseded generation.
   Label it as previous evidence and exclude it from current completion counts.
3. Group lookups by work. Select the accessible publication, otherwise the
   corresponding accessible preprint. Check only the selected version. Bind
   its exact bytes across uses of one work, allowing different file paths.
   Independent review must judge every use, its accessible source and, for
   operative uses, its premises and consequence. Count a source as confirmed
   only with the independent judgment and archived text. Abstracts, metadata
   and retrieval logs remain visible with their own scope and never count as
   verified texts. Each adverse judgment must bind to a matching finding in
   its review and to confirmed evidence at acceptance. Match the exact use,
   owner and documentary or mathematical scope. A premise refutation and a
   consequence refutation have separate Lean certificates. No transfer of theorem
   numbers or claims about an unseen version. When neither is available,
   preserve a separate retrieval log, skip the text check and show the
   limitation in both reports. Independent review checks the log and records
   a reasoned `not_applicable` for `citation_source`. This cannot count as
   verified text. A run with only such limitations closes as
   `completed_with_findings`, with `source_notices` separate from mathematical
   findings. Never waive operative Lean certificates, a known discrepancy or
   an explicitly requested recheck. A missing lead cannot support priority.
   Legacy unresolved records without an access receipt remain open.
4. Draft reports and independent readers can run concurrently. Defer only the
   aggregate report reader while its evidence readers are runnable or running.
   Record observed partial token counters once per session, including when a
   sibling was interrupted. Combine observed fields across retry waves and
   preserve the first wave on cancellation. Reject repeated reader identities
   while retaining measured counters for unrelated new readers. Partial totals
   are lower bounds. Parallel durations
   are not additive wall time.

### Three phases on one seven-step loop

| Boundary | Input and completion record | What may overlap | What is still required |
|---|---|---|---|
| 1 · Author | Frozen source and a verified blank managed scaffold. A single lead can write, check and integrate Lean continuously. `candidate_snapshot` records the actual catalogue, coverage, incomplete items, project digest and any `candidate.zip`. | Initial source reading, rendering, dependency review and evidence collection can overlap the writer. | A partial handoff is labelled partial. A complete candidate covers the provisional map only. Neither status clears the independent source checks. |
| 2 · Verify | The manuscript plus the submitted candidate or an explicitly trusted external project. `acceptance` records the current assessment and open conditions. | Separate readers may work on ready portions. A source edit affects its own consumers and verified reuse decisions. | Preserve every required direct and blind semantic review, proof route, local check, citation, historical and integrated machine obligation. A stopped phase is distinct from the status in its assessment. |
| 3 · Deliver | A bound, independently inspected report draft and verification checkpoint. `delivery` binds the delivered bytes. | The current graph, usage and linked evidence are readable from task creation. Preparation may overlap other work. | Recheck report content, the actual extracted archive, current policy, browser interactions and release hashes. No release is claimed from the existence of a file. |

Step 1 freezes source and inputs. Step 2 registers the mathematical inventory,
uses and dependencies. Step 3 checks definitions, statements, actual Lean types,
definitions and independent semantics. Step 4 checks proofs, local witnesses,
citations and research. Step 5 integrates the project, independent reviews,
trusted axiom checks, full build, isolated rebuild, placeholder scan, kernel
replay and coverage. Step 6 applies fixed acceptance rules. Step 7 releases
checked files. The controller may revisit the affected part of any earlier
step. A later mathematical result cannot waive an earlier obligation.

Fresh whole-paper tasks select `pipelined` by default under a compatible
continuous profile. `sequential` gates source verification behind the candidate.
`external` skips autonomous first authorship and requires express permission
to execute the submitted Lake project. Record the pre-relocation project and
the input actually built, then report any Lean additions, changes and deletions.
A project supplied by another tool conveys no source verdict. Existing scoped
and revision requests use the compatible dispatcher. The plan shown before
launch and the initial task set must have the same binding. Dynamically
expanded tasks retain their role, scope and required component capability.
The acceptance procedure is fixed. Replacing an adapter changes the binding
and cannot change the acceptance decision.

### Evidence timing and technical recovery

An author can inspect compiler output and a provisional source map before any
adjudication. Keep the working copy, author markers, versioned navigation,
independent semantic judgments and approval distinct. Only the exact previous
same-edition graph may provide navigation during a revision. It cannot enter
the current registry or supply a proof-state badge. Derive page navigation from
the original reading build. A re-render may add navigation only when its source,
PDF and rendered page bytes match. Label inferred positions as approximate.

Show the current run's live stage costs from creation. Report cached input as
part of total input. Identify missing usage. Measure elapsed time across process
overlap once. Distinguish observed transport retries, rate limits, compiler
failures and mathematical revisions. If an execution epoch is recovered, show
the original elapsed time, the gap between epochs and continuation separately.
A resumed test retains the original ledger and cannot count as a new cold trial.
Show the mathematical items identified by each scoped return separately from
the affected scheduler jobs, the previously active attempts and the actual
repeat calls. Links point to the current source view. Display a historical
return without turning it into a current failure or a repair approval.

During a paper-wide statement review, a recorded return to the same checked
author batch can defer new downstream proof work while its peers finish.
Keep pending statement readers, other batches and running reviews moving.
A request to reread a blind translation alone must never defer proofs.
The join, invalidation, evidence checks, required review rows and acceptance
policy are unchanged. Only the scheduler can defer a launch.

For a claim, compare the actual mapped principal declaration and any linked
construction to the full source statement. The written proof may provide
implementation details. A separate local certificate cannot silently supply
a missing conclusion. Review each intermediate isomorphism when the source
asserts a chain. Distinguish inhabitation of an equivalence type from the
formulas of specified forward and inverse maps. Equivalent encodings are
admissible when the mapped interface entails the stated data. Independent
readers decide this for each item. A compiler observation about an explicit
map or a chain can focus the author. Its presence or absence has no verdict
or effect on the required rows. The blind reader receives only Lean evidence.

Source self-checks compare changed proof steps, changed premise bindings and
lost checks. The author must inspect uncovered inferences. A shared-check or
connective explanation carries no mathematical approval. Preserve every
mandatory local obligation. Show the independent reader disjoint source spans
after it selects witnesses. The controller cannot infer correctness from an
overlap or replace a witness. A documented inventory defect always requires
revision or a hold, even when the judge has decided every dispute.

A completed adverse adjudication requires the same merged checklist, census
coverage, independence, issue decisions and evidence as every other completed
adjudication. Retain the worker's original request for repair. An interrupted
assembly can be recovered into a separate epoch only after reconstructing
these checks. Keep every original attempt and its blocked status. A recovered
finding reopens its source owner with a repair guard. A fresh full adjudication
remains mandatory. See [operational safeguards](OPERATION-0131.md).

A blocked independent historical comparison may leave independent work running.
Only a fresh native adjudicator on the exact four inputs may qualify. Require the
entire checklist and validate every objection, including those after the first
unresolved one. The held job must remain absent from completed receipts and keep
the final review, acceptance and publication locked, including after restart.
Show the outstanding edition, statement or proof and the corresponding source
passage on the live and interim reader. After a new source edition or supplement
recompute the affected decisions. An unavailable text never proves a paper false.

An interrupted writer can see a private text suggestion for the same assignment,
session, plan, template and edition. No response, binary, approval or execution
right transfers. Require new submission and the normal builds and reviews.
A read-only artifact integrity check cannot resolve a held review.

The interim reader may display an unmerged, whole-paper interface when its
unique submission and machine audit bind every node of the same graph.
Never replace the whole paper with a proof shard. Bind the displayed module
bytes and the optional review-source.zip to the same selection. A stale
download fails. The Stage 1 candidate.zip retains its identity. Both remain
provisional. Preserve a separate delivery archive and its reproduction checks.
An optional interim reconstruction binds the actual audit attempt and
manifest, correspondence, proof steps and checked certificates. Rebuild in
isolation, verify exact declaration identities and replay coverage. A relocated
archive has its own digest and retains pending human and source review.

Before freezing a local clause, flag an outstanding target when its owner
already has a proof or its wording suggests a hypothesis. The author and
independent readers decide its mathematical meaning. An assumption in a
parent theorem is not an unconditional theorem. Bind its exact interpretation
without eliminating the original binder. A later proof retains the signed
target and is checked against it, or explicitly returns the interface for
correction. A grouped premise display never authorizes reuse across contexts.

In pipelined fresh work, if the original author had no working index when
the registry changed, use the verified project and checked new registry to
detect unbound local goals and steps. Offer only that author's original
annotations to the existing continuation. Require the recorded intake,
author, retained files, source scope and index to match. A missing binding
does not establish a mathematical error. The final graph, compiled project
and all independent checks still govern.

Separate a round-trip judgment from direct checks of available premises.
A same-run positive round-trip alone can survive discharge of previously
open premises when the source inventory, compiled binding, terms, proof,
old local certificates and both the main and local blind readings are
unchanged. Match every newly supplied positive certificate to a distinct
previously open use. Keep the exact prior review and record the changed
context. Recheck the affected direct and proof judgments. A missing receipt,
explicit challenge, repair, or contrary assessment disables this shortcut.

When the same continuous writer returns a proof to its own interface, a
single joint resubmission can supply both inputs. Bind it to the preceding
revision, the original job, its author, the unmodified source and graph,
all written answers and the actual new source bytes. Preserve the direct
reader's local certificate objections in the required answer list. Only a
fully prepared proof partition may enter normal proof checks automatically.
Do not carry a review decision, change the merge policy or accept an
unexplained objection. Independent reviewers and the final checks still run.

An early written review must cover its exact assigned original items and
steps. A numbered transport is equivalent only after lossless expansion.
Expose mismatches before submission. An incomplete return contributes
nothing to approval. Keep early coverage separate from formal proof-route
credit and show activity per actual work type. Report compiler exits
separately from unready evidence, stale sources and cache hits.

For literature rework, index acquired sources once. The first independent
search can start early. After a registry return, defer a replacement search
and its final review until the graph is stable. Only sealed documents, prior
queries and changes within this run are reusable as research context. Require
a new scope, applicability, comparison and novelty judgment. An abstract alone
does not establish a cited proof. Never transfer an isolated Lean bridge or
a prior verdict through this channel.

### Authoritative source and evolving graph

For TeX requests, the frozen source, inclusion tree, exact excerpts and local
dependencies determine what is to be verified. A separately generated reading
copy, auxiliary numbers and page images aid navigation only. A failed preview
does not introduce a missing-PDF objection to a TeX task. An explicitly chosen
PDF edition or a PDF entrypoint requires page coverage and independent edition
review. Never use a generated PDF as a substitute for a designated edition.

Extract a provisional reference graph before the first model call. Review and
record the source-only decisions independently. Preserve ambiguous references,
unlabelled definitions, remote proof locations, original and supplemental IDs,
and the direction of statement and proof edges. Prose which introduces a real
mathematical object receives a formalization obligation when in scope. Pure
navigation or background is identified separately. Derive the Lean view from
the actual compiler record and expose differences. No separate Agent is required
to redraw a second graph. A working or stale graph has no independent clearance.

### Research, continuity and publication

Use `novelty_mode=research` for scoped public search by an independent research
Agent. Require identified comparisons, source, date, reason and limits. Report
qualitative relationships as qualitative. A stronger historical reduction or
strict extension still requires the checked, isolated formal comparison. In
`formal` mode, qualitative-only decisions cannot discharge formal comparisons.
The operative citation contract and all local Lean checks remain in force
in both modes. No search establishes universal priority.

A question or note has no ledger authority. A formal follow-up freezes an
exact parent and creates a separately scoped revision. Bind its question and
intent to fresh independent checks on the target, with the original and repaired
outcomes retained. Reuse unrelated judgments only under all ordinary guards.
Never splice an old successful result into a new question.

Track attempt intervals, measured suspension, overlap, worker time, repeated
dispatch, observed usage and unreported sessions. Sum input and output once.
Cache hits are part of input. Unknown is not zero. A candidate, research
judgment, review, assessment, machine result, operational state, publication
and human review are separate facts. Report `human_review=pending` unless a
separate human process supplies a decision.

Publish only the version-bound report.html, lean-project.zip, verification.zip,
REPRODUCE.md and release.json through the release exporter. An interim snapshot
has different names and no release authority. Retain author drafts, receipts,
questions, CLI logs and execution credentials in their distinct private scopes.

## Execution ownership

Conversational Codex or the user supplies the exact source, scope, route requirement,
environment, optional baseline and handoff as a JSON request. Direct Python startup
(`run.py` or the module entrypoint) and Skill startup use the same controller.
Neither requires a continuing outer conversation. The program freezes these inputs
and controls Steps 1–7, node readiness, Agent dispatch, checks, revisions,
integration, acceptance and delivery. Mathematical representations, library
reuse, proof strategy, research tools and semantic judgments remain with Agents.
Versioned component interfaces permit replacing tools and role backends without
changing this acceptance policy. Replacement does not authorize weaker evidence.

In whole-paper execution, a compatible author component can continue the same
observed, run-local session from a committed source inventory into Lean
authoring. The approved graph and current assignment determine the work. All
independent census, graph, statement, proof and final-review sessions are
separate from their authors.

## Revision control and evidence reuse in 0.11.0

These scheduling rules leave the mathematical obligations in force. A scheduling
decision never serves as a proof, a source comparison, or a clearance.

### Returns and failure handling

Each returned submission has a controller-owned `revision-decision.json`. It
links its preceding attempt, the input manifests including the author's reply,
the obligation, objections, evidence fingerprints, and disposition. The
obligation key uses the task and the registered item and aspect, or the
localized finding scope. Rewording a complaint or changing an author's issue
number does not reset it. For historical checks, identity uses primary document
hashes and the relevant locators. Every change to the full submitted evidence
still participates in ordinary review invalidation. A fingerprint detects
recurrence only. A reviewer decides whether the evidence answers the objection.

Outside the scoped graph policy above, two consecutive adverse reviews of the same obligation on the same evidence
trigger independent adjudication. The fourth consecutive return in a review
lane also escalates if the assignments keep changing. A fresh session inspects
the full affected assignment, the two sides and all open issues on the same
inputs. It submits the ordinary review plus one reasoned decision, location and
effect per issue. Incomplete adjudication, continuing disagreement or an
unresolved effect leaves the task blocked. A confirmed defect requires the
ordinary adverse finding and all its closure evidence. A successful response
must pass the same normal policy checks. A blind reader never receives dispute
materials. Repeated author or mechanical failures stop for inspection after
three consecutive identical bases or four consecutive returns in one lane.
These are local safeguards. There is no aggregate token or time budget.

An unhandled failure or a blocked required task stops new dispatch. The
controller signals managed workers to stop and preserves published receipts
and failed work. Superseded work cannot halt the current generation. An
optional section forecast can fail without certifying or blocking the paper.
Recovery verifies the frozen controller and inputs and routes any committed
but unprocessed return. It cannot turn a disputed answer into an approval.

### Independent graph adjudication

The controller plans from the sealed prior review and the current input
manifests before reading any new answer. A new judge decides all disputed
IDs, global and section coverage, affected owners and consumers, new items,
changed evidence and ambiguous cases. A verified census supplement may keep
the unchanged prefix. Changed reference sites and their uses reopen.
Unsupported history requires a full review. Corrupt evidence cannot authorize
reuse. The judge cannot supply edits to the registry.

An independent affirmative judgment can survive with its original session,
attempt, artifact, item binding and rationale when its complete evidence is
unchanged and outside the disputed source and dependency closure. A prior
approval subject to a pending guard cannot silently pass. For possible
indirect impact and correspondence witnesses, the judge checks the effect
against each affected interface and its bound consumers. A joint explanation
requires the same effect. Dissent and changes to a judgment, owner or proof context require
a complete individual decision. For source correspondences use three layers.

1. Bind the question to the frozen manuscript, observation, owner, local
   catalogue, exact source, steps, premises, uses and statement context.
   Compare positive decisions only within the authorized review lineage.
2. Bind the selected local check IDs to that question. Different sets need
   an explicit independent decision and a separate reason for the selection.
   A direct statement link without IDs is available only to a nonmandatory
   whole-node observation when dropping support. All registered goals remain.
   A change in step evidence or premise context requires full reassessment.
3. Compare a duplicate-free ID list as a set only within this binding.
   Preserve both ordered submissions, explanations, readers and digests.
   This rule never applies to proof steps, citations or inference order.

On repair, changed selections with the same bound question may be shown
side by side. Require an explicit choice and reason or a full reading.
The editor's selection cannot sign the repair. A permutation can restore a
comparison only. Never suppress an objection, a sibling conflict or an
independent impact decision. Report selection reviews separately and count
permutations within confirmed impacts. Newly implicated owners and supporting statements
reopen affected approvals before assembly. A changed correspondence cannot
silently substitute evidence for a sibling clause.

#### Persistent decisions and current effects

Keep a signed local correspondence or individual reference role only within
its authenticated statement and proof interfaces. Require unchanged bindings,
one owner, registered witnesses, coverage by the two parent contexts and
separation of local sources from objections. Never infer a new signature for
a prior reader. Missing evidence, outstanding prior guards and direct disputes
cannot authorize this path. The controller freezes membership before answers.

* When both interfaces and the entire local context are independently clear
  of the dispute, retain the unchanged record with its own reader.
* For possible indirect effects, require a new independent impact decision on
  each active parent explicitly covering the listed consumers. Bind it to the
  exact scope, actual upstream findings and both ends of owner changes. Keep
  the old signed local judgment separately. A vote for one parent cannot
  decide another, and ordinary confirmations confer no propagation authority.
* A missing impact assessment, a changed parent, a newly implicated owner or
  an overlapping new objection requires individual answers for affected items.
  Rejections and different evidence remain express. Verify distinct sibling
  allocation over the entire merged checklist. The reviewer can override
  any retained item. The program cannot decide the mathematical effect.
* On repair reconstruct the receipt from the sealed parent, original readers,
  assignment and answer. Reinstate any outstanding section or coverage review
  and recalculate local bindings before permitting any reuse. A cleared impact
  applies only to its original dispute and must not clear the next revision.
* Count direct retention, retention conditional on a current impact decision,
  and explicit responses separately. Scope decisions are a subset of explicit
  responses. Count a changed selection once. A replay projection cannot
  authorize a release or claim observed model savings.

Request preflight and publication assemble the exact full checklist, verify
all observation owners, local witnesses and distinct clause obligations, and
test each issue against the current review and its located findings. The
controller binds the scoped answer, prior authorizations and merged review
to the actual session. A subsequent repair recomputes that provenance before
using it. Preserve all findings, the bounded repair count and the terminal
hold. Report fresh assignments, explicit impact decisions, overrides and
unchanged carry separately from mathematical acceptance.

For repairs, bind the original registered source and mapped statement, the
actual revised Lean proof and the exact allowed Lean declarations. Candidate
preflight and formal audit both check these references. Only an explicitly
omitted candidate location with a unique, unchanged compiler mapping can be
filled in. The final checked source range must identify the actual declaration.
Agents still classify the mathematical repair and its effect on the original proof.

### Continuous author and early handoff

For new prompt-paced runs without an explicit partition count the program
selects a single author or a bounded set of source regions from frozen TeX.
Explicit counts default to fixed. Record the strategy and actual partitioning.
The scheduling estimate counts headings, environments, proof and body length,
references and links crossing section boundaries. Those lexical hints can
adjust concurrency only. They have no authority to establish a mathematical edge.
The independent census, whole-registry preflight and graph review are mandatory.
The lead can continue writing and compiling during those reviews. A ready
section can enter local machine and independent checks as soon as its source
and prerequisites are confirmed. A change confined to a proof may retain a
matching interface and local goal names. Discard the affected proof, step
evidence, certificates and judgments. Match all inputs again on integration.
Revalidate the lead's identity, predecessor, draft snapshot and remaining
questions on continuation. An early proof also needs the checked dependency
closure, local certificates, statement reviews and all registered proof steps.
Scheduling may suppress redundant optional readers. A mandatory review always
checks the actual committed receipts and obtains any missing judgments.

### Proof and documentary review

Only a fully prepared and checked tree can give independent proof windows a
common immutable base. Preserve the statement review prerequisites of each
window and serialize the checked merges. On rework compute paths from the
source graph, local premises and observed Lean declaration and step edges.
Include revised branches and reopen consumers. Incomplete dependency coverage
widens the scope. A merge conflict requires a checked rebase. Changed merged
evidence cannot inherit a local verdict. If only a later step diagnostic changes
under identical node bindings and locations, the final reader may explicitly
reconfirm the matching prefix. The changed suffix and the node-level differences
still require explicit individual review.

Review each citation occurrence against the cited edition, hypotheses and
consequence. A localized applicability objection attaches to that occurrence.
A source objection also reaches other uses of the same external result or
document. Bind the compiled owner, prerequisites and actual certificate terms.
Use the full snapshot when precise evidence is unavailable. Historical review
distinguishes priority, validity of the printed argument and effect on the
pending claim. Compare potentially equivalent results in depth. Record the
limits of unrelated historical questions. An unresolved material premise or
comparison remains open. A prior-specific objection reopens related uses of the
work and dependent comparisons. A broad objection keeps its broad scope.
Use the optional search field `claims` to scope a query to registered
contributions. Omission makes the search common to all. A claim follows its
searches, related nodes, primary documents and isolated bridge receipts.
Novelty review can retain an unrelated positive contribution on a localized
return. The report itself is always read again. Record any uncertainty about
the historical text in `impact.limitation`, with a reason and independent
assessments of effects on priority and correctness. An unresolved effect blocks
acceptance. An unavailable or unsettled proof cannot establish the same result.
Incidental limitations must be disclosed and assessed, including a reasoned
judgment that neither priority nor correctness depends on them.
Only independently cleared items with unchanged evidence may be reused.
The whole-report review, rebuild, kernel replay, human-review boundary and
delivery checks remain mandatory.

## Required records

The inventory contains source-bound stable IDs, printed/supplemental numbering,
paper order and subsection, statement/proof/context dependencies, component
claims, risk-triggered local goals, original inference steps, missing material,
shared external-result records, individual citation uses and contribution claims.
A source-first independent census and graph review establish its coverage.

### Durable arguments and independent evidence

After a complete ordinary review response, keep a run-local, controller-sealed
`checks/argument-state.json` alongside the actual inventory and responses.
Bind each source fact by owner, role, local ID, content and direct inputs.
Separate additions, edits, removals and possible consumers through either
revision. A path is a reading aid. Absence of a path carries no clearance.

Retain the wave, input receipts, exact reviewer and earlier witness, including
its order and explanation. Store the full and append-only census comparison
fingerprints only for positive decisions. Verify the old file against its
published manifest and actual responses before reading a fingerprint. Rebuild
the current evidence independently, enforce prefix eligibility, independence,
impact, objections and coverage anew. Missing legacy indexes require full
reconstruction. Reject changed sealed data. Never promote an advisory change
map, a cache hit, a new adjudicator or a shared name to an approval.
Report indexed items and prior reads separately from actual reuse and the
number of responses. Record unchanged facts as having no registered path.

### A judgment and its consequences

The independent reader may support several positive checks with one
justification. Eligible IDs belong to the current frozen assignment, one
registered owner, at most one observation tree and one change context.
Each selected consequence still requires explicit evidence. An occurrence
requires the dependency judgment, exact target, role and any paired reference.
Keep changed selections, disputed uses, risks, exclusions and objections
separate. The reader decides if the reasoning is shared. The controller
expands the named IDs, validates exact coverage, individual witnesses and
prior sibling reservations, and binds the original answer and its members
to the review receipt. Show actual response and check counts separately.
A proposed group alone has no authority. Adjudication keeps its own protocol.

The author can bind a premise once to named local outputs. Direct permissions
apply only to the specified outputs, plus any separately declared local
permissions. After a blind inventory is available, the preflight can flag
a deficit of distinct co-located statement checks, a missing local risk
witness, a role disagreement or a compound inference. These prompts grant
no permission and cannot attest to a missing proof or resolve an objection.

### First-reading assertions

Step 2 compiles first-reading assertions and inferences into the canonical
inventory. Fresh manuscript authors must locate five kinds of use. Each
clause has a distinct local statement check and records the following.

| What needs the object | Binding | Program check |
|---|---|---|
| Defining equation or construction body | roles.definition | Exact clause and direct declaration edge |
| Claim, domain, quantified hypothesis, promised output | type_inputs | Same check, including a genuinely empty list |
| Written proof | Consuming step and premise, with input_uses on checked steps | No unattached proof edge |
| Explanatory material | roles.background | Exact context edge without proof authority |
| Local verification only | roles.check_only | Subset of this check's separately supplied permission list |

The direct declaration graph is exactly the union of body and statement
inputs. Context edges are exactly the union of background inputs. A direct
use can also occur in a proof. On the same clause, background and check-only
roles are mutually exclusive and cannot replace a direct input. An indirect
object in roles.via requires a direct provider with its own declaration edge
to that object. Validate this path after resolving all regional names.
Never add an edge from a lexical match or a Lean permission.

An independent reviewer checks the roles against the original clause,
including hidden assumptions, possible alternate readings and whether
the chosen provider actually suffices. A declared route is evidence to
inspect. It cannot clear a finding. Group repeated author prompts by owner
and object, retaining their distinct clause locations. A local-only change
reopens the owner's evidence and local goals without changing a downstream
mathematical statement. An explicit construction producer
must be a premise dependency with exactly the selected inference and frozen
passage. Review evidence binds that inference, its premises and local goals.
Legacy entries without these annotations do not acquire them by inference.

The controller regenerates source-arguments.json for the checked inventory.
It indexes sources, consumers, roles, local checks, citations and questions.
The author can trace each local input through earlier steps to its exact
premises, supporting sources and local permissions. The object_uses index
distinguishes declared statement inputs, goal permissions, direct proof inputs
and paths through producers. For fresh native source registration, each
locally checked inference with premises maps each premise exactly once to
an object, a use and specific local goals. Direct Lean requests must be
supported by that premise and allowed at each selected goal. A named
indirect object must have a registered one-hop path through this input or
an earlier result. The complete inventory resolves regional paths. Neither
path grants a permission. The reading and its evidence bind these annotations.
Independent readers still assess omitted inputs, actual mathematical use,
the chosen goals and proof route. A missing legacy map remains unknown.
The author can query consumers by premise or target and inspect per-goal
bindings. Folded contextual suggestions retain their source and reason.
They never suppress obligations, conflicts, review assignments or decisions.
A potential use, a duplicate route and a narrowed
source span need a mathematical decision. Grouping related questions preserves
all their consumer IDs. No object hint changes an edge or a review decision.
Independent readers receive only prompts for their assigned registry owners.
An assigned item can have an exact cross-reference outside this slice of
the independent census. Link a unique internal match by target, file and
absolute character range. Do not infer omission from a partial view. The
reader must independently decide whether a registered role is correct.
The program separately binds the complete census position lookup to the
individual reading request. A helper warning about a nearby occurrence
leaves the objection intact, including any separate issue of applicability.
The independent census receives no such prompts. Location and wording cues
are advisory and can both miss issues and produce false alarms. They cannot
add an inferred edge, authorize a proof premise, discharge a claim, replace a
source reading or transfer an earlier decision. A regional draft cannot
substitute for the joined inventory. Rebuild the index on changed inputs.

The controller binds each exact proof passage once and records each item and
step that uses it. Different proposed readings of one passage need an
independent judgment of their actual premises and roles. Reuse is decided
per graph-review judgment against the frozen evidence for that obligation.
Whole-paper coverage and all unresolved or affected judgments need a current
review before the graph freezes.
Compatible reviewed registry edits are applied together and validated against
the exact source and inventory revision. Uncertain edits retain their reviewer
evidence and local records for an author decision. Frozen PDF page bindings
give separate physical ranges for statements and proofs. They support source
navigation alongside the independent review of the TeX and PDF editions.

When an earlier-result or definition premise cites one registered source item
by an exact non-local TeX reference, the program binds both the proof's use and
the registered defining passage. Graph reviewers see both anchors and assess
whether that passage supplies the premise actually used. An ambiguous or
implicit reference remains for an agent to resolve from the manuscript.

For a citation author's source-only retry, the controller can carry the
documented background uses from the exact preceding attempt. It checks the
intake, registry and Lean proof input bindings, each primary document's hash and
the actual source author identities. Unresolved uses stay assigned to citation
work. A citation-check failure or independent review finding reopens the
assignment. The integrated citation checks and independent final review use the
full registry in either case.

For a registry with background citations only, Step 5 may start the clean
archive rebuild and kernel replay from the checked proof project while agents
complete citation work and independent proof review. The integrated check may
adopt that exact same-run rebuild only after rechecking the source and archive
bytes, module set, certificate checks, requested declarations, Lean tools and
compiled import fingerprints. If the binding or import environment changed,
the integrated check performs its own rebuild and replay. All proof and
citation acceptance conditions still apply.

Definitions and proposition interfaces are translated before proofs. Every
required local goal is frozen with actual Lean evidence at this point. Each
node has a Lean-only back-translation and independent direct/round-trip review.
The program generates node jobs from the frozen DAG. Ready branches may run in
parallel; integrations are serialized, source-bound and checked before and after
merge. Conflicting edits go back to the correct branch on an explicit new base.
An optional isolated Lean exploration can start at intake. Only same-intake
source suggestions may enter formal author worktrees. Graph freeze, compiled
statement acceptance and independent proof review retain their ordinary gates.

Final checks cover all local modules and declarations, exact proof/negation
targets, definitions and related interfaces, placeholders, transitive axioms,
clean rebuild and actual kernel replay. A compiler result is one evidence axis.

## Original proofs, repairs and closure

Keep these axes separate: source statement fidelity, conclusion status,
original written-proof validity, actual Lean route, repaired text and evidence.
The repair classes are routine completion, local repair, substantive completion,
alternative proof, statement revision and Lean-translation repair. The record
preserves the original passage/step, revised passage, original and revised
targets, actual checked proof, added lemmas, affected scope and independent
classification. Statement-preserving classes require an actual Lean target
comparison and review that no assumptions or core method were silently changed.

A verified repair never overwrites an original error. An alternate proof alone
does not establish that the written proof was wrong. A changed statement is
checked and displayed separately. Exact theorem refutation and exact local-step
refutation close only the specific target they negate. A gap description alone
does not become a Lean refutation. Unresolved scope stays `interim`; fully
adjudicated scope with confirmed original problems is `completed_with_findings`.
Human review remains pending unless explicitly supplied by the researcher.

A local check may invoke the interface of a compiled and explicitly allowed
theorem. The available-premise check traverses that statement's dependencies.
It also follows the entire proof closure to catch reliance on the item's own
conclusion. Independent proof review, actual dependency reporting and axiom
inspection still include the invoked theorem and its proof.

Documentary or novelty findings cannot excuse an unmet proof-route requirement
or certify that an original proof is invalid. A substantive source gap requires
an exact source step, its mandatory positive local Lean check, checked completion
and an independent classification; a new proof of the whole conclusion alone
does not close that step. A documented absent proof is reported as absent.

Definition and statement retranslation has a separate program-generated
`interface-revisions.json` history. It preserves the actual before/after checked
Lean types, definition bodies, source bindings and previous review observations.
The final independent reviewer classifies every change. Object-valued definitions
need actual compiled code and semantic review, never an invented proposition
certificate. A translation correction does not itself establish a manuscript error.

## Version inheritance

Import a named native run or validated original-edition baseline without
changing its inputs, evidence, rules or verdict. Compare both graphs, source
statements/definitions, proofs, actual Lean signatures/bodies, environments,
citation occurrences and contribution records. Produce separate statement and
proof candidates with trigger paths. Removed dependencies are traced through
the old graph as well as new dependencies through the current graph.

Code reuse does not transfer mathematical acceptance. Review inheritance needs
the same applicable policy, exact current source/Lean evidence and independent
identity provenance. Inherited records keep their original session and version;
they are not counted as fresh Agent calls or new token usage. Incompatible old
review formats supply source and proof material for new review. Every selected
revision candidate has one current independent decision in its own dimension.

## Delivery and reader

Deliver a reproducible paper-order Lean project, correspondence and source
evidence, assessment and change impact, measured phase metrics, standalone HTML,
source ZIP, file manifest, checks and independent reviews. Required UI content
and navigation remain those in the original specification: three mathematical
graph views and ordered main-result list, source/Lean reader, hierarchical source
and module view, citation/novelty results, review/repair/revision records and exact
version downloads. Runtime state, mathematical acceptance and human review are
separate. Program-derived status and counts use the same frozen evidence live
and offline. Technical hashes/logs are expandable details.

The requirement audit records implementation and exercised evidence separately;
software fixtures never count as actual mathematical or literature verification.

## Execution details introduced by the migration

The fixed `report_draft` is produced before independent whole-report review.
Native inheritance may select an exact committed checkpoint; the controller follows
its recorded input DAG, preserving old attempt manifests and independent identities.
Document bytes as well as filenames/locators participate in revision impact.
Registered missing material generates per-dimension paths and blocks affected
node dispatch, while unrelated ready branches may continue.

Translation repair references a prior actual checked declaration and source;
it cannot invent a previous incorrect Lean snippet. Exact conditional results
expose closed proposition wrappers and named external conditions; the kernel
checks the complete implication. Every claimed complete solution of a registered
open problem covers all its original parts or closes an overstatement finding.

The source ZIP carries literal local dependencies and `REPRODUCE.py`; clean local
Mathlib uses an exact Git pin. Extraction precedes dependency relocation and fresh
build/replay. Nonliteral dependency layouts require an explicit adapter and cannot
silently pass reproduction. Runtime metrics distinguish fresh observed sessions,
inherited records, cache reuse and synthetic fixtures. Host/project CPU, RSS and
storage observations are read-only and labeled with their measurement limits.

## Auxiliary reader interaction

Reader questions use the configured Agent through the same component contract,
with a version-bound, selected-source/Lean context and actual execution/session
records. They run as separate sidecars and never publish formalization/review or
acceptance receipts. Stale questions/annotations are rejected. Native usage stays
with the configured local CLI/backend; no account material enters delivery.

Human notes and explicitly approved AI note proposals are append-only records,
bound to the selected evidence version/node. Offline reports can copy evidence
questions and import/export same-version notes without a server. An annotation
cannot change mathematical status, frozen code, original source or human-review
acceptance. Suggested original/source changes re-enter intake as a new edition.

The fixed controller also checks delivery completeness independently of the
replaceable renderer: canonical artifact names, checked source and exact ZIP bytes,
current mappings/assessment, input-bound manifest, extracted-source replay receipt
and embedded same-version offline data. Replacing a renderer cannot omit them.

## Independent source and Lean evidence in 0.10.3

1. The continuous author can work from the intake snapshot before IDs are
   assigned. The controller resolves explicit TeX labels or exact source line
   ranges against the current inventory. Registered character offsets can
   distinguish same-line items. A goal may also specify its exact obligation
   kind. Ambiguous or conflicting anchors
   remain unbound. These bindings propose declarations, never mathematical
   dependencies. The independent census reads the manuscript alone.
2. The source graph records dependencies of definitions and statements,
   proof dependencies, premises of individual steps and reading context
   separately. An item can have multiple roles. A premise introduced earlier
   retains its actual origin and an explicit use at the consuming inference.
   Only independently reviewed source evidence can change this graph.
   Before dispatch, distinguish a start pointer from two verified PDF
   boundaries. Check whether a step lacks a local goal, a premise omits the
   consuming passage or a specialization only cites the producer statement.
   Author prompts are advisory. Never create mathematical premises or copy
   a proof as support without an explicit author selection. Keep the
   independent source census isolated from the registry.
   A reading may collect all evidence for one argument. Grouping never
   establishes an owner, edge, role, or verdict. A joint answer names the
   exact ordered IDs and gives a judgment that applies to each individually.
   It may cover a unique matching occurrence with its target and role,
   a sequence of clauses or proof steps with individual witnesses and
   certificates, or the same context change with each prior witness intact.
   In ordinary source review a common positive answer may address one
   mathematical problem. Bind the member list before reading the answer.
   Require a standalone reason per inventory or dependency decision and
   exact local evidence for each separate observed clause, step or claim.
   Retain the common rationale in the signed answer. Reject missing or
   repeated IDs and inconsistent owners. The single reading plan must
   cover every supplied line exactly once per worker. Preserve original
   sources, earlier objections, and fallback access for rereading.
   Identical wording alone confers no equivalence of judgments.
   Preserve the assignment digest, session, original answer and expanded rows.
   Separate disputed or dissimilar decisions. Apply the same coverage,
   source, independence and disposition gates after expansion. No group
   can release a section or replace a scope, risk or adjudication decision.
   For a disputed theorem, keep primary, disputed, negative and ambiguous
   readings independent. An unchanged signed correspondence or exact reference
   can enter local comparison only on a verified input lineage. Follow its
   registered check, actual use, inference steps, premise producers, origins
   and source spans. Compare both old and new assignments. Unlocated effects,
   new local collisions and changed upstream questions reopen affected readings.
   A separate independent opinion is required for the exact remaining members
   and contested inputs, including unregistered mathematical effects. Preserve
   original readers. A confirmed repeat of a typed locator-only question needs
   the same exact passage and an explicit judgment. It cannot resolve the PDF
   location. Count these additional judgments separately from the checklist.
   Repeat full validation on recovery and compare the next repair afresh.
   Source-bound edits can link an existing exact certificate to an empty
   clause or reclassify a single reference. They return to graph review.
   Optional research suggestions require their own affirmed checklist row
   and justification outside scope. They cannot waive a check or a finding.
3. Steps 3–5 keep an independent compiler graph. Record references in the type
   and body of a definition, construction witness, proposition, proof term and
   proof annotations. Preserve transitive evidence. For role attribution,
   stop at the first mapped paper declaration after any local helpers.
   Mentioning a proposition in a type does not establish use of its proof.
   Match external results by occurrence. Shared declarations, indirect-only
   paths, missing uses and additional uses are explicit review material.
   A path in a containing declaration does not identify a tactic.
4. The controller binds the source obligations, compiled mappings, step
   excerpts and observed paths in a separate receipt for each audit. A
   local branch may defer an unavailable dependency until integration.
   All integrated checks must cover the current nodes and all applicable
   roles. The proof and final checks also cover every in-scope inference.
   An exact direct review sees the interface differences. The proof and
   correspondence reviews decide their own assigned differences. Shared
   locators and paths can be read once. Each assigned row needs a decision
   and evidence. Blind translation never receives the source comparison.
5. A positive review of a difference requires an explicit consistent or valid
   judgment and a nonempty explanation. The reviewer must check the original
   passage and actual route, including implicit arguments and unfolding.
   Any changed method, gap or repair follows the original disposition policy.
   A confirmed finding or an accepted alternative does not certify fidelity.
   Step 6 independently checks receipt freshness, roles, coverage and decisions.
   Step 7 checks the dependency index against the offline HTML and reader data.
   The reader separates reviewed correspondence, explained discrepancies,
   deviations and open obligations. Human review remains pending.

## Partial section submissions in 0.10.14

When the lead submits a joined project with open coauthor questions,
retain the author, question, scope and unconfirmed status. A coauthor may
explicitly submit a strict subset of their statements for early checks.
Keep the full assignment on hold if no subset is identified. Recompute
each eligible statement group and its full prerequisite closure against
an independent graph receipt. Protect already running jobs. Require exact
compiled declarations, current mappings and all local targets. Treat
incomplete or ambiguous evidence conservatively. The full inventory,
individual proof obligations, independent reviews and author confirmation
remain required for the final paper.

## Scoped returns and provisional work in 0.10.13

* A contested, uniquely identified reference with a different role in
  the independent census and a located objection can return once to a
  fresh source reader. Hide all proposed corrections. Freeze the old
  reading, reference numbers, targets, source spans and unassigned data.
  Require a fresh justification even if the prior role stands. Bind
  both readings and their producers in the receipt. Review every owner,
  consumer, shared use, affected section and global coverage again.
  Unresolved disagreements remain open.
* A proposed proof passage cannot drop a still-bound step from the end
  of a complete TeX proof. Preserve every unanswered objection across
  a partial merge. A controller suggestion carries no approval.
* An unfinished author may continue on a validated same-edition inventory
  while its successor is pending. After a revision, individual unchanged
  calculations may be offered for explicit reselection. Never propagate
  a theorem, proof, premise or verdict through these choices. Require
  current-graph validation and independent reviews before acceptance.

## Source graph repair and reassessment in 0.10.2

* First inventory. Show cross-section notation, registered use sites, missing
  step inputs and possible shared checks while the author can still revise.
  These are navigation aids. Only project an already declared operative role
  onto an edge when the exact reference, label, source, target and absence
  of a cycle have been checked. The independent source-first census can flag
  uncovered prose and implicit transitions using the frozen source and its
  own observations only. Never supply the author's registry to that reader.
* Repair. Bind a step and a named component to the same new statement check
  only on an explicit, exact assignment. Preserve existing obligations.
  Apply compatible edits together. Require explicit premise introductions,
  route conflicting choices to the author, then validate the whole registry.
* Reassessment. Preserve exact independent positives only with unchanged
  evidence, valid correspondence and independence. An added separate goal
  reopens owner inventory. A previously matched sibling can survive only if
  its evidence and distinct certificates still match. An unresolved PDF
  boundary reopens the affected written step. Review all new or nonpositive
  rows, missing bindings, local changes and forced reconciliation explicitly.
* If only the statement context changed, share identical differences inside
  an assignment. Record prior provenance, exact changes, current inputs and
  each consumer. A named reviewer must decide every ID anew. A common reason
  can only supplement the previous individual evidence. Use explicit rows
  for changed judgments, matches or exceptions. Reject missing, repeated,
  foreign or stale responses. The ordinary whole-graph checks still govern
  coverage, findings, disposition, receipt publication and freeze.
  The indexed reading brief must match all assigned IDs and observations.
  Preserve the complete task alongside it for independent inspection.
* Distinguish planned reassessment in `checks/graph-reassessment.json` from
  actual confirmations in each worker's `checks/graph-context-confirmations.json`.
  Dispatch replays measure work assignments only.

## Incremental review in 0.10.1

* Step 2 may distribute unresolved objections by nonoverlapping source owners.
  Retain exact reviewed occurrences and their provenance. The program can
  locate a missing page boundary by a verified enclosure on one page, but
  cannot change a mathematical passage to satisfy a page objection. An
  author decides premise origins. A merge is a proposal subject to the full
  inventory validator and independent graph review, including coverage.
* A local Step 4 proof needs its entire source dependency closure, including
  proof passages and premises, clear of objections. Require both statement
  reviews, the frozen author snapshot, local proof checks and independent
  route review. Advisory feedback alone supplies no approval. Recheck evidence
  and independence against the actual integrated inputs before reuse.
* Partition final correspondence work by whole nodes. Invalidate affected
  evidence and consumers. A missing, ambiguous or incomplete binding requires
  fresh review. Reassemble the exact assigned rows with independent receipts.
  Require a fresh review of the complete current report, integrated machine
  checks, acceptance and delivery even if every local judgment was retained.

## Continuous authorship in 0.10.0

The seven stages specify evidence and acceptance order. They impose no order
on mathematical discovery. For continuous whole-paper work one initial author
owns the mutable Lean project from intake through statement and proof writing.
The controller may collect exact declarations, proof anchors, and local checks
from the same source. These are candidates only. A graph decision neither
interrupts the author nor waives any review. No review may use its own producer.

The working inbox and coverage display carry no authority. Local formal review
requires independent source clearance, an observed author, the exact edition,
an immutable snapshot including local imports, complete assigned interfaces,
and the normal machine checks. Revalidate every reused judgment on its actual
inputs. A changed obligation, stale snapshot or ambiguous binding requires
fresh evidence. Preserve the full assigned scope when requesting corrections.
An empty citation register can bind the checked proof directly. The integrated
checks, historical comparisons, final review and delivery requirements remain.
Record observed author invocations independently of automatic candidate jobs.

## Execution refinements in 0.9.49

These requirements apply to a fresh prompt-paced paper. The seven stages and
the mathematical acceptance criteria above remain in force.

* **Source.** Record changes in statements and their parents, written proofs,
  individual local goals and premise contexts, citation occurrences, and
  display locations separately. A completed independent shard is advisory.
  A local statement assignment requires a published wave with verified
  coverage, positive checks, no relevant objections, and closed prerequisites.
  A later wave can revoke readiness. Reuse requires current source, Lean,
  reviewer and evidence bindings. The full graph must still close.
* **Authorship.** The writer selects declarations, step fragments, endpoints
  and explanations. A compact index expands to the full candidate. Ambiguous
  anchors require explicit locations. Drafts, layout suggestions and build
  checkpoints confer no mathematical decision. Each local obligation stays
  registered, including open premise uses. The blind reader supplies one
  natural-language reading per interface and goal. Independent direct and
  round-trip judgments retain separate evidence.
* **Proofs.** Dispatch only the proof targets whose direct, round-trip and
  transitive statement, proof and context prerequisites are complete. Replace
  only unclaimed suffixes. Preserve all actual attempts and rework records.
  Source-only review can supply matching positive judgments. The Lean route,
  adverse evidence, repairs and changed items still need independent review.
  Merge serially, rechecking the frozen interfaces and proof coverage.
* **Research.** Earlier search records supply leads, pinned documents and
  dates. The full citation, literature, historical isolation and final
  comparisons retain their own checks. No search supplies a novelty decision.
* **Delivery.** Rehearse the final merge on a separate copy for background-only
  citations. Only the actual post-review integration can reach acceptance.
  Compare the regenerated ZIP bytes, source, dependency plan, tools, resolution
  environment, inspected names, certificates and imported module hashes before
  reusing an observed isolated build and replay. A mismatch requires a fresh
  audit. Verify statement, proof and inference links in the checked files and
  review the final rendered report independently. Keep the human decision
  separate. Timing and capacity targets confer no approval or exemption.

## Author handoff and returns in 0.12.26

The latest frozen graph controls the obligation set. On a proof-only change,
an unchanged, unambiguous local target name may enter a new statement
candidate only with its exact step, premise, citation-use and declaration
bindings. Discard affected proof bindings, local checks and certificates.
Require all current interfaces and locations before automatic submission.
An incomplete or disputed draft stays with a live writer.

A live statement writer may explicitly resubmit a complete proof in response
to a statement objection from that proof window. Bind all return events,
node responses, original reviewers and peers, author provenance, index,
expanded candidate and project. Require the corresponding current compiler
and independent statement passes. A missing or stale response, an unrelated
review, or changed branch requires a separate proof turn. Every submitted
proof still needs the normal compiler, independent proof and route review,
integrated checks and delivery gates. Report changes to registrations and
coordinates separately from judgments. No historical replay is an approval.

### Scoped returns and supplemental sources

A compressed argument may combine a statement and its justification. The
controller may point to overlapping TeX ranges and multiple inferential
steps. A reader still decides whether a written proof is complete and how
to classify a repair. A writer may respond using a compact choice form for
an unchanged, compiler-bound proof. Restore the entire submission from an
exact template. Every added lemma must be used and distinct from the target.
Check the closure against the declared local context even if the allowlist
is empty. Missing choices and stale proof coordinates cannot confer approval.
Run the same compiler, independent proof and final checks on the expanded
result. Do not conflate a proof completion with the original argument.

Keep unresolved historical questions on their exact prior and aspect. Show
the citation use and the affected result where unambiguous. If this is the
only outstanding prerequisite, explain why a new source is required. Allow
unrelated work and safe snapshots. A supplemental check creates a separate,
scoped request preserving the parent's exact source bytes, entrypoint and
edition. Index new files separately. Each assigned comparison requires a
fresh independent disposition with a reason on the current evidence. A
filename, a related preprint, a Lean build or a parent verdict cannot settle
a missing journal comparison. A scoped review never changes the parent's
record or by itself establishes whole-paper acceptance. Refuse an in-place
resume under a different controller, but retain read access and live pause.

### Outstanding editions at individual citations

The dispute rules below apply to a real unresolved objection, an explicit
edition challenge or legacy evidence. For an ordinary availability gap use
the single-edition and documented-skip rules above.

A returned source packet may explicitly mark every challenged primary file
as unavailable or unresolved. When a prior independent reader challenged
exactly this set of background uses on the same proof and edition and the
author supplies identical primary bytes, record the open obligations after
unrelated work drains. A changed document, a partial set or an operative
citation retains normal bounded handling. Preserve both receipts and the
proposal. Do not infer a source judgment from a repeated title or wording.

Show each blocked source occurrence separately from prior-work questions.
If an author requests another revision despite marking a preprint verified,
keep the cited edition's last independent objection visible and identify
its provenance. A reference supplement can address that occurrence even
when novelty analysis is disabled. Bind the active return manifest twice,
on request resolution and input freezing, together with occurrence ID,
external result and owner. A fresh documentary packet and fresh explicit
independent source decision are mandatory. A confirmed error remains a
finding. An unresolved question or a skipped check cannot close it.

### Documentary returns and shared sources

For an independent source-only return on an all-background bibliography, bind
the latest negative author assignment to its exact review and the previously
committed submission. Recompute the complete list of use IDs, the four checks
per occurrence, their positive producers and the return scope. Expand a
source objection transitively across the same bibliographic key, document
hash or external result. Never use that shortcut for an operative application,
an ambiguous finding, a changed proof basis or an incomplete reading. Preserve
eligible records and document paths byte for byte. Missing review coverage
reopens the work. A changed artifact fails validation.

Reread the named edition and pinpoint for the returned family. Transport the
full bibliography to the independent checker in source order and require all
original checks. The author cannot change carried material or approve it.
Recompute final correspondence dependencies against the resulting inventory,
proof and use records. If historical review has already parked a named
occurrence and the independent source reviewer can work on that very use,
defer dispatch of the volatile whole-report reader until that review returns.
All unrelated work, including report drafting and correspondence, may proceed.

A reader supplement must carry the prior comparison and each linked citation
occurrence, preserving their potentially different owner nodes. Verify the
current source disposition, independent pinpoint judgment, and the statement
and proof aspects of the prior separately. Do not infer a bibliographic error
from an unavailable edition or reassign the prior's novelty assessment to a
citation.

### Repeated primary-source disputes across final readers

An author must not receive the same unresolved pinpoint indefinitely as a
new objection under a different reader name. After one author return, link
a repeated background-source objection only when the intake, inventory and
checked proof receipts, cited occurrence, exact TeX span, owner, step,
external result, source decision and primary file hash agree. Preserve both
review identities, both author attempts and the full current assignment.
Track changes to ancillary files separately. Do not match by title or prose.
When a return contains several source objections, bind each occurrence and
require equality of the entire set, irrespective of order. A new, removed or
changed occurrence disables this shortcut. Each issue keeps its own decision.
A proposed correction in a separate file cannot change the frozen manuscript.
Changed proof inputs, a different primary document, mixed objections and
operative citations keep their ordinary review path.

A match can only escalate to independent adjudication. It cannot resolve a
finding, pass a check or promote a preprint to the cited edition. The
adjudicator must be distinct from the prior and current producers and
readers, read current attachments, answer every issue and complete the
ordinary review. Missing primary evidence stays open. The two submissions and all previous receipts remain available.

### Returning a mathematical step to the same author

Only a matching submitted draft and an exact prefix of its frozen feedback
identify previously presented events. Retain the entire history. A fresh
report finding must identify its assigned manuscript step. Names in the
objection may locate compiler-checked project declarations reachable from
the proof. The author decides which inference the code actually establishes.
A compact proof delta is available on a matching complete source manifest
and checked step bindings. Expand against the frozen template before normal
validation. Any change to the paper, code, dependencies, repairs or step
meaning remains subject to the ordinary evidence and review requirements.

After changes restricted to exactly the returned step locators, the program
may reattach a complete set of background documents from the same run,
author, registry, source and checked Lean files. All uses must be separate
from the returned steps. Preserve every original source file and its actual
author identity. Use the current proof records in the assembled proposal.
No review, edition identification or release decision follows from this
operation. Mixed findings, intervening returns or operative uses remove
this shortcut. Later checks must still validate coverage, independence
and each outstanding objection.


### Identity, migration and project maintenance

Keep the registered object, printed number, TeX label, source edition, revision,
declaration and proof location distinct. Compare both the written step and
the checked Lean expressions. A rendering-only difference gives no evidence
of a changed Lean term. Possible renames or merged objects require semantic
review. Version inspection cannot grant inheritance or write to either ledger.

A separate module layout operation requires an exact inventory and check,
an unused destination, a matching move plan and explicit trust in the build.
Preserve the original code bytes in each moved module. Document forwarding
imports, changed declaration locations, types, bodies, additions and removals.
Rebuild and replay the resulting archive. Publish it as a candidate with its
own diagnostic results. New source correspondence, author attribution and
formal acceptance require ordinary verification of the new edition.

