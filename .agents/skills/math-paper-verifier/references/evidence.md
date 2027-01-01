# Version, repair and node-integration evidence

The program creates these records. Agent output supplies mathematics and semantic
judgments, never the authority to publish a receipt or revise another version.

## Repairs and formal closure

| Class | Required distinction and evidence |
| --- | --- |
| `routine_completion` | Same statement and core method, no added assumptions, routine omitted elaboration; exact original-target proof and independent classification |
| `local_repair` | Original location/error is preserved; corrected passage has a checked proof of the same statement, same core method, complete affected scope |
| `substantive_completion` | Same target but a substantial new lemma/argument; actual added lemmas must occur in the proof closure and avoid downstream circularity |
| `alternative_proof` | Same target, different method; actual original-target proof plus independent original-validity and route decisions; it does not establish the written proof was wrong |
| `statement_revision` | Revised goal is separately checked and displayed; old goal/status and assumptions remain visible; no automatic original acceptance |
| `translation_repair` | Prior checked Lean declaration/source from an exact imported baseline or committed current-run attempt, plus corrected code, exact current target and independent semantic review |

Every repair record includes original/revised spans, original/revised goals and
proof, original-certificate reference where available, original step IDs, added
lemmas, permitted dependencies and affected nodes. Use `translation_before: null`
for the other classes. A translation repair must cite an actual old check record;
it cannot invent old code. Independent `repair_decisions` explicitly record same
statement, same method, no added assumptions, complete coverage and resolution.
Disagreement is rework/open evidence, not a passing repair.

A local error requires a compiled certificate of the exact negated local goal in
its original context. A whole-theorem counterexample targets that whole theorem.
A compiler failure or a missing proof is not a mathematical refutation. An
unresolved gap may stay open even if another proof establishes the conclusion.

For a substantive gap, bind the exact source step and supply the frozen positive
local Lean check as well as the completed proof and independent repair decision.
A bibliographic/novelty finding cannot establish proof invalidity or waive route
review. An absent written proof is recorded as absent, without a fabricated error.

Definition/statement corrections are also tracked automatically in
`interface-revisions.json`, using committed actual before/after declarations,
types, bodies, bindings and previous reviews. They are not proof-repair goals:
an object-valued definition needs compilation and semantic review. Final review
must classify every history entry as translation repair, source update,
equivalent reorganization, review correction or unresolved. The program validates
coverage; the Agent decides the mathematical classification.

## Revision inheritance

For a new version, create a new run with `scope: "revision"` and a native baseline.
For a stopped run on the same edition, keep its original scope and select an
exact committed node-merge attempt as `baseline.subject`. A partial checkpoint
is explicitly marked partial; it does not manufacture a completed global
interface check. Already checked Lean code is reused; current check obligations
are bound to exact evidence, with the final isolated build/replay executed anew.
See [strict development receipt reuse](incremental-and-batches.md).
Unchanged source-only census/reviews can retain their
original identities; any changed source or task scope requires fresh review.
Use nullable `subject` for the baseline's current completed evidence, or select an
exact committed attempt/job checkpoint. Input and artifact hashes are validated
before importing. Old rules, verdicts and source bytes remain unchanged.

The program compares source statements/definitions separately from written proofs,
local premises, actual Lean types/bodies, imports, both dependency graphs, citation
occurrences, literature bytes and contribution records. Old removed edges still
propagate impact. Unbound convention changes conservatively invalidate all relevant
semantic reuse. Locator-only moves are shown separately. Supplemental IDs cannot
be reassigned to a different concept, including earlier graphs in the same run.

Review/code reuse keeps original session, role, version and artifact provenance.
Inherited evidence is never a new Agent session or new token usage. Incompatible
policy, changed source/type/body/environment or repair context requires fresh
review. Legacy imports supply proof material and validation records, not native
v2 semantic verdicts. All selected revision candidates receive a current independent
statement/proof/citation/contribution decision. Candidate counts and actual required
modifications remain distinct.

## Parallel branches and merges

A frozen DAG generates subsection statement and proof batches. Mutually dependent
subsection groups are joined; each item retains separate mappings, local goals
and review obligations. Statement batches wait for statement/context prerequisites;
proof branches wait for the frozen statement set and proof prerequisites. Literature
and independent census are separate ready branches. This version deliberately has
a global interface barrier before proof work; it does not claim cross-stage streaming.

The engine fixes branch base, node IDs and subsection files. Preflight checks actual
Lean evidence and independent review before a serial three-way merge. Postflight
recompiles/checks the merged sources, compares actual statement/body/proof/local-goal
bindings and rebinds unchanged inference positions to compiler-derived ranges.
An overlap rebases only the conflicting worker onto the current accepted head and
reruns its affected checks/review. No worker overwrites the integration head.
Rework cancels only attempts in the invalidated dependency cone. Unrelated live
workers continue; generation guards reject stale publications. Concurrent Lean
insertions at the same source gap may be combined, but must pass compilation and
the existing before/after statement, definition and proof binding guards.

Blind back-translation reads both `lean-only-packet.json` and `lean-support.json`.
The latter includes actual elaborated types, definition bodies and comment-free
source snippets for custom definitions, not just names and hashes. Manuscript
text remains excluded. Lean declaration line ranges are compiler-derived;
incorrectly hand-counted line numbers do not trigger mathematical retranslation.

Source-facing definitions and key reasoning belong in `PaperOrder/SectionNN.lean`,
one module per registered subsection; proof and statement positions may differ
across sections. `Support/` holds shared infrastructure. `PaperOrder/MainResults.lean`
imports the actual principal-result modules without duplicating their statements.
The reader offers paper order, actual folders and imports over the same code.

Publication records preserve the date at the precision of the cited source:
year, year and month, or calendar date. Search events keep their actual
calendar date. An independent reviewer checks whether the source and its
precision establish the priority claimed in the report.

## Replacement boundary

Use trusted `module:factory` plugins and capability/role bindings in the frozen
request. `execute(Task, Context) -> Result` stays stable. Node postflight uses the
configured checker as well as global checks. Fixed controller guards compare
individually reviewed node bindings and aggregate review coverage. The acceptance
kernel itself is not replaceable by a worker. Changing a plugin requires a new run.

A plugin is trusted executable code, not an adversarial sandbox. Protocol/session
separation is not proof of cognitive independence. Source-only historical isolation
controls the Lean dependency environment, not an Agent's prior mathematical knowledge.

## Portability conditions

A delivered ZIP includes exact project source, literal local source dependencies,
fixed dependency metadata and `REPRODUCE.py`. A clean local Mathlib is represented
by its exact credential-free Git pin; no private Mathlib copy is created. General
computed Lake dependency paths, modified local Mathlib and unavailable dependencies
need an explicit compatible dependency/tool adapter. Failures preserve the run and
receipts; they never count as successful reproduction. The test suite exercises
local source relocation and actual extracted-source rebuilds without network access.
For a local TOML Lean package, bundle its declared targets and local import
closure, not unrelated research folders under a shared package root. Custom
target globs, non-TOML target inventories and native/resource dependencies need
an explicit adapter; an extracted rebuild remains mandatory.

## Reader questions and annotations

The optional `reader_assistant` role is a replaceable explanatory sidecar using
the configured local runtime. It receives version-bound source/Lean evidence,
records actual sessions and usage, and supports cancellation. Reader answers and
human/approved AI notes do not edit formal receipts, source, code or acceptance.
Offline copy/import/export preserves version/node binding. A proposed source
amendment must enter a new revision task, never overwrite the frozen edition.
