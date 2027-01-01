# Parallel core proof authors

This protocol is internal to a fresh, continuous paper run. The user launches
the verifier once. The primary native session chooses the mathematics. Only
the controller launches proof workers. Never launch nested verifier runs.

## Queue and release

While the lead is active, the controller protects up to core_proof_workers
native places. It leaves room for the lead, two readers and the existing
compiler allowance. For eight processes and three proof workers this allows
four ordinary native launches, three proofs and one compiler. Other native
roles share those four places. At zero proof workers there is no reservation.
Provider cooldown, cancellation, input hashes and exclusive leases still apply.
A reservation or a dispatch is not a completed branch. Count native starts
and verified integrations separately. Unused capacity returns on team close.

Submit stable independent groups together and continue writing unleased
sections. Read `queue_seconds` separately from worker time. The controller
checks available seats before returning a waiting request. After 120 seconds
a busy pool of at least eight process places can extend the wait once to at
most 300 seconds from reservation. Both limits are capped at one quarter of
the worker timeout. A lease never bypasses admission or the pre-dispatch
contract check. Reclaim a group explicitly if progress depends on it.
Wait for the controller to release the lease before editing the file.

## Isolated formalization

With sequential execution or a stop at formalization, use the provisional
backbone. No checked inventory is scheduled during this phase. Use only
`prepare(..., draft=True)` with an exact literal proof or inner line range.
Keep ambiguous assignments with the lead. Do not wait for an inventory board.
Read `status()` for changes and `status(full=True)` for guides and hashes.
Read each ready proposal against the frozen passage and call `adopt` only on
agreement. Wait for integration before using the result. Reclaim only a failed,
obsolete or declined assignment that still has a lease.

The controller checks the frozen interface and compiles both the isolated
and integrated text. A `candidate-only` binding in `binding.json` grants no
approval. Leave the inert draft marker untouched. Map the actual full theorem
in `candidate-map.json` if needed. A helper does not discharge a larger claim.
Verification must still establish the source correspondence and proof route.

## Advance orders

When a shared interface is stable but the checked inventory has not arrived,
use the copied mpv_core.prepare helper. The keys are exact TeX labels or
pairs of source filename and first proof line. Use a single target file.

    from mpv_core import prepare
    prepare("left", "PaperOrder/Section03.lean",
            {("paper.tex", 123): "theorem Paper.left (n : Nat) : n = n"},
            "Apply the shared reflexivity lemma.")

With a concurrent registry the default above waits in awaiting_inventory. For an exact literal proof environment
use the same call with the final keyword argument draft=True to start before inventory.
For a smaller argument strictly inside one proof use a three-part key.

    prepare("inner-a", "PaperOrder/Section03.lean",
            {("paper.tex", 128, 131): "theorem Paper.innerA (n : Nat) : n = n"},
            "Apply the shared lemma to this step.", draft=True)

Use the actual file and exact inclusive lines. Only one explicit range per order.
The lead chooses the boundary and prerequisites. Shared labels, nested proofs,
ambiguous slices and partial lines should wait for the checked graph.
For independent inner arguments in one module, prepare separate range orders on
the same untouched base. Each compiler uses a private copy. Read and adopt all
ready proposals individually, explicitly reclaim failed peers, then wait for
integration. The controller compares all names, source ranges, input hashes and
dependencies and appends the approved blocks together in manuscript order.
The joint rebuild and independent statement and proof checks remain mandatory.
Continue on unreserved material. The controller matches each source anchor
exactly once and rechecks the target, imports, controls and ownership before
dispatch. Reclaim obsolete orders, or use a fresh key after a decline.
Use submit for an already checked board. Do not send both for the same work.

During a core proof only, three recent native Lean diagnostics on that
target may justify one extension up to 300 seconds. The number of reported
errors must strictly fall and the first local failure must advance. Global
heartbeat errors remain in the count. All extensions together stay within
the configured hard deadline. A diagnostic is only a scheduling signal.
The controller still builds the branch and the integrated project.

## Lead decisions

1. Plan the source argument and the faithful Lean representation first.
   Keep shared definitions, instances, reusable API lemmas and all
   paper-facing statements under the lead's control. Test representative
   uses. Shared paper definitions remain in their assigned paper sections.
2. While awaiting a checked inventory, work on common prerequisites.
   Read `author-board.json` and the matching `author-plan.json`. Consult
   `core_proofs.sections`, `requires`, and `do_not_overlap`. The independent
   example is a suggestion. Check every premise against the original.
3. Prepare each target's actual proof file with compilable imports and closed
   namespaces. For a cross-section claim, put its proposition in the statement
   file, then use that proposition as the proof target. Group related theorems
   in the same proof module in dependency order. Retain hard-to-split mutual
   arguments, new common definitions and ambiguous routes with the lead.
4. When `request.json` exposes `core_proofs`, send independent groups in one
   turn. Use actual registry IDs and fresh fully qualified theorem names.
   Each header is one line without the proof assignment. For example, in
   the lead's task directory with illustrative synthetic names,

```python
from mpv_core import submit, status, adopt, reclaim
submit("left", {"L": "theorem Paper.left (n : Nat) : n = n"}, "Apply the shared reflexivity lemma.")
submit("right", {"R": "theorem Paper.right (n : Nat) : n = n"}, "Follow the second original proof.")
```

Continue work on unreserved material. Never duplicate a pending proof or
edit its target or prerequisites. A draft may start after intake and compilation of its pinned prerequisites.
With a concurrent registry only an exact match to the checked inventory releases it to the lead.
For isolated authoring follow the separate handoff above. The process scheduler controls all seats.
The optional `core_proof_workers` setting defaults to two with seven available
workers and three with eight or more on the continuous profile. Zero disables
this facility. A managed scaffold and a capable native adapter are required.

## Ownership and returns

| State in `status()["groups"]` | Lead action |
| --- | --- |
| declined | No lease. Read the reason and fix the conflicting assignment before using another key. |
| awaiting_binding | The worker returned a draft. Continue other work until the checked source and header match. A mismatch requires reclaiming the task. |
| queued, running | Work elsewhere. Shared read-only inputs may overlap. A write/read conflict prevents dispatch. |
| ready | Review the mathematical argument, guide and exact text in `core-proofs/<group>/proposal.lean`. Call `adopt("left")` only if faithful. |
| integrated | The controller rechecked the affected source scope and appended the reviewed bytes. Inspect the result in the lead tree. |
| invalidating, reclaiming | Wait for the old process to finish cancellation before taking over. |
| returned | Inspect the failed contract, source or compiler record. Use `reclaim("left", "specific reason")`. |
| reclaimed | The lead is responsible for completing or repairing this proof. No automatic retry. |
| unfinished | The lead ended with unresolved work. Continue through the formal author path. |

A worker reads the frozen paper, the assigned proof and any available checked steps,
the lead's route, the exact Lean headers and an isolated project. It edits
only indented tactic bodies between the fixed headers and end markers.
Use local `have` statements. Return a precise mathematical gap or incompatible
interface to the lead. Never silently substitute a new proof route.
The controller verifies returned text and compiles it separately. A changed
import, source premise, relevant citation, definition or proof passage
invalidates the affected proposal. The lead must resolve any remaining issues.

## Handoff

Read the integrated code against the paper, run the normal incremental
project checks and submit every file. The controller checks the joint import
of integrated proof modules, records all producer sessions and measured usage,
and keeps aborted work separate. Each worker is an author and must remain
excluded from independent review. No branch or joint check supplies formal
acceptance. The full source alignment, theorem and proof review, citation,
kernel, replay and delivery criteria remain mandatory.
