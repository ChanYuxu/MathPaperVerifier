# Coordinating one problem across the four skills

Read for an authorized multistage run, rerun or cross-stage repair. A local
polish, status inspection or limited audit does not start the whole pipeline.
Use the role skills for mathematical work; this contract prevents integration
mistakes, not mathematical mistakes. Optional working records below are ordinary
checkpoint files, not new fields required by the Collector Store schema.

For skill maintenance and the community methods adopted by each role, see
[the integration note](SKILL-INTEGRATION.md). Research runs load the role's
relevant method references rather than this full provenance inventory.

## One target, current evidence and a visible result

At intake, save the exact problem identity/target, requested outcome, designated
source version, current four run paths and existing upstream exports in one
small working index. Reuse a stable problem identity across roles. A rerun has
new evidence/reviews while retaining its relation to the earlier result; it is
not automatically a newly discovered theorem. Verify an incoming export's
actual files against its manifest before adopting any claim.

Carry a substantive problem handoff in each receiving stage's frozen input or
checkpoint, rather than relying on similar run titles or a flat metadata stub.
Use the same stable problem `id`/`canonical_key`, meaningful mathematical title,
and nested `question` containing the exact statement, assumptions and success
criterion. For example, the existing helper recognizes this ordinary JSON shape:

```json
{
  "problem": {
    "id": "STABLE-QUESTION-ID",
    "canonical_key": "field/exact-question",
    "title": "Mathematical question title",
    "question": {"statement": "Full target with its definitions and quantifiers"}
  }
}
```

Actual handoffs include the full substantive context, not these illustrative
strings. Retain genuine upstream run/export references where available. Check
the cross-stage links at intake; repair missing evidence through a new genuine
handoff checkpoint, preserving frozen inputs. Do not fabricate problem records,
edit UI data or claim verdict transfer merely to make stage cards link.

Distinguish a frozen input tree hash from a raw file hash. A source binding
may cover an input file/tree or a file in a named additional source artifact,
as defined in the Verifier report format. An additional artifact's manifest
hash is not automatically a valid source-file hash. Exact TeX/PDF excerpts
still need their own byte/file bindings. Do not substitute either hash kind for the other
when identifying the current clean manuscript or a displayed source fragment.

Identify which deliverables are requested and what would support them. Keep
literature status/priority, informal proof, statement/model fidelity, original
prose proof, Lean proof route, actual checks, delivery and human approval
separate. State decisive unread sources at intake; do not first discover that
the novelty gate is open while assembling the Writer's final report.

| Transition | Receiving stage verifies | Work that can continue with an open gate |
| --- | --- | --- |
| Collector → Prover | Exact target/definitions; author-posed versus researcher-defined origin; closest original statements; explicit unread-source queue | A self-contained proof can proceed with priority unresolved. An unread result cannot serve as a premise. |
| Prover → Verifier | Frozen full argument and claim DAG; original target; endpoint/model conventions; actual internal challenge; external premises and reuse origins | Inventory/translation may start on a draft, but draft claims do not inherit acceptance. |
| Verifier → Writer | Actual current source/clean-TeX hash; accepted export/subject/review; complete correspondence and proof-route distinctions | Writing may proceed as a draft. Verification badges require the exact current version. |
| Writer → final delivery | Exact clean/marked/report bytes; all requested files; actual rebuild/render receipts; per-requirement outcomes; final delivery review | Priority or author approval stays visibly unresolved; delivery passing never silently passes those gates. |

Carry the complete required evidence once through the recording helper. Keep a
compact index for readers and reviewers instead of making additional ad hoc
recursive export mirrors. Self-contained exports may legitimately duplicate
evidence; do not delete historical copies or replace them with nonportable
absolute links merely to reduce size. Check archive size and links before delivery.

## Cheap checks before expensive review and kernel replay

For structured candidate/report review and Verifier preflight, freeze exactly
one JSON object file as the subject checkpoint. Freeze source/excerpt/project
folders separately as evidence; a directory containing report, manifests and
other JSON files is not a single JSON subject. Bind both artifacts in the review
packet. Preserve each excerpt's relative path within its frozen artifact and
check that it resolves, with the expected hash, after copying the packet away
from `work/`. A descriptor never replaces the source files a reviewer must read.

For a manuscript, review the first coherent draft's prose and technical-section
openings before freezing final verification/delivery inputs. Resolve authorized
editorial repairs early, retaining the separate full mathematical/source and
final acceptance against the manuscript's frozen catalog.

1. Build the source inventory from the current source, including detached
   proofs and substantive context/comparison passages. Keep one maintained
   binding table; derive duplicated source/node/Writer views from it. Planned
   interfaces belong in a clearly labeled plan, not contradictory current fields.
   Trace statements and proofs to local definitions and operative lemmas;
   an acyclic graph can still omit a prerequisite. Keep background context edges
   separate from every definition/fact actually needed by a node.
2. Freeze the inventory and use the [Step 2 graph check](../.agents/skills/pmr-verifier/references/inventory-tools.md#freeze-and-check-the-source-graph)
   before its native coverage review. The tool checks the recorded source and
   dependency structure. The reviewer reads the source for omissions and
   examines the mathematical role of each edge.
3. Specify every source-facing interface before the final proof pass, including
   operative prose. Print actual expanded types and check the full original
   binders/hypotheses/conclusion against them, including premises unused by a
   stronger internal proof. A stronger internal result needs an
   exact public wrapper or a justified, exactly located internal proof fact.
   Definitions also need source-domain interfaces when generalized internals
   differ from the printed scope. Inspect reviewers' detailed assumption/model/
   conclusion comparisons and strict preflight diagnostics, not just a headline
   pass. Repair actual declarations and mappings rather than relabeling a
   mismatched relation. Resolve these issues before freezing the code for costly
   whole-project checks.
4. Freeze the source-only project and use the
   [Step 5 check plan](../.agents/skills/pmr-verifier/references/check-tools.md).
   The runner creates isolated trees and binds the actual build, catalogue,
   placeholder and replay evidence to the planned modules and declarations.
5. Give the checked packet to a fresh semantic reviewer, then freeze the Step 6
   report with the checked handoff. Inspect recorded gates with final preflight
   and request the independent whole-report review. Reviewers still inspect
   the source mathematics and actual Lean code.
6. Freeze the current acceptance decision and package that exact receipt. Use
   the [Step 6 acceptance tools](../.agents/skills/pmr-verifier/references/acceptance-tools.md)
   and [Step 7 delivery tools](../.agents/skills/pmr-verifier/references/delivery-tools.md).

```text
python3 scripts/research.py preflight RUN --subject INVENTORY-ID --phase inventory
python3 scripts/research.py preflight RUN --subject REPORT-ID --phase final
```

These commands support **Verifier** records only, create no events, do not
execute Lean and always return `acceptance=false`. A nonzero exit identifies
record inconsistencies or missing recorded gates. Final preflight does not
replace the separately bound final native whole-report review. A limited audit
can intentionally retain blockers; report its actual scope rather than trying
to manufacture a passing preflight.

## Recheck according to what actually changed

For Verifier revisions, run `research.py change-impact RUN --subject REPORT`
after freezing the current report and its actual Lean catalogue. The command
computes candidates from both editions, including the transitive dependents
through private and supporting declarations. For reports with a source
registry, `review-packet` supplies separate statement and proof queues and the
current reference comparison. Review each queued node and dimension and record
whether it actually needs a change. Use the table below to decide what
evidence and checks apply. The candidate calculation does not schedule work or
choose a proof strategy.

| Change | Required follow-through |
| --- | --- |
| Lean source, model, wrapper, dependency or pins | Recheck affected mathematical/dependency closure; freeze current code and rerun the required current project checks/replay before strict completion; fresh affected semantic and final reviews. |
| Mathematical source statement/proof/operative excerpt or graph | Recheck coverage and affected source/proof/graph judgments; invalidate changed bindings. Reuse machine receipts only if their exact proof/source/config inputs remain unchanged and still support the current obligation. |
| Editorial prose only | Refresh manuscript/excerpt bindings and review the exact changed source scope and its rendered result. Unchanged Lean inputs retain only their original check scope; obtain current manuscript correspondence and final report/delivery review. |
| Mapping metadata only | Correct every current view, freeze a new report, preflight and obtain fresh final report review. Unchanged Lean inputs do not require pretending a new build was run. |
| Marking/layout/report PDF/HTML only | Rebuild/render/inspect affected delivered documents and check links; fresh final delivery review on the new bytes. Do not replace manuscript or mathematical verdicts with presentation judgments. |

This is not permission to carry a passed verdict onto a changed subject. Reuse
unchanged evidence with its original identity and explicit scope; record why it
still applies. A genuinely revised reviewed subject gets a fresh native reviewer.
Use a fresh native session ID for each review stage in a run. Within a single
Verifier Step 3 sweep, the same independent reviewer can register reviews for
distinct nodes of one frozen graph. A revised candidate for the same node
requires a fresh reviewer. Identical submissions recover idempotently.
Preserve additional scope notes as history and use the actual reviewer IDs.
Resolve conflicting reviews from original evidence, never by taking the first
or most favorable record.

## Operational recovery and final browser check

Save the returned checkpoint/review/export ID immediately after each successful
mutation. If subsequent telemetry or packaging fails, inspect that saved result
and its actual manifest before retrying. Do not create another export or round
because a progress message failed. Project-wide `progress` uses neither `--node`
nor `--subject`; node-specific progress needs both together. These observations
never establish verification.

Before final delivery, browse the exact new run in all four stages. Confirm
cross-stage links retain this problem/current run, older runs remain selectable,
and the current problem is prominent. Exercise an actual definition, numbered
statement, operative prose interface, dependency selection/reset and delivered
PDF/report link. Compare the displayed original with the actual PDF/TeX and the
Lean snippet with frozen code, including result-type `let` bindings. Missing or
conflicting evidence stays unavailable/pending. Different valid proof routes
stay distinct from faithful reproduction and from failed compilation. Put
identifiers/hashes/command logs in detail views; show results and real blockers
first. Bind final visual receipts/screenshots to the exact delivery edition.

For software/skill maintenance, test these decisions in isolated fixtures and
read old real records without creating activity or new mathematical acceptance.
Changed live helpers may need a service refresh for later authorized work;
do not resume a research run just to demonstrate a skill improvement.
