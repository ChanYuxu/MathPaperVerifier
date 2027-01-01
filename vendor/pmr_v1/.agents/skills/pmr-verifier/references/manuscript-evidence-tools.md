# Manuscript evidence and disposition

Use this contract when the frozen run lists `verification_manuscript.py` under
`rules.files`. Read the frozen rules when resuming earlier runs. Source
spans use the normal [source-span command](source-registry.md) and records live
in the report's `source_registry`.

## Step 2. Main results and cited premises

- Mark each selected primary result with `is_main: true` and add its node ID
  to `main_results`. Each entry has `source` (a manuscript span supporting the
  result's role) and `reason`. Run `verify-graph` and independently review
  the identity and coverage of the main results. Changing this registry
  requires another Step 2 graph freeze.
- For every operative citation, register its own use ID and original proof
  step. Add an `id` to every premise. Give the original condition, its local
  source span or supporting node, or a `missing` reason. Supply a
  `hypothesis_source` span where a condition has an exact location in the
  cited excerpts. Include convention or definition excerpts needed to recover
  implicit assumptions.

## Steps 4–5. Citation and contribution evidence

Each operative use's Lean annotation adds `applicability` with
`instantiation` and `conclusion` text and a `premises` object keyed by the
frozen premise IDs. Each entry has a `state` (`matched`, `missing` or
`unresolved`), a specific `reason`, and optionally `lean`
({`name`, `type_sha256`}). The program checks the binding to the declaration
and its actual proof. Add `--inspect LEAN_NAME` to the proof audit if an
imported witness is referenced. The independent proof reviewer judges whether
the supplied witness or the local context meets the original premise.
`proof-preflight` reports binding problems. Correct the annotation and audit
before sending the packet to review.

In `source_evidence_review.uses` provide a separate row for each use in the
packet. For proof uses include `decision` (`applicable`, `not_applicable`
or `unresolved`), `reason`, `attribution` (`correct`, `incorrect` or
`unresolved`), and a `premises` table with each `decision`
(`met`, `missing` or `unresolved`) and `reason`. Step 5 also reviews
context citations using `decision: context` and an attribution decision.
The coverage check rejects an applicable use with any premise left open.

Add `contributions` to the Step 5 draft. Each record supplies the associated
main `nodes`, verbatim `claim` span, and a `kind` selected from
`statement`, `proof`, `generalization`, `construction`, `counterexample`,
`problem_solution` and `exposition`. Record `search.as_of` (ISO date),
`queries` (`source` and `query` for each search or citation traversal),
`limits` and optional `followups`. For a main result without a novelty claim,
use `exposition` and bind the actual presentation in the manuscript.

Key `comparisons` by registered external result ID. Give `relation` and
`reason`, the exact prior source, and `prior_proof` (`stated_only`,
`proved` or `unresolved`). Bind `proof_source` if the prior proof is
available and checked, in the same registered source file or a registered
supporting source. Relation values are `same_statement`, `special_case`,
`reduction`, `strict_extension`, `different_proof`, `different_model`,
`partial_solution`, `does_not_cover` and `unresolved`.
`publication` in the comparison and `manuscript_publication` in the
contribution each contain a
`date` and a frozen `source` supporting that date. Optional `lean` is an
array of proved comparison bindings. Use the certificate itself to check the
mathematics, including both sides of an equivalence and the witness needed for a
strict extension. Build evidence is checked separately from these judgments.

In the Step 5 source review add the same `contributions` keys. Each row gives
a `decision` (`precedent`, `reduction`, `extension`, `distinct_proof`,
`not_found`, `no_claim` or `unresolved`), `reason`, and `comparisons`
with each decision (`supported`, `different` or `unresolved`) and reason.
Assess the author's precise wording separately using `claim_supported` where
the evidence supports a yes/no judgment. An earlier-date conclusion needs
frozen evidence for both dates. `not_found` describes the recorded search
when relevant leads have been addressed.

For a `problem_solution`, a `problem` entry can bind the exact public
problem and its subquestions. Set `result` to its registered external result
ID. Key `parts` by stable subquestion IDs. Each part gives a `source` span
inside that result's registered excerpts, `claimed` (`full`, `partial` or
`none`), and the contribution's `nodes` that address it. The independent
`problem_parts` review covers the same IDs with `solved`, `partial`,
`open` or `unresolved` and a reason. A claim of full coverage needs a
reviewed full solution for the parts claimed in full.

For a comparison with a constrained set of available results, give its Lean
binding a `dependency_boundary` array of exact declaration bindings. The
program audits the reachable types and bodies and checks the declared
boundary. A theorem outside the boundary must be removed or independently
justified and registered in the permitted background. Review the provenance,
date, mathematical role and applicability of the permitted results.
For a verified reduction or strict extension also use the
[isolated comparison command](historical-comparison-tools.md) and its
independent scope review.

## Steps 3–5. Local Lean obligations

For runs that freeze `verification_assurance.py`, put the selected checks in
the Step 5 draft's `source_registry.obligations`. Choose them based on the
mathematical risk and the authorized scope. Apply the
[mandatory triggers](verification-contract-tools.md#steps-35-when-a-local-lean-check-is-required)
first. Each record has a stable ID,
`node`, `kind`, `claim`, and `goal` as a Lean binding
(`name` and `type_sha256`). The goal declaration specifies the actual local
proposition, including all operative hypotheses.

| Kind | Source anchor |
| --- | --- |
| `statement_clause`, `model_bridge`, `representative_instance`, `construction` | `source` inside the frozen statement, such as the relevant clause of a split conclusion, construction or boundary case |
| `proof_step` | `step` in that node's frozen proof map |
| `citation_premise` | `use` and `premise` identifying this application and its instantiated hypothesis |
| `citation_conclusion` | `use` identifying the conclusion and its local conversion |

List each local premise in `context` with `claim`, `source` and `state`
(`available` or `pending`). Supply an audited `lean` binding and
`outcome` (`proved` or `refuted`), or use `pending`. The default for a
registered obligation is required. Use `required: false` for an additional
diagnostic check. The program only matches required obligations to mandatory triggers.
Where dependency control matters,
give the permitted `dependency_boundary`.

`lean-check-plan` selects the named targets and `lean-check-run` asks Lean
to compare each certificate with the exact goal or its negation in the
isolated rebuild. Generate a fresh `review-packet` after the checks.
The Step 5 review adds `source_evidence_review.obligations` with the same
IDs, decisions `consistent`, `different` or `unresolved`, and reasons.
The reviewer checks the proposition, the hypotheses available at that point
and the proposed correspondence. A required local refutation of an original
step or citation application goes through the finding and disposition below.

## Steps 4–6. Verify a manuscript repair

Freeze the revised text with `checkpoint` and bind its excerpt with
`source-span --artifact`. In the Step 5 draft, register
`source_registry.repairs` by stable repair ID. Each repair has `node`,
`kind` (`local_fix`, `substantial_completion` or `statement_revision`),
`revised_source` and `reason`. For a proof repair, set `step` to the
affected original inference. Keep the manuscript input and its original
proof assessment as the basis for that inference.

- `claims` maps each affected original public declaration to an exact
  `goal` and proved `lean` binding. For a statement revision, use separate
  Lean targets for the revised claims and identify each by a stable key.
- `steps` maps the repaired and affected frozen step IDs to their actual
  `goal` and `lean` evidence. For a proof repair include the changed step.
- `additions` gives the checked `goal`, `lean` and mathematical `role`
  of each added substantial lemma. The check traces the certificate from
  the revised proof to its recorded steps and additions.

Step 5 reviews every registered ID in `source_evidence_review.repairs`.
Give `decision` (`verified`, `needs_work` or `unresolved`), `reason`
and `method` (`preserved`, `changed` or `unresolved`). For a verified
proof repair, record `original_issue` as `gap` or `invalid` in agreement
with the independently reviewed original Step 4 inference. The program
requires the original claims, the repaired step and actual checked Lean
paths before accepting a same-statement repair. The revised excerpt,
certificates and independent decisions are available from the node in the
live and offline reports. Use the ordinary revision baseline when a new
manuscript edition is itself the target.

## Steps 4–6. Evidence of a defect

For a theorem refutation, formalize the negation of the entire frozen
interface, retaining its assumptions and quantifiers. Start with the usual
Step 4 take receipt. Run the dependency audit with
`--compare-not INTERFACE COUNTEREXAMPLE`, then run
`interface-check --stage complete --take ID --refutation COUNTEREXAMPLE` with
the ordinary subject, project, catalogue and audit arguments. The proof
receipt records the refuted interface. Review the original inference and the
counterexample using the usual proof preflight and handoff. A refuted result
cannot supply a proved prerequisite to another branch.

Record each Step 5 finding in `source_registry.findings` under a stable ID.
Every entry gives `node`, `kind` and a precise `reason` and consequence.

| Kind | Required binding |
| --- | --- |
| `theorem` | The checked Step 4 refutation receipt through the report's node mapping. |
| `proof_step` | Frozen `step` ID, `local_claim`, and `goal` and `lean` declaration/type bindings. The check plan compares the certificate with the negation of that local inference. Independently check its exact local premises and the scope of the counterexample. |
| `citation` | The `use` ID and `issue` (`applicability` or `attribution`). Include the source/use comparison and relevant premise judgments. |
| `contribution` | The `contribution` and `result` IDs with the specific endorsed prior comparison and a false `claim_supported` judgment. |

The Step 5 source review gives every finding a `decision` (`confirmed`,
`dismissed` or `unresolved`) and a `reason`. The separate Step 6 reviewer
checks the exact report, audit scope, confirmed findings and unresolved items.
A passing review of evidence can support a confirmed problem with the original.
`acceptance-check` distinguishes `accepted`, `completed_with_findings` and
`interim`, and supplies `assessment.manuscript_review` and `return_to`.
Save and deliver the current receipt. Use an interim receipt when another item
is open or a repair is proposed. Bind a revised manuscript using the normal
[revision baseline](acceptance-tools.md) and retain the original outcome.

The live workspace and `report.html` show the same main-result registry,
individual citation evidence, scoped comparisons, defects and impact paths.
The retained evidence is in `source-evidence.json` and the formal disposition
is in `assessment.json` and `acceptance.json`.
