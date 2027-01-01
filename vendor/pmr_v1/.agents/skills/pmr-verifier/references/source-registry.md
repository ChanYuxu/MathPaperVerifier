# Program-checked source registry and proof comparison

Add `source_registry` to the same frozen JSON subject as `nodes` and `inventory`.
Use `schema_version: "pmr-verifier-source/1"`. For a run with a frozen
`verification-task.json`, the program derives the proof-route requirement from
that file. Leave the registry's optional `proof_route_required` field out or
match the recorded policy. Older runs without an intake file continue to use
the registry boolean. Empty sections are objects. IDs are stable throughout
revisions. Every required source ID frozen at intake must appear as a
mathematical node in the inventory. Use the same inventory for the
index, graph and registry. Each mathematical node supplies
`statement_dependencies` and `proof_dependencies`. Their union equals
`dependencies`. Put background relationships in `context_dependencies`.
An item can occur in both operative lists.

With explicit `required_proof_ids`, the selected proofs must have complete
route evidence and independent correspondence review. Supporting results still
require source statements, operative dependency edges and actual Lean evidence.
Their written-proof comparisons may be omitted if outside the scoped request.
Any submitted observations about their routes stay visible in the report.

## Source spans and declaration bindings

A span has `file` (relative to the frozen input), `file_sha256`, `start` and
`end` (zero-based, half-open UTF-8 **byte** offsets), and `sha256` of those exact
bytes. Add `artifact` for a different frozen evidence checkpoint. For a PDF,
add the one-based `page` and integer `box: [x, y, width, height]` in points from
the upper left. In that case offsets are in the output of:

```text
pdftotext -f PAGE -l PAGE -r 72 -x X -y Y -W WIDTH -H HEIGHT -enc UTF-8 -layout FILE -
```

If the PDF text cannot be extracted, retain the page and outstanding visual
evidence in the report. A program-verified text excerpt requires reproducible
source bytes. Review formulas, layout and image-only source against the pixels.
For a TeX project, preserve the complete input tree and every span across files.
Use the actual printed PDF locator as well when available.

A Lean binding has `name` and `type_sha256` from the actual catalogue's
`expanded_type_fingerprint`. A Lean step fragment adds `source`, a span in
`project_artifact` whose file and range are checked against its compiler
declaration. Use node `lean_sources: {"Full.name": {"file": "...", "sha256":
"..."}}` to bind each mapped or supporting declaration's own file. The
primary `proof_sha256` remains compatible with existing single-file records.

Bind a detached proof at its actual location. Record separated spans without
including intervening unrelated text. A context citation includes its comparison
passage and bibliography locator. Freeze exact excerpts and relative evidence
files for reviewers, with the actual source and declaration context.

## Registry sections

- **`statements`** maps each mathematical node ID to its source spans. Include
  the node's `source_sha256` and `source_excerpt_sha256` pair, and additional
  operative conventions and clauses. Change review compares these separately
  from the written proof.
- **`definitions`** maps every unnumbered definition node ID to `number` (positive JSON integer),
  `definition`, `scope`, `spans`, `used_by` and `lean` (declaration bindings).
  Each span has `role` of `definition`, `condition` or `use`. `used_by` lists
  the mathematical nodes with this prerequisite. `bridges` optionally lists
  proved Lean bindings. Assign supplementary numbers in source order and keep
  established numbers across revisions. Open the paper to identify missing
  concepts, distinct scopes and theorem numbering. The checker verifies the
  submitted source spans and registered relationships.
- **`results`** maps each external result ID to `bib_key`, `version`, `locator`,
  `url` and `source` (the exact frozen external statement span). `correction`
  can record the originally printed locator and the reason for a corrected
  locator. When one result cites separated clauses or more than one page,
  keep its primary span in `source` and bind the remaining exact spans in
  `additional_sources`. Use `source: null` while awaiting the external statement.
- **`uses`** maps each citation-use ID to `result`, `node`, `role` (`proof` or
  `context`), `source` (the manuscript occurrence) and `application` (direction,
  instance and role). Proof uses also provide `premises` (each has
  `hypothesis` and either a bound `source` span or supporting `node` ID), and
  any proved `bridges`. Their `lean` records have one of these shapes:

| `lean.status` | Additional data |
| --- | --- |
| `proved` | Lean binding and `coverage` describing the proved direction or result. The declaration must be a proof in the current audit and occur in a traced Lean proof path. Add `--inspect Full.name` to the audit for an imported declaration. |
| `conditional` | Lean binding of the defined proposition, `coverage`, and `parameter` naming the explicit binder of that proposition in the relevant public Lean type. The target stays conditional. Check downstream uses where the direct parameter no longer appears. |
| `different_route` | `reason` describing how the Lean proof avoids this citation. Review the original citation's applicability and the new route separately. |
| `unresolved` | `reason` identifying the missing result, source or applicability evidence. |

- **`proofs`** maps each proof node ID to `status` (`written`, `cited` or
  `unavailable`), `spans` (include detached proofs), `steps` and `references`.
  Each keyed step has `claim`, a `source` span within the proof, `uses` (source
  prerequisite IDs), `citations` (operative use IDs at this location), and
  `lean` (actual bound declaration/step fragments). A written proof requires
  its substantive steps. Prove steps with local arguments or small lemmas as
  appropriate. Keep the comparison at mathematical granularity.

Use the [Step 2 graph check](inventory-tools.md#freeze-and-check-the-source-graph)
to get extracted TeX reference candidates and diagnostics. Use each key under
`source_evidence.proofs[NODE].references` to account for that occurrence in the
report's `references`: `{"role": "proof", "target": "SOURCE-ID-OR-USE-ID"}` or
`{"role": "context", "reason": "..."}`. Review custom macros, PDF references
and implicit dependencies from the original. In final preflight, the program
also compares the compiled proof-term paths. A type-only mention, an
unexpanded import or an indirect path can require different interpretation.
Read the actual evidence rather than matching only names.

## Close external proof dependencies

Close in Lean every external proof dependency within the authorized scope.
For each result, cover every direction and instance the manuscript uses.
Keep hypotheses stated in the manuscript in the original theorem
interface. Review context citations for their actual role.

1. Use [Lean library lookup](lean-retrieval.md) to find reusable proofs in
   the pinned environment. Check the actual type, hypotheses, model and
   axiom dependencies. Bind the audited declaration and any proved
   bridges, and confirm the actual proof path.
2. Fill gaps by proving the direction, special case or bridge the manuscript
   needs. Read the original proof and follow relevant proof references.
   Record the exact Lean goal, substantive proof attempts and their outcomes
   in checkpoints linked to the registered result and affected uses.
3. Use `conditional` only after multiple substantive attempts, a documented
   search of the original literature and relevant proof references that found
   no usable proof, and a reasoned assessment that the remaining goal is
   unlikely to close in the near term within the authorized work. Record the
   sources checked, the exact blocker and what could unblock it. Keep
   unfinished work `unresolved` if these conditions have yet to be met.

For a conditional derivation, first verify the external statement and its
applicability. Preserve the frozen original target. Check a separate Lean
derivation with the external proposition as a named explicit parameter, for
example `ExternalResult → PaperTarget`. Record the parameter in the registry
and report the preflight's `conditional_targets` with their actual Lean
types and the affected `downstream` node IDs. A node marked `conditional`
still carries the premise. At each `check_discharge` node, locate and verify
how the proof supplies it. Use the frozen dependency graph to list affected
downstream nodes that still await formalization. Keep strict acceptance
pending for each original target whose added premise remains open. If the
external statement or its applicability remains unverified, record
`unresolved` and identify the missing evidence.

On the same evidence snapshot, review the external proof and each citation's
applicability separately. Use the current Lean audit to verify the proof
and its exact coverage. For each use ID, independently check the original
instantiation, each local premise and the conclusion bridge. Follow the
[local Lean check rules](verification-contract-tools.md#steps-35-when-a-local-lean-check-is-required)
for required premise and conclusion checks. Keep the original citation's
applicability decision when a verified alternative Lean route bypasses it.

## Independent review and deliverables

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
    A("Exact source<br/>and Lean proofs") --> B("preflight + review-packet<br/>Compare proof paths")
    B -->|"Review packet"| C("<b>Independent Agent</b><br/>Checks definitions, uses, routes")
    C -->|"Decisions by ID"| D("Bind decisions<br/>to packet digest")
    D -.->|"Evidence changes"| B
    D -->|"Current decisions"| E("<b>Step 6</b><br/>Assess report")

    classDef review fill:#EAF8F3,stroke:#83BCAE,color:#134638,stroke-width:1.2px;
    class C review;
    classDef milestone fill:#E7EFFD,stroke:#A3B9E1,color:#1D3763,stroke-width:1.2px;
    class E milestone;
    linkStyle default stroke:#416BC8,color:#2B50A2,stroke-width:1.9px;
    linkStyle 1,2 stroke:#1A856E,color:#116653,stroke-width:1.9px;
    linkStyle 3 stroke:#6E7C92,color:#475976,stroke-width:1.5px,stroke-dasharray:5 4;
```

Pass the current `review-packet` to an independent Agent. Use the following
structure in its final review of the report. All IDs come from the packet.
With explicit `required_proof_ids`, all those proofs need a route decision.
For other tasks, decisions cover all registered proofs.

```json
{
  "source_evidence_review": {
    "evidence_sha256": "<source_evidence.sha256>",
    "definitions": {"DEF": {"decision": "consistent", "reason": "<source and model argument>"}},
    "uses": {"USE": {"decision": "applicable", "reason": "<check each premise and bridge>"}},
    "proofs": {
      "THM": {
        "decision": "faithful",
        "reason": "<source and Lean route comparison>",
        "steps": {"STEP": {"decision": "corresponds", "reason": "<compare actual derivations>"}},
        "differences": {"PACKET-DIFF-ID": {"decision": "explained", "reason": "<role of the changed dependency>"}}
      }
    }
  }
}
```

Definition decisions are `consistent`, `different` or `unresolved`. Operative
citation-use decisions are `applicable`, `not_applicable` or `unresolved`.
Route decisions are `faithful`, `different_valid_route`, `failed`,
`not_in_manuscript` or `unresolved`. Steps use `corresponds`, `different`
or `unresolved`. Differences use `explained`, `different` or `unresolved`.
Confirm the role of each key inference and construction. Identical sets of
dependencies can produce different arguments. Explain any alternate proof and
keep the written proof's validity separate. Return the actual independent
review, including findings, even when some evidence remains incomplete.

Use [revision review](revision-review.md) for changed evidence. Preflight,
review and export bind the same intake. See
[acceptance](report-format.md#step-6-acceptance) for the status decisions.
[Manuscript evidence and disposition](manuscript-evidence-tools.md) adds the
main result registry, per-use premise reviews, literature comparisons and
version-bound findings for runs with the new manuscript policy.

